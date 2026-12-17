import io, sys, tempfile, unittest, zipfile
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.projects.preview import CSP, inject_shim, mime_for, preview_headers, zip_project

class PreviewTests(unittest.TestCase):
    def test_headers_isolate_the_page(self):
        h = preview_headers(); self.assertIn("sandbox", h["Content-Security-Policy"]); self.assertNotIn("allow-same-origin", CSP)
        self.assertIn("connect-src 'none'", CSP); self.assertEqual(h["X-Content-Type-Options"], "nosniff"); self.assertEqual(h["Cache-Control"], "no-store")
    def test_shim_goes_first_in_head_or_at_the_top(self):
        self.assertTrue(inject_shim("<html><head><title>x</title></head>").startswith("<html><head><script>")); self.assertTrue(inject_shim("<h1>x</h1>").startswith("<script>"))
        self.assertIn("<script>", inject_shim("<HEAD class='a'><meta></HEAD>")[:40].replace("<HEAD class='a'>", ""))
    def test_mime_does_not_depend_on_the_os_registry(self):
        self.assertEqual(mime_for("app.js"), "text/javascript; charset=utf-8"); self.assertEqual(mime_for("a/b.CSS"), "text/css; charset=utf-8"); self.assertEqual(mime_for("x.bin"), "application/octet-stream")
    def test_shim_is_valid_javascript(self):
        import shutil, subprocess
        node = shutil.which("node")
        if not node: self.skipTest("node unavailable")
        js = inject_shim("<head>").replace("<head>", "").removeprefix("<script>").removesuffix("</script>")
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "s.js").write_text(js); self.assertEqual(subprocess.run([node, "--check", str(Path(d) / "s.js")], capture_output=True).returncode, 0)
            (Path(d) / "run.js").write_text("global.window = global;\n" + js + "\nwindow.localStorage.setItem('a', 1); if (window.localStorage.getItem('a') !== '1') process.exit(3);")
            self.assertEqual(subprocess.run([node, str(Path(d) / "run.js")], capture_output=True).returncode, 0)

class ZipTests(unittest.TestCase):
    def test_zip_contents_and_limits(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d); (root / "a.txt").write_text("hi"); (root / "sub").mkdir(); (root / "sub" / "b.py").write_text("x"); (root / "__pycache__").mkdir(); (root / "__pycache__" / "c.pyc").write_bytes(b"x")
            z = zipfile.ZipFile(io.BytesIO(zip_project(root))); self.assertEqual(sorted(z.namelist()), ["a.txt", "sub/b.py"]); self.assertEqual(z.read("a.txt"), b"hi")
            with self.assertRaises(ValueError): zip_project(root, max_bytes=1)

if __name__ == "__main__": unittest.main()
