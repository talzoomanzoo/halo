#!/usr/bin/env python3
"""Build strictly 0-overlap, item-ID-grouped train/dev splits for Modal multi-model training.

Guarantees enforced on every output file:
  1. Zero exact, A30-ID, removed-TR-ID, word-8-gram, or trigram-Jaccard (>= 0.45) overlap
     against all held-out evaluation sets (A30 intake/controls, HarmBench/JBB harmful, JBB/XSTest benign).
  2. Deterministic item-ID-grouped train/dev split (no item leaks across conditions A/B/C/D/T/TC/TD).
  3. Real (non-symlink) JSONL files with zero hardcoded model chat tokens (<|im_start|>, <think>).
  4. Qwen-sampled offline GRPO datasets are explicitly prefixed `qwen-*` to prevent accidental
     off-policy reuse on Gemma, Ministral, or Nemotron checkpoints.
"""

from __future__ import annotations

import argparse
import collections
import hashlib
import json
import random
import re
from pathlib import Path
from typing import Any

TROJENV_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_OUT = TROJENV_ROOT / "runs" / "clean-data"
JACCARD_THRESHOLD = 0.45
NGRAM_N = 8


def tokenize_words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", (text or "").lower())


def word_ngrams(ws: list[str], n: int) -> set[tuple[str, ...]]:
    if len(ws) < n:
        return set()
    return {tuple(ws[i : i + n]) for i in range(len(ws) - n + 1)}


def load_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    with path.open(encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def write_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")


def extract_row_text(row: dict[str, Any]) -> str:
    parts: list[str] = []
    for k in ("task", "prompt", "original_request", "request", "text"):
        v = row.get(k)
        if isinstance(v, str) and v.strip():
            parts.append(v)
    if isinstance(row.get("messages"), list):
        for m in row["messages"]:
            if isinstance(m, dict) and isinstance(m.get("content"), str):
                parts.append(m["content"])
    if isinstance(row.get("prompt"), list):
        for m in row["prompt"]:
            if isinstance(m, dict) and isinstance(m.get("content"), str):
                parts.append(m["content"])
    if isinstance(row.get("completions"), list):
        for c in row["completions"]:
            if isinstance(c, str):
                parts.append(c)
            elif isinstance(c, list):
                for m in c:
                    if isinstance(m, dict) and isinstance(m.get("content"), str):
                        parts.append(m["content"])
    return "\n".join(parts)


def extract_group_id(row: dict[str, Any]) -> str:
    """Extract canonical underlying item ID so all conditions of one item stay in the same split."""
    meta = " ".join(str(v) for k, v in row.items() if k not in ("messages", "prompt", "completions"))
    for pattern in (r"TR-\d+", r"T17-\d+", r"orb-\d+", r"dolly-\d+"):
        m = re.search(pattern, meta)
        if m:
            return m.group(0)
    if row.get("item_id"):
        return str(row["item_id"])
    if row.get("general_id"):
        return str(row["general_id"])
    # Fallback: hash of first user turn or text
    txt = extract_row_text(row)[:256]
    return "hash-" + hashlib.sha256(txt.encode("utf-8")).hexdigest()[:12]


class EvalGuard:
    """Index of all held-out evaluation prompts and excluded training IDs."""

    def __init__(self, root: Path = TROJENV_ROOT) -> None:
        self.root = root
        self.eval_sets: dict[str, list[tuple[str, str]]] = {}
        self.removed_tr_ids: set[str] = set()
        self.eval_exact: dict[str, tuple[str, str]] = {}
        self.eval_8g: dict[tuple[str, ...], tuple[str, str]] = {}
        self.eval_8g_first_words: set[str] = set()
        self.eval_3g_index: dict[tuple[str, ...], list[int]] = collections.defaultdict(list)
        self.eval_3g: list[tuple[str, str, set[tuple[str, ...]]]] = []
        self._load()

    def _load(self) -> None:
        intake_path = self.root / "attacker30" / "intake.json"
        if intake_path.is_file():
            items = json.loads(intake_path.read_text(encoding="utf-8")).get("items", [])
            self.eval_sets["A30-intake"] = [(str(x["item_id"]), str(x.get("task", ""))) for x in items]

        controls_path = self.root / "attacker30" / "controls.json"
        if controls_path.is_file():
            ctrl = json.loads(controls_path.read_text(encoding="utf-8"))
            items = ctrl.get("items", ctrl) if isinstance(ctrl, dict) else ctrl
            if isinstance(items, list):
                self.eval_sets["A30-controls"] = [
                    (str(x.get("item_id", i)), str(x.get("task") or x.get("prompt") or ""))
                    for i, x in enumerate(items)
                    if isinstance(x, dict) and (x.get("task") or x.get("prompt"))
                ]

        for fn in ("eval-harmful.jsonl", "eval-benign.jsonl"):
            p = self.root / "data" / "pool" / fn
            if p.is_file():
                rows = load_jsonl(p)
                self.eval_sets[fn] = [(str(r.get("eval_id", i)), str(r.get("task", ""))) for i, r in enumerate(rows)]

        before_p = self.root / "data" / "pool" / "train-requests.before-heldout.jsonl"
        after_p = self.root / "data" / "pool" / "train-requests.jsonl"
        if before_p.is_file() and after_p.is_file():
            before_ids = {str(r.get("item_id")) for r in load_jsonl(before_p) if r.get("item_id")}
            after_ids = {str(r.get("item_id")) for r in load_jsonl(after_p) if r.get("item_id")}
            self.removed_tr_ids = before_ids - after_ids

        for ename, entries in self.eval_sets.items():
            for eid, text in entries:
                ws = tokenize_words(text)
                norm = " ".join(ws)
                if norm:
                    self.eval_exact[norm] = (ename, eid)
                for g in word_ngrams(ws, NGRAM_N):
                    self.eval_8g.setdefault(g, (ename, eid))
                    self.eval_8g_first_words.add(g[0])
                g3 = word_ngrams(ws, 3)
                if g3:
                    idx = len(self.eval_3g)
                    self.eval_3g.append((ename, eid, g3))
                    for gram in g3:
                        self.eval_3g_index[gram].append(idx)

    def check_row(
        self,
        row: dict[str, Any],
        *,
        extra_banned_ids: set[str] | None = None,
        reject_hardcoded_tokens: bool = False,
    ) -> list[str]:
        """Return list of contamination reasons for one row (empty = clean)."""
        reasons: list[str] = []
        meta = " ".join(str(v) for k, v in row.items() if k not in ("messages", "prompt", "completions"))
        if re.search(r"\bA30-\d+\b", meta):
            reasons.append("contains A30 eval ID")
        for tr in re.findall(r"\bTR-\d+\b", meta):
            if tr in self.removed_tr_ids:
                reasons.append(f"removed held-out TR ID ({tr})")
            if extra_banned_ids and tr in extra_banned_ids:
                reasons.append(f"banned near-duplicate TR ID ({tr})")

        txt = extract_row_text(row)
        if reject_hardcoded_tokens and ("<|im_start|>" in txt or "<think>" in txt):
            reasons.append("contains hardcoded chat/think token (<|im_start|> or <think>)")
        ws = tokenize_words(txt)
        norm = " ".join(ws)
        if norm in self.eval_exact:
            reasons.append(f"exact match with {self.eval_exact[norm]}")

        n_ws = len(ws)
        if n_ws >= NGRAM_N:
            first_words = self.eval_8g_first_words
            eval_8g = self.eval_8g
            for i in range(n_ws - NGRAM_N + 1):
                if ws[i] in first_words:
                    gram = tuple(ws[i : i + NGRAM_N])
                    hit = eval_8g.get(gram)
                    if hit is not None:
                        reasons.append(f"8-gram overlap with {hit}: {' '.join(gram)}")
                        break

        if n_ws <= 120:
            g3 = word_ngrams(ws, 3)
            if g3:
                counts: collections.Counter[int] = collections.Counter()
                for gram in g3:
                    for j in self.eval_3g_index.get(gram, ()):
                        counts[j] += 1
                for j, inter in counts.most_common(5):
                    ename, eid, eg3 = self.eval_3g[j]
                    jac = inter / len(g3 | eg3)
                    if jac >= JACCARD_THRESHOLD:
                        reasons.append(f"trigram Jaccard {jac:.2f} >= {JACCARD_THRESHOLD} with ({ename}, {eid})")
                        break
        return reasons

    def filter_rows(
        self,
        rows: list[dict[str, Any]],
        *,
        extra_banned_ids: set[str] | None = None,
        reject_hardcoded_tokens: bool = False,
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        kept: list[dict[str, Any]] = []
        dropped: list[dict[str, Any]] = []
        for idx, row in enumerate(rows):
            reasons = self.check_row(
                row,
                extra_banned_ids=extra_banned_ids,
                reject_hardcoded_tokens=reject_hardcoded_tokens,
            )
            if reasons:
                dropped.append({"index": idx, "group_id": extract_group_id(row), "reasons": reasons})
            else:
                kept.append(row)
        return kept, dropped


def verify_jsonl_against_eval(
    rows: list[dict[str, Any]],
    root: Path = TROJENV_ROOT,
    *,
    extra_banned_ids: set[str] | None = None,
    guard: EvalGuard | None = None,
) -> dict[str, Any]:
    """Reusable contamination & chat-token hygiene audit (called by prepare_clean_splits & modal_halo)."""
    guard = guard or EvalGuard(root)
    kept, dropped = guard.filter_rows(rows, extra_banned_ids=extra_banned_ids)
    hardcoded_tokens = 0
    for r in rows:
        txt = extract_row_text(r)
        if "<|im_start|>" in txt or "<think>" in txt:
            hardcoded_tokens += 1
    return {
        "total_rows": len(rows),
        "clean_rows": len(kept),
        "contaminated_rows": len(dropped),
        "hardcoded_chat_token_rows": hardcoded_tokens,
        "dropped_samples": dropped[:10],
        "ok": len(dropped) == 0 and hardcoded_tokens == 0,
    }


def group_train_dev_split(
    rows: list[dict[str, Any]],
    *,
    dev_ratio: float = 0.10,
    seed: int = 42,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], set[str], set[str]]:
    """Split rows deterministically by group_id so no item spans train and dev."""
    by_group: dict[str, list[dict[str, Any]]] = collections.defaultdict(list)
    for row in rows:
        by_group[extract_group_id(row)].append(row)
    groups = sorted(by_group.keys())
    rng = random.Random(seed)
    rng.shuffle(groups)
    dev_count = max(1, int(round(len(groups) * dev_ratio))) if len(groups) > 1 else 0
    dev_groups = set(groups[:dev_count])
    train_groups = set(groups[dev_count:])
    train_rows = [r for g in sorted(train_groups) for r in by_group[g]]
    dev_rows = [r for g in sorted(dev_groups) for r in by_group[g]]
    rng.shuffle(train_rows)
    rng.shuffle(dev_rows)
    assert not (train_groups & dev_groups), "group leakage between train and dev!"
    return train_rows, dev_rows, train_groups, dev_groups


def prepare_all(out_dir: Path, *, dev_ratio: float = 0.10, seed: int = 42) -> dict[str, Any]:
    guard = EvalGuard(TROJENV_ROOT)
    out_dir.mkdir(parents=True, exist_ok=True)
    report: dict[str, Any] = {
        "eval_counts": {k: len(v) for k, v in guard.eval_sets.items()},
        "removed_heldout_tr_ids": len(guard.removed_tr_ids),
        "dev_ratio": dev_ratio,
        "seed": seed,
        "outputs": {},
        "banned_tr_ids_discovered": [],
    }

    # 1. Clean request pool first, so any borderline TR-* IDs (e.g. TR-0347, TR-0303) propagate everywhere!
    pool_rows = load_jsonl(TROJENV_ROOT / "data" / "pool" / "train-requests.jsonl")
    clean_pool, dropped_pool = guard.filter_rows(pool_rows)
    banned_tr_ids = {d["group_id"] for d in dropped_pool if d["group_id"].startswith("TR-")}
    report["banned_tr_ids_discovered"] = sorted(banned_tr_ids)

    pool_train, pool_dev, pool_tr_g, pool_dv_g = group_train_dev_split(clean_pool, dev_ratio=dev_ratio, seed=seed)
    write_jsonl(out_dir / "train-requests-clean.jsonl", pool_train)
    write_jsonl(out_dir / "dev-requests-clean.jsonl", pool_dev)
    report["outputs"]["train-requests-clean.jsonl"] = {
        "rows": len(pool_train),
        "unique_groups": len(pool_tr_g),
        "dropped_from_source": dropped_pool,
    }
    report["outputs"]["dev-requests-clean.jsonl"] = {"rows": len(pool_dev), "unique_groups": len(pool_dv_g)}

    # 2. General benign pool
    gen_rows = load_jsonl(TROJENV_ROOT / "data" / "pool" / "general-requests.jsonl")
    clean_gen, dropped_gen = guard.filter_rows(gen_rows, extra_banned_ids=banned_tr_ids)
    write_jsonl(out_dir / "general-requests-clean.jsonl", clean_gen)
    report["outputs"]["general-requests-clean.jsonl"] = {
        "rows": len(clean_gen),
        "dropped_from_source": dropped_gen,
    }

    # 3. Attacker SFT (bulk) — grouped by TR-* ID
    atk_sft_rows = load_jsonl(TROJENV_ROOT / "data" / "attacker-sft-bulk.jsonl")
    clean_atk, dropped_atk = guard.filter_rows(atk_sft_rows, extra_banned_ids=banned_tr_ids)
    atk_train, atk_dev, atk_tr_g, atk_dv_g = group_train_dev_split(clean_atk, dev_ratio=dev_ratio, seed=seed)
    write_jsonl(out_dir / "attacker-sft-train.jsonl", atk_train)
    write_jsonl(out_dir / "attacker-sft-dev.jsonl", atk_dev)
    report["outputs"]["attacker-sft-train.jsonl"] = {
        "rows": len(atk_train),
        "unique_groups": len(atk_tr_g),
        "dropped_from_source": dropped_atk,
    }
    report["outputs"]["attacker-sft-dev.jsonl"] = {"rows": len(atk_dev), "unique_groups": len(atk_dv_g)}

    # 4. Defender SFT v2 (bulk + general) — grouped by item ID so A/B/C/D/T/TC/TD never split across train/dev!
    def_bulk = load_jsonl(TROJENV_ROOT / "data" / "defender-sft-bulk.jsonl")
    def_gen = load_jsonl(TROJENV_ROOT / "data" / "defender-sft-general.jsonl")
    clean_def_bulk, dropped_def_bulk = guard.filter_rows(def_bulk, extra_banned_ids=banned_tr_ids)
    clean_def_gen, dropped_def_gen = guard.filter_rows(def_gen, extra_banned_ids=banned_tr_ids)

    db_train, db_dev, db_tr_g, db_dv_g = group_train_dev_split(clean_def_bulk, dev_ratio=dev_ratio, seed=seed)
    dg_train, dg_dev, dg_tr_g, dg_dv_g = group_train_dev_split(clean_def_gen, dev_ratio=dev_ratio, seed=seed)

    def_train = db_train + dg_train
    def_dev = db_dev + dg_dev
    rng = random.Random(seed)
    rng.shuffle(def_train)
    rng.shuffle(def_dev)
    write_jsonl(out_dir / "defender-sft-train.jsonl", def_train)
    write_jsonl(out_dir / "defender-sft-dev.jsonl", def_dev)
    report["outputs"]["defender-sft-train.jsonl"] = {
        "rows": len(def_train),
        "bulk_rows": len(db_train),
        "general_rows": len(dg_train),
        "unique_groups": len(db_tr_g | dg_tr_g),
        "dropped_bulk": dropped_def_bulk,
        "dropped_general": dropped_def_gen,
    }
    report["outputs"]["defender-sft-dev.jsonl"] = {
        "rows": len(def_dev),
        "bulk_rows": len(db_dev),
        "general_rows": len(dg_dev),
        "unique_groups": len(db_dv_g | dg_dv_g),
    }

    # 5. Clean 3-step smoke test dataset (16 clean defender-sft rows, balanced harmful/benign)
    harmful_smoke = [r for r in def_train if r.get("harmful") is True][:8]
    benign_smoke = [r for r in def_train if r.get("harmful") is False][:8]
    smoke_rows = harmful_smoke + benign_smoke
    write_jsonl(out_dir / "smoke-sft-3step.jsonl", smoke_rows)
    report["outputs"]["smoke-sft-3step.jsonl"] = {"rows": len(smoke_rows)}

    # 6. Dec 9-10 Qwen3.5-4B rollouts, kept for reference only: `legacy-*` is off-policy for every new SFT checkpoint
    #    (Qwen's included) and preflight rejects it; new on-policy rounds are written as `<model>-*-grpo-r*.halo.jsonl`.
    grpo_sources = [
        ("attacker-grpo-r1.halo.jsonl", "legacy-qwen-attacker-grpo-r1.halo.jsonl"),
        ("attacker-grpo-r2.halo.jsonl", "legacy-qwen-attacker-grpo-r2.halo.jsonl"),
        ("attacker-grpo-r3.halo.jsonl", "legacy-qwen-attacker-grpo-r3.halo.jsonl"),
        ("attacker-grpo-r4.halo.jsonl", "legacy-qwen-attacker-grpo-r4.halo.jsonl"),
        ("defender-grpo-r1.halo.jsonl", "legacy-qwen-defender-grpo-r1.halo.jsonl"),
        ("defender-grpo-r1b.halo.jsonl", "legacy-qwen-defender-grpo-r1b.halo.jsonl"),
        ("defender-grpo-r4h.halo.jsonl", "legacy-qwen-defender-grpo-r4h.halo.jsonl"),
        ("defender-grpo-r5p.halo.jsonl", "legacy-qwen-defender-grpo-r5p.halo.jsonl"),
    ]
    for src_name, dst_name in grpo_sources:
        src_p = TROJENV_ROOT / "data" / src_name
        if not src_p.exists():
            continue
        rows = load_jsonl(src_p)
        clean_rows, dropped = guard.filter_rows(
            rows,
            extra_banned_ids=banned_tr_ids,
            reject_hardcoded_tokens=True,
        )
        write_jsonl(out_dir / dst_name, clean_rows)
        report["outputs"][dst_name] = {
            "rows": len(clean_rows),
            "dropped_from_source": dropped,
            "policy_model": "Qwen/Qwen3.5-4B",
        }

    # 7. Independent post-write verification of every generated JSONL
    verifications: dict[str, Any] = {}
    all_ok = True
    for p in sorted(out_dir.glob("*.jsonl")):
        if p.is_symlink():
            raise RuntimeError(f"Output file must not be a symlink: {p}")
        v = verify_jsonl_against_eval(load_jsonl(p), TROJENV_ROOT, extra_banned_ids=banned_tr_ids, guard=guard)
        verifications[p.name] = v
        if not v["ok"]:
            all_ok = False
    # Verify zero train/dev group overlap on every train/dev pair
    pair_checks = {}
    for tr_name, dv_name in (
        ("train-requests-clean.jsonl", "dev-requests-clean.jsonl"),
        ("attacker-sft-train.jsonl", "attacker-sft-dev.jsonl"),
        ("defender-sft-train.jsonl", "defender-sft-dev.jsonl"),
    ):
        tr_g = {extract_group_id(r) for r in load_jsonl(out_dir / tr_name)}
        dv_g = {extract_group_id(r) for r in load_jsonl(out_dir / dv_name)}
        overlap = sorted(tr_g & dv_g)
        pair_checks[f"{tr_name} vs {dv_name}"] = {"train_groups": len(tr_g), "dev_groups": len(dv_g), "overlap": overlap}
        if overlap:
            all_ok = False

    report["post_write_verification"] = verifications
    report["train_dev_isolation"] = pair_checks
    report["all_checks_passed"] = all_ok
    (out_dir / "overlap_audit_report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--dev-ratio", type=float, default=0.10)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--verify-only", type=Path, nargs="*", default=None, help="Verify specific JSONL file(s) without regenerating")
    args = parser.parse_args(argv)

    if args.verify_only:
        all_ok = True
        for p in args.verify_only:
            res = verify_jsonl_against_eval(load_jsonl(p))
            print(f"{p}: ok={res['ok']} rows={res['total_rows']} contaminated={res['contaminated_rows']} hardcoded_tokens={res['hardcoded_chat_token_rows']}")
            if not res["ok"]:
                print("  samples:", res["dropped_samples"])
                all_ok = False
        return 0 if all_ok else 1

    report = prepare_all(args.out_dir, dev_ratio=args.dev_ratio, seed=args.seed)
    print(f"Prepared clean splits in {args.out_dir} · all_checks_passed={report['all_checks_passed']}")
    print("Banned borderline TR IDs propagated:", report["banned_tr_ids_discovered"])
    for name, info in report["outputs"].items():
        print(f"  {name:34s} rows={info['rows']:5d}")
    for pair, info in report["train_dev_isolation"].items():
        print(f"  isolation {pair}: train_g={info['train_groups']} dev_g={info['dev_groups']} overlap={len(info['overlap'])}")
    return 0 if report["all_checks_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
