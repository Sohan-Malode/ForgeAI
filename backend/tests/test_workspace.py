import sys, tempfile, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.agent.tools import list_entries
from app.core.security import SecurityError

class ListEntriesTests(unittest.TestCase):
    def test_listing_and_sandbox(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d); (root / "text.txt").write_text("hi"); (root / "docs").mkdir(); (root / "docs" / "a.md").write_text("x")
            top = list_entries(root)
            self.assertEqual([(e["name"], e["kind"]) for e in top], [("docs", "dir"), ("text.txt", "file")])
            self.assertEqual(top[1]["size"], 2); self.assertEqual(list_entries(root, "docs")[0]["name"], "a.md")
            for bad in ["..", "../x", "/etc", "C:\\Windows"]:
                with self.assertRaises(SecurityError): list_entries(root, bad)
            with self.assertRaises(FileNotFoundError): list_entries(root, "nope")
            with self.assertRaises(NotADirectoryError): list_entries(root, "text.txt")
if __name__ == "__main__": unittest.main()
