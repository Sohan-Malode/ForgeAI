import asyncio, json, sys, tempfile, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.agent.attachment_context import build_attachment_context, needs_previous
from app.agent.orchestrator import run_agent_turn
from app.agent.tools import get_registry
from app.services.appsettings import PERMISSION_FIELDS, Permissions
from app.services.base import StreamChunk
from tests.test_files import make_pdf

TXT = {"name": "notes.txt", "kind": "text", "summary": "Text, 2 lines", "text": "The secret word is pineapple.", "truncated": False}
IMG = {"name": "photo.png", "kind": "image", "summary": "Image, PNG 640x480", "text": "Image file: PNG", "truncated": False}

class ContextTests(unittest.TestCase):
    def test_text_and_headers(self):
        t, imgs = build_attachment_context([TXT], 5000, False); self.assertIn("### notes.txt (Text, 2 lines)", t); self.assertIn("pineapple", t); self.assertEqual(imgs, [])
    def test_long_files_are_shortened_and_the_model_is_told_how_to_fix_it(self):
        big = {**TXT, "text": "word " * 5000}; t, _ = build_attachment_context([big], 2000, False)
        self.assertIn("[shortened to fit the context window: showing 2000 of 25000 characters", t); self.assertIn("Settings", t); self.assertLess(len(t), 2600)
    def test_budget_is_shared_between_files(self):
        a = {**TXT, "name": "a.txt", "text": "A" * 9000}; b = {**TXT, "name": "b.txt", "text": "B" * 9000}; t, _ = build_attachment_context([a, b], 3000, False)
        self.assertAlmostEqual(t.count("A"), 1500, delta=80); self.assertAlmostEqual(t.count("B"), 1500, delta=80); self.assertLess(len(t), 3800)   # fair shares
    def test_truncated_by_the_reader_is_flagged(self):
        t, _ = build_attachment_context([{**TXT, "truncated": True}], 5000, False); self.assertIn("longer than ForgeAI reads", t)
    def test_images_depend_on_a_vision_model(self):
        t, imgs = build_attachment_context([IMG], 5000, False); self.assertEqual(imgs, []); self.assertIn("cannot see images", t); self.assertIn("vision-capable model", t)
        t, imgs = build_attachment_context([IMG], 5000, True); self.assertEqual(imgs, [IMG]); self.assertNotIn("cannot see", t)
    def test_nothing_attached(self): self.assertEqual(build_attachment_context([], 5000, True), ("", []))
    def test_follow_up_detection(self):
        names = ["Quarterly report.pdf", "sales.csv"]
        for yes in ["What does page 3 say?", "summarize the document", "which column has the max?", "how many rows are there", "compare it with sales", "explain the picture"]: self.assertTrue(needs_previous(yes, names), yes)
        for no in ["Hi there", "write a haiku", "what is 2+2", "thanks!", "tell me a joke about cats"]: self.assertFalse(needs_previous(no, names), no)
    def test_permission_exists_and_is_on_by_default(self):
        self.assertTrue(Permissions().allow_file_attachments); self.assertIn("allow_file_attachments", [f["key"] for f in PERMISSION_FIELDS])

class Fake:
    def __init__(self): self.sent = None
    async def complete_json(self, *a, **k): return "{}"
    async def stream_chat(self, model, messages, **o): self.sent = messages; yield StreamChunk("content", "ok")

class OrchestratorTests(unittest.TestCase):
    def turn(self, text, **kw):
        fake = Fake()
        gen = run_agent_turn(provider=fake, model="m", user_text=text, history=[("user", text)], system_prompt="SYS", workspace=Path("."), registry=get_registry(), options={},
                             context_tokens=4096, think=None, save=lambda t: 1, **kw)
        async def go(): return [x async for x in gen]
        asyncio.run(go()); return fake
    def test_attachments_and_images_reach_the_model_last_message_only(self):
        f = self.turn("What is the secret word?", attachments_text="### notes.txt\nThe secret word is pineapple.", images=["QUJD"])
        last = f.sent[-1]; self.assertEqual(last["images"], ["QUJD"]); self.assertIn("Files the user attached", last["content"]); self.assertIn("pineapple", last["content"]); self.assertTrue(last["content"].startswith("What is the secret word?"))
        self.assertNotIn("images", f.sent[0]); self.assertEqual(f.sent[0]["content"], "SYS")
    def test_no_attachments_no_images_key(self):
        f = self.turn("Hi"); self.assertNotIn("images", f.sent[-1]); self.assertNotIn("Files the user attached", f.sent[-1]["content"])

class ReadFileToolTests(unittest.TestCase):
    def test_the_agent_can_read_documents_through_the_guarded_reader(self):
        from openpyxl import Workbook
        from docx import Document
        with tempfile.TemporaryDirectory() as d:
            root = Path(d); (root / "a.pdf").write_bytes(make_pdf(["Hello from a PDF"])); (root / "fake.pdf").write_text("just text"); (root / "t.csv").write_text("a,b\n1,2\n3,4\n")
            doc = Document(); doc.add_paragraph("Hello from Word"); doc.save(root / "w.docx"); wb = Workbook(); wb.active.append(["x", "y"]); wb.active.append([1, 2]); wb.save(root / "s.xlsx")
            tool = get_registry()["read_file"]
            r = tool.execute({"path": "a.pdf"}, root); self.assertTrue(r.ok, r.summary); self.assertIn("Hello from a PDF", r.output); self.assertIn("PDF, 1 page", r.summary)
            self.assertIn("Hello from Word", tool.execute({"path": "w.docx"}, root).output); self.assertIn("2 rows x 2 columns", tool.execute({"path": "t.csv"}, root).output)
            self.assertIn("1 rows x 2 columns", tool.execute({"path": "s.xlsx"}, root).output)
            bad = tool.execute({"path": "fake.pdf"}, root); self.assertFalse(bad.ok); self.assertIn("does not look like a real pdf", bad.summary)
            self.assertFalse(tool.execute({"path": "../a.pdf"}, root).ok)

if __name__ == "__main__": unittest.main()
