"""Validation of generated tool specs and of the arguments passed to tools. Stdlib only."""
from __future__ import annotations
import ast
import json
import re
from dataclasses import dataclass, field
from typing import Any

from .deps import valid_package

NAME_RE = re.compile(r"^[a-z][a-z0-9_]{2,39}$")
PARAM_NAME_RE = re.compile(r"^[a-z_][a-z0-9_]{0,29}$")
PARAM_TYPES = {"string", "number", "integer", "boolean", "list", "object"}
MAX_CODE = 20_000
MAX_TESTS = 6
MAX_PARAMS = 8


@dataclass
class Spec:
    name: str
    description: str
    params: list[dict]
    code: str
    tests: list[dict]
    dependencies: list[str] = field(default_factory=list)


def _is_type(value: Any, t: str) -> bool:
    if t == "string":
        return isinstance(value, str)
    if t == "boolean":
        return isinstance(value, bool)
    if t == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if t == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if t == "list":
        return isinstance(value, list)
    return isinstance(value, dict)


def coerce_args(params: list[dict], args: dict) -> tuple[dict, str | None]:
    """Check call arguments against the manifest. Returns (clean_args, error)."""
    declared = {p["name"]: p for p in params}
    if "__error__" in args:
        return {}, str(args["__error__"])
    unknown = [k for k in args if k not in declared]
    if unknown:
        return {}, f"Unknown argument(s): {', '.join(sorted(unknown))}"
    clean: dict = {}
    for name, p in declared.items():
        if name not in args or args[name] is None:
            if p.get("required", True):
                return {}, f"Missing required argument '{name}'"
            continue
        v = args[name]
        if p["type"] == "number" and isinstance(v, str):
            try:
                v = float(v) if any(c in v for c in ".eE") else int(v)
            except ValueError:
                pass
        if p["type"] == "integer" and isinstance(v, float) and v.is_integer():
            v = int(v)
        if not _is_type(v, p["type"]):
            return {}, f"Argument '{name}' must be a {p['type']}"
        clean[name] = v
    return clean, None


def validate_spec(raw: Any) -> tuple[Spec | None, list[str]]:
    """Strictly validate model output. Returns (spec, errors); spec is None when there are errors."""
    errs: list[str] = []
    if not isinstance(raw, dict):
        return None, ["The response was not a JSON object"]
    name = str(raw.get("name") or "").strip()
    if not NAME_RE.fullmatch(name):
        errs.append("name must be snake_case: 3-40 chars, letters/digits/underscore, starting with a letter")
    desc = str(raw.get("description") or "").strip()
    if not desc:
        errs.append("description is required")
    params_raw = raw.get("params")
    params: list[dict] = []
    if not isinstance(params_raw, list) or len(params_raw) > MAX_PARAMS:
        errs.append(f"params must be a list of at most {MAX_PARAMS} items")
    else:
        for p in params_raw:
            if not isinstance(p, dict) or not PARAM_NAME_RE.fullmatch(str(p.get("name") or "")) or p.get("type") not in PARAM_TYPES:
                errs.append(f"invalid parameter {p!r}: needs a snake_case name and type in {sorted(PARAM_TYPES)}")
                continue
            params.append({"name": p["name"], "type": p["type"], "description": str(p.get("description") or "")[:200],
                           "required": bool(p.get("required", True))})
        if len({p["name"] for p in params}) != len(params):
            errs.append("duplicate parameter names")
    code = raw.get("code")
    if not isinstance(code, str) or not code.strip():
        errs.append("code is required")
        code = ""
    elif len(code) > MAX_CODE:
        errs.append(f"code is longer than {MAX_CODE} characters")
    else:
        errs += _check_signature(code, params)

    tests: list[dict] = []
    tests_raw = raw.get("tests")
    if not isinstance(tests_raw, list) or not 1 <= len(tests_raw) <= MAX_TESTS:
        errs.append(f"provide 1 to {MAX_TESTS} tests")
    else:
        for i, t in enumerate(tests_raw, 1):
            try:
                if not isinstance(t, dict):
                    raise ValueError("test case must be an object")
                # Native JSON values are the preferred format. Accept the legacy
                # string-encoded fields so existing drafts/specs remain compatible.
                if "args" in t and "expected" in t:
                    args = t["args"]
                    expected = t["expected"]
                else:
                    args = json.loads(t["args_json"])
                    expected = json.loads(t["expected_json"])
                if not isinstance(args, dict):
                    raise ValueError("test args must be a JSON object")
            except (KeyError, TypeError, ValueError, json.JSONDecodeError) as e:
                errs.append(f"test {i} is invalid ({e}); provide args as an object and expected as a JSON value")
                continue
            clean, err = coerce_args(params, args) if params or not args else ({}, None)
            if err:
                errs.append(f"test {i}: {err}")
                continue
            tests.append({"description": str(t.get("description") or f"test {i}")[:120], "args": clean, "expected": expected})

    deps: list[str] = []
    for d in raw.get("dependencies") or []:
        if not isinstance(d, str) or not valid_package(d.strip()):
            errs.append(f"invalid dependency {d!r}")
        elif d.strip() not in deps:
            deps.append(d.strip())
    if errs:
        return None, errs
    return Spec(name, desc[:300], params, code, tests, deps), []


def _check_signature(code: str, params: list[dict]) -> list[str]:
    try:
        tree = ast.parse(code)
    except SyntaxError as e:
        return [f"code has a syntax error on line {e.lineno}: {e.msg}"]
    fn = next((n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "run"), None)
    if fn is None:
        return ["code must define a top-level function named run"]
    a = fn.args
    if a.posonlyargs:
        return ["run() must not use positional-only parameters; the harness calls run(**args)"]
    if a.vararg or a.kwarg:
        return ["run must not use *args or **kwargs; list each parameter explicitly"]
    names = [x.arg for x in a.args + a.kwonlyargs]
    declared = [p["name"] for p in params]
    errs = []
    for d in declared:
        if d not in names:
            errs.append(f"run() is missing the declared parameter '{d}'")
    for n in names:
        if n not in declared:
            errs.append(f"run() has undeclared parameter '{n}'")
    n_pos_defaults = len(a.defaults)
    no_default = {x.arg for x in a.args[: len(a.args) - n_pos_defaults]}
    no_default |= {x.arg for x, dflt in zip(a.kwonlyargs, a.kw_defaults) if dflt is None}
    for p in params:
        if not p.get("required", True) and p["name"] in no_default:
            errs.append(f"optional parameter '{p['name']}' must have a default value")
    return errs
