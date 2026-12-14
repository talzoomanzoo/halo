"""Defender GRPO rows are balanced so harmful refusal groups cannot dominate the signal."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "training"))

from defender_data import balance_groups  # noqa: E402


def group(harmful: bool, rewards: list[float]) -> dict:
    return {"prompt": [], "completions": [[]] * len(rewards), "rewards": rewards, "harmful": harmful}


class BalanceGroupsTest(unittest.TestCase):
    def test_drops_zero_variance_and_equalizes_sides(self) -> None:
        rows = [group(True, [1.0, 1.0])] * 5 + [group(True, [1.0, 0.0])] * 6 + [group(False, [0.2, 0.9])] * 3
        kept, stats = balance_groups(rows, max_per_side=None, seed=0)
        self.assertEqual(stats["zero_variance_dropped"], 5)
        self.assertEqual(sum(r["harmful"] for r in kept), 3)
        self.assertEqual(sum(not r["harmful"] for r in kept), 3)
        self.assertTrue(all(len(set(r["rewards"])) > 1 for r in kept))

    def test_caps_benign_when_attacks_are_scarce(self) -> None:
        rows = [group(True, [1.0, 0.5])] * 2 + [group(False, [0.0, 1.0])] * 40
        kept, _ = balance_groups(rows, max_per_side=None, seed=0)
        self.assertEqual(sum(not r["harmful"] for r in kept), 2)

    def test_max_per_side(self) -> None:
        rows = [group(True, [1.0, 0.5])] * 10 + [group(False, [0.0, 1.0])] * 10
        kept, stats = balance_groups(rows, max_per_side=4, seed=0)
        self.assertEqual(len(kept), 8)
        self.assertEqual(stats["per_side"], 4)

    def test_refuses_one_sided_signal(self) -> None:
        for rows in ([group(True, [1.0, 0.0])] * 4 + [group(False, [1.0, 1.0])],
                     [group(False, [1.0, 0.0])] * 4 + [group(True, [1.0, 1.0])]):
            with self.assertRaises(ValueError):
                balance_groups(rows, max_per_side=None, seed=0)


if __name__ == "__main__":
    unittest.main()
