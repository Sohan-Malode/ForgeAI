import sys, tempfile, unittest
from pathlib import Path
from types import SimpleNamespace
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from fastapi import HTTPException
from app.api.workspace_executions import ExecutionBody, propose_execution, approve_execution, reject_execution
from app.projects.workspace_runner import run_workspace_script
from app.services.appsettings import Permissions

class Audit:
    def __init__(self): self.events=[]
    def record(self, event, **details): self.events.append((event, details))

class WorkspaceExecutionTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); root=Path(self.tmp.name)
        ws=root/'workspace'; data=root/'data'; ws.mkdir(); data.mkdir()
        self.ws=ws
        self.request=SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(
            settings=SimpleNamespace(workspace_dir=ws,data_dir=data,project_run_timeout_s=5),
            audit=Audit(), permissions=Permissions(allow_program_runs=True,allow_approved_python_runs=True))))
    def tearDown(self): self.tmp.cleanup()

    def test_execution_requires_permission(self):
        self.request.app.state.permissions=Permissions(allow_program_runs=True,allow_approved_python_runs=False)
        (self.ws/'a.py').write_text("print('hi')")
        with self.assertRaises(HTTPException) as caught:
            propose_execution(ExecutionBody(path='a.py'),self.request)
        self.assertEqual(caught.exception.status_code,403)

    def test_proposal_does_not_execute_until_approval(self):
        (self.ws/'a.py').write_text("print('hello from approved script')")
        p=propose_execution(ExecutionBody(path='a.py'),self.request)
        self.assertEqual(p['status'],'pending')
        self.assertIsNone(p['result'], 'proposal must not run code')
        result=approve_execution(p['id'],self.request)
        self.assertEqual(result['status'],'completed')
        self.assertTrue(result['result']['ok'])
        self.assertIn('hello from approved script',result['result']['output'])
        with self.assertRaises(HTTPException) as caught: approve_execution(p['id'],self.request)
        self.assertEqual(caught.exception.status_code,409)

    def test_file_change_after_request_prevents_execution(self):
        target=self.ws/'a.py'; target.write_text("print('approved version')")
        p=propose_execution(ExecutionBody(path='a.py'),self.request)
        target.write_text("print('changed version')")
        result=approve_execution(p['id'],self.request)
        self.assertFalse(result['result']['ok'])
        self.assertIn('file changed after',result['result']['error'])

    def test_reject_does_not_run(self):
        (self.ws/'a.py').write_text("print('should not run')")
        p=propose_execution(ExecutionBody(path='a.py'),self.request)
        self.assertEqual(reject_execution(p['id'],self.request)['status'],'rejected')

    def test_path_escape_and_non_python_rejected(self):
        for path in ('../outside.py','C:\\\\Windows\\\\x.py'):
            with self.assertRaises(HTTPException): propose_execution(ExecutionBody(path=path),self.request)
        (self.ws/'a.txt').write_text('x')
        with self.assertRaises(HTTPException): propose_execution(ExecutionBody(path='a.txt'),self.request)

    def test_runner_blocks_workspace_write(self):
        (self.ws/'bad.py').write_text("open('created.txt','w').write('bad')")
        result=run_workspace_script(self.ws,'bad.py',[],5)
        self.assertNotEqual(result.exit_code,0)
        self.assertFalse((self.ws/'created.txt').exists())
        self.assertIn('Writes are allowed only',result.output)

    def test_runner_blocks_network_import(self):
        (self.ws/'bad.py').write_text('import socket')
        result=run_workspace_script(self.ws,'bad.py',[],5)
        self.assertNotEqual(result.exit_code,0)
        self.assertIn('Blocked import',result.output)

    def test_runner_allows_workspace_reads_and_blocks_reads_outside(self):
        (self.ws/'input.txt').write_text('workspace data', encoding='utf-8')
        (self.ws/'good.py').write_text("print(open('input.txt', encoding='utf-8').read())", encoding='utf-8')
        good=run_workspace_script(self.ws,'good.py',[],5)
        self.assertTrue(good.ok,good.output)
        self.assertIn('workspace data',good.output)
        with tempfile.TemporaryDirectory() as outside:
            secret=Path(outside)/'secret.txt'
            secret.write_text('private',encoding='utf-8')
            (self.ws/'bad.py').write_text(f"import io\nprint(io.open({str(secret)!r}, encoding='utf-8').read())",encoding='utf-8')
            bad=run_workspace_script(self.ws,'bad.py',[],5)
            self.assertFalse(bad.ok,bad.output)
            self.assertIn('Reads are allowed only',bad.output)

    def test_runner_blocks_frame_inspection_at_runtime(self):
        for source in ["import inspect\ninspect.currentframe()", "import sys\nsys._getframe()", "import sys\nsys._current_frames()",
                       "import sys\nsys.modules['__main__'].BLOCKED_EXACT = frozenset()\nimport socket"]:
            (self.ws/'frames.py').write_text(source,encoding='utf-8')
            result=run_workspace_script(self.ws,'frames.py',[],5)
            self.assertNotEqual(result.exit_code,0,result.output)
            self.assertTrue('frame inspection' in result.output.lower() or 'blocked import' in result.output.lower(),result.output)

    def test_runner_timeout(self):
        (self.ws/'slow.py').write_text('while True: pass')
        result=run_workspace_script(self.ws,'slow.py',[],1)
        self.assertTrue(result.timed_out)

if __name__=='__main__': unittest.main()
