"""End-to-end check of a separately configured, disposable ForgeAI instance.

Start the backend with FORGEAI_SMOKE_TEST_ROOT set to a unique child of the system
Temp directory, and FORGEAI_DATA=<root>/data and FORGEAI_WORKSPACE=<root>/workspace.
Run this script in an environment with those same variables. The API's reported
paths must match exactly or this script stops before mutating state. Example:

    $env:FORGEAI_SMOKE_TEST_ROOT = Join-Path $env:TEMP ("forgeai-smoke-" + [guid]::NewGuid().ToString("N"))
    $env:FORGEAI_DATA = Join-Path $env:FORGEAI_SMOKE_TEST_ROOT 'data'
    $env:FORGEAI_WORKSPACE = Join-Path $env:FORGEAI_SMOKE_TEST_ROOT 'workspace'

Part 1: streaming chat. Part 2: read a test-created workspace file. Part 3: unsupported request.
Part 4: tool generation, verification, draft approval and execution. Part 5: project generation,
preview, modification and optional Python project tests. Part 6: background runs and cancellation.
Part 7: settings, permission enforcement and memory. Part 8: attachments and request hardening.
Only resources created and tracked by this invocation are removed; existing memories and settings
are preserved. This script never calls the broad memory-clear endpoint.
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import time
import uuid
from pathlib import Path
from urllib.parse import quote, urlparse

import httpx

BASE = os.environ.get("FORGEAI_SMOKE_BASE_URL", "http://127.0.0.1:8000")
RESTORED_PERMISSION_KEYS = (
    "allow_program_runs",
    "allow_tool_creation",
    "allow_memory",
    "allow_file_attachments",
)
REQUIRED_ENABLED_PERMISSIONS = RESTORED_PERMISSION_KEYS
warnings: list[str] = []
created_tools: set[str] = set()
created_projects: set[str] = set()
preexisting_tools: set[str] = set()
preexisting_projects: set[str] = set()


class SmokeSafetyError(RuntimeError):
    pass


def _canonical(path: str | Path, *, strict: bool = True) -> str:
    return os.path.normcase(str(Path(path).expanduser().resolve(strict=strict)))


def _path_has_reparse_component(path: Path) -> bool:
    current = Path(path.anchor)
    for part in path.parts[1:]:
        current = current / part
        if current.exists() and _is_reparse_point(current):
            return True
    return False


def _is_reparse_point(path: Path) -> bool:
    is_junction = getattr(path, "is_junction", lambda: False)
    return path.is_symlink() or is_junction()


def verify_isolated_instance(settings_payload, health_payload, environ, base_url=BASE):
    """Fail closed unless the running API reports a dedicated disposable test root."""
    parsed = urlparse(base_url)
    if parsed.scheme != "http" or parsed.hostname not in {"127.0.0.1", "localhost", "::1"} or parsed.username or parsed.password:
        raise SmokeSafetyError("Smoke tests require a local loopback HTTP backend.")

    required = ("FORGEAI_SMOKE_TEST_ROOT", "FORGEAI_DATA", "FORGEAI_WORKSPACE")
    missing = [key for key in required if not environ.get(key)]
    if missing:
        raise SmokeSafetyError(
            "Refusing to run against an unspecified ForgeAI instance. Start a separate backend with "
            "FORGEAI_SMOKE_TEST_ROOT, FORGEAI_DATA and FORGEAI_WORKSPACE set to a unique disposable "
            "directory under the system Temp folder. Missing: " + ", ".join(missing)
        )

    raw_root = Path(environ["FORGEAI_SMOKE_TEST_ROOT"]).expanduser()
    raw_data = Path(environ["FORGEAI_DATA"]).expanduser()
    raw_workspace = Path(environ["FORGEAI_WORKSPACE"]).expanduser()
    if any(_path_has_reparse_component(path) for path in (raw_root, raw_data, raw_workspace)):
        raise SmokeSafetyError("Refusing an isolated root or data/workspace path that contains a reparse point.")

    try:
        root = Path(_canonical(raw_root))
        temp_root = Path(_canonical(tempfile.gettempdir()))
        if os.path.commonpath([str(root), str(temp_root)]) != str(temp_root) or root == temp_root:
            raise SmokeSafetyError("The disposable test root must be a child of the system Temp directory.")
        if not root.name.casefold().startswith("forgeai-smoke-"):
            raise SmokeSafetyError("The disposable test root name must begin with 'forgeai-smoke-'.")
        expected_data = root / "data"
        expected_workspace = root / "workspace"
        data = Path(_canonical(raw_data))
        workspace = Path(_canonical(raw_workspace))
        if data != expected_data or workspace != expected_workspace:
            raise SmokeSafetyError("FORGEAI_DATA and FORGEAI_WORKSPACE must be exactly <test-root>/data and <test-root>/workspace.")
        if not data.is_dir() or not workspace.is_dir():
            raise SmokeSafetyError("The isolated backend data and workspace directories must already exist.")
        readonly = settings_payload.get("readonly", {})
        if _canonical(readonly.get("data", "")) != str(data):
            raise SmokeSafetyError("The backend-reported data directory does not match the isolated test directory.")
        if _canonical(readonly.get("workspace", "")) != str(workspace):
            raise SmokeSafetyError("The backend-reported workspace does not match the isolated test directory.")
        if _canonical(health_payload.get("workspace", "")) != str(workspace):
            raise SmokeSafetyError("The health endpoint workspace does not match the isolated test directory.")
    except (OSError, ValueError) as exc:
        if isinstance(exc, SmokeSafetyError):
            raise
        raise SmokeSafetyError("Could not verify the disposable test paths: " + str(exc)) from exc

    return {"root": root, "data": data, "workspace": workspace}


def capture_settings(payload):
    values = {field["key"]: field["value"] for field in payload.get("fields", [])}
    defaults = {field["key"]: field.get("default") for field in payload.get("fields", [])}
    permissions = {field["key"]: field["value"] for field in payload.get("permissions", [])}
    required_values = {"context_tokens"}
    missing_values = required_values - values.keys()
    missing_permissions = set(RESTORED_PERMISSION_KEYS) - permissions.keys()
    if missing_values or missing_permissions:
        raise SmokeSafetyError("Settings response is incomplete; refusing to change settings.")
    return {"values": values, "defaults": defaults, "permissions": permissions}


def require_coverage_permissions(original):
    missing = [key for key in REQUIRED_ENABLED_PERMISSIONS if original["permissions"][key] is not True]
    if missing:
        raise SmokeSafetyError(
            "The isolated smoke instance must start with these permissions enabled for full coverage: "
            + ", ".join(missing)
        )


def restore_settings(client, original):
    """Patch only values this smoke test may change; the server preserves other/unknown fields."""
    payload = {
        "values": {"context_tokens": original["values"]["context_tokens"]},
        "permissions": {key: original["permissions"][key] for key in RESTORED_PERMISSION_KEYS},
    }
    response = client.put("/api/settings", json=payload)
    if response.status_code != 200:
        raise RuntimeError("Could not restore original settings: HTTP " + str(response.status_code))
    after = capture_settings(response.json())
    for key, value in payload["values"].items():
        if after["values"].get(key) != value:
            raise RuntimeError("Setting was not restored: " + key)
    for key, value in payload["permissions"].items():
        if after["permissions"].get(key) != value:
            raise RuntimeError("Permission was not restored: " + key)


def capture_memory_snapshot(client):
    rows = client.get("/api/memory").json()
    return {row["id"]: dict(row) for row in rows}


def assert_original_memories_unchanged(client, original):
    current = {row["id"]: dict(row) for row in client.get("/api/memory").json()}
    for note_id, note in original.items():
        if current.get(note_id) != note:
            raise RuntimeError("A pre-existing memory changed or disappeared (id " + str(note_id) + ").")


def capture_existing_resources(client):
    return {
        "conversations": {row["id"] for row in client.get("/api/conversations").json()},
        "tools": {row["name"] for row in client.get("/api/tools").json()["tools"]},
        "projects": {row["name"] for row in client.get("/api/projects").json()},
        "files": {row["id"] for row in client.get("/api/files").json()},
        "memories": {row["id"] for row in client.get("/api/memory").json()},
    }


def new_resource_set():
    return {
        "conversations": set(), "tools": set(), "projects": set(), "files": set(), "memories": set(),
        "ownership_errors": [],
    }


def track_uploaded_file(uploaded, name, metadata, initial_file_ids, resources):
    """Track a file only when its successful upload response proves it is new to this run."""
    uploaded[name] = metadata
    file_id = metadata.get("id") if isinstance(metadata, dict) else None
    if not isinstance(file_id, (str, int)) or isinstance(file_id, bool) or not str(file_id):
        resources["ownership_errors"].append(
            "Preserved uploaded file because the API response did not provide an ownership ID: " + name
        )
        return False
    elif file_id in initial_file_ids:
        resources["ownership_errors"].append(
            "Preserved uploaded file because its ID existed before this run: " + str(file_id)
        )
        return False
    else:
        resources["files"].add(file_id)
        return True


def cleanup_test_resources(client, created, existing):
    endpoints = {
        "conversations": "/api/conversations/",
        "tools": "/api/tools/",
        "projects": "/api/projects/",
        "files": "/api/files/",
        "memories": "/api/memory/",
    }
    errors = []
    for kind, endpoint in endpoints.items():
        for identifier in created.get(kind, set()) - existing.get(kind, set()):
            try:
                response = client.delete(endpoint + quote(str(identifier), safe=""))
                if response.status_code not in (200, 204, 404):
                    errors.append("Could not remove tracked " + kind + " resource " + str(identifier) + ": HTTP " + str(response.status_code))
            except Exception as exc:
                errors.append("Could not remove tracked " + kind + " resource " + str(identifier) + ": " + str(exc))
    return errors


def cleanup_uploaded_files(client, uploaded, initial_file_ids, resources):
    """Delete only upload IDs returned by this run and absent from the initial snapshot."""
    errors = []
    for name, metadata in uploaded.items():
        file_id = metadata.get("id") if isinstance(metadata, dict) else None
        if not isinstance(file_id, (str, int)) or isinstance(file_id, bool) or not str(file_id):
            errors.append("Preserved uploaded file because ownership could not be established: " + name)
            continue
        if file_id in initial_file_ids:
            errors.append("Preserved uploaded file because its ID existed before this run: " + str(file_id))
            continue
        if file_id not in resources.get("files", set()):
            errors.append("Preserved uploaded file because its ID was not recorded as created by this run: " + str(file_id))
            continue
        try:
            response = client.delete("/api/files/" + quote(str(file_id), safe=""))
            if response.status_code not in (200, 204, 404):
                errors.append("Could not remove current-run uploaded file " + str(file_id) + ": HTTP " + str(response.status_code))
                continue
            if client.get("/api/files/" + quote(str(file_id), safe="")).status_code != 404:
                errors.append("Could not verify removal of current-run uploaded file " + str(file_id))
                continue
            resources["files"].discard(file_id)
        except Exception as exc:
            errors.append("Could not safely remove current-run uploaded file " + str(file_id) + ": " + str(exc))
    return errors


def path_identity(path):
    info = Path(path).lstat()
    return (info.st_dev, info.st_ino)


def cleanup_workspace_fixture(workspace, directory, file_path, directory_identity, file_identity, workspace_identity):
    errors = []
    workspace = Path(workspace)
    directory = Path(directory)
    file_path = Path(file_path)
    if directory_identity is None:
        return errors
    try:
        if _is_reparse_point(workspace) or path_identity(workspace) != workspace_identity:
            return ["Preserved smoke fixture because the workspace identity changed."]
        if _is_reparse_point(directory) or directory.parent.resolve() != workspace.resolve():
            return ["Preserved smoke fixture directory because its path changed or became a link."]
        if not directory.exists():
            return errors
        if path_identity(directory) != directory_identity:
            return ["Preserved smoke fixture directory because its identity changed."]
        if file_path.exists() or file_path.is_symlink():
            if file_identity is None or _is_reparse_point(file_path) or path_identity(file_path) != file_identity:
                return ["Preserved smoke fixture file because its identity changed."]
            file_path.unlink()
        directory.rmdir()  # only succeeds if no other files appeared in this unique test directory
    except OSError as exc:
        errors.append("Could not safely remove the smoke fixture: " + str(exc))
    return errors


def cleanup_test_state(client, original_settings, resources, existing, original_memories, workspace_fixture):
    errors = list(resources.get("ownership_errors", []))
    try:
        restore_settings(client, original_settings)
    except Exception as exc:
        errors.append(str(exc))
    marker = resources.get("memory_marker")
    if marker:
        try:
            collect_marked_memory_ids(client, marker, original_memories, resources)
        except Exception as exc:
            errors.append("Could not identify smoke-created memory notes: " + str(exc))
    try:
        errors.extend(report_untracked_resources(client, resources, existing))
    except Exception as exc:
        errors.append("Could not verify the resource cleanup inventory: " + str(exc))
    errors.extend(cleanup_test_resources(client, resources, existing))
    for file_id in resources.get("files", set()) - existing.get("files", set()):
        try:
            if client.get("/api/files/" + quote(str(file_id), safe="")).status_code != 404:
                errors.append("Could not verify cleanup of current-run uploaded file " + str(file_id))
        except Exception as exc:
            errors.append("Could not verify cleanup of current-run uploaded file " + str(file_id) + ": " + str(exc))
    try:
        assert_original_memories_unchanged(client, original_memories)
    except Exception as exc:
        errors.append(str(exc))
    errors.extend(cleanup_workspace_fixture(**workspace_fixture))
    return errors


def restore_permissions(client, original, keys):
    payload = {key: original["permissions"][key] for key in keys}
    response = client.put("/api/settings", json={"permissions": payload})
    if response.status_code != 200:
        raise RuntimeError("Could not restore original permissions: HTTP " + str(response.status_code))
    current = capture_settings(response.json())["permissions"]
    for key, value in payload.items():
        if current.get(key) != value:
            raise RuntimeError("Permission was not restored: " + key)


def collect_marked_memory_ids(client, marker, original_memories, resources):
    for note in client.get("/api/memory").json():
        if note["id"] not in original_memories and marker.casefold() in note["text"].casefold():
            resources["memories"].add(note["id"])


def create_conversation(client):
    response = client.post("/api/conversations")
    if response.status_code not in (200, 201):
        fail("conversation creation failed: HTTP " + str(response.status_code))
    conversation_id = response.json()["id"]
    resources["conversations"].add(conversation_id)
    return conversation_id


def report_untracked_resources(client, created, existing):
    current = capture_existing_resources(client)
    errors = []
    for kind in ("conversations", "tools", "projects", "files"):
        unexpected = current[kind] - existing[kind] - created.get(kind, set())
        if unexpected:
            errors.append("Preserved untracked new " + kind + " resources instead of deleting them: " + ", ".join(map(str, sorted(unexpected, key=str))))
    return errors


model = None
WITH_PYTHON = False
run_prefix = ""
resources = new_resource_set()


def fail(msg):
    print(f"FAIL: {msg}")
    raise SystemExit(1)


def track_run_resources(data):
    for step in data.get("steps", []):
        args = step.get("args") or {}
        tool = args.get("tool")
        project = args.get("project")
        if (isinstance(tool, str) and step.get("status") == "done"
                and step.get("tool") is None and tool not in preexisting_tools):
            created_tools.add(tool)
            resources["tools"].add(tool)
        if (isinstance(project, str) and step.get("status") == "done"
                and project not in preexisting_projects):
            created_projects.add(project)
            resources["projects"].add(project)


def stream(c, cid, content):
    """Returns (events, reply_text, seconds_to_first_token)."""
    events, tokens, t0, first = [], [], time.time(), None
    body = {"content": content, **({"model": model} if model else {})}
    with c.stream("POST", f"/api/conversations/{cid}/stream", json=body) as r:
        if r.status_code != 200:
            fail(f"stream returned {r.status_code}: {r.read().decode()[:300]}")
        ev = None
        for line in r.iter_lines():
            if line.startswith("event:"):
                ev = line[6:].strip()
            elif line.startswith("data:"):
                d = json.loads(line[5:])
                events.append((ev, d))
                if ev == "run":
                    track_run_resources(d)
                if ev == "token":
                    first = first or time.time() - t0
                    tokens.append(d["t"])
                elif ev == "error":
                    fail(f"server reported: {d['message']}")
    return events, "".join(tokens), first


def main():
    global model, WITH_PYTHON, run_prefix, resources, preexisting_tools, preexisting_projects
    args = [arg for arg in sys.argv[1:] if not arg.startswith("--")]
    model = args[0] if args else None
    WITH_PYTHON = "--python" in sys.argv
    run_prefix = "forgeai_smoke_" + uuid.uuid4().hex[:12]
    resources = new_resource_set()
    resources["memory_marker"] = run_prefix + " memory"
    created_tools.clear()
    created_projects.clear()
    warnings = []
    cleanup_errors = []

    parsed = urlparse(BASE)
    if parsed.scheme != "http" or parsed.hostname not in {"127.0.0.1", "localhost", "::1"} or parsed.username or parsed.password:
        fail("FORGEAI_SMOKE_BASE_URL must point to a local loopback backend.")

    with httpx.Client(base_url=BASE, timeout=httpx.Timeout(10, read=900)) as c:
        h = c.get("/api/health").json()
        cfg = c.get("/api/settings").json()
        try:
            isolation = verify_isolated_instance(cfg, h, os.environ, BASE)
            original_settings = capture_settings(cfg)
            require_coverage_permissions(original_settings)
            original_memories = capture_memory_snapshot(c)
            existing = capture_existing_resources(c)
            initial_file_ids = set(existing["files"])
        except SmokeSafetyError as exc:
            fail(str(exc))
        preexisting_tools = set(existing["tools"])
        preexisting_projects = set(existing["projects"])
        print("isolated paths:", str(isolation["data"]), str(isolation["workspace"]))
        print("health:", json.dumps(h["ollama"]))
        if not h["ollama"]["connected"]:
            fail("Ollama is not reachable from the backend")
        made: list[int] = []
        tool_names: list[str] = []
        project_names: list[str] = []
        smoke_dir = isolation["workspace"] / ("_" + run_prefix)
        smoke_file = smoke_dir / "hello.txt"
        smoke_dir_identity = None
        smoke_file_identity = None
        workspace_fixture = {"workspace": isolation["workspace"], "directory": smoke_dir, "file_path": smoke_file,
                             "workspace_identity": path_identity(isolation["workspace"]),
                             "directory_identity": None, "file_identity": None}
        uploaded = {}
        try:
            # ---- Part 1: plain chat
            cid = create_conversation(c); made.append(cid)
            events, text, first = stream(c, cid, "Reply with exactly: pong")
            names = [e for e, _ in events]
            if "token" not in names or names[-1] != "done": fail("chat: did not receive tokens followed by done")
            if "plan" in names: fail("chat: a plain greeting should not create a plan")
            detail = c.get(f"/api/conversations/{cid}").json()
            if [m["role"] for m in detail["messages"]] != ["user", "assistant"]: fail("chat: reply was not saved")
            print(f"[1] chat OK  first token {first:.1f}s  reply {text!r}")

            # ---- Part 2: agent reads a workspace file
            fixture_request = f"Read the file {smoke_dir.name}/hello.txt and tell me the secret word."
            r = c.get("/api/agent/classify", params={"text": fixture_request}).json()
            if r["intent"] != "analyze_files": fail(f"classify: expected analyze_files, got {r}")
            smoke_dir.mkdir()
            smoke_dir_identity = path_identity(smoke_dir)
            workspace_fixture["directory_identity"] = smoke_dir_identity
            with smoke_file.open("x", encoding="utf-8") as fixture:
                smoke_file_identity = path_identity(smoke_file)
                workspace_fixture["file_identity"] = smoke_file_identity
                fixture.write("The secret word is pineapple.")
            cid2 = create_conversation(c); made.append(cid2)
            t0 = time.time()
            events, text, first = stream(c, cid2, fixture_request)
            names = [e for e, _ in events]
            plan = next((d for e, d in events if e == "plan"), None)
            final = next((d for e, d in reversed(events) if e == "run"), None)
            if not plan or not final: fail(f"agent: no plan/run events (got {sorted(set(names))})")
            reads = [s for s in final["steps"] if s["tool"] == "read_file" and s["status"] == "done"]
            if not reads: fail(f"agent: no successful read_file step. steps={json.dumps(final['steps'])[:400]}")
            print(f"[2] agent OK  planner={plan['planner']}  steps={[ (s['tool'], s['status']) for s in final['steps'] ]}  total {time.time()-t0:.1f}s")
            if plan["planner"] == "fallback": warnings.append(f"planner fell back: {plan.get('note')}")
            if "pineapple" not in text.lower(): warnings.append(f"reply did not mention the file's contents: {text[:120]!r}")
            runs = c.get(f"/api/conversations/{cid2}/runs").json()
            if not runs: fail("agent: the run was not stored")
            stored = runs[-1]
            if not any(s["tool"] == "read_file" and s["status"] == "done" for s in stored["steps"]): fail(f"agent: stored run lost the successful read: {stored}")
            if stored["status"] != "completed":
                bad = [f"{s['title']}: {s['summary']}" for s in stored["steps"] if s["status"] == "failed"]
                warnings.append(f"the model's plan contained a step that failed (the answer still used the file): {bad}")

            # ---- Part 3: an action ForgeAI cannot do yet is planned but not executed, and says so
            cid3 = create_conversation(c); made.append(cid3)
            events, text, _ = stream(c, cid3, "Automate my daily report so it runs every morning")
            final = next((d for e, d in reversed(events) if e == "run"), None)
            if not final: fail("unsupported request: no run event")
            if final["intent"] != "automate": fail(f"unsupported request: expected intent automate, got {final['intent']}")
            if not any(s["status"] == "blocked" for s in final["steps"]): fail(f"unsupported request: no step was marked 'not available yet': {final['steps']}")
            if "not available" not in (final.get("note") or "").lower(): fail("unsupported request: the plan does not say it is not available yet")
            print(f"[3] unsupported request planned, honestly marked not available  ({len(final['steps'])} steps)")

            # ---- Part 4: tool creation (slow: the model writes and repairs code)
            print("[4] tool creation: the model writes code and it is tested in a sandbox (can take a few minutes on a CPU)...")
            cid4 = create_conversation(c); made.append(cid4)
            t0 = time.time()
            events, text, _ = stream(c, cid4, f"Create a tool called {run_prefix}_word_count that counts the words in a text")
            final = next((d for e, d in reversed(events) if e == "run"), None)
            if not final: fail("tool: no run event")
            last = final["steps"][-1]
            if final["intent"] != "build_tool": fail(f"tool: expected intent build_tool, got {final['intent']}")
            if last["status"] != "done" or not last["args"].get("tool"):
                warnings.append("the model could not produce a working tool this time: " + "; ".join(f"{s['title']}: {s['status']} {s['summary'][:80]}" for s in final["steps"]))
            else:
                name = last["args"]["tool"]; tool_names.append(name)
                d = c.get(f"/api/tools/{name}").json()
                if d["manifest"]["status"] != "draft" or d["manifest"]["enabled"]: fail("tool: a new tool must be a disabled draft")
                if not d["manifest"]["tests_passed"] and not d["manifest"]["dependencies"]: fail("tool: draft saved without passing tests")
                if c.post(f"/api/tools/{name}/run", json={"args": d["tests"][0]["args"]}).status_code != 409: fail("tool: a draft must not be runnable")
                if d["manifest"]["dependencies"]:
                    warnings.append(f"tool needs packages {d['manifest']['dependencies']}; approval/run not exercised")
                else:
                    r = c.post(f"/api/tools/{name}/approve", json={})
                    if r.status_code != 200: fail(f"tool: approve failed: {r.text[:300]}")
                    r = c.post(f"/api/tools/{name}/run", json={"args": d["tests"][0]["args"]}).json()
                    if not r["ok"] or r["result"] != d["tests"][0]["expected"]: fail(f"tool: run returned {r}")
                    print(f"[4] tool '{name}' created, tested, approved and run in the sandbox  (total {time.time()-t0:.0f}s, repairs: {d['manifest']['repairs']})")

            # ---- Part 5: project creation (slow: the model writes all the files)
            def build_project(prompt, label):
                print(f"[5] {label}: the model plans and writes the files (can take several minutes on a CPU)...")
                cid = create_conversation(c); made.append(cid); t = time.time()
                events, text, _ = stream(c, cid, prompt)
                run = next((d for e, d in reversed(events) if e == "run"), None)
                if not run: fail("project: no run event")
                if run["intent"] != "build_app": fail(f"project: expected intent build_app, got {run['intent']}")
                saved = run["steps"][-1]
                if saved["status"] != "done" or not saved["args"].get("project"):
                    warnings.append(f"{label}: no project was produced this time: " + "; ".join(f"{s['title']}: {s['status']} {s['summary'][:80]}" for s in run["steps"]))
                    return None, t
                project_names.append(saved["args"]["project"]); return saved["args"]["project"], t

            name, t0 = build_project(f"Build a simple one-page website for a bakery called Crumb with a hero section and a menu; name the project {run_prefix}_bakery", "website project")
            if name:
                d = c.get(f"/api/projects/{name}").json(); m = d["manifest"]
                if m["kind"] != "web" or "index.html" not in [f["path"] for f in m["files"]]: fail(f"project: unexpected manifest {m}")
                r = c.get(f"/api/projects/{name}/preview/")
                if r.status_code != 200 or "sandbox" not in r.headers.get("content-security-policy", "") or "allow-same-origin" in r.headers.get("content-security-policy", ""):
                    fail(f"project: preview is not isolated: {r.status_code} {dict(r.headers)}")
                if c.get(f"/api/projects/{name}/preview/../../x").status_code not in (404, 400, 422): fail("project: preview path traversal was not rejected")
                if not c.get(f"/api/projects/{name}/zip").content.startswith(b"PK"): fail("project: zip download failed")
                res = c.post(f"/api/projects/{name}/test").json()
                if m["status"] == "failing" or not res["ok"]: warnings.append(f"website project has check problems: {res['problems'][:2]}")
                print(f"[5] website project '{name}' created ({len(m['files'])} files, status {m['status']}, repairs {m['repairs']}), isolated preview and zip OK  (total {time.time()-t0:.0f}s)")
                # changing an existing project: it must edit it in place (not say it cannot), and keep the old version
                print(f"[5] changing project '{name}': the model edits the existing files (can take several minutes on a CPU)...")
                cid5 = create_conversation(c); made.append(cid5); t1 = time.time()
                events, text, _ = stream(c, cid5, f"In the {name} project, change the page background colour to dark blue and the text to white")
                run = next((d for e, d in reversed(events) if e == "run"), None)
                if not run: fail("project change: no run event")
                if run["intent"] != "modify_project" or run["planner"] != "factory": fail(f"project change: expected a real modify_project run, got {run['intent']} / {run['planner']}")
                if "cannot execute yet" in (run.get("note") or "") or any(s_["status"] == "blocked" for s_ in run["steps"]): fail("project change: the request was treated as 'not available yet'")
                hist = [h for h in c.get(f"/api/projects/{name}").json().get("history", []) if h.get("kind") == "modify"]
                if run["steps"][-1]["status"] == "done" and not hist: fail("project change: the run says it saved changes but the project history has no 'modify' entry")
                if not hist: warnings.append("project change: the model did not produce a usable change this time: " + "; ".join(f"{s_['title']}: {s_['status']} {s_['summary'][:80]}" for s_ in run["steps"]))
                else: print(f"[5] project '{name}' changed in place ({', '.join(hist[0]['details'].get('changed', []) + hist[0]['details'].get('added', [])) or 'rolled back'}), previous version kept  (total {time.time()-t1:.0f}s)")
            if WITH_PYTHON:
                name, t0 = build_project(f"Create a Python program project named {run_prefix}_temperature that converts temperatures between Celsius and Fahrenheit, with unit tests", "python project")
                if name:
                    m = c.get(f"/api/projects/{name}").json()["manifest"]
                    res = c.post(f"/api/projects/{name}/test").json()
                    if m["kind"] != "python": fail(f"project: expected a python project, got {m['kind']}")
                    if not res["ok"]: warnings.append(f"python project tests did not pass: {res['problems'][:1]}")
                    else:
                        out = c.post(f"/api/projects/{name}/run", json={"args": [], "stdin": ""}).json()
                        print(f"[5] python project '{name}' created, {res['tests']['count']} unit tests passed in the sandbox, program exit code {out['exit_code']}  (total {time.time()-t0:.0f}s)")

            # ---- Part 6: background runs
            print("[6] background runs: closing the connection must not stop the work...")
            def first_token_then_hang_up(cid, prompt):
                body = {"content": prompt, **({"model": model} if model else {})}
                with c.stream("POST", f"/api/conversations/{cid}/stream", json=body) as r:
                    if r.status_code != 200: fail(f"background: stream returned {r.status_code}: {r.read().decode()[:200]}")
                    for line in r.iter_lines():
                        if line.startswith("event: token"): return True      # leaving the block closes the connection
                return False
            def wait_idle(seconds):
                end = time.time() + seconds
                while time.time() < end:
                    if c.get("/api/runs/active").json() is None: return True
                    time.sleep(0.5)
                return False
            story = "Write a story of about 200 words about a lighthouse keeper."
            cid6 = create_conversation(c); made.append(cid6)
            if not first_token_then_hang_up(cid6, story): fail("background: no token arrived before the connection was closed")
            time.sleep(1)
            act = c.get("/api/runs/active").json()
            if not act or act["conversation_id"] != cid6: fail(f"background: the run stopped when the connection closed (active={act})")
            other = create_conversation(c); made.append(other)
            busy = c.post(f"/api/conversations/{other}/stream", json={"content": "hello"})
            if busy.status_code != 409: fail(f"background: a second request should be refused while busy, got {busy.status_code}")
            if len(c.get(f"/api/conversations/{other}").json()["messages"]) != 0: fail("background: a refused request left a message behind")
            names, tokens, ev = [], [], None
            with c.stream("GET", f"/api/conversations/{cid6}/stream") as r:
                if r.status_code != 200: fail(f"background: re-attach returned {r.status_code}")
                for line in r.iter_lines():
                    if line.startswith("event:"): ev = line[6:].strip(); names.append(ev)
                    elif line.startswith("data:") and ev == "token": tokens.append(json.loads(line[5:])["t"])
            if names[:1] != ["meta"] or names[-1] != "done": fail(f"background: the re-attached stream did not replay from the start and finish: {names[:3]}...{names[-2:]}")
            saved = c.get(f"/api/conversations/{cid6}").json()["messages"]
            if saved[-1]["role"] != "assistant" or saved[-1]["content"] != "".join(tokens): fail("background: the finished reply was not saved in full")
            if not wait_idle(10): fail("background: the run never finished")
            print(f"[6] run survived the closed connection, re-attached with full replay ({len(tokens)} tokens), refused a second request while busy")
            cid7 = create_conversation(c); made.append(cid7)
            if not first_token_then_hang_up(cid7, story): fail("stop: no token arrived")
            if not c.post(f"/api/conversations/{cid7}/cancel").json()["cancelled"]: fail("stop: nothing was cancelled")
            if not wait_idle(15): fail("stop: the run did not end after cancelling")
            part = c.get(f"/api/conversations/{cid7}").json()["messages"]
            if [m["role"] for m in part] != ["user", "assistant"] or not part[1]["content"].strip(): fail(f"stop: the partial reply was not kept: {part}")
            print(f"[6] Stop cancelled the run and kept the partial reply ({len(part[1]['content'])} characters)")

            # ---- Part 7: settings, permissions, memory, storage, audit
            print("[7] settings, permissions, memory, storage and the audit log...")
            cfg = c.get("/api/settings").json()
            keys = {f["key"] for f in cfg["fields"]}
            if not {"default_model", "ollama_url", "context_tokens"} <= keys: fail(f"settings: missing fields {keys}")
            def put(body): return c.put("/api/settings", json=body)
            for bad in [{"values": {"context_tokens": 10}}, {"values": {"ollama_url": "http://evil.example.com:11434"}}, {"values": {"nope": 1}}, {"permissions": {"made_up": True}}, {"values": {"ollama_url": "ftp://127.0.0.1"}}]:
                r = put(bad)
                if r.status_code != 422: fail(f"settings: {bad} should be refused with 422, got {r.status_code}")
            orig_ctx = next(f for f in cfg["fields"] if f["key"] == "context_tokens")["value"]
            r = put({"values": {"context_tokens": 3072}})
            if r.status_code != 200 or next(f for f in r.json()["fields"] if f["key"] == "context_tokens")["value"] != 3072: fail(f"settings: update failed: {r.text[:200]}")
            if next(f for f in c.get("/api/settings").json()["fields"] if f["key"] == "context_tokens")["value"] != 3072: fail("settings: the change was not kept")
            put({"values": {"context_tokens": orig_ctx}})
            if next(f for f in c.get("/api/settings").json()["fields"] if f["key"] == "context_tokens")["value"] != orig_ctx: fail("settings: original context token value was not restored")
            try:
                # permissions are enforced by the server
                if put({"permissions": {"allow_program_runs": False}}).status_code != 200: fail("permissions: could not change")
                for path, method in [("/api/projects/nothing-here/test", "post"), ("/api/projects/nothing-here/run", "post"), ("/api/tools/nothing_here/run", "post"), ("/api/tools/nothing_here/test", "post")]:
                    r = getattr(c, method)(path, json={}) if path.endswith("/run") else getattr(c, method)(path)
                    if r.status_code != 403: fail(f"permissions: {path} should be refused (403) while running code is off, got {r.status_code}")
                put({"permissions": {"allow_program_runs": original_settings["permissions"]["allow_program_runs"]}})
                if put({"permissions": {"allow_tool_creation": False}}).status_code != 200: fail("permissions: could not change")
                cidp = create_conversation(c); made.append(cidp)
                events, text, _ = stream(c, cidp, f"Create a tool that reverses a text and name it {run_prefix}_permission_reverser")
                run = next((d for e, d in reversed(events) if e == "run"), None)
                if not run: fail("permissions: no run event")
                if any(s["status"] == "done" and (s.get("args") or {}).get("tool") for s in run["steps"]): fail("permissions: a tool was created although tool creation is off")
                if "settings" not in (run.get("note") or "").lower(): fail(f"permissions: the plan does not say it is turned off in Settings: {run.get('note')}")
                if any(t["status"] == "draft" and t["request"].startswith("Create a tool that reverses") for t in c.get("/api/tools").json()["tools"]): fail("permissions: a draft tool exists")
                print("[7] permissions are enforced by the server (running code and tool creation refused)")
            finally:
                restore_permissions(c, original_settings, ("allow_program_runs", "allow_tool_creation", "allow_memory"))
            # Memory: preserve existing notes and use a unique marker for every note created here.
            memory_marker = resources["memory_marker"]
            r = c.post("/api/memory", json={"text": memory_marker + " I like short answers"})
            if r.status_code != 201: fail(f"memory: add failed: {r.status_code} {r.text[:200]}")
            created_memory_id = r.json()["id"]
            resources["memories"].add(created_memory_id)
            if c.post("/api/memory", json={"text": "my password is hunter2"}).status_code != 422: fail("memory: a secret should be refused")
            cidm = create_conversation(c); made.append(cidm)
            memory_prompt = f"Remember that {memory_marker} favourite colour is teal"
            stream(c, cidm, memory_prompt)
            collect_marked_memory_ids(c, memory_marker, original_memories, resources)
            notes = [n["text"] for n in c.get("/api/memory").json()]
            if not any(memory_marker in n.lower() and "teal" in n.lower() for n in notes): fail("memory: the uniquely marked note from chat was not saved")
            events, text, _ = stream(c, cidm, "Remember that my password is hunter2")
            if any("hunter2" in n["text"] for n in c.get("/api/memory").json()): fail("memory: a secret was saved from chat")
            events, text, _ = stream(c, cidm, f"What is {memory_marker}'s favourite colour? Answer in one word.")
            if "teal" not in text.lower(): warnings.append(f"memory: the model did not use the saved note: {text[:100]!r}")
            assert_original_memories_unchanged(c, original_memories)
            print("[7] memory saved from chat and the API, secrets refused, existing notes preserved")
            # storage + audit
            st = c.get("/api/storage").json()
            if st["total"] <= 0 or not st["items"]: fail(f"storage: unexpected {st}")
            if c.post("/api/storage/clear-conversations", json={"confirm": False}).status_code != 400: fail("storage: clearing conversations must require confirmation")
            events_logged = {a["event"] for a in c.get("/api/audit?limit=100").json()}
            if "settings_changed" not in events_logged: fail(f"audit: settings changes were not logged: {events_logged}")
            print(f"[7] storage ({st['total']//1024} KB) and the audit log ({len(events_logged)} kinds of event) respond")

            # ---- Part 8: file attachments and request hardening
            print("[8] file attachments and request hardening...")
            import io as _io
            def tiny_pdf(text):
                content = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET"
                objs = [b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
                        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
                        f"<< /Length {len(content)} >>\nstream\n{content}\nendstream".encode(), b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
                out, offs = bytearray(b"%PDF-1.4\n"), []
                for i, o in enumerate(objs, 1): offs.append(len(out)); out += f"{i} 0 obj\n".encode() + o + b"\nendobj\n"
                x = len(out); out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode()
                for o in offs: out += f"{o:010d} 00000 n \n".encode()
                return bytes(out + f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{x}\n%%EOF\n".encode())
            from docx import Document
            from openpyxl import Workbook
            from PIL import Image
            d = Document(); d.add_heading("Plan", 1); d.add_paragraph("The launch date is March 3rd."); b = _io.BytesIO(); d.save(b); docx_bytes = b.getvalue()
            wb = Workbook(); wb.active.append(["region", "units"]); [wb.active.append([f"R{i}", i * 10]) for i in range(1, 6)]; b = _io.BytesIO(); wb.save(b); xlsx_bytes = b.getvalue()
            b = _io.BytesIO(); Image.new("RGB", (64, 48), (200, 30, 30)).save(b, "PNG"); png_bytes = b.getvalue()
            csv_bytes = ("name,score\n" + "\n".join(f"p{i},{i * 3}" for i in range(1, 41))).encode()
            samples = {"notes.txt": (b"The secret word is pineapple.", "text"), "scores.csv": (csv_bytes, "csv"), "plan.docx": (docx_bytes, "docx"),
                       "sales.xlsx": (xlsx_bytes, "xlsx"), "invoice.pdf": (tiny_pdf("Invoice 4711 total 99"), "pdf"), "red.png": (png_bytes, "image")}
            uploaded = {}
            try:
                for name, (data, kind) in samples.items():
                    r = c.post("/api/files", files={"file": (name, data)})
                    if r.status_code != 201: fail(f"files: uploading {name} failed: {r.status_code} {r.text[:200]}")
                    m = r.json()
                    if not track_uploaded_file(uploaded, name, m, initial_file_ids, resources):
                        fail(f"files: ownership of uploaded {name} could not be established; preserving it")
                    if m["kind"] != kind or not m["summary"] or m["name"] != name: fail(f"files: unexpected result for {name}: {m}")
                refused = {"program.exe": (b"MZ\x90\x00" + b"x" * 50, 415), "fake.pdf": (b"I am only text", 415), "empty.txt": (b"", 422),
                           "locked.pdf": (b"%PDF-1.4 not really", 422), "bomb.docx": (b"PK\x03\x04" + b"\x00" * 100, 422)}
                for name, (data, want) in refused.items():
                    r = c.post("/api/files", files={"file": (name, data)})
                    if r.status_code != want: fail(f"files: {name} should be refused with {want}, got {r.status_code}")
                r = c.post("/api/files", files={"file": ("../../evil.txt", b"x")})
                if r.status_code != 201: fail(f"files: path-traversal upload failed: {r.status_code} {r.text[:200]}")
                if not track_uploaded_file(uploaded, "evil.txt", r.json(), initial_file_ids, resources):
                    fail("files: ownership of uploaded path-traversal fixture could not be established; preserving it")
                if r.json()["name"] != "evil.txt": fail(f"files: a path in the file name was not neutralised: {r.text[:200]}")
                ws_dir = Path(h["workspace"])
                if (ws_dir.parent / "evil.txt").exists() or (ws_dir / "evil.txt").exists() or not list((ws_dir / "uploads").glob("*-evil.txt")): fail("files: the upload was stored outside the uploads folder")
                if c.get(f"/api/files/{uploaded['notes.txt']['id']}").json()["preview"].find("pineapple") < 0: fail("files: preview is missing the contents")
                if c.get("/api/files/../../etc/passwd").status_code not in (404, 422): fail("files: an id that is not an id must be refused")
                print(f"[8] uploaded {len(samples)} kinds of file (txt, csv, docx, xlsx, pdf, png); exe, spoofed, empty, corrupt and path-traversal names handled")

                cid8 = create_conversation(c); made.append(cid8)
                body = {"content": "What is the secret word in the attached file? Answer with one word.", "attachments": [uploaded["notes.txt"]["id"]], **({"model": model} if model else {})}
                toks = []
                with c.stream("POST", f"/api/conversations/{cid8}/stream", json=body) as r:
                    if r.status_code != 200: fail(f"files: chat with an attachment returned {r.status_code}: {r.read().decode()[:200]}")
                    ev = None
                    for line in r.iter_lines():
                        if line.startswith("event:"): ev = line[6:].strip()
                        elif line.startswith("data:") and ev == "token": toks.append(json.loads(line[5:])["t"])
                answer = "".join(toks)
                if "pineapple" not in answer.lower(): warnings.append(f"the model did not read the attached text file: {answer[:100]!r}")
                atts = c.get(f"/api/conversations/{cid8}/attachments").json()
                msgs = c.get(f"/api/conversations/{cid8}").json()["messages"]
                if [a["name"] for a in atts] != ["notes.txt"] or atts[0]["message_id"] != msgs[0]["id"]: fail(f"files: the attachment is not linked to the user message: {atts}")
                events, text, _ = stream(c, cid8, "Please repeat the secret word from the file once more, in one word.")
                if "pineapple" not in text.lower(): warnings.append(f"follow-up about the earlier file did not use it: {text[:100]!r}")
                cidc = create_conversation(c); made.append(cidc)
                body = {"content": "How many rows are in the attached table and what are its columns? Be brief.", "attachments": [uploaded["scores.csv"]["id"]], **({"model": model} if model else {})}
                toks = []
                with c.stream("POST", f"/api/conversations/{cidc}/stream", json=body) as r:
                    ev = None
                    for line in r.iter_lines():
                        if line.startswith("event:"): ev = line[6:].strip()
                        elif line.startswith("data:") and ev == "token": toks.append(json.loads(line[5:])["t"])
                if "40" not in "".join(toks): warnings.append(f"the model did not report the table size (40 rows): {''.join(toks)[:120]!r}")
                print("[8] attached files reached the model, were linked to the message, and a follow-up reused them")

                if c.put("/api/settings", json={"permissions": {"allow_file_attachments": False}}).status_code != 200: fail("files: could not change the permission")
                try:
                    if c.post("/api/files", files={"file": ("a.txt", b"hello")}).status_code != 403: fail("files: uploads must be refused while attachments are turned off")
                finally:
                    restore_permissions(c, original_settings, ("allow_file_attachments",))
            finally:
                cleanup_errors.extend(cleanup_uploaded_files(c, uploaded, initial_file_ids, resources))

            # request hardening (as a hostile web page or a rebinding attack would try it)
            r = c.post("/api/conversations/1/cancel", headers={"Origin": "http://evil.example.com"})
            if r.status_code != 403: fail(f"hardening: a cross-site POST must be refused, got {r.status_code}")
            if c.get("/api/health", headers={"Host": "evil.example.com"}).status_code != 400: fail("hardening: a foreign Host header must be refused")
            hdr = c.get("/api/health").headers
            if hdr.get("x-content-type-options") != "nosniff" or hdr.get("x-frame-options") != "DENY": fail(f"hardening: security headers missing: {dict(hdr)}")
            r = c.post("/api/conversations/1/stream", content=b"x" * 2_000_000, headers={"Content-Type": "application/json"})
            if r.status_code != 413: fail(f"hardening: an oversize body must be refused with 413, got {r.status_code}")
            if c.get("/api/health", headers={"Origin": "http://evil.example.com"}).status_code != 200: fail("hardening: read requests must not be broken by an Origin header")
            print("[8] hardening: cross-site POST refused, foreign Host refused, oversize body refused, security headers present")
        finally:
            workspace_fixture["directory_identity"] = smoke_dir_identity
            workspace_fixture["file_identity"] = smoke_file_identity
            cleanup_errors = cleanup_test_state(c, original_settings, resources, existing, original_memories, workspace_fixture)
            for cleanup_error in cleanup_errors:
                print("CLEANUP ERROR:", cleanup_error)

    if cleanup_errors:
        fail("one or more cleanup checks failed; see CLEANUP ERROR above")
    for warning in warnings: print("WARN:", warning)
    print("PASS: chat, agent tools, planning, tool/project creation, background runs, settings, permissions, memory, file attachments, hardening and persistence all work" + (" (with warnings above)" if warnings else ""))


if __name__ == "__main__":
    main()
