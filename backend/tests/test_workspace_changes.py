import hashlib, sys, tempfile, unittest
from pathlib import Path
from types import SimpleNamespace
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from fastapi import HTTPException
from app.api.workspace_changes import ProposalBody, propose_change, approve_proposal, reject_proposal, list_proposals
from app.services.appsettings import Permissions


class Audit:
    def __init__(self): self.events = []
    def record(self, event, **details): self.events.append((event, details))


class WorkspaceChangeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        ws, data = root / "workspace", root / "data"
        ws.mkdir(); data.mkdir()
        self.request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(
            settings=SimpleNamespace(workspace_dir=ws, data_dir=data), audit=Audit(),
            permissions=Permissions(allow_workspace_changes=True))))
        self.ws = ws

    def tearDown(self): self.tmp.cleanup()

    def test_workspace_change_permission_is_enforced(self):
        self.request.app.state.permissions = Permissions(allow_workspace_changes=False)
        with self.assertRaises(HTTPException) as caught:
            propose_change(ProposalBody(path="blocked.txt", content="x"), self.request)
        self.assertEqual(caught.exception.status_code, 403)

    def test_create_requires_proposal_then_approval(self):
        result = propose_change(ProposalBody(path="src/hello.py", content="print('hello')"), self.request)
        self.assertEqual(result["status"], "pending")
        self.assertFalse((self.ws / "src/hello.py").exists())
        applied = approve_proposal(result["id"], self.request)
        self.assertTrue(applied["ok"])
        self.assertEqual((self.ws / "src/hello.py").read_text(), "print('hello')")
        self.assertEqual(list_proposals(self.request)["proposals"][0]["status"], "approved")

    def test_replace_requires_current_hash_and_rechecks_before_apply(self):
        target = self.ws / "note.txt"; target.write_text("old")
        digest = hashlib.sha256(b"old").hexdigest()
        with self.assertRaises(HTTPException) as caught:
            propose_change(ProposalBody(path="note.txt", content="new", operation="replace"), self.request)
        self.assertEqual(caught.exception.status_code, 409)
        proposal = propose_change(ProposalBody(path="note.txt", content="new", operation="replace", expected_sha256=digest), self.request)
        target.write_text("changed after proposal")
        with self.assertRaises(HTTPException) as caught:
            approve_proposal(proposal["id"], self.request)
        self.assertEqual(caught.exception.status_code, 409)
        self.assertEqual(target.read_text(), "changed after proposal")

    def test_replace_accepts_uppercase_sha256_from_powershell(self):
        target = self.ws / "note.txt"
        target.write_text("old")
        digest = hashlib.sha256(b"old").hexdigest().upper()
        proposal = propose_change(ProposalBody(
            path="note.txt", content="new", operation="replace", expected_sha256=digest
        ), self.request)
        self.assertEqual(proposal["status"], "pending")
        applied = approve_proposal(proposal["id"], self.request)
        self.assertTrue(applied["ok"])
        self.assertEqual(target.read_text(), "new")

    def test_reject_does_not_change_workspace(self):
        proposal = propose_change(ProposalBody(path="new.txt", content="x"), self.request)
        result = reject_proposal(proposal["id"], self.request)
        self.assertEqual(result["status"], "rejected")
        self.assertFalse((self.ws / "new.txt").exists())

    def test_path_traversal_and_existing_create_are_rejected(self):
        for path in ("../outside.txt", "C:\\\\Windows\\\\x.txt", "/tmp/x"):
            with self.assertRaises(HTTPException):
                propose_change(ProposalBody(path=path, content="x"), self.request)
        (self.ws / "exists.txt").write_text("original")
        with self.assertRaises(HTTPException) as caught:
            propose_change(ProposalBody(path="exists.txt", content="replacement"), self.request)
        self.assertEqual(caught.exception.status_code, 409)

    def test_proposal_is_single_use(self):
        proposal = propose_change(ProposalBody(path="one.txt", content="1"), self.request)
        approve_proposal(proposal["id"], self.request)
        with self.assertRaises(HTTPException) as caught:
            approve_proposal(proposal["id"], self.request)
        self.assertEqual(caught.exception.status_code, 409)


if __name__ == "__main__": unittest.main()
