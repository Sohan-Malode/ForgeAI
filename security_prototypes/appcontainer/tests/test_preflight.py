"""Policy regression tests for fail-closed host/runtime preflight."""
import copy
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import preflight


class PreflightPolicyTests(unittest.TestCase):
    def setUp(self):
        self.os_info = {
            "version": "10.0.26300", "build": 26300, "revision": 9974,
            "edition": "CoreSingleLanguage", "architecture": "x64",
        }
        self.python_info = {
            "implementation": "cpython", "version": "3.13.14",
            "architecture": "AMD64", "pointer_bits": 64,
            "missing_dependencies": [],
        }

    def rejected(self, mutate_os=None, mutate_python=None):
        os_info = copy.deepcopy(self.os_info)
        python_info = copy.deepcopy(self.python_info)
        if mutate_os:
            mutate_os(os_info)
        if mutate_python:
            mutate_python(python_info)
        return preflight.validate_environment(os_info, python_info)

    def test_detected_tested_configuration_is_eligible(self):
        self.assertEqual([], self.rejected())

    def test_rejects_unsupported_windows_version(self):
        errors = self.rejected(lambda info: info.update(version="6.3.9600", build=9600))
        self.assertTrue(any("Windows 10/11" in error for error in errors))

    def test_rejects_non_x64_windows(self):
        errors = self.rejected(lambda info: info.update(architecture="ARM64"))
        self.assertTrue(any("x64 Windows" in error for error in errors))

    def test_rejects_unrecognized_or_unsupported_edition(self):
        errors = self.rejected(lambda info: info.update(edition="Enterprise"))
        self.assertTrue(any("Home or Pro" in error for error in errors))

    def test_rejects_other_python_version_and_implementation(self):
        errors = self.rejected(mutate_python=lambda info: info.update(version="3.13.15", implementation="pypy"))
        self.assertTrue(any("CPython is required" in error for error in errors))
        self.assertTrue(any("3.13.14" in error for error in errors))

    def test_rejects_non_x64_python(self):
        errors = self.rejected(mutate_python=lambda info: info.update(architecture="ARM64", pointer_bits=64))
        self.assertTrue(any("x64 CPython" in error for error in errors))

    def test_rejects_missing_runtime_dependencies(self):
        errors = self.rejected(mutate_python=lambda info: info.update(missing_dependencies=["python313.dll"]))
        self.assertTrue(any("python313.dll" in error for error in errors))


if __name__ == "__main__":
    unittest.main(verbosity=2)
