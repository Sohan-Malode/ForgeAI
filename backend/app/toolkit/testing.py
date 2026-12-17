"""Runs a tool's declarative tests in the sandbox and records the outcome."""
from __future__ import annotations
import json
import math
import re
from copy import deepcopy
from pathlib import Path
from typing import Any

from .sandbox import run_in_sandbox
from .spec import Spec
from .store import ToolStore


def same(expected: Any, actual: Any) -> bool:
    """JSON equality, with bool distinct from numbers and floats compared with a small tolerance."""
    if isinstance(expected, bool) or isinstance(actual, bool):
        return isinstance(expected, bool) and isinstance(actual, bool) and expected == actual
    if isinstance(expected, (int, float)) and isinstance(actual, (int, float)):
        return math.isclose(expected, actual, rel_tol=1e-9, abs_tol=1e-9)
    if isinstance(expected, list) and isinstance(actual, list):
        return len(expected) == len(actual) and all(same(e, a) for e, a in zip(expected, actual))
    if isinstance(expected, dict) and isinstance(actual, dict):
        return expected.keys() == actual.keys() and all(same(expected[k], actual[k]) for k in expected)
    return expected == actual


def evaluate(tool_dir: Path, tests: list[dict], *, timeout: float = 10, deps_dir: Path | None = None) -> dict:
    """Run declarative tests against the code in tool_dir (a saved tool or a temporary folder)."""
    results = []
    for t in tests:
        r = run_in_sandbox(tool_dir, t["args"], timeout=timeout, deps_dir=deps_dir)
        passed = r.ok and same(t["expected"], r.result)
        results.append({"kind": "generated", "description": t["description"], "passed": passed, "args": t["args"], "expected": t["expected"],
                        "actual": r.result if r.ok else None, "error": None if passed else (r.error or "output differs from expected"),
                        "duration_ms": r.duration_ms})
    n_pass = sum(x["passed"] for x in results)
    return {"passed": n_pass, "total": len(results), "ok": bool(results) and n_pass == len(results), "results": results}


_TOP_LEVEL_JSON_TYPES = (str, int, float, bool, list, dict)


def _return_contract(value: Any) -> tuple[bool, Any, str | None]:
    """Independently enforce the declared top-level JSON return contract."""
    if not isinstance(value, _TOP_LEVEL_JSON_TYPES):
        actual = None if value is None else repr(value)[:500]
        return False, actual, "Return must be a string, number, boolean, list, or object"
    try:
        json.dumps(value, ensure_ascii=False, allow_nan=False)
    except (TypeError, ValueError) as e:
        return False, repr(value)[:500], f"Return is not strict JSON: {e}"
    return True, value, None


def _contract_result(description: str, args: dict, value: Any = None, error: str | None = None) -> dict:
    passed = False
    actual = "No result"
    reason = error
    if error is None:
        passed, actual, reason = _return_contract(value)
    return {"kind": "contract", "description": description, "passed": passed, "args": args,
            "expected": "A successful call returning a JSON string, number, boolean, list, or object",
            "actual": actual, "error": reason, "duration_ms": 0}


def _requirement_edges(request: str, spec: Spec) -> list[tuple[str, dict, Any, bool]]:
    """Build only explicit, type-safe edge probes mentioned in the original request."""
    text = request.lower()
    words = set(re.findall(r"[a-z_][a-z0-9_]*", text))
    probes: list[tuple[str, dict, Any, bool]] = []
    rejects_empty = bool(re.search(r"\b(reject|disallow|forbid|invalid|error|raise|fail|must not|cannot|can't)\b.{0,40}\b(empty|blank)\b", text)
                         or re.search(r"\b(empty|blank)\b.{0,40}\b(invalid|not allowed|rejected|raise|error)\b", text))
    asks_empty = bool(re.search(r"\b(empty|blank)\b", text)) and not rejects_empty and not bool(re.search(r"\b(not|never|non)[ -]?empty\b", text))
    empty_zero = bool(re.search(r"\b(empty|blank)\b.{0,80}\b(return|result|output|count)\b.{0,30}\b(zero|0)\b", text)
                       or re.search(r"\b(return|result|output|count)\b.{0,30}\b(zero|0)\b.{0,80}\b(empty|blank)\b", text))
    for param in spec.params:
        p_name, p_type = param["name"], param["type"]
        named = p_name.lower() in words
        if p_type == "string" and asks_empty:
            if named or sum(p["type"] == "string" for p in spec.params) == 1:
                probes.append((f"Requirement edge: empty string for '{p_name}'", {p_name: ""}, 0 if empty_zero else None, empty_zero))
        elif p_type in ("integer", "number"):
            rejects_zero = bool(re.search(r"\b(not|never|reject|disallow|forbid|invalid|error|raise)\b.{0,30}\b(zero|0)\b", text)
                                or re.search(r"\b(zero|0)\b.{0,30}\b(invalid|not allowed|rejected)\b", text))
            if re.search(r"\bzero\b|\b0\b", text) and not rejects_zero and (named or sum(p["type"] in ("integer", "number") for p in spec.params) == 1):
                probes.append((f"Requirement edge: zero for '{p_name}'", {p_name: 0}, None, False))
            rejects_negative = bool(re.search(r"\b(no|not|never|reject|disallow|forbid|invalid|error|raise)\b.{0,30}\bnegative\b", text))
            if re.search(r"\bnegative\b", text) and not rejects_negative and (named or sum(p["type"] in ("integer", "number") for p in spec.params) == 1):
                probes.append((f"Requirement edge: negative value for '{p_name}'", {p_name: -1 if p_type == "integer" else -1.0}, None, False))
        elif p_type == "list" and re.search(r"\bempty list\b", text) and (named or sum(p["type"] == "list" for p in spec.params) == 1):
            probes.append((f"Requirement edge: empty list for '{p_name}'", {p_name: []}, None, False))
        elif p_type == "object" and re.search(r"\bempty (object|dict(ionary)?)\b", text) and (named or sum(p["type"] == "object" for p in spec.params) == 1):
            probes.append((f"Requirement edge: empty object for '{p_name}'", {p_name: {}}, None, False))
    return probes


def evaluate_suite(tool_dir: Path, spec: Spec, request: str, *, timeout: float = 10,
                   deps_dir: Path | None = None) -> dict:
    """Run model examples plus independent signature/return-contract and explicit edge probes."""
    model = evaluate(tool_dir, spec.tests, timeout=timeout, deps_dir=deps_dir)
    results = list(model["results"])
    contract_results: list[dict] = []

    # Model-authored expected values are checked separately from this output contract.
    for result in model["results"]:
        if result["error"] and result["error"] != "output differs from expected":
            contract_results.append(_contract_result(
                f"Return contract for generated case '{result['description']}'", result["args"], error=result["error"]))
        else:
            contract_results.append(_contract_result(
                f"Return contract for generated case '{result['description']}'", result["args"], value=result["actual"]))

    # Verify that optional declared parameters can actually be omitted and use their Python defaults.
    for param in (p for p in spec.params if not p.get("required", True)):
        args = deepcopy(spec.tests[0]["args"])
        args.pop(param["name"], None)
        r = run_in_sandbox(tool_dir, args, timeout=timeout, deps_dir=deps_dir)
        contract_results.append(_contract_result(
            f"Optional default: omit '{param['name']}'", args,
            value=r.result if r.ok else None,
            error=None if r.ok else (r.error or "The tool did not complete")))

    # Add edge calls only when the user explicitly asks for the corresponding boundary behavior.
    for label, override, expected, has_expected in _requirement_edges(request, spec):
        args = deepcopy(spec.tests[0]["args"])
        args.update(override)
        r = run_in_sandbox(tool_dir, args, timeout=timeout, deps_dir=deps_dir)
        if has_expected:
            passed = r.ok and same(expected, r.result)
            contract_results.append({"kind": "requirement", "description": label, "passed": passed, "args": args,
                                     "expected": expected, "actual": r.result if r.ok else None,
                                     "error": None if passed else (r.error or "Output differs from the explicit requirement"),
                                     "duration_ms": r.duration_ms})
        else:
            contract_results.append(_contract_result(
                label, args, value=r.result if r.ok else None,
                error=None if r.ok else (r.error or "The tool did not complete")))

    results.extend(contract_results)
    passed = sum(r["passed"] for r in results)
    return {"passed": passed, "total": len(results), "ok": bool(results) and passed == len(results), "results": results}


def run_tests(store: ToolStore, name: str, *, timeout: float = 10, record: bool = True) -> dict:
    deps = store.deps_dir(name) if store.manifest(name).get("deps_installed") else None
    out = evaluate(store.tool_dir(name), store.tests(name), timeout=timeout, deps_dir=deps)
    if record:
        store.update(name, tests_passed=out["ok"])
        store.add_history(name, {"kind": "test", "ok": out["ok"], "summary": f"{out['passed']}/{out['total']} tests passed",
                                 "details": out["results"]})
    return out
