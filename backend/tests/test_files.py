import base64, io, json, struct, sys, tempfile, unittest, zipfile
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.core.security import SecurityError
from app.files.extract import ExtractResult, extract, kind_of, sniff, supported_extensions
from app.files.store import UploadError, UploadStore, sanitize_name

def make_pdf(lines):
    esc = lambda s: s.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    content = "BT /F1 12 Tf 72 720 Td 14 TL " + " ".join(f"({esc(l)}) Tj T*" for l in lines) + " ET"
    objs = [b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
            f"<< /Length {len(content)} >>\nstream\n{content}\nendstream".encode(), b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    out, offs = bytearray(b"%PDF-1.4\n"), []
    for i, o in enumerate(objs, 1):
        offs.append(len(out)); out += f"{i} 0 obj\n".encode() + o + b"\nendobj\n"
    x = len(out); out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode()
    for o in offs: out += f"{o:010d} 00000 n \n".encode()
    out += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{x}\n%%EOF\n".encode()
    return bytes(out)

class Base(unittest.TestCase):
    def setUp(self): self.tmp = tempfile.TemporaryDirectory(); self.root = Path(self.tmp.name)
    def tearDown(self): self.tmp.cleanup()
    def file(self, name, data):
        p = self.root / name; p.write_bytes(data if isinstance(data, bytes) else data.encode("utf-8")); return p

class ExtractTests(Base):
    def test_text_and_code(self):
        r = extract(self.file("notes.txt", "The secret word is pineapple.\nSecond line é ✓")); self.assertTrue(r.ok, r.error); self.assertIn("pineapple", r.text); self.assertIn("é ✓", r.text); self.assertEqual(r.kind, "text")
        r = extract(self.file("app.py", "def f():\n    return 1\n")); self.assertIn("def f", r.text)
        r = extract(self.file("bin.txt", b"abc\x00\x01\x02")); self.assertFalse(r.ok); self.assertIn("binary", r.error)
    def test_big_text_is_truncated_not_loaded_whole(self):
        r = extract(self.file("big.txt", "line of text\n" * 400_000)); self.assertTrue(r.ok); self.assertTrue(r.truncated); self.assertLessEqual(len(r.text), 40_000)
    def test_json(self):
        r = extract(self.file("a.json", json.dumps({"a": 1, "b": [1, 2], "name": "é"}))); self.assertTrue(r.ok); self.assertIn("object with 3 keys", r.summary); self.assertIn('"name": "é"', r.text)
        r = extract(self.file("bad.json", '{"a": ')); self.assertTrue(r.ok); self.assertIn("syntax problem", r.summary)
        self.assertIn("list of 3 items", extract(self.file("l.json", "[1,2,3]")).summary)
    def test_csv_is_summarised_not_just_dumped(self):
        rows = ["name,age,score,city"] + [f"p{i},{20 + i},{i * 1.5},Town{i % 3}" for i in range(500)] + ["empty,,,"]
        r = extract(self.file("people.csv", "\n".join(rows))); self.assertTrue(r.ok, r.error)
        self.assertEqual(r.meta, {"rows": 501, "columns": 4}); self.assertIn("501 rows x 4 columns", r.text)
        self.assertIn("age (integer, 1 empty)", r.text); self.assertIn("score (number, 1 empty)", r.text); self.assertIn("name (text)", r.text)
        self.assertIn("age: min 20, max 519", r.text); self.assertIn("\np0 | 20 | 0.0 | Town0\n", r.text)   # one cell per column, nothing padded on
    def test_csv_dialects_and_bom(self):
        r = extract(self.file("semi.csv", "\ufeffa;b;c\n1;2;3\n4;5;6\n")); self.assertEqual(r.meta, {"rows": 2, "columns": 3}); self.assertIn("a (integer)", r.text)
        r = extract(self.file("t.tsv", "x\ty\n1\t2\n")); self.assertEqual(r.meta["columns"], 2)
        self.assertFalse(extract(self.file("empty.csv", "")).ok)
    def test_xlsx(self):
        from openpyxl import Workbook
        wb = Workbook(); ws = wb.active; ws.title = "Sales"; ws.append(["region", "units", "price"])
        for i in range(30): ws.append([f"R{i % 4}", i, round(i * 1.25, 2)])
        ws2 = wb.create_sheet("Notes"); ws2.append(["note"]); ws2.append(["hello"]); wb.create_sheet("Empty"); p = self.root / "s.xlsx"; wb.save(p)
        r = extract(p); self.assertTrue(r.ok, r.error); self.assertIn("3 sheet(s)", r.summary); self.assertIn("Sheet 'Sales': 30 rows x 3 columns", r.text); self.assertIn("units (integer)", r.text)
        self.assertIn("Sheet 'Notes': 1 rows", r.text); self.assertIn("Sheet 'Empty': empty", r.text)
    def test_docx_keeps_headings_and_tables(self):
        from docx import Document
        d = Document(); d.add_heading("Quarterly report", 1); d.add_paragraph("Revenue grew by twelve percent."); d.add_heading("Details", 2)
        t = d.add_table(rows=2, cols=2); t.cell(0, 0).text = "Region"; t.cell(0, 1).text = "Revenue"; t.cell(1, 0).text = "North"; t.cell(1, 1).text = "42"; p = self.root / "r.docx"; d.save(p)
        r = extract(p); self.assertTrue(r.ok, r.error); self.assertIn("# Quarterly report", r.text); self.assertIn("## Details", r.text); self.assertIn("Region | Revenue", r.text); self.assertIn("North | 42", r.text); self.assertEqual(r.meta["tables"], 1)
        self.assertLess(r.text.index("Revenue grew"), r.text.index("North | 42"))   # order preserved
    def test_pdf(self):
        r = extract(self.file("a.pdf", make_pdf(["Invoice number 4711", "Total due: 99 euro"]))); self.assertTrue(r.ok, r.error); self.assertIn("[Page 1]", r.text); self.assertIn("Invoice number 4711", r.text); self.assertEqual(r.meta["pages"], 1)
    def test_pdf_problems(self):
        from pypdf import PdfWriter
        w = PdfWriter(); w.add_blank_page(200, 200); buf = io.BytesIO(); w.write(buf)
        r = extract(self.file("scan.pdf", buf.getvalue())); self.assertFalse(r.ok); self.assertIn("OCR", r.error)
        w = PdfWriter(); w.add_blank_page(200, 200); w.encrypt("pw"); buf = io.BytesIO(); w.write(buf)
        r = extract(self.file("locked.pdf", buf.getvalue())); self.assertFalse(r.ok); self.assertIn("password", r.error)
        r = extract(self.file("junk.pdf", b"%PDF-1.4\n" + b"garbage" * 100)); self.assertFalse(r.ok)
    def test_corrupt_office_files_fail_cleanly(self):
        for name in ("x.docx", "x.xlsx"):
            r = extract(self.file(name, b"PK\x03\x04" + b"\x00" * 200)); self.assertFalse(r.ok); self.assertTrue(r.error)
            r = extract(self.file("y" + name, b"not a zip at all")); self.assertFalse(r.ok)
    def test_decompression_bomb_is_refused_before_it_is_opened(self):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z: z.writestr("word/document.xml", b"\x00" * 300_000_000)
        self.assertLess(len(buf.getvalue()), 2_000_000)
        r = extract(self.file("bomb.docx", buf.getvalue())); self.assertFalse(r.ok); self.assertIn("decompression bomb", r.error)
        r = extract(self.file("bomb.xlsx", buf.getvalue())); self.assertFalse(r.ok); self.assertIn("decompression bomb", r.error)
    def test_images(self):
        from PIL import Image
        im = Image.new("RGB", (640, 480), (200, 30, 30)); p = self.root / "red.png"; im.save(p)
        r = extract(p); self.assertTrue(r.ok, r.error); self.assertEqual((r.meta["width"], r.meta["height"], r.meta["format"]), (640, 480, "PNG")); self.assertIsNone(r.image_b64); self.assertIn("640 x 480", r.text)
        r = extract(p, want_image=True); jpg = base64.b64decode(r.image_b64); self.assertTrue(jpg.startswith(b"\xff\xd8\xff")); self.assertEqual(Image.open(io.BytesIO(jpg)).size, (640, 480))
        big = Image.new("RGB", (3000, 2000), "blue"); bp = self.root / "big.jpg"; big.save(bp); r = extract(bp, want_image=True); self.assertLessEqual(max(Image.open(io.BytesIO(base64.b64decode(r.image_b64))).size), 1344)
        rgba = Image.new("RGBA", (50, 50), (0, 0, 0, 0)); rp = self.root / "t.png"; rgba.save(rp); self.assertTrue(extract(rp, want_image=True).ok)
    def test_image_exif_never_includes_gps(self):
        from PIL import Image
        im = Image.new("RGB", (10, 10)); ex = Image.Exif(); ex[271] = "ACME"; ex[272] = "Cam1"; ex[34853] = {1: "N", 2: (1.0, 2.0, 3.0)}; p = self.root / "e.jpg"; im.save(p, exif=ex)
        r = extract(p); self.assertEqual(r.meta.get("camera make"), "ACME"); self.assertNotIn("gps", json.dumps(r.meta).lower()); self.assertNotIn("34853", json.dumps(r.meta))
    def test_pixel_bomb_image_is_refused(self):
        from PIL import Image
        Image.MAX_IMAGE_PIXELS = None; p = self.root / "huge.png"; Image.new("1", (10001, 10001)).save(p)
        r = extract(p); self.assertFalse(r.ok); self.assertIn("DecompressionBomb", r.error)
    def test_timeout_and_missing_and_unsupported(self):
        r = extract(self.file("a.txt", "x"), timeout=0.001); self.assertFalse(r.ok); self.assertIn("took longer", r.error)
        self.assertFalse(extract(self.root / "nope.txt").ok); self.assertFalse(extract(self.file("a.exe", b"MZ")).ok)
    def test_the_worker_cannot_write_or_leave_files_behind(self):
        before = sorted(p.name for p in self.root.iterdir()); extract(self.file("a.txt", "x")); extract(self.file("d.csv", "a,b\n1,2\n"))
        self.assertEqual(sorted(p.name for p in self.root.iterdir()), sorted(before + ["a.txt", "d.csv"]))

class KindAndSniffTests(Base):
    def test_kinds(self):
        for n, k in [("a.PDF", "pdf"), ("a.docx", "docx"), ("a.xlsx", "xlsx"), ("a.csv", "csv"), ("a.tsv", "csv"), ("a.json", "json"), ("a.PNG", "image"), ("a.py", "text"), ("a.md", "text")]: self.assertEqual(kind_of(n), k, n)
        for n in ["a.exe", "a.dll", "a.zip", "a.docm", "a.xlsm", "a.lnk", "a.bat.exe", "noext", "a.svg", "a.html.exe"]: self.assertIsNone(kind_of(n), n)
        self.assertIn(".pdf", supported_extensions()); self.assertNotIn(".exe", supported_extensions())
    def test_sniff_catches_spoofed_content(self):
        self.assertTrue(sniff(self.file("a.pdf", make_pdf(["x"])), "pdf")); self.assertFalse(sniff(self.file("b.pdf", "I am text"), "pdf")); self.assertFalse(sniff(self.file("c.docx", "hello"), "docx"))
        self.assertTrue(sniff(self.file("d.png", b"\x89PNG\r\n\x1a\n" + b"x" * 20), "image")); self.assertFalse(sniff(self.file("e.png", b"MZ\x90\x00" + b"x" * 20), "image"))
        self.assertFalse(sniff(self.file("f.txt", b"abc\x00def"), "text")); self.assertTrue(sniff(self.file("g.txt", "plain"), "text")); self.assertFalse(sniff(self.root / "missing.pdf", "pdf"))

class StoreTests(Base):
    def store(self, **kw): return UploadStore(self.root / "ws" / "uploads", self.root / "data" / "uploads", **kw)
    def test_sanitize(self):
        for raw, want in [("../../evil.txt", "evil.txt"), ("C:\\Users\\x\\con.txt", "_con.txt"), ("CON.txt", "_CON.txt"), ("nul", "_nul"), ("my report (final).pdf", "my report (final).pdf"), ("a/b\\c.csv", "c.csv"), ("..", "file"), (".bashrc", "bashrc"), ("na\x00me.txt", "name.txt"), ("résumé.docx", "r_sum_.docx"), ("", "file"), ("   ", "file")]:
            self.assertEqual(sanitize_name(raw), want, repr(raw))
        long = sanitize_name("x" * 300 + ".pdf"); self.assertLessEqual(len(long), 80); self.assertTrue(long.endswith(".pdf"))
    def test_save_get_delete_and_ids_are_validated(self):
        s = self.store(); uid, path, size, sha = s.save_stream("../../notes.txt", [b"hello ", b"world"])
        self.assertEqual((size, path.read_bytes()), (11, b"hello world")); self.assertEqual(path.parent, s.files_root); self.assertTrue(path.name.startswith(uid + "-")); self.assertEqual(len(sha), 64)
        meta = s.finalize(uid, {"name": "notes.txt", "stored": path.name, "size": size, "kind": "text"}); self.assertEqual(s.get(uid)["name"], "notes.txt"); self.assertEqual(s.path_of(meta), path)
        for bad in ["../x", "..", "a" * 12 + "/", "ZZZZZZZZZZZZ", "", "abc"]:
            with self.assertRaises(UploadError, msg=bad): s.get(bad)
        s.delete(uid); self.assertFalse(path.exists()); self.assertEqual(s.list(), [])
    def test_size_limits_remove_partial_files(self):
        s = self.store(max_file_bytes=1000)
        with self.assertRaises(UploadError) as cm: s.save_stream("big.txt", (b"x" * 400 for _ in range(10)))
        self.assertEqual(cm.exception.status, 413); self.assertEqual(list(s.files_root.iterdir()), [])
        def boom():
            yield b"abc"; raise RuntimeError("connection dropped")
        with self.assertRaises(RuntimeError): s.save_stream("x.txt", boom())
        self.assertEqual(list(s.files_root.iterdir()), [])
    def test_count_and_total_limits(self):
        s = self.store(max_files=2, max_total_bytes=100)
        for i in range(2):
            uid, p, size, _ = s.save_stream(f"f{i}.txt", [b"x" * 30]); s.finalize(uid, {"name": "f", "stored": p.name, "size": size, "kind": "text"})
        with self.assertRaises(UploadError) as cm: s.save_stream("third.txt", [b"x"]); self.assertEqual(cm.exception.status, 409)
        s2 = self.store(max_total_bytes=50, max_files=10)
        with self.assertRaises(UploadError) as cm: s2.save_stream("more.txt", [b"x" * 40])
        self.assertEqual(cm.exception.status, 409)
    def test_clear_and_same_name_uploads_do_not_collide(self):
        s = self.store(); ids = []
        for _ in range(3): uid, p, size, _ = s.save_stream("same.txt", [b"x"]); s.finalize(uid, {"name": "same.txt", "stored": p.name, "size": size, "kind": "text"}); ids.append(uid)
        self.assertEqual(len(set(ids)), 3); (s.files_root / "stray.tmp").write_bytes(b"x"); self.assertEqual(s.clear(), 3); self.assertEqual(list(s.files_root.iterdir()), []); self.assertEqual(s.list(), [])

if __name__ == "__main__": unittest.main()
