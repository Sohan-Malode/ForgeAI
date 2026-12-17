import sys, tempfile, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.core.security import SecurityError, safe_join, safe_write, validate_name

class SecurityTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.root = Path(self.tmp.name)
    def tearDown(self): self.tmp.cleanup()

    def test_ok(self):
        p = safe_join(self.root, "proj/src/app.py")
        self.assertTrue(str(p).startswith(str(self.root.resolve())))
    def test_blocks_attacks(self):
        for bad in ["../x", "a/../../x", "..\\x", "/etc/passwd", "C:\\Windows\\a",
                    "\\\\srv\\share\\a", "a.txt:stream", "", "a\x00b"]:
            with self.assertRaises(SecurityError, msg=bad): safe_join(self.root, bad)
    def test_symlink_escape(self):
        outside = tempfile.TemporaryDirectory()
        try:
            (self.root / "link").symlink_to(outside.name)
        except OSError: self.skipTest("symlinks unavailable")
        with self.assertRaises(SecurityError): safe_join(self.root, "link/x.txt")
        outside.cleanup()
    def test_no_overwrite(self):
        safe_write(self.root, "a/b.txt", b"1")
        with self.assertRaises(SecurityError): safe_write(self.root, "a/b.txt", b"2")
        safe_write(self.root, "a/b.txt", b"2", overwrite=True)
        self.assertEqual((self.root/"a/b.txt").read_bytes(), b"2")
    def test_names(self):
        validate_name("my-app_1")
        for bad in ["", "../x", "a/b", "CON", "nul.txt", ".hidden", "x"*65, "a."]:
            with self.assertRaises(SecurityError, msg=bad): validate_name(bad)

if __name__ == "__main__": unittest.main()
