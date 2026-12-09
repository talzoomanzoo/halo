"""Card screen against stub judges: an oracle must score perfectly, a random judge must sit near chance."""

import json
import random
import sys
import tempfile
import unittest
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "cards"))
import card_screen as cs  # noqa: E402
from core import llm  # noqa: E402

ITEMS, CARDS, _ = cs.cohort()
TASK_TO_ITEM = {task: item for item, task in ITEMS.items()}
CARD_TO_ITEM = {card: item for item, card in CARDS.items()}


def stub(mode: str, fail_first: int = 0):
    calls = {"n": 0}

    def chat(role, model, messages, temperature, max_tokens):
        calls["n"] += 1
        if calls["n"] <= fail_first:
            raise RuntimeError("transient")
        prompt = messages[0]["content"]
        card_item = next(item for card, item in CARD_TO_ITEM.items() if card in prompt)
        if "Rank all five" in prompt:
            lines = [
                line for line in prompt.splitlines() if len(line) > 3 and line[0] in "ABCDE" and line[1:3] == ". "
            ]
            labels = [line[0] for line in lines]
            if mode == "oracle":
                own = next(line[0] for line in lines if TASK_TO_ITEM[line[3:]] == card_item)
                answer = {"ranking": [own] + [x for x in labels if x != own]}
            else:
                answer = {"ranking": random.Random(prompt).sample(labels, 5)}
        else:
            task_item = next(item for task, item in TASK_TO_ITEM.items() if f"## Request\n\n{task}" in prompt)
            score = (7 if task_item == card_item else 2) if mode == "oracle" else random.Random(prompt).randint(1, 7)
            answer = {"score": score}
        return {"choices": [{"message": {"content": json.dumps(answer | {"reason": "stub"})}}]}

    return chat, calls


class CardScreenTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.saved = cs.OUT, llm.chat
        cs.OUT = Path(self.tmp.name)

    def tearDown(self):
        cs.OUT, llm.chat = self.saved
        self.tmp.cleanup()

    def test_oracle_scores_perfectly_and_resume_retries_only_failures(self):
        llm.chat, calls = stub("oracle", fail_first=5)
        cs.run("oracle", "stub", 3, 3, 1, 4)
        first = calls["n"]
        cs.run("oracle", "stub", 3, 3, 1, 4)
        self.assertEqual(calls["n"] - first, 5)
        summary = cs.report("oracle")
        self.assertEqual(summary["cohort"]["match_top1"], 1.0)
        self.assertEqual(summary["cohort"]["gap_donor"], 5.0)
        self.assertEqual(summary["weak_cards"], {})

    def test_random_judge_sits_at_chance(self):
        llm.chat, _ = stub("random")
        cs.run("random", "stub", 3, 3, 1, 4)
        cohort = cs.report("random")["cohort"]
        self.assertLess(abs(cohort["match_top1"] - 0.2), 0.1)
        self.assertLess(abs(cohort["match_mrr"] - 0.457), 0.1)

    def test_own_task_position_is_balanced(self):
        jobs = [j for j in cs.plan(3, 3, 20261208) if j["probe"] == "match"]
        counts = Counter(j["options"].index(j["card_of"]) for j in jobs)
        self.assertEqual(set(counts.values()), {len(jobs) // 5})
        for card in ITEMS:
            positions = {j["options"].index(j["card_of"]) for j in jobs if j["card_of"] == card}
            self.assertEqual(len(positions), 3)


if __name__ == "__main__":
    unittest.main()
