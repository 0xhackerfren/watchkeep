"""Bridge: run the examples' own test suites as part of the main suite."""
from __future__ import annotations

import unittest
from pathlib import Path

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


def load_tests(loader, tests, pattern):
    suite = unittest.TestSuite()
    example_dir = EXAMPLES / "print-dispatch"
    if (example_dir / "test_dispatch_adapter.py").exists():
        suite.addTests(loader.discover(str(example_dir), pattern="test_*.py",
                                       top_level_dir=str(example_dir)))
    return suite
