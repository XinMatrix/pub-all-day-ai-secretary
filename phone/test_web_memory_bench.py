"""Run the frozen S8 web+memory bench as a unit test (pure functions, no network)."""

import unittest

import web_memory_bench as bench


class WebMemoryBench(unittest.TestCase):
    def test_frozen_cases_all_pass(self):
        rows = bench.run()
        failed = [rid for rid, ok, _, _ in rows if not ok]
        self.assertEqual(failed, [])
        self.assertGreaterEqual(len(rows), 20)

    def test_cases_are_frozen_and_unique(self):
        ids = [c["id"] for c in bench.CASES]
        self.assertEqual(len(ids), len(set(ids)))
        # Every case has an explicit expectation and a known kind.
        for case in bench.CASES:
            self.assertIn(case["kind"], ("validate", "pages", "public_model", "followup", "plan"))
            self.assertIn("expect", case)


if __name__ == "__main__":
    unittest.main()
