"""Tool factory: request -> generated spec -> validate -> safety scan -> sandboxed tests -> (repair) -> draft.

Yields (step, status, summary, detail, args) updates for the activity card. Nothing is installed or enabled:
the result is always a DRAFT that needs the user's approval. Stdlib only; the model is injected.
"""
from __future__ import annotations
import asyncio
import json
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, AsyncIterator, Optional

from ..services.base import ProviderError
from .scan import scan_code
from .spec import PARAM_TYPES, Spec, validate_spec
from .store import ToolStore
from .testing import evaluate_suite
from .deps import valid_package

STEP_TITLES = ["Design the tool", "Write the code", "Check the code for safety", "Run the tests", "Save a draft for your approval"]
Update = tuple[int, str, str, str, Optional[dict]]

SPEC_SCHEMA: dict = {
    "type": "object",
    "properties": {
        "name": {"type": "string"},
        "description": {"type": "string"},
        "params": {"type": "array", "maxItems": 8, "items": {"type": "object", "properties": {
            "name": {"type": "string"}, "type": {"type": "string", "enum": sorted(PARAM_TYPES)},
            "description": {"type": "string"}, "required": {"type": "boolean"}},
            "required": ["name", "type", "description", "required"]}},
        "code": {"type": "string"},
        "tests": {"type": "array", "maxItems": 6, "items": {"type": "object", "properties": {
            "description": {"type": "string"}, "args": {"type": "object"}, "expected": {}},
            "required": ["description", "args", "expected"]}},
        "dependencies": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["name", "description", "params", "code", "tests", "dependencies"],
}

SYSTEM = """You write small, reusable Python tools for ForgeAI. Reply with JSON only.
A tool is ONE Python module with a function run(...). Rules:
- name: snake_case, 3-40 characters.
- run() takes exactly the declared params as keyword arguments (optional params need default values) and returns a JSON-serializable value (str, number, bool, list or dict).
- It must be a pure function: NO file access, NO network, NO subprocess, no eval/exec/open/getattr. Use only the standard library and import modules at the top of the file.
- tests: 2 to 4 cases. Each test must contain args as a JSON object and expected as the exact JSON value returned by run(). Do NOT encode either field as a JSON string.
- dependencies: [] unless a third-party package is truly necessary.
Example of the expected reply:
{"name":"word_count","description":"Count the words in a text.","params":[{"name":"text","type":"string","description":"Text to count","required":true}],"code":"def run(text):\\n    return len(text.split())\\n","tests":[{"description":"two words","args":{"text":"hello world"},"expected":2},{"description":"empty","args":{"text":""},"expected":0}],"dependencies":[]}"""


@dataclass
class FactoryOutcome:
    ok: bool = False
    name: Optional[str] = None
    summary_for_model: str = ""
    repairs: int = 0
    verification_candidate: bool = False


class ToolFactory:
    def __init__(self, provider: Any, model: str, store: ToolStore, reserved: set[str], *, options: dict | None = None,
                 gen_timeout: float = 300, test_timeout: float = 10, max_repairs: int = 2):
        self.provider, self.model, self.store, self.reserved = provider, model, store, reserved
        self.options, self.gen_timeout, self.test_timeout, self.max_repairs = options or {}, gen_timeout, test_timeout, max_repairs

    async def _generate(self, request: str, previous: Any, problems: list[str]) -> str:
        msgs = [{"role": "system", "content": SYSTEM}, {"role": "user", "content": request[:2000]}]
        if previous is not None and problems:
            msgs.append({"role": "assistant", "content": json.dumps(previous)[:8000]})
            msgs.append({"role": "user", "content": "That tool has problems:\n- " + "\n- ".join(problems[:24])
                         + "\nReturn the full corrected tool as JSON."})
        opts = {"num_predict": 2000, **self.options}
        return await asyncio.wait_for(self.provider.complete_json(self.model, msgs, SPEC_SCHEMA, **opts), self.gen_timeout)

    async def run(self, request: str, outcome: FactoryOutcome) -> AsyncIterator[Update]:
        yield 1, "running", "Designing the tool…", "", None
        yield 2, "running", "Writing the code (this can take a minute on a CPU)…", "", None
        spec: Optional[Spec] = None
        previous: Any = None
        problems: list[str] = []
        failing_step = 2
        introduced = False
        scan = None
        tests_out = None
        last_test_report: dict | None = None
        for attempt in range(self.max_repairs + 1):
            outcome.repairs = attempt
            spec, scan, tests_out = None, None, None
            try:
                raw = await self._generate(request, previous, problems)
            except asyncio.TimeoutError:
                problems, failing_step = [f"The model took longer than {self.gen_timeout:g}s"], 2
                break
            except ProviderError as e:
                problems, failing_step = [str(e)], 2
                break
            try:
                obj = json.loads(raw)
            except (json.JSONDecodeError, TypeError):
                problems, failing_step, previous = ["The reply was not valid JSON"], 2, None
                yield 2, "running", f"Attempt {attempt + 1}: invalid reply, retrying…", "", None
                continue
            previous = obj
            spec, errs = validate_spec(obj)
            if errs:
                problems, failing_step, spec = errs, 2, None
                yield 2, "running", f"Attempt {attempt + 1}: {errs[0]}; repairing…", "\n".join(errs), None
                continue
            if not introduced:
                introduced = True
                sig = ", ".join(p["name"] for p in spec.params)
                yield 1, "done", f"{spec.name}({sig})", spec.description, None
            yield 2, "done", f"Attempt {attempt + 1}: {len(spec.code.splitlines())} lines of Python", spec.code, None
            yield 3, "running", "Scanning the code…", "", None
            scan = scan_code(spec.code)
            if not scan.ok:
                problems = [f"line {f.line}: {f.message}" for f in scan.blocked]
                failing_step = 3
                yield 3, "running", f"Attempt {attempt + 1}: {problems[0]}; repairing…", "\n".join(problems), None
                continue
            warns = [f for f in scan.findings if f.severity == "warn"]
            yield 3, "done", "No blocking issues" + (f", {len(warns)} warning(s)" if warns else ""), "\n".join(w.message for w in warns), None

            deps = sorted(set(spec.dependencies) | set(scan.third_party))
            if deps:
                bad = [d for d in deps if not valid_package(d)]
                if bad:
                    problems, failing_step = [f"invalid dependency name(s): {', '.join(bad)}"], 3
                    continue
                spec.dependencies = deps
                plan = {
                    "model_tests": [t["description"] for t in spec.tests],
                    "independent_checks": ["declared return type and JSON compatibility for each model test",
                                           *[f"omit optional parameter '{p['name']}'" for p in spec.params if not p.get("required", True)]],
                    "requirement_edges": "Explicitly requested empty, zero, negative, list, and object edge cases where applicable",
                    "execution": "Complete suite runs in the sandbox after explicit package approval and installation",
                }
                candidate_manifest = {
                    "name": self.store.unique_name(spec.name, self.reserved), "description": spec.description,
                    "params": spec.params, "dependencies": deps, "requested_packages": deps,
                    "request": request[:500], "findings": [f.public() for f in scan.findings],
                    "tests_passed": None, "test_plan": plan, "model": self.model, "repairs": outcome.repairs,
                }
                try:
                    self.store.create_candidate(candidate_manifest, spec.code, spec.tests)
                except Exception as e:
                    message = f"Could not save the verification candidate: {type(e).__name__}: {e}"
                    yield 5, "failed", message[:200], message, None
                    outcome.ok = False
                    outcome.summary_for_model = f"Tool creation FAILED; no incomplete candidate was kept. {message}"
                    return
                name = candidate_manifest["name"]
                detail = json.dumps({"packages": deps, "test_plan": plan}, ensure_ascii=False)
                yield 4, "blocked", "Waiting for explicit package approval before testing", detail, None
                yield 5, "done", f"Saved '{name}' as a verification candidate", "Review the source and test plan, then explicitly approve package installation in Tools. The candidate cannot run or be enabled.", {"tool": name, "candidate": True}
                outcome.ok, outcome.name, outcome.verification_candidate = True, name, True
                outcome.summary_for_model = (
                    f"Saved verification candidate '{name}' for {spec.description}. It requires explicit approval to install: "
                    f"{', '.join(deps)}. The complete test suite has NOT run yet; the candidate is not a draft, approved, enabled, or runnable. "
                    "Review its source and test plan in Tools, then approve package installation and verification."
                )
                return
            yield 4, "running", "Running the tests in a sandbox…", "", None
            try:
                with tempfile.TemporaryDirectory(prefix="forgeai-draft-") as tmp:
                    Path(tmp, "tool.py").write_text(spec.code, encoding="utf-8")
                    tests_out = await asyncio.to_thread(evaluate_suite, Path(tmp), spec, request, timeout=self.test_timeout)
            except Exception as e:
                problems = [f"Sandbox test execution could not start or complete: {type(e).__name__}: {e}"]
                failing_step, spec = 4, None
                last_test_report = {"ok": False, "passed": 0, "total": 1, "results": [{
                    "kind": "contract", "description": "Sandbox execution available", "passed": False, "args": {},
                    "expected": "Sandboxed tests and contract checks complete",
                    "actual": "Sandbox unavailable", "error": problems[0], "duration_ms": 0}]}
                break
            last_test_report = tests_out
            if tests_out["ok"]:
                break
            bad = [r for r in tests_out["results"] if not r["passed"]]
            problems = [self._format_failure(r) for r in bad]
            failing_step, spec = 4, None
            yield 4, "running", f"Attempt {attempt + 1}: {tests_out['passed']}/{tests_out['total']} checks passed; repairing…", json.dumps(tests_out, ensure_ascii=False), None
        else:
            spec = None  # every attempt failed

        if spec is None or (tests_out is not None and not tests_out["ok"]):
            summary = problems[0] if problems else "unknown problem"
            if not introduced:
                yield 1, "failed", "Could not design a valid tool", "", None
            for i in range(failing_step, 6):
                if i == failing_step:
                    detail = json.dumps(last_test_report, ensure_ascii=False) if i == 4 and last_test_report else "\n".join(problems)
                    yield i, "failed", summary[:200], detail, None
                else:
                    yield i, "skipped", "", "", None
            outcome.ok = False
            outcome.summary_for_model = ("Tool creation FAILED after %d attempt(s); nothing was saved. Problems: %s"
                                         % (outcome.repairs + 1, "; ".join(problems[:5])))
            return

        name = self.store.unique_name(spec.name, self.reserved)
        findings = [f.public() for f in scan.findings] if scan else []
        manifest = {"name": name, "description": spec.description, "params": spec.params, "dependencies": spec.dependencies,
                    "request": request[:500], "findings": findings, "tests_passed": tests_out["ok"] if tests_out else None,
                    "model": self.model, "repairs": outcome.repairs}
        try:
            self.store.create_draft(manifest, spec.code, spec.tests)
        except Exception as e:
            message = f"Could not save the tool draft: {type(e).__name__}: {e}"
            yield 5, "failed", message[:200], message, None
            outcome.ok = False
            outcome.summary_for_model = f"Tool creation FAILED; the draft could not be saved and no incomplete draft was kept. {message}"
            return
        if tests_out:
            history_warning = ""
            try:
                self.store.add_history(name, {"kind": "test", "ok": True, "summary": f"{tests_out['passed']}/{tests_out['total']} checks passed",
                                              "details": tests_out["results"]})
            except Exception as e:
                # The draft has already been fully committed; keep it and report the history issue.
                history_warning = f"Could not record test history: {type(e).__name__}: {e}"
            detail = json.dumps({**tests_out, "warning": history_warning or None}, ensure_ascii=False)
            yield 4, "done", f"{tests_out['passed']}/{tests_out['total']} checks passed" + (f" after {outcome.repairs} repair(s)" if outcome.repairs else ""), detail, None
        yield 5, "done", f"Saved '{name}' as a draft", "Review and approve it in Tools; nothing is installed until you do", {"tool": name}
        outcome.ok, outcome.name = True, name
        params = ", ".join(f"{p['name']}: {p['type']}" for p in spec.params) or "none"
        outcome.summary_for_model = (
            f"Created DRAFT tool '{name}': {spec.description} Parameters: {params}. "
            + f"Tests and independent contract checks: {tests_out['passed']}/{tests_out['total']} passed in a sandbox. "
            + (f"It needed {outcome.repairs} automatic repair(s). " if outcome.repairs else "")
            + "It is NOT installed or enabled yet; the user must review the code and approve it in the Tools page.")

    @staticmethod
    def _format_failure(result: dict) -> str:
        def compact(value: Any) -> str:
            try:
                text = json.dumps(value, ensure_ascii=False, allow_nan=False)
            except (TypeError, ValueError):
                text = repr(value)
            return text if len(text) <= 2000 else text[:2000] + "… (truncated)"

        label = {"contract": "independent contract check", "requirement": "requirement-derived edge check"}.get(result.get("kind"), "generated test")
        return (f"{label} '{result['description']}' failed; args={compact(result.get('args'))}; "
                f"expected={compact(result.get('expected'))}; actual={compact(result.get('actual'))}; "
                f"failure reason={result.get('error') or 'output differs from expected'}")
