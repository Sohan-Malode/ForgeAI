import ast
import sys
import unittest
import tempfile
from pathlib import Path
from unittest.mock import patch

SCRIPT_DIR = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPT_DIR))

import smoke_chat


def temporary_test_directory(prefix="forgeai-smoke-safety-"):
    """Create a unique fixture directory under the current user's temp root."""
    return tempfile.TemporaryDirectory(prefix=prefix)

def settings_payload():
    return {
        "fields": [
            {"key": "context_tokens", "value": 3072, "default": 4096},
            {"key": "default_model", "value": "local-model", "default": "local-model"},
        ],
        "permissions": [
            {"key": "allow_program_runs", "value": False},
            {"key": "allow_tool_creation", "value": True},
            {"key": "allow_memory", "value": False},
            {"key": "allow_file_attachments", "value": True},
            {"key": "allow_project_generation", "value": False},
        ],
        "readonly": {},
    }


class Response:
    def __init__(self, status_code=200, payload=None):
        self.status_code = status_code
        self.payload = payload

    def json(self):
        return self.payload


class FakeClient:
    def __init__(self, memories=None, tools=None, projects=None, files=None):
        self.settings = settings_payload()
        self.memories = list(memories or [])
        self.tools = list(tools or [])
        self.projects = list(projects or [])
        self.files = list(files or [])
        self.deleted = []
        self.put_payloads = []

    def get(self, path):
        if path == "/api/settings":
            return Response(payload=self.settings)
        if path == "/api/memory":
            return Response(payload=list(self.memories))
        if path == "/api/tools":
            return Response(payload={"tools": list(self.tools)})
        if path == "/api/projects":
            return Response(payload=list(self.projects))
        if path == "/api/files":
            return Response(payload=list(self.files))
        if path.startswith("/api/files/"):
            file_id = path.rsplit("/", 1)[1]
            found = next((row for row in self.files if str(row["id"]) == file_id), None)
            return Response(status_code=200 if found else 404, payload=found)
        return Response(payload=[])

    def put(self, path, json):
        self.put_payloads.append((path, json))
        if "values" in json:
            by_key = {field["key"]: field for field in self.settings["fields"]}
            for key, value in json["values"].items():
                by_key[key]["value"] = value
        if "permissions" in json:
            by_key = {field["key"]: field for field in self.settings["permissions"]}
            for key, value in json["permissions"].items():
                by_key[key]["value"] = value
        return Response(payload=self.settings)

    def delete(self, path):
        if path == "/api/memory":
            raise AssertionError("broad memory deletion is forbidden in smoke tests")
        self.deleted.append(path)
        if path.startswith("/api/memory/"):
            note_id = int(path.rsplit("/", 1)[1])
            self.memories = [note for note in self.memories if note["id"] != note_id]
        if path.startswith("/api/files/"):
            file_id = path.rsplit("/", 1)[1]
            self.files = [row for row in self.files if str(row["id"]) != file_id]
        return Response(status_code=204)


class SmokeChatSafetyTests(unittest.TestCase):
    def test_smoke_source_never_calls_broad_memory_delete(self):
        source = Path(smoke_chat.__file__).read_text(encoding="utf-8")
        tree = ast.parse(source)
        broad_calls = [
            node for node in ast.walk(tree)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "delete"
            and node.args
            and isinstance(node.args[0], ast.Constant)
            and node.args[0].value == "/api/memory"
        ]
        self.assertEqual(broad_calls, [])

    def test_refuses_normal_or_unconfigured_backend_before_mutation(self):
        with self.assertRaises(smoke_chat.SmokeSafetyError):
            smoke_chat.verify_isolated_instance(
                {"readonly": {"data": "D:/ForgeAI/data", "workspace": "D:/ForgeAI/workspace"}},
                {"workspace": "D:/ForgeAI/workspace"},
                {},
            )

    def test_accepts_only_paths_matching_explicit_disposable_instance(self):
        with temporary_test_directory(prefix="forgeai-smoke-") as temp:
            with patch.object(smoke_chat.tempfile, "gettempdir", return_value=str(Path(temp).parent)):
                root = Path(temp)
                data = root / "data"
                workspace = root / "workspace"
                data.mkdir()
                workspace.mkdir()
                env = {
                    "FORGEAI_SMOKE_TEST_ROOT": str(root),
                    "FORGEAI_DATA": str(data),
                    "FORGEAI_WORKSPACE": str(workspace),
                }
                config = {"readonly": {"data": str(data), "workspace": str(workspace)}}
                result = smoke_chat.verify_isolated_instance(config, {"workspace": str(workspace)}, env)
                self.assertEqual(result["data"], data.resolve())
                self.assertEqual(result["workspace"], workspace.resolve())
                config["readonly"]["data"] = str(Path(temp).parent / "ForgeAI" / "data")
                with self.assertRaises(smoke_chat.SmokeSafetyError):
                    smoke_chat.verify_isolated_instance(config, {"workspace": str(workspace)}, env)

    def test_settings_restore_exact_original_permission_values_and_only_changed_fields(self):
        client = FakeClient()
        original = smoke_chat.capture_settings(client.settings)
        smoke_chat.restore_settings(client, original)
        path, payload = client.put_payloads[-1]
        self.assertEqual(path, "/api/settings")
        self.assertEqual(payload["values"], {"context_tokens": 3072})
        self.assertEqual(payload["permissions"], {
            "allow_program_runs": False,
            "allow_tool_creation": True,
            "allow_memory": False,
            "allow_file_attachments": True,
        })
        self.assertNotIn("allow_project_generation", payload["permissions"])
        self.assertEqual(client.settings["fields"][1]["value"], "local-model")

    def test_disabled_original_permission_refuses_full_smoke_coverage(self):
        original = smoke_chat.capture_settings(settings_payload())
        with self.assertRaises(smoke_chat.SmokeSafetyError):
            smoke_chat.require_coverage_permissions(original)

    def test_preexisting_memory_and_resources_are_never_deleted(self):
        original_note = {"id": 4, "text": "keep this", "source": "user", "created_at": "old"}
        client = FakeClient(
            memories=[original_note, {"id": 9, "text": "smoke marker", "source": "user", "created_at": "new"}],
            tools=[{"name": "forgeai_smoke_unique_tool"}],
            projects=[{"name": "forgeai_smoke_unique_project"}],
        )
        resources = smoke_chat.new_resource_set()
        resources["memory_marker"] = "smoke marker"
        resources["memories"].add(9)
        resources["tools"].add("preexisting-tool")
        resources["projects"].add("preexisting-project")
        resources["conversations"].update({10, 11})
        baseline = {
            "memories": {4},
            "tools": {"preexisting-tool"},
            "projects": {"preexisting-project"},
            "conversations": {10},
            "files": set(),
        }
        errors = smoke_chat.cleanup_test_resources(client, resources, baseline)
        self.assertEqual(errors, [])
        self.assertNotIn("/api/memory/4", client.deleted)
        self.assertIn("/api/memory/9", client.deleted)
        self.assertNotIn("/api/conversations/10", client.deleted)
        self.assertIn("/api/conversations/11", client.deleted)
        self.assertNotIn("/api/tools/preexisting-tool", client.deleted)
        self.assertNotIn("/api/projects/preexisting-project", client.deleted)
        self.assertFalse(any(path == "/api/memory" or "confirm=true" in path for path in client.deleted))
        self.assertEqual(client.memories, [original_note])

    def test_cleanup_removes_only_explicitly_tracked_resources(self):
        client = FakeClient()
        created = smoke_chat.new_resource_set()
        created["conversations"].add(22)
        created["files"].add("upload-id")
        created["memories"].add(31)
        existing = {"conversations": {21}, "files": {"old-upload"}, "memories": {30}}
        errors = smoke_chat.cleanup_test_resources(client, created, existing)
        self.assertEqual(errors, [])
        self.assertEqual(set(client.deleted), {
            "/api/conversations/22",
            "/api/files/upload-id",
            "/api/memory/31",
        })

    def test_attachment_cleanup_preserves_preexisting_file_ids(self):
        client = FakeClient(files=[{"id": "preexisting-upload", "name": "keep.txt"}])
        resources = smoke_chat.new_resource_set()
        uploaded = {}
        initial_ids = {"preexisting-upload"}
        self.assertFalse(smoke_chat.track_uploaded_file(
            uploaded, "collision.txt", {"id": "preexisting-upload"}, initial_ids, resources
        ))
        errors = smoke_chat.cleanup_uploaded_files(client, uploaded, initial_ids, resources)
        self.assertTrue(errors)
        self.assertNotIn("/api/files/preexisting-upload", client.deleted)
        self.assertEqual(client.files, [{"id": "preexisting-upload", "name": "keep.txt"}])

    def test_attachment_cleanup_removes_current_run_file_only(self):
        client = FakeClient(files=[{"id": "current-upload", "name": "new.txt"}])
        resources = smoke_chat.new_resource_set()
        uploaded = {}
        initial_ids = set()
        self.assertTrue(smoke_chat.track_uploaded_file(
            uploaded, "new.txt", {"id": "current-upload"}, initial_ids, resources
        ))
        errors = smoke_chat.cleanup_uploaded_files(client, uploaded, initial_ids, resources)
        self.assertEqual(errors, [])
        self.assertEqual(client.deleted, ["/api/files/current-upload"])
        self.assertEqual(client.files, [])
        self.assertEqual(resources["files"], set())

    def test_concurrent_namespaced_tool_and_project_are_not_claimed_or_deleted(self):
        prefix = "forgeai_smoke_concurrent_"
        smoke_chat.run_prefix = prefix
        client = FakeClient(
            tools=[{"name": prefix + "tool"}],
            projects=[{"name": prefix + "project"}],
        )
        original = smoke_chat.capture_settings(client.settings)
        existing = {
            "conversations": set(), "tools": set(), "projects": set(), "files": set(), "memories": set(),
        }
        workspace_fixture = {
            "workspace": Path("unused"), "directory": Path("unused"), "file_path": Path("unused"),
            "directory_identity": None, "file_identity": None, "workspace_identity": None,
        }
        errors = smoke_chat.cleanup_test_state(
            client, original, smoke_chat.new_resource_set(), existing, {}, workspace_fixture
        )
        self.assertTrue(any("Preserved untracked new tools" in error for error in errors))
        self.assertTrue(any("Preserved untracked new projects" in error for error in errors))
        self.assertEqual(client.deleted, [])

    def test_run_recorded_tool_and_project_resources_are_cleaned(self):
        client = FakeClient()
        resources = smoke_chat.new_resource_set()
        existing = {"tools": set(), "projects": set()}
        smoke_chat.resources = resources
        smoke_chat.preexisting_tools = set()
        smoke_chat.preexisting_projects = set()
        smoke_chat.track_run_resources({"steps": [
            {"status": "done", "args": {"tool": "run_tool"}, "tool": None},
            {"status": "done", "args": {"project": "run_project"}},
        ]})
        errors = smoke_chat.cleanup_test_resources(client, resources, existing)
        self.assertEqual(errors, [])
        self.assertEqual(set(client.deleted), {"/api/tools/run_tool", "/api/projects/run_project"})

    def test_exception_path_still_restores_settings_and_cleans_exact_resources(self):
        client = FakeClient(files=[{"id": "old-file", "name": "keep.txt"}])
        original = smoke_chat.capture_settings(client.settings)
        created = smoke_chat.new_resource_set()
        created["conversations"].add(77)
        created["files"].add("new-file")
        baseline = {"conversations": set(), "tools": set(), "projects": set(), "files": {"old-file"}, "memories": set()}
        client.files.append({"id": "new-file", "name": "new.txt"})
        with temporary_test_directory() as temp:
            workspace = Path(temp)
            directory = workspace / "_run"
            directory.mkdir()
            fixture = directory / "hello.txt"
            fixture.write_text("fixture", encoding="utf-8")
            artifact = {
                "workspace": workspace,
                "directory": directory,
                "file_path": fixture,
                "workspace_identity": smoke_chat.path_identity(workspace),
                "directory_identity": smoke_chat.path_identity(directory),
                "file_identity": smoke_chat.path_identity(fixture),
            }
            with self.assertRaisesRegex(ValueError, "simulated mid-test failure"):
                try:
                    raise ValueError("simulated mid-test failure")
                finally:
                    errors = smoke_chat.cleanup_test_state(client, original, created, baseline, {}, artifact)
            self.assertEqual(errors, [])
            self.assertFalse(directory.exists())
        self.assertIn("/api/conversations/77", client.deleted)
        self.assertIn("/api/files/new-file", client.deleted)
        self.assertNotIn("/api/files/old-file", client.deleted)
        self.assertEqual(client.settings["permissions"][2]["value"], False)

    def test_workspace_cleanup_preserves_identity_mismatch(self):
        with temporary_test_directory() as temp:
            workspace = Path(temp)
            directory = workspace / "_forgeai_smoke_test"
            directory.mkdir()
            fixture = directory / "hello.txt"
            fixture.write_text("fixture", encoding="utf-8")
            errors = smoke_chat.cleanup_workspace_fixture(
                workspace, directory, fixture, (999, 999), smoke_chat.path_identity(fixture),
                smoke_chat.path_identity(workspace),
            )
            self.assertTrue(errors)
            self.assertTrue(fixture.exists())


if __name__ == "__main__":
    unittest.main()
