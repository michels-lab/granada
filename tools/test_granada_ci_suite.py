"""Partition checks using synthetic unittest modules; no runtime calls."""
import unittest
from collections import Counter
from granada_ci_suite import partition


def case(module):
    klass = type("Fixture", (unittest.TestCase,), {"__module__": module, "test_ok": lambda self: None})
    return klass("test_ok")


class PartitionTests(unittest.TestCase):
    def test_exact_union_preserves_discovery_multiplicity(self):
        first = case("test_granada_a")
        second = case("test_granada_b")
        other = case("test_granada_new_feature")
        original = [first, second, other, first]
        buckets = partition(unittest.TestSuite(original), {"a": ("test_granada_a.py",), "b": ("test_granada_b.py",)})
        self.assertEqual(buckets["a"], [first, first])
        self.assertEqual(buckets["remaining"], [other])
        self.assertEqual(Counter(map(id, original)), Counter(id(c) for v in buckets.values() for c in v))

    def test_overlapping_and_unmatched_patterns_fail_closed(self):
        suite = unittest.TestSuite([case("test_granada_a"), case("test_granada_b")])
        for groups in ({"a": ("test_granada_a.py",), "b": ("test_granada_*.py",)},
                       {"missing": ("test_granada_absent.py",)}):
            with self.assertRaises(ValueError):
                partition(suite, groups)

    def test_missing_remainder_is_not_silent_success(self):
        suite = unittest.TestSuite([case("test_granada_a")])
        with self.assertRaises(ValueError):
            partition(suite, {"a": ("test_granada_a.py",)})
