"""Tool library API: list, inspect, approve, enable/disable, test, run and delete generated tools."""
import asyncio
import json
import tempfile
from pathlib import Path
from typing import Any
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from ..agent.tools import get_registry
from ..toolkit import deps as deps_mod
from ..toolkit.sandbox import run_in_sandbox
from ..toolkit.scan import scan_code
from ..toolkit.spec import coerce_args
from ..toolkit.factory import ToolFactory
from ..toolkit.spec import Spec, validate_spec
from ..toolkit.store import ToolStore
from ..toolkit.testing import evaluate_suite, run_tests
from .guards import audit, require

router = APIRouter(prefix="/api/tools", tags=["tools"])


def _store(request: Request) -> ToolStore:
    return request.app.state.tool_store


def _manifest(store: ToolStore, name: str) -> dict:
    if not store.exists(name):
        raise HTTPException(404, "Tool not found")
    return store.manifest(name)


@router.get("")
def list_tools(request: Request):
    builtin = [{"name": t.name, "description": t.description, "risk": t.risk, "params": t.params} for t in get_registry().values()]
    return {"builtin": builtin, "tools": _store(request).list()}


@router.get("/{name}")
def get_tool(name: str, request: Request):
    store = _store(request)
    m = _manifest(store, name)
    return {"manifest": m, "source": store.source(name), "tests": store.tests(name), "history": store.history(name)}


class ApproveBody(BaseModel):
    approve_dependencies: bool = False


@router.post("/{name}/approve")
def approve(name: str, body: ApproveBody, request: Request):
    store = _store(request)
    m = _manifest(store, name)
    require(request, "allow_program_runs", "Running generated code")   # approving runs the tool's tests, so check before installing anything
    if m["status"] == "approved":
        raise HTTPException(409, "This tool is already approved")
    if m["status"] != "draft":
        raise HTTPException(409, "Only a verified draft can be approved")
    if not scan_code(store.source(name)).ok:  # re-checked at approval in case the file was edited on disk
        raise HTTPException(409, "The code no longer passes the safety scan, so it cannot be approved")
    if m["dependencies"] and not m.get("deps_installed"):
        require(request, "allow_package_installs", "Installing packages")
        if not body.approve_dependencies:
            raise HTTPException(409, "This tool needs packages (" + ", ".join(m["dependencies"]) + "). Approve installing them to continue.")
        ok, tail = deps_mod.install(m["dependencies"], store.deps_dir(name))
        store.add_history(name, {"kind": "install", "ok": ok, "summary": "Installed packages" if ok else "Package install failed", "details": tail})
        if not ok:
            raise HTTPException(409, "Installing the packages failed: " + tail[-300:])
        store.update(name, deps_installed=True)
    out = run_tests(store, name, timeout=request.app.state.settings.tool_run_timeout_s)
    if not out["ok"]:
        raise HTTPException(409, f"Tests failed ({out['passed']}/{out['total']}), so the tool was not approved")
    store.add_history(name, {"kind": "approve", "ok": True, "summary": "Approved by you"})
    audit(request, "tool_approved", tool=name, packages=", ".join(m["dependencies"]))
    return store.update(name, status="approved", enabled=True, approved_at=store.now())


class VerifyCandidateBody(BaseModel):
    approved_packages: list[str] = Field(default_factory=list)


@router.post("/{name}/verify-candidate")
async def verify_candidate(name: str, body: VerifyCandidateBody, request: Request):
    """Install only explicitly approved candidate packages, test, and promote passing candidates to drafts."""
    store = _store(request)
    m = _manifest(store, name)
    if m.get("status") != "verification_candidate":
        raise HTTPException(409, "Tool is not awaiting verification")
    require(request, "allow_program_runs", "Running generated code")
    packages = m.get("dependencies") or []
    if not isinstance(packages, list) or not all(isinstance(p, str) and deps_mod.valid_package(p) for p in packages):
        raise HTTPException(409, "Candidate has an invalid package list and cannot be verified")
    if not m.get("deps_installed"):
        require(request, "allow_package_installs", "Installing packages")
        if sorted(body.approved_packages) != sorted(packages):
            raise HTTPException(409, "Explicitly approve the complete package list to continue: " + ", ".join(packages))
    scan = scan_code(store.source(name))
    if not scan.ok:
        raise HTTPException(409, "The candidate no longer passes the safety scan")
    if not set(scan.third_party).issubset(packages):
        raise HTTPException(409, "The candidate imports packages that were not approved")
    if packages and not m.get("deps_installed"):
        try:
            ok, tail = deps_mod.install(packages, store.deps_dir(name))
        except (OSError, ValueError) as e:
            ok, tail = False, f"{type(e).__name__}: {e}"
        if not ok:
            store.clear_candidate_deps(name)
            store.update(name, verification_error=f"Package installation failed: {tail[-1000:]}")
            store.add_history(name, {"kind": "install", "ok": False, "summary": "Package install failed", "details": tail})
            return store.manifest(name)
        store.update(name, deps_installed=True, verification_error=None)
        store.add_history(name, {"kind": "install", "ok": True, "summary": "User-approved packages installed", "details": tail})
        audit(request, "tool_candidate_packages_approved", tool=name, packages=", ".join(packages))

    spec = Spec(name, m["description"], m["params"], store.source(name), store.tests(name), packages)
    try:
        out = evaluate_suite(store.tool_dir(name), spec, m.get("request", ""), timeout=request.app.state.settings.tool_run_timeout_s,
                             deps_dir=store.deps_dir(name) if packages else None)
    except Exception as e:
        reason = f"Verification could not complete: {type(e).__name__}: {e}"
        out = {"ok": False, "passed": 0, "total": 1, "results": [{
            "kind": "contract", "description": "Complete sandbox verification", "passed": False, "args": {},
            "expected": "All generated and independent checks complete", "actual": "Sandbox verification failed",
            "error": reason, "duration_ms": 0}]}
    if out["ok"]:
        store.update(name, tests_passed=True, verification_report=out, verification_error=None)
        store.add_history(name, {"kind": "verification", "ok": True, "summary": f"{out['passed']}/{out['total']} checks passed", "details": out["results"]})
        return store.promote_candidate(name)

    # Repair with the actual failed outputs. Every repaired source is rescanned and the complete
    # generated + independent suite is rerun before it can become a draft.
    model = m.get("model") or request.app.state.settings.default_model
    factory = ToolFactory(request.app.state.provider, model, store, set(),
                          options={"num_ctx": request.app.state.settings.context_tokens},
                          gen_timeout=request.app.state.settings.tool_gen_timeout_s,
                          test_timeout=request.app.state.settings.tool_run_timeout_s)
    previous = {"name": name, "description": m["description"], "params": m["params"],
                "code": spec.code, "tests": store.tests(name), "dependencies": packages}
    problems = [factory._format_failure(row) for row in out["results"] if not row["passed"]]
    repair_error = None
    for repair_no in range(1, factory.max_repairs + 1):
        try:
            raw = await factory._generate(m.get("request", ""), previous, problems)
            generated = json.loads(raw)
        except Exception as e:
            repair_error = f"Automatic repair could not generate a response: {type(e).__name__}: {e}"
            break
        repaired, errors = validate_spec(generated)
        if errors or repaired is None:
            problems = errors or ["The repair did not return a valid tool specification"]
            repair_error = problems[0]
            continue
        if repaired.name != name:
            problems = [f"The repair changed the candidate name to '{repaired.name}'"]
            repair_error = problems[0]
            continue
        repaired_scan = scan_code(repaired.code)
        if not repaired_scan.ok:
            problems = [f"line {f.line}: {f.message}" for f in repaired_scan.blocked]
            repair_error = problems[0]
            continue
        repaired_packages = sorted(set(repaired.dependencies) | set(repaired_scan.third_party))
        if not all(deps_mod.valid_package(p) for p in repaired_packages):
            problems = ["The repair requested an invalid package name"]
            repair_error = problems[0]
            continue
        repaired_plan = dict(m.get("test_plan") or {})
        repaired_plan["model_tests"] = [test["description"] for test in repaired.tests]
        if not set(repaired_packages).issubset(packages):
            store.clear_candidate_deps(name)
            store.update_candidate(name, repaired.code, repaired.tests, dependencies=repaired_packages,
                                   requested_packages=repaired_packages, deps_installed=False, tests_passed=None,
                                   verification_error="Repair requires explicit approval for additional packages",
                                   repairs=m.get("repairs", 0) + repair_no, test_plan=repaired_plan)
            store.add_history(name, {"kind": "repair", "ok": False, "summary": "Repair needs package approval", "details": problems})
            return store.manifest(name)
        with tempfile.TemporaryDirectory(prefix="forgeai-candidate-repair-") as tmp:
            Path(tmp, "tool.py").write_text(repaired.code, encoding="utf-8")
            try:
                out = await asyncio.to_thread(evaluate_suite, Path(tmp), repaired, m.get("request", ""),
                                              timeout=request.app.state.settings.tool_run_timeout_s,
                                              deps_dir=store.deps_dir(name) if repaired_packages else None)
            except Exception as e:
                out = {"ok": False, "passed": 0, "total": 1, "results": [{
                    "kind": "contract", "description": "Complete sandbox verification", "passed": False, "args": {},
                    "expected": "All generated and independent checks complete", "actual": "Sandbox verification failed",
                    "error": f"{type(e).__name__}: {e}", "duration_ms": 0}]}
        store.update_candidate(name, repaired.code, repaired.tests, dependencies=repaired_packages,
                               requested_packages=repaired_packages, tests_passed=out["ok"],
                               verification_report=out, verification_error=None if out["ok"] else "Required tests failed",
                               repairs=m.get("repairs", 0) + repair_no, test_plan=repaired_plan)
        store.add_history(name, {"kind": "repair", "ok": out["ok"], "summary": f"Repair {repair_no}: {out['passed']}/{out['total']} checks passed",
                                 "details": out["results"]})
        if out["ok"]:
            return store.promote_candidate(name)
        previous = {"name": name, "description": repaired.description, "params": repaired.params,
                    "code": repaired.code, "tests": repaired.tests, "dependencies": repaired_packages}
        problems = [factory._format_failure(row) for row in out["results"] if not row["passed"]]
        repair_error = "Required tests still failed after repair"

    store.update(name, tests_passed=False, verification_report=out,
                 verification_error=repair_error or "Required tests failed after automatic repair")
    store.add_history(name, {"kind": "verification", "ok": False,
                             "summary": f"{out['passed']}/{out['total']} checks passed; candidate retained",
                             "details": out["results"]})
    return store.manifest(name)


class EnabledBody(BaseModel):
    enabled: bool


@router.post("/{name}/enabled")
def set_enabled(name: str, body: EnabledBody, request: Request):
    store = _store(request)
    if _manifest(store, name)["status"] != "approved":
        raise HTTPException(409, "Approve the tool first")
    store.add_history(name, {"kind": "enable" if body.enabled else "disable", "ok": True, "summary": "Enabled" if body.enabled else "Disabled"})
    audit(request, "tool_enabled" if body.enabled else "tool_disabled", tool=name)
    return store.update(name, enabled=body.enabled)


@router.post("/{name}/test")
def test_tool(name: str, request: Request):
    require(request, "allow_program_runs", "Running generated code")
    store = _store(request)
    m = _manifest(store, name)
    if m.get("status") == "verification_candidate":
        raise HTTPException(409, "Approve packages and verify this candidate before running its tests")
    return run_tests(store, name, timeout=request.app.state.settings.tool_run_timeout_s)


class RunBody(BaseModel):
    args: dict[str, Any] = {}


@router.post("/{name}/run")
def run_tool(name: str, body: RunBody, request: Request):
    require(request, "allow_program_runs", "Running generated code")
    store = _store(request)
    m = _manifest(store, name)
    if m["status"] != "approved" or not m.get("enabled"):
        raise HTTPException(409, "Only approved, enabled tools can be run")
    clean, err = coerce_args(m["params"], body.args)
    if err:
        raise HTTPException(422, err)
    deps = store.deps_dir(name) if m.get("deps_installed") else None
    r = run_in_sandbox(store.tool_dir(name), clean, timeout=request.app.state.settings.tool_run_timeout_s, deps_dir=deps)
    store.add_history(name, {"kind": "run", "source": "user", "ok": r.ok, "args": clean, "summary": "ok" if r.ok else (r.error or "failed"), "duration_ms": r.duration_ms})
    audit(request, "tool_run", tool=name, ok=r.ok)
    return {"ok": r.ok, "result": r.result, "error": r.error, "log": r.log, "duration_ms": r.duration_ms}


@router.delete("/{name}", status_code=204)
def delete_tool(name: str, request: Request):
    store = _store(request)
    _manifest(store, name)
    store.delete(name)
    audit(request, "tool_deleted", tool=name)
