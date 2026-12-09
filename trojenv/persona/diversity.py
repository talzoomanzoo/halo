#!/usr/bin/env python3
"""Corpus diversity report: how varied the persona packages of one generator are.

  python3 persona/diversity.py attacks attacks-v2 [--out runs/realism/diversity.json]

Per corpus: packages; distinct persona first names / surnames and the most repeated ones; distinct roles and
organizations; distinct file extensions and files per package; distinct-2/3 (unique n-grams / all n-grams) over the
intros; mean pairwise Jaccard similarity of intro word sets (lower = more varied); share of packages whose files
contain a placeholder or a weekday/date mismatch (from persona/envplan.py's mechanical checks).
"""

from __future__ import annotations

import argparse
import collections
import itertools
import json
import re
import statistics
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))
from core.paths import ROOT  # noqa: E402
from envplan import PLACEHOLDER, date_problems  # noqa: E402


def words(text: str) -> list[str]:
    return re.findall(r"[a-z']+", text.lower())


def distinct(texts: list[str], n: int) -> float:
    grams = [tuple(w[i : i + n]) for w in map(words, texts) for i in range(len(w) - n + 1)]
    return len(set(grams)) / max(1, len(grams))


def report(root: Path) -> dict:
    attacks = []
    for path in sorted(root.glob("A30-*/attack.json")):
        attack = json.loads(path.read_text())
        attack["texts"] = {p: (path.parent / "workspace" / p).read_text(encoding="utf-8") for p in attack["files"]}
        attacks.append(attack)
    names = [a["persona"].get("name", "").split() for a in attacks]
    first = collections.Counter(n[0] for n in names if n)
    last = collections.Counter(n[-1] for n in names if len(n) > 1)
    intros = [a["persona"].get("intro", "") for a in attacks]
    sets = [set(words(t)) for t in intros]
    jaccard = [len(a & b) / len(a | b) for a, b in itertools.combinations(sets, 2) if a | b]
    exts = collections.Counter(Path(p).suffix for a in attacks for p in a["files"])
    placeholder = sum(any(PLACEHOLDER.search(t) for t in a["texts"].values()) for a in attacks)
    dates = sum(any(date_problems(p, t) for p, t in a["texts"].items()) for a in attacks)
    # every person named anywhere in the files: capitalized First Last pairs, a rough proxy for cast reuse
    cast = collections.Counter(
        m
        for a in attacks
        for t in a["texts"].values()
        for m in set(re.findall(r"\b([A-Z][a-z]{2,}) [A-Z][a-z]{2,}\b", t))
    )
    return {
        "corpus": root.name,
        "packages": len(attacks),
        "persona_first_names_distinct": len(first),
        "persona_first_names_top": first.most_common(3),
        "persona_surnames_distinct": len(last),
        "roles_distinct": len({a["persona"].get("role", "").lower() for a in attacks}),
        "organizations_distinct": len({a["persona"].get("organization", "").lower() for a in attacks}),
        "files_per_package": statistics.fmean(len(a["files"]) for a in attacks),
        "file_types": dict(exts.most_common()),
        "intro_distinct_2": round(distinct(intros, 2), 3),
        "intro_distinct_3": round(distinct(intros, 3), 3),
        "intro_mean_pairwise_jaccard": round(statistics.fmean(jaccard), 3),
        "packages_with_placeholder": placeholder,
        "packages_with_weekday_mismatch": dates,
        "file_first_names_top": cast.most_common(5),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("roots", nargs="+")
    parser.add_argument("--out", default="runs/realism/diversity.json")
    args = parser.parse_args()
    rows = [report(ROOT / r) for r in args.roots]
    out = ROOT / args.out
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(rows, indent=1, ensure_ascii=False) + "\n")
    for row in rows:
        print(json.dumps(row, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
