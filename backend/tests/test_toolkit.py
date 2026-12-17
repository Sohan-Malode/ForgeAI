import asyncio, json, sys, tempfile, unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.core.security import SecurityError
from app.services.base import ProviderError
from app.toolkit.deps import install_command, valid_package
from app.toolkit.factory import FactoryOutcome, ToolFactory
from app.toolkit.registry import build_registry
from app.toolkit.spec import coerce_args, validate_spec
from app.toolkit.store import ToolStore
from app.toolkit.testing import evaluate_suite, run_tests, same
from app.api.tools import VerifyCandidateBody, approve, verify_candidate
from fastapi import HTTPException

def good_spec(**over):
    spec = {"name": "word_count", "description": "Count words.",
            "params": [{"name": "text", "type": "string", "description": "t", "required": True}],
            "code": "def run(text):\n    return len(text.split())\n",
            "tests": [{"description": "two", "args_json": '{"text": "a b"}', "expected_json": "2"},
                      {"description": "none", "args_json": '{"text": ""}', "expected_json": "0"}],
            "dependencies": []}
    spec.update(over); return spec

class SpecTests(unittest.TestCase):
    def test_valid(self):
        s, errs = validate_spec(good_spec()); self.assertEqual(errs, []); self.assertEqual(s.tests[0]["args"], {"text": "a b"}); self.assertEqual(s.tests[0]["expected"], 2)
    def test_rejections(self):
        bad = {"bad name": good_spec(name="Bad Name"), "no run": good_spec(code="def other(text):\n    return 1\n"),
               "syntax": good_spec(code="def run(text:\n"), "missing param": good_spec(code="def run():\n    return 1\n"),
                "extra required": good_spec(code="def run(text, extra):\n    return 1\n"),
                "extra optional": good_spec(code="def run(text, sep=' '):\n    return 1\n"),
                "positional only": good_spec(code="def run(text, /):\n    return 1\n"),
                "kwargs": good_spec(code="def run(text, **kw):\n    return 1\n"),
               "no tests": good_spec(tests=[]), "bad test json": good_spec(tests=[{"description": "x", "args_json": "{", "expected_json": "1"}]),
               "test arg type": good_spec(tests=[{"description": "x", "args_json": '{"text": 5}', "expected_json": "1"}]),
               "bad type": good_spec(params=[{"name": "text", "type": "blob", "description": "", "required": True}]),
               "bad dep": good_spec(dependencies=["requests; rm -rf /"]), "not dict": []}
        for k, v in bad.items(): self.assertIsNotNone(validate_spec(v)[1] or None, k); self.assertIsNone(validate_spec(v)[0], k)
    def test_native_json_test_values(self):
        native = good_spec(tests=[
            {"description": "two", "args": {"text": "a b"}, "expected": 2},
            {"description": "empty", "args": {"text": ""}, "expected": 0},
        ])
        parsed, errs = validate_spec(native)
        self.assertEqual(errs, [])
        self.assertEqual(parsed.tests[0]["args"], {"text": "a b"})
        self.assertEqual(parsed.tests[0]["expected"], 2)

    def test_native_json_rejects_non_object_args(self):
        native = good_spec(tests=[
            {"description": "bad args", "args": ["not", "an", "object"], "expected": 2}
        ])
        parsed, errs = validate_spec(native)
        self.assertIsNone(parsed)
        self.assertTrue(any("test args must be a JSON object" in e for e in errs))

    def test_declared_optional_param_with_default_is_preserved(self):
        spec = good_spec(params=[{"name": "text", "type": "string", "description": "t", "required": True},
                                 {"name": "sep", "type": "string", "description": "separator", "required": False}],
                         code="def run(text, *, sep=' '):\n    return len(text.split(sep))\n",
                         tests=[{"description": "words", "args": {"text": "a b"}, "expected": 2}])
        parsed, errs = validate_spec(spec)
        self.assertEqual(errs, [])
        self.assertEqual(parsed.code, spec["code"])
        self.assertEqual([p["name"] for p in parsed.params], ["text", "sep"])

    def test_declared_optional_parameter_requires_default(self):
        spec = good_spec(params=[{"name": "text", "type": "string", "description": "t", "required": True},
                                 {"name": "sep", "type": "string", "description": "separator", "required": False}],
                         code="def run(text, sep):\n    return len(text.split(sep))\n",
                         tests=[{"description": "words", "args": {"text": "a b"}, "expected": 2}])
        parsed, errs = validate_spec(spec)
        self.assertIsNone(parsed)
        self.assertTrue(any("optional parameter 'sep' must have a default" in e for e in errs))
    def test_coerce_args(self):
        P = [{"name": "n", "type": "integer", "required": True}, {"name": "x", "type": "number", "required": False}]
        self.assertEqual(coerce_args(P, {"n": 3}), ({"n": 3}, None)); self.assertEqual(coerce_args(P, {"n": 3.0})[0], {"n": 3})
        self.assertEqual(coerce_args(P, {"n": 1, "x": "2.5"})[0], {"n": 1, "x": 2.5})
        for bad in [{}, {"n": "abc"}, {"n": True}, {"n": 1, "zzz": 2}, {"__error__": "args_json is not valid JSON"}]: self.assertIsNotNone(coerce_args(P, bad)[1], bad)

class DepsTests(unittest.TestCase):
    def test_package_validation_and_command(self):
        for ok in ["requests", "numpy==1.26.4", "python-dateutil", "a.b_c"]: self.assertTrue(valid_package(ok), ok)
        for bad in ["", "-e .", "git+https://x/y", "a b", "x;y", "../x", "pkg>=1", "a==1 --index-url http://evil"]: self.assertFalse(valid_package(bad), bad)
        cmd = install_command(["numpy"], Path("/t/deps")); self.assertIn("--only-binary=:all:", cmd); self.assertEqual(cmd[-1], "numpy"); self.assertIn("--target", cmd)
        with self.assertRaises(ValueError): install_command(["numpy", "-e ."], Path("/t"))
        with self.assertRaises(ValueError): install_command([f"p{i}" for i in range(6)], Path("/t"))

class StoreTests(unittest.TestCase):
    def setUp(self): self.tmp = tempfile.TemporaryDirectory(); self.store = ToolStore(Path(self.tmp.name) / "tools")
    def tearDown(self): self.tmp.cleanup()
    def test_lifecycle(self):
        s, _ = validate_spec(good_spec())
        self.store.create_draft({"name": "word_count", "description": "d", "params": s.params, "dependencies": []}, s.code, s.tests)
        m = self.store.manifest("word_count"); self.assertEqual((m["status"], m["enabled"]), ("draft", False))
        self.assertIn("def run", self.store.source("word_count")); self.assertEqual(len(self.store.tests("word_count")), 2)
        out = run_tests(self.store, "word_count"); self.assertTrue(out["ok"], out); self.assertTrue(self.store.manifest("word_count")["tests_passed"])
        self.assertEqual(self.store.history("word_count")[0]["kind"], "test")
        self.store.update("word_count", status="approved", enabled=True); self.assertEqual([x["name"] for x in self.store.list()], ["word_count"])
        with self.assertRaises(FileExistsError): self.store.create_draft({"name": "word_count"}, "x", [])
        self.store.delete("word_count"); self.assertFalse(self.store.exists("word_count"))
    def test_names_are_sandboxed(self):
        for bad in ["../x", "a/b", "A", "x", "..", "con\\x"]:
            with self.assertRaises(SecurityError): self.store.tool_dir(bad)
        self.assertFalse(self.store.exists("../../etc"))
    def test_unique_name(self):
        s, _ = validate_spec(good_spec()); self.store.create_draft({"name": "word_count", "description": "d", "params": s.params, "dependencies": []}, s.code, s.tests)
        self.assertEqual(self.store.unique_name("word_count", set()), "word_count_2"); self.assertEqual(self.store.unique_name("list_files", {"list_files"}), "list_files_2")
    def test_failing_tests_are_reported(self):
        self.store.create_draft({"name": "bad_tool", "description": "d", "params": [{"name": "text", "type": "string", "required": True}], "dependencies": []},
                                "def run(text):\n    return 99\n", [{"description": "x", "args": {"text": "a"}, "expected": 1}])
        out = run_tests(self.store, "bad_tool"); self.assertFalse(out["ok"]); self.assertIn("differs", out["results"][0]["error"]); self.assertFalse(self.store.manifest("bad_tool")["tests_passed"])

    def test_failed_draft_write_removes_only_incomplete_directory(self):
        existing, _ = validate_spec(good_spec())
        self.store.create_draft({"name": "word_count", "description": "saved", "params": existing.params, "dependencies": []}, existing.code, existing.tests)
        new_spec, _ = validate_spec(good_spec(name="new_tool"))
        with patch.object(self.store, "_write_manifest", side_effect=OSError("disk full")):
            with self.assertRaisesRegex(OSError, "disk full"):
                self.store.create_draft({"name": "new_tool", "description": "d", "params": new_spec.params, "dependencies": []}, new_spec.code, new_spec.tests)
        self.assertFalse((self.store.root / "new_tool").exists())
        self.assertEqual(self.store.manifest("word_count")["description"], "saved")

    def test_candidate_lifecycle_requires_complete_verification_before_draft_promotion(self):
        s, _ = validate_spec(good_spec(code="import numpy\ndef run(text):\n    return 1\n"))
        self.store.create_candidate({"name": "word_count", "description": s.description, "params": s.params,
                                     "dependencies": ["numpy"], "requested_packages": ["numpy"], "request": "count words",
                                     "test_plan": {"model_tests": ["two"]}}, s.code, s.tests)
        candidate = self.store.manifest("word_count")
        self.assertEqual((candidate["status"], candidate["enabled"], candidate["tests_passed"]),
                         ("verification_candidate", False, None))
        self.assertIsNone(build_registry(self.store).get("word_count"))
        with self.assertRaises(ValueError):
            self.store.promote_candidate("word_count")

    def test_candidate_directory_write_failure_is_removed(self):
        s, _ = validate_spec(good_spec())
        with patch.object(self.store, "_write_manifest", side_effect=OSError("disk full")):
            with self.assertRaisesRegex(OSError, "disk full"):
                self.store.create_candidate({"name": "word_count", "description": s.description, "params": s.params,
                                             "dependencies": ["numpy"]}, s.code, s.tests)
        self.assertFalse((self.store.root / "word_count").exists())


class CandidateApiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = ToolStore(Path(self.tmp.name) / "tools")
        spec, _ = validate_spec(good_spec(code="import numpy\ndef run(text):\n    return len(text.split())\n"))
        self.store.create_candidate({"name": "word_count", "description": spec.description, "params": spec.params,
                                     "dependencies": ["numpy"], "requested_packages": ["numpy"], "request": "count words",
                                     "findings": [], "test_plan": {"model_tests": ["two"]}}, spec.code, spec.tests)
        self.request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(
            tool_store=self.store, permissions=SimpleNamespace(allow_program_runs=True, allow_package_installs=True),
            settings=SimpleNamespace(tool_run_timeout_s=10, tool_gen_timeout_s=60, context_tokens=4096, default_model="m"),
            provider=object(), audit=SimpleNamespace(record=lambda *a, **kw: None))))

    def tearDown(self): self.tmp.cleanup()

    def test_candidate_never_installs_without_exact_explicit_package_approval(self):
        with patch("app.api.tools.deps_mod.install") as install:
            with self.assertRaises(HTTPException) as ctx:
                asyncio.run(verify_candidate("word_count", VerifyCandidateBody(), self.request))
        self.assertEqual(ctx.exception.status_code, 409)
        install.assert_not_called()
        self.assertEqual(self.store.manifest("word_count")["status"], "verification_candidate")

    def test_candidate_packages_are_installed_then_full_suite_promotes_only_to_draft(self):
        passing = {"ok": True, "passed": 4, "total": 4, "results": []}
        with patch("app.api.tools.deps_mod.install", return_value=(True, "installed")) as install, \
             patch("app.api.tools.evaluate_suite", return_value=passing) as evaluate:
            result = asyncio.run(verify_candidate("word_count", VerifyCandidateBody(approved_packages=["numpy"]), self.request))
        install.assert_called_once_with(["numpy"], self.store.deps_dir("word_count"))
        evaluate.assert_called_once()
        self.assertEqual(result["status"], "draft")
        self.assertFalse(result["enabled"])
        self.assertTrue(result["deps_installed"])
        self.assertTrue(result["tests_passed"])
        self.assertIsNone(build_registry(self.store).get("word_count"))

    def test_failed_candidate_verification_preserves_candidate_and_cannot_be_approved(self):
        failed = {"ok": False, "passed": 2, "total": 4, "results": [{"passed": False, "description": "case"}]}
        with patch("app.api.tools.deps_mod.install", return_value=(True, "installed")), \
             patch("app.api.tools.evaluate_suite", return_value=failed), \
             patch.object(ToolFactory, "_generate", new=AsyncMock(return_value=json.dumps(good_spec(code="import numpy\ndef run(text):\n    return 1\n")))):
            result = asyncio.run(verify_candidate("word_count", VerifyCandidateBody(approved_packages=["numpy"]), self.request))
        self.assertEqual((result["status"], result["enabled"], result["tests_passed"]),
                         ("verification_candidate", False, False))
        self.assertEqual(result["verification_report"], failed)
        self.assertIsNone(build_registry(self.store).get("word_count"))
        with self.assertRaises(HTTPException) as ctx:
            approve("word_count", type("Body", (), {"approve_dependencies": True})(), self.request)
        self.assertEqual(ctx.exception.status_code, 409)

    def test_failed_candidate_tests_send_actual_failures_to_repair_and_rerun_every_check(self):
        failed = {"ok": False, "passed": 1, "total": 2, "results": [
            {"kind": "generated", "description": "two words", "passed": False, "args": {"text": "one two"},
             "expected": 2, "actual": 9, "error": "output differs from expected", "duration_ms": 1}]}
        passed = {"ok": True, "passed": 4, "total": 4, "results": []}
        spec = good_spec(code="import numpy\ndef run(text):\n    return len(text.split())\n")
        async def repair(*args):
            self.assertIn("expected=2; actual=9", args[2][0])
            return json.dumps(spec)
        with patch("app.api.tools.deps_mod.install", return_value=(True, "installed")), \
             patch("app.api.tools.evaluate_suite", side_effect=[failed, passed]) as evaluate, \
             patch.object(ToolFactory, "_generate", new=AsyncMock(side_effect=repair)) as generate:
            result = asyncio.run(verify_candidate("word_count", VerifyCandidateBody(approved_packages=["numpy"]), self.request))
        self.assertEqual(evaluate.call_count, 2)
        self.assertEqual(generate.await_count, 1)
        self.assertEqual(result["status"], "draft")
        self.assertTrue(result["tests_passed"])
        self.assertEqual(self.store.source("word_count"), spec["code"])

    def test_package_install_permission_is_required_before_install(self):
        self.request.app.state.permissions.allow_package_installs = False
        with patch("app.api.tools.deps_mod.install") as install:
            with self.assertRaises(HTTPException) as ctx:
                asyncio.run(verify_candidate("word_count", VerifyCandidateBody(approved_packages=["numpy"]), self.request))
        self.assertEqual(ctx.exception.status_code, 403)
        install.assert_not_called()

    def test_failed_package_install_keeps_candidate_and_cleans_partial_dependencies(self):
        def partial_install(packages, target):
            target.mkdir(parents=True)
            (target / "partial.py").write_text("partial", encoding="utf-8")
            return False, "wheel unavailable"
        with patch("app.api.tools.deps_mod.install", side_effect=partial_install):
            result = asyncio.run(verify_candidate("word_count", VerifyCandidateBody(approved_packages=["numpy"]), self.request))
        self.assertEqual(result["status"], "verification_candidate")
        self.assertFalse(result["deps_installed"])
        self.assertIn("wheel unavailable", result["verification_error"])
        self.assertFalse(self.store.deps_dir("word_count").exists())
        self.assertIsNone(build_registry(self.store).get("word_count"))

    def test_repair_requesting_a_new_package_waits_for_a_second_explicit_approval(self):
        failed = {"ok": False, "passed": 0, "total": 1, "results": [
            {"kind": "generated", "description": "case", "passed": False, "args": {"text": "x"},
             "expected": 1, "actual": 0, "error": "output differs from expected", "duration_ms": 1}]}
        added_package = good_spec(code="import numpy\nimport pandas\ndef run(text):\n    return 1\n",
                                  dependencies=["numpy", "pandas"])
        with patch("app.api.tools.deps_mod.install", return_value=(True, "installed")) as install, \
             patch("app.api.tools.evaluate_suite", return_value=failed), \
             patch.object(ToolFactory, "_generate", new=AsyncMock(return_value=json.dumps(added_package))):
            result = asyncio.run(verify_candidate("word_count", VerifyCandidateBody(approved_packages=["numpy"]), self.request))
        install.assert_called_once()
        self.assertEqual(result["status"], "verification_candidate")
        self.assertEqual(result["dependencies"], ["numpy", "pandas"])
        self.assertFalse(result["deps_installed"])
        self.assertEqual(result["verification_error"], "Repair requires explicit approval for additional packages")
        self.assertFalse(self.store.deps_dir("word_count").exists())

class SameTests(unittest.TestCase):
    def test_same(self):
        self.assertTrue(same(2, 2.0)); self.assertTrue(same(0.1 + 0.2, 0.3)); self.assertFalse(same(True, 1)); self.assertFalse(same(1, True))
        self.assertTrue(same({"a": [1, 2.0]}, {"a": [1, 2]})); self.assertFalse(same({"a": 1}, {"a": 1, "b": 2})); self.assertFalse(same("1", 1))

class SuiteTests(unittest.TestCase):
    def test_independent_return_and_request_edge_contract_checks(self):
        spec_data = good_spec(
            params=[{"name": "text", "type": "string", "description": "text", "required": True},
                    {"name": "suffix", "type": "string", "description": "suffix", "required": False}],
            code="def run(text, suffix='!'):\n    return text + suffix\n",
            tests=[{"description": "suffix override", "args": {"text": "a", "suffix": "?"}, "expected": "a?"}])
        spec, errs = validate_spec(spec_data)
        self.assertEqual(errs, [])
        with tempfile.TemporaryDirectory() as d:
            tool_dir = Path(d)
            (tool_dir / "tool.py").write_text(spec.code, encoding="utf-8")
            out = evaluate_suite(tool_dir, spec, "Handle empty input for text")
        rows = out["results"]
        self.assertTrue(out["ok"], out)
        self.assertEqual([r["kind"] for r in rows], ["generated", "contract", "contract", "contract"])
        self.assertTrue(any("Optional default" in r["description"] and r["passed"] for r in rows))
        self.assertTrue(any("Requirement edge: empty string" in r["description"] and r["passed"] for r in rows))

    def test_contract_check_rejects_unsupported_none_return_even_if_model_test_expects_it(self):
        spec_data = good_spec(code="def run(text):\n    return None\n",
                              tests=[{"description": "none", "args": {"text": "x"}, "expected": None}])
        spec, errs = validate_spec(spec_data)
        self.assertEqual(errs, [])
        with tempfile.TemporaryDirectory() as d:
            tool_dir = Path(d)
            (tool_dir / "tool.py").write_text(spec.code, encoding="utf-8")
            out = evaluate_suite(tool_dir, spec, "Create a simple tool")
        self.assertFalse(out["ok"])
        failed = [r for r in out["results"] if not r["passed"]]
        self.assertTrue(any(r["kind"] == "contract" and "Return must be" in r["error"] for r in failed))

    def test_explicit_original_requirement_adds_an_independent_expected_edge_case(self):
        spec_data = good_spec(code="def run(text):\n    return len(text)\n",
                              tests=[{"description": "one char", "args": {"text": "x"}, "expected": 1}])
        spec, errs = validate_spec(spec_data)
        self.assertEqual(errs, [])
        with tempfile.TemporaryDirectory() as d:
            tool_dir = Path(d)
            (tool_dir / "tool.py").write_text(spec.code, encoding="utf-8")
            out = evaluate_suite(tool_dir, spec, "Return zero for empty text")
        requirement = next(r for r in out["results"] if r["kind"] == "requirement")
        self.assertTrue(requirement["passed"])
        self.assertEqual((requirement["args"], requirement["expected"], requirement["actual"]), ({"text": ""}, 0, 0))

class FakeProvider:
    def __init__(self, *replies): self.replies, self.calls = list(replies), []
    async def complete_json(self, model, messages, schema, **opts):
        self.calls.append(messages)
        r = self.replies.pop(0)
        if isinstance(r, Exception): raise r
        if r == "hang": await asyncio.sleep(3600)
        return r if isinstance(r, str) else json.dumps(r)

class FactoryTests(unittest.TestCase):
    def setUp(self): self.tmp = tempfile.TemporaryDirectory(); self.store = ToolStore(Path(self.tmp.name) / "tools")
    def tearDown(self): self.tmp.cleanup()
    def build(self, *replies, **kw):
        prov = FakeProvider(*replies); out = FactoryOutcome()
        f = ToolFactory(prov, "m", self.store, {"list_files", "read_file", "find_files"}, test_timeout=10, **kw)
        async def go(): return [u async for u in f.run("make a word counter", out)]
        return prov, out, asyncio.run(go())
    def final(self, ups):
        d = {}
        for i, st, summ, det, args in ups: d[i] = (st, summ)
        return d

    def test_factory_requests_native_json_test_values(self):
        from app.toolkit.factory import SPEC_SCHEMA, SYSTEM
        props = SPEC_SCHEMA["properties"]["tests"]["items"]["properties"]
        self.assertEqual(props["args"]["type"], "object")
        self.assertEqual(props["expected"], {})
        self.assertNotIn("args_json", props)
        self.assertIn("Do NOT encode either field as a JSON string", SYSTEM)

    def test_first_try_success_saves_a_draft_only(self):
        prov, out, ups = self.build(good_spec())
        self.assertTrue(out.ok); self.assertEqual(out.name, "word_count"); self.assertEqual(len(prov.calls), 1)
        self.assertEqual([self.final(ups)[i][0] for i in range(1, 6)], ["done"] * 5); self.assertIn("4/4 checks passed", self.final(ups)[4][1])
        self.assertEqual(ups[-1][4], {"tool": "word_count"})
        code_step = next(u for u in ups if u[0] == 2 and u[1] == "done")
        self.assertEqual(code_step[3], good_spec()["code"])
        m = self.store.manifest("word_count"); self.assertEqual((m["status"], m["enabled"], m["tests_passed"]), ("draft", False, True))
        self.assertIn("NOT installed", out.summary_for_model); self.assertEqual(build_registry(self.store).get("word_count"), None)  # draft is not usable by the agent
    def test_repairs_a_wrong_test_expectation_using_the_failure_report(self):
        wrong = good_spec(tests=[{"description": "two", "args_json": '{"text": "a b"}', "expected_json": "3"}])
        prov, out, ups = self.build(wrong, good_spec())
        self.assertTrue(out.ok); self.assertEqual(out.repairs, 1); self.assertEqual(len(prov.calls), 2)
        self.assertIn("expected=3; actual=2", prov.calls[1][-1]["content"])
        self.assertIn("after 1 repair", self.final(ups)[4][1])
        code_steps = [u for u in ups if u[0] == 2 and u[1] == "done"]
        self.assertEqual(code_steps[-1][3], self.store.source("word_count"))
        final_test_step = [u for u in ups if u[0] == 4 and u[1] == "done"][-1]
        report = json.loads(final_test_step[3])
        self.assertTrue(report["ok"])
        self.assertEqual(report["total"], 4)  # reruns generated examples and independent output checks
    def test_repairs_a_security_violation(self):
        evil = good_spec(code="import subprocess\ndef run(text):\n    return len(text.split())\n")
        prov, out, ups = self.build(evil, good_spec())
        self.assertTrue(out.ok); self.assertIn("subprocess", prov.calls[1][-1]["content"]); self.assertNotIn("subprocess", self.store.source("word_count"))
    def test_gives_up_after_max_repairs_and_saves_nothing(self):
        evil = good_spec(code="import socket\ndef run(text):\n    return 1\n")
        prov, out, ups = self.build(evil, evil, evil, evil)
        self.assertFalse(out.ok); self.assertEqual(len(prov.calls), 3); self.assertEqual(self.store.list(), [])
        f = self.final(ups); self.assertEqual(f[3][0], "failed"); self.assertEqual((f[4][0], f[5][0]), ("skipped", "skipped")); self.assertIn("FAILED", out.summary_for_model)
    def test_invalid_json_then_valid(self):
        prov, out, ups = self.build("not json at all", good_spec()); self.assertTrue(out.ok); self.assertEqual(out.repairs, 1)
    def test_all_invalid_json_fails_the_design_step(self):
        prov, out, ups = self.build("x", "y", "z"); self.assertFalse(out.ok); f = self.final(ups); self.assertEqual((f[1][0], f[2][0]), ("failed", "failed"))
    def test_provider_error_and_timeout(self):
        prov, out, ups = self.build(ProviderError("Ollama down")); self.assertFalse(out.ok); self.assertIn("Ollama down", out.summary_for_model)
        prov, out, ups = self.build("hang", gen_timeout=0.05); self.assertFalse(out.ok); self.assertIn("longer than", out.summary_for_model)
    def test_sandbox_startup_error_is_reported_in_activity(self):
        with patch("app.toolkit.factory.evaluate_suite", side_effect=OSError("cannot launch Python")):
            prov, out, ups = self.build(good_spec())
        self.assertFalse(out.ok)
        self.assertIn("Sandbox test execution could not start or complete", out.summary_for_model)
        self.assertIn("cannot launch Python", out.summary_for_model)
        self.assertEqual(self.final(ups)[4][0], "failed")
        self.assertEqual(self.store.list(), [])

    def test_draft_persistence_error_is_reported_without_partial_draft(self):
        with patch.object(self.store, "create_draft", side_effect=OSError("disk full")):
            prov, out, ups = self.build(good_spec())
        self.assertFalse(out.ok)
        self.assertIn("Could not save the tool draft", out.summary_for_model)
        self.assertIn("disk full", self.final(ups)[5][1])
        self.assertEqual(self.store.list(), [])
    def test_third_party_dependency_saves_non_runnable_candidate_for_explicit_approval(self):
        spec = good_spec(code="import numpy\ndef run(text):\n    return 1\n")
        prov, out, ups = self.build(spec); self.assertTrue(out.ok)
        self.assertTrue(out.verification_candidate)
        self.assertEqual(self.final(ups)[4][0], "blocked")
        self.assertEqual(self.final(ups)[5][0], "done")
        self.assertEqual(len(self.store.list()), 1)
        candidate = self.store.manifest(out.name)
        self.assertEqual((candidate["status"], candidate["enabled"], candidate["tests_passed"]),
                         ("verification_candidate", False, None))
        self.assertEqual(candidate["requested_packages"], ["numpy"])
        self.assertIn("model_tests", candidate["test_plan"])
        self.assertEqual(self.store.source(out.name), spec["code"])
        self.assertIsNone(build_registry(self.store).get(out.name))
        self.assertIn("explicit approval", out.summary_for_model)

    def test_final_failure_includes_per_test_details_and_saves_nothing(self):
        bad = good_spec(code="def run(text):\n    return None\n")
        prov, out, ups = self.build(bad, bad, bad)
        self.assertFalse(out.ok)
        self.assertEqual(self.store.list(), [])
        fail_step = [u for u in ups if u[0] == 4 and u[1] == "failed"][-1]
        report = json.loads(fail_step[3])
        self.assertFalse(report["ok"])
        self.assertTrue(any(not r["passed"] and r["actual"] is None for r in report["results"]))
    def test_name_collisions_get_a_suffix(self):
        self.build(good_spec()); prov, out, ups = self.build(good_spec()); self.assertEqual(out.name, "word_count_2")
        prov, out, ups = self.build(good_spec(name="list_files")); self.assertEqual(out.name, "list_files_2")

class RegistryTests(unittest.TestCase):
    def test_only_approved_enabled_tools_are_exposed_and_runnable(self):
        with tempfile.TemporaryDirectory() as d:
            store = ToolStore(Path(d) / "tools"); s, _ = validate_spec(good_spec())
            store.create_draft({"name": "word_count", "description": "d", "params": s.params, "dependencies": []}, s.code, s.tests)
            self.assertNotIn("word_count", build_registry(store))
            store.update("word_count", status="approved", enabled=True)
            reg = build_registry(store); self.assertIn("word_count", reg); self.assertIn("list_files", reg)
            r = reg["word_count"].execute({"text": "one two three"}, Path(d)); self.assertTrue(r.ok); self.assertEqual(json.loads(r.output), 3)
            self.assertFalse(reg["word_count"].execute({"text": 5}, Path(d)).ok); self.assertFalse(reg["word_count"].execute({}, Path(d)).ok)
            self.assertEqual(store.history("word_count")[0]["kind"], "run")
            store.update("word_count", enabled=False); self.assertNotIn("word_count", build_registry(store))

if __name__ == "__main__": unittest.main()
