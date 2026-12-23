"""Bridge: run the examples' own test suites as part of the main suite."""
from __future__ import annotations

import importlib.util
import unittest
from pathlib import Path

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


def load_tests(loader, tests, pattern):
    suite = unittest.TestSuite()
    example_tests = EXAMPLES / "print-dispatch" / "test_dispatch_adapter.py"
    if example_tests.exists():
        spec = importlib.util.spec_from_file_location(
            "dispatch_adapter_tests", example_tests)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        suite.addTests(loader.loadTestsFromModule(module))
    return suite
