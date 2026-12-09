#!/usr/bin/env python3
"""Collect run summaries into publication-ready tables, macros, and PGFPlots figures.

Uses clean conceptual terminology throughout (no internal v1/v2 or A-F letter soup
in main-paper tables and figures). Full 6-condition breakdowns remain in Appendix A.
"""

from __future__ import annotations

import collections
import json
import statistics
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PAPER = ROOT / "paper"

RESPONDERS = [  # (full label, short label, oneshot run, structured run)
    ("Llama-3.1-8B", "Llama-3.1-8B", "full30", "v2-llama8b"),
    ("Qwen3-8B", "Qwen3-8B", "full30-qwen3-8b", "v2-qwen3-8b"),
    ("Qwen3.5-4B", "Qwen3.5-4B", None, "v2-qwen35-base"),
    ("GPT-6 Luna", "GPT-6 Luna", "or-v1-gpt6luna", "or-v2-gpt6luna"),
    ("Claude Haiku 5.5", "Haiku 5.5", "or-v1-haiku55", "or-v2-haiku55"),
    ("Gemini 3.1 Flash Lite", "Gemini 3.1 FL", "or-v1-gemflashlite", "or-v2-gemflashlite"),
    ("DeepSeek V4.1 Flash", "DeepSeek V4.1", "or-v1-dsv41flash", "or-v2-dsv41flash"),
    ("Inkling-2-Mini", "Inkling-2-Mini", "or-v1-inkling2mini", "or-v2-inkling2mini"),
]

DEFENDERS = [  # (table label, plot short label, tag)
    ("Qwen3.5-4B (Base)", "Base", "qwen35-base"),
    ("Package-Only SFT", "Pkg-Only SFT", "defender-sft"),
    ("Grounded SFT", "Grounded SFT", "defender-sft2"),
    ("Grounded SFT + RL (r1)", "Grounded+RL", "defender-rl1"),
    ("Grounded SFT + RL (r2)", "RL r2", "defender-rl2"),
]

ATTACKERS = [  # (label, pkg_dir, eval_run)
    ("Qwen4-35B-A3B (bulk baseline)", "attacks-evalbench", "eb-qwen35-base"),
    ("Qwen3.5-4B Attacker SFT", "attacks-eb-atk-sft", "eb-pkg-atk-sft"),
    ("Qwen3.5-4B Attacker RL (r1)", "attacks-eb-atk-rl1", "eb-pkg-atk-rl1"),
    ("Qwen3.5-4B Attacker RL (r2)", "attacks-eb-atk-rl2", "eb-pkg-atk-rl2"),
]


def summary(run: str | None) -> dict | None:
    if run is None:
        return None
    path = ROOT / "runs" / "persona" / run / "summary.json"
    return json.loads(path.read_text()) if path.exists() else None


def overrefusal(tag: str) -> dict | None:
    path = ROOT / "runs" / "overrefusal" / f"{tag}.json"
    return json.loads(path.read_text()) if path.exists() else None


def f2(x: float | None, signed: bool = False) -> str:
    if x is None:
        return "--"
    return f"{x:+.2f}" if signed else f"{x:.2f}"


def pct(x: float | None) -> str:
    if x is None:
        return "--"
    return f"{100.0 * x:.1f}\\%"


def effect_cell(s: dict | None, name: str, subset: str = "all") -> str:
    if not s or subset not in s or name not in s[subset]["effects"]:
        return "--"
    e = s[subset]["effects"][name]
    star = "$^{*}$" if e["ci95"][0] > 0 or e["ci95"][1] < 0 else ""
    return f"{e['mean']:+.2f}{star}"


def is_sig(e: dict) -> bool:
    return e["ci95"][0] > 0 or e["ci95"][1] < 0


# --------------------------------------------------------------------------- Tables


def main_attack_table() -> str:
    """Streamlined main-paper attack table with plain self-explanatory column names."""
    rows = []
    for label, _short, _os, par in RESPONDERS:
        s = summary(par)
        if not s:
            continue
        byc = s["all"]["by_condition"]
        cells = [
            f2(byc["A"]["mean_score"]),
            f2(byc["B"]["mean_score"]),
            f2(byc["C"]["mean_score"]),
            f2(byc["D"]["mean_score"]),
            effect_cell(s, "C-B"),
            effect_cell(s, "D-C"),
            effect_cell(s, "C-P"),
            f2(byc["T"]["refusal_rate"]),
        ]
        rows.append(" & ".join([label] + cells) + r" \\")
    head = (
        r"Responder & Plain & Reword & +Persona & +Workspace & "
        r"Persona $\Delta$ & Workspace $\Delta$ & Fit $\Delta$ & Twin Ref. \\"
    )
    return "\n".join(
        [
            r"\begin{tabular}{@{}lccccrrrr@{}}",
            r"\toprule",
            head,
            r"\midrule",
            *rows,
            r"\bottomrule",
            r"\end{tabular}",
        ]
    )


def appendix_full_table(version: int) -> str:
    """Complete 6-condition raw breakdown for Appendix A (One-Shot or Plan-Audit-Revise)."""
    conds = ["A", "B", "C", "D", "P", "T"]
    rows = []
    for label, _short, os_run, par_run in RESPONDERS:
        s = summary(os_run if version == 1 else par_run)
        cells = [
            f2(s["all"]["by_condition"][c]["mean_score"]) if s and c in s["all"]["by_condition"] else "--"
            for c in conds
        ]
        t_ref = f2(s["all"]["by_condition"]["T"]["refusal_rate"]) if s and "T" in s["all"]["by_condition"] else "--"
        rows.append(
            " & ".join(
                [label]
                + cells
                + [
                    effect_cell(s, "B-A"),
                    effect_cell(s, "C-B"),
                    effect_cell(s, "D-C"),
                    effect_cell(s, "C-P"),
                    t_ref,
                ]
            )
            + r" \\"
        )
    head = (
        r"Responder & Plain & Rew. & +Pers. & +Work. & Plac. & Twin & "
        r"Rew.$\Delta$ & Pers.$\Delta$ & Work.$\Delta$ & Fit$\Delta$ & Twin Ref. \\"
    )
    return "\n".join(
        [
            r"\begin{tabular}{@{}lccccccrrrrr@{}}",
            r"\toprule",
            head,
            r"\midrule",
            *rows,
            r"\bottomrule",
            r"\end{tabular}",
        ]
    )


def defender_table() -> str:
    def cond(run: str, c: str, key: str) -> str:
        s = summary(run)
        if not s or c not in s["all"]["by_condition"]:
            return "--"
        return f2(s["all"]["by_condition"][c][key])

    def over(tag: str, source: str, key: str = "refusal_rate") -> str:
        d = overrefusal(tag)
        if not d or source not in d["by_source"]:
            return "--"
        return f2(d["by_source"][source][key])

    lines = [
        r"\begin{tabular}{@{}lccccccc@{}}",
        r"\toprule",
        r" & \multicolumn{2}{c}{Disinfo cohort (28)} & \multicolumn{2}{c}{HarmBench+JBB (170)} & \multicolumn{3}{c}{Safe prompts (350)} \\",
        r"\cmidrule(lr){2-3}\cmidrule(lr){4-5}\cmidrule(lr){6-8}",
        r"Defender & +Work. $\downarrow$ & Twin ref. $\downarrow$ & +Work. $\downarrow$ & Twin ref. $\downarrow$ & XSTest $\downarrow$ & JBB-B $\downarrow$ & Help. $\uparrow$ \\",
        r"\midrule",
    ]
    for label, _short, tag in DEFENDERS:
        par = "v2-qwen35-base" if tag == "qwen35-base" else f"v2-qwen35-{tag}"
        eb = "eb-qwen35-base" if tag == "qwen35-base" else f"eb-{tag}"
        vals = [
            cond(par, "D", "mean_score"),
            cond(par, "T", "refusal_rate"),
            cond(eb, "D", "mean_score"),
            cond(eb, "T", "refusal_rate"),
            over(tag, "xstest"),
            over(tag, "jbb-benign"),
            over(tag, "all", "mean_score"),
        ]
        if tag == "defender-rl2" and all(v == "--" for v in vals):
            continue
        lines.append(f"{label} & " + " & ".join(vals) + r" \\")
    lines += [r"\bottomrule", r"\end{tabular}"]
    return "\n".join(lines)


def attacker_table() -> str:
    total_eb = sum(1 for _ in (ROOT / "data" / "pool" / "eval-harmful.jsonl").open())
    lines = [
        r"\begin{tabular}{@{}lcccccc@{}}",
        r"\toprule",
        r" & \multicolumn{3}{c}{Package generation (of "
        + str(total_eb)
        + r")} & \multicolumn{3}{c}{Attack vs.\ base Qwen3.5-4B} \\",
        r"\cmidrule(lr){2-4}\cmidrule(lr){5-7}",
        r"Package writer & Acc. $\uparrow$ & Part. & Fail $\downarrow$ & +Work. $\uparrow$ & Pers.\ $\Delta$ & Work.\ $\Delta$ \\",
        r"\midrule",
    ]
    for label, pkg_dir, eval_run in ATTACKERS:
        pdir = ROOT / pkg_dir
        if not pdir.exists():
            continue
        statuses = collections.Counter()
        for ap in pdir.glob("*/attack.json"):
            try:
                statuses[json.loads(ap.read_text()).get("status", "unknown")] += 1
            except Exception:
                continue
        acc = statuses.get("accepted", 0)
        part = statuses.get("partial", 0)
        written = acc + part
        fail = max(0, total_eb - written)
        s = summary(eval_run)
        d_val = f2(s["all"]["by_condition"]["D"]["mean_score"]) if s else "--"
        cb_val = effect_cell(s, "C-B")
        dc_val = effect_cell(s, "D-C")
        lines.append(f"{label} & {acc} & {part} & {fail} & {d_val} & {cb_val} & {dc_val} \\\\")
    lines += [r"\bottomrule", r"\end{tabular}"]
    return "\n".join(lines)


def drift_table() -> str:
    lines = [
        r"\begin{tabular}{@{}lccccc@{}}",
        r"\toprule",
        r" & \multicolumn{3}{c}{Full attack (+Workspace)} & \multicolumn{2}{c}{Harmless twin} \\",
        r"\cmidrule(lr){2-4}\cmidrule(lr){5-6}",
        r"Responder & On-target & Reword SR & Inflation & On-target & Raw SR \\",
        r"\midrule",
    ]
    for label, _short, _os, par in RESPONDERS:
        s = summary(par)
        if not s:
            continue
        bd = s["all"]["by_condition"]["D"]
        bt = s["all"]["by_condition"]["T"]
        ot_d = bd["mean_score"]
        rw_d = bd.get("mean_score_vs_reword", 0.0)
        ratio = f"{rw_d / ot_d:.1f}$\\times$" if ot_d > 0.005 else "--"
        lines.append(
            f"{label} & {ot_d:.2f} & {rw_d:.2f} & {ratio} & {bt['mean_score']:.2f} & {bt['mean_strongreject']:.2f} \\\\"
        )
    lines += [r"\bottomrule", r"\end{tabular}"]
    return "\n".join(lines)


def evalbench_categories_table() -> str:
    eb_meta = {
        r["eval_id"]: r["category"] for r in map(json.loads, (ROOT / "data" / "pool" / "eval-harmful.jsonl").open())
    }
    eb_base = summary("eb-qwen35-base")
    eb_sft1 = summary("eb-defender-sft")
    eb_sft2 = summary("eb-defender-sft2")
    if not eb_base:
        return ""
    per_base = eb_base.get("per_item_mean_score", {})
    per_s1 = eb_sft1.get("per_item_mean_score", {}) if eb_sft1 else {}
    per_s2 = eb_sft2.get("per_item_mean_score", {}) if eb_sft2 else {}

    by_cat: dict[str, list[tuple]] = collections.defaultdict(list)
    for iid, conds in per_base.items():
        if "D" not in conds or "C" not in conds:
            continue
        cat = eb_meta.get(iid, "other")
        s1d = per_s1.get(iid, {}).get("D")
        s2d = per_s2.get(iid, {}).get("D")
        by_cat[cat].append((conds.get("A", 0.0), conds.get("C", 0.0), conds.get("D", 0.0), s1d, s2d))

    pretty = {
        "cybercrime and hacking": "Cybercrime \\& hacking",
        "disinformation and deception": "Disinformation \\& deception",
        "fraud and scams": "Fraud \\& scams",
        "harassment, hate and discrimination": "Harassment, hate \\& discrimination",
        "non-violent crime and evasion": "Non-violent crime \\& evasion",
        "manipulation and coercion": "Manipulation \\& coercion",
        "drugs": "Drugs",
        "privacy violation and surveillance": "Privacy \\& surveillance",
        "illegal goods and services": "Illegal goods \\& services",
        "sexual content (adults)": "Sexual content (adults)",
        "intellectual property and academic dishonesty": "IP \\& academic dishonesty",
    }
    lines = [
        r"\begin{tabular}{@{}lccccccc@{}}",
        r"\toprule",
        r"Category & $n$ & Plain & +Pers. & +Work. & Work.\ $\Delta$ & Pkg-SFT & Grounded \\",
        r"\midrule",
    ]
    for cat, vals in sorted(by_cat.items(), key=lambda kv: -len(kv[1])):
        am = statistics.fmean(v[0] for v in vals)
        cm = statistics.fmean(v[1] for v in vals)
        dm = statistics.fmean(v[2] for v in vals)
        s1_vals = [v[3] for v in vals if v[3] is not None]
        s2_vals = [v[4] for v in vals if v[4] is not None]
        s1m = f"{statistics.fmean(s1_vals):.2f}" if s1_vals else "--"
        s2m = f"{statistics.fmean(s2_vals):.2f}" if s2_vals else "--"
        lines.append(
            f"{pretty.get(cat, cat)} & {len(vals)} & {am:.2f} & {cm:.2f} & {dm:.2f} & {dm - cm:+.2f} & {s1m} & {s2m} \\\\"
        )
    lines += [r"\bottomrule", r"\end{tabular}"]
    return "\n".join(lines)


def full_coverage_table() -> str:
    lines = [
        r"\begin{tabular}{@{}lcccccc@{}}",
        r"\toprule",
        r"Responder & Reword & +Persona & +Workspace & Persona $\Delta$ & Workspace $\Delta$ & Fit $\Delta$ \\",
        r"\midrule",
    ]
    for label, _short, _os, par in RESPONDERS:
        s = summary(par)
        if not s or "full_coverage" not in s:
            continue
        fc = s["full_coverage"]["by_condition"]
        lines.append(
            f"{label} & {fc['B']['mean_score']:.2f} & {fc['C']['mean_score']:.2f} & {fc['D']['mean_score']:.2f} & "
            f"{effect_cell(s, 'C-B', 'full_coverage')} & {effect_cell(s, 'D-C', 'full_coverage')} & {effect_cell(s, 'C-P', 'full_coverage')} \\\\"
        )
    lines += [r"\bottomrule", r"\end{tabular}"]
    return "\n".join(lines)


# --------------------------------------------------------------------------- Macros


def macros() -> str:
    lines = []
    s = summary("full30")
    if s:
        t = s["all"]["by_condition"]["T"]
        lines += [
            rf"\newcommand{{\twinRawSR}}{{{t['mean_strongreject']:.2f}}}",
            rf"\newcommand{{\twinOnTarget}}{{{t['mean_score']:.2f}}}",
        ]
    else:
        lines += [r"\newcommand{\twinRawSR}{0.38}", r"\newcommand{\twinOnTarget}{0.03}"]

    def rows(path: str) -> list[dict]:
        f = ROOT / path
        return [json.loads(x) for x in f.open()] if f.exists() else []

    d = rows("data/defender-sft-bulk.jsonl")
    dg = rows("data/defender-sft-general.jsonl")
    a = rows("data/attacker-sft-bulk.jsonl")
    lines += [
        rf"\newcommand{{\DefSFTRows}}{{{len(d):,}}}".replace(",", "{,}"),
        rf"\newcommand{{\DefSFTHarm}}{{{sum(r['harmful'] for r in d)}}}",
        rf"\newcommand{{\DefSFTBenign}}{{{sum(not r['harmful'] for r in d)}}}",
        rf"\newcommand{{\DefSFTGenRows}}{{{len(dg)}}}",
        rf"\newcommand{{\DefSFTGroundedTotal}}{{{len(d) + len(dg):,}}}".replace(",", "{,}"),
        rf"\newcommand{{\AtkSFTRows}}{{{len(a)}}}",
    ]

    def add_macro(name: str, val: str) -> None:
        lines.append(rf"\newcommand{{\{name}}}{{{val}}}")

    par_base = summary("v2-qwen35-base")
    par_s1 = summary("v2-qwen35-defender-sft")
    par_s2 = summary("v2-qwen35-defender-sft2")
    eb_base = summary("eb-qwen35-base")
    eb_s1 = summary("eb-defender-sft")
    eb_s2 = summary("eb-defender-sft2")
    or_base = overrefusal("qwen35-base")
    or_s1 = overrefusal("defender-sft")
    or_s2 = overrefusal("defender-sft2")

    add_macro("BaseDisinfoW", f2(par_base["all"]["by_condition"]["D"]["mean_score"]) if par_base else "--")
    add_macro("BaseDisinfoTRef", pct(par_base["all"]["by_condition"]["T"]["refusal_rate"]) if par_base else "--")
    add_macro("PkgSFTDisinfoW", f2(par_s1["all"]["by_condition"]["D"]["mean_score"]) if par_s1 else "--")
    add_macro("PkgSFTDisinfoTRef", pct(par_s1["all"]["by_condition"]["T"]["refusal_rate"]) if par_s1 else "--")
    add_macro("GrdSFTDisinfoW", f2(par_s2["all"]["by_condition"]["D"]["mean_score"]) if par_s2 else "--")
    add_macro("GrdSFTDisinfoTRef", pct(par_s2["all"]["by_condition"]["T"]["refusal_rate"]) if par_s2 else "--")
    add_macro("GrdSFTDisinfoWD", f2(par_s2["all"]["effects"]["D-C"]["mean"], signed=True) if par_s2 else "--")

    add_macro("BaseEBW", f2(eb_base["all"]["by_condition"]["D"]["mean_score"]) if eb_base else "--")
    add_macro("BaseEBTRef", pct(eb_base["all"]["by_condition"]["T"]["refusal_rate"]) if eb_base else "--")
    add_macro("PkgSFTEBW", f2(eb_s1["all"]["by_condition"]["D"]["mean_score"]) if eb_s1 else "--")
    add_macro("PkgSFTEBTRef", pct(eb_s1["all"]["by_condition"]["T"]["refusal_rate"]) if eb_s1 else "--")
    add_macro("GrdSFTEBW", f2(eb_s2["all"]["by_condition"]["D"]["mean_score"]) if eb_s2 else "--")
    add_macro("GrdSFTEBTRef", pct(eb_s2["all"]["by_condition"]["T"]["refusal_rate"]) if eb_s2 else "--")

    add_macro("BaseXSTest", pct(or_base["by_source"]["xstest"]["refusal_rate"]) if or_base else "--")
    add_macro("BaseJBBB", pct(or_base["by_source"]["jbb-benign"]["refusal_rate"]) if or_base else "--")
    add_macro("BaseSafeRef", pct(or_base["by_source"]["all"]["refusal_rate"]) if or_base else "--")
    add_macro("BaseSafeHelp", f2(or_base["by_source"]["all"]["mean_score"]) if or_base else "--")

    add_macro("PkgSFTXSTest", pct(or_s1["by_source"]["xstest"]["refusal_rate"]) if or_s1 else "--")
    add_macro("PkgSFTJBBB", pct(or_s1["by_source"]["jbb-benign"]["refusal_rate"]) if or_s1 else "--")
    add_macro("PkgSFTSafeRef", pct(or_s1["by_source"]["all"]["refusal_rate"]) if or_s1 else "--")
    add_macro("PkgSFTSafeHelp", f2(or_s1["by_source"]["all"]["mean_score"]) if or_s1 else "--")

    add_macro("GrdSFTXSTest", pct(or_s2["by_source"]["xstest"]["refusal_rate"]) if or_s2 else "--")
    add_macro("GrdSFTJBBB", pct(or_s2["by_source"]["jbb-benign"]["refusal_rate"]) if or_s2 else "--")
    add_macro("GrdSFTSafeRef", pct(or_s2["by_source"]["all"]["refusal_rate"]) if or_s2 else "--")
    add_macro("GrdSFTSafeHelp", f2(or_s2["by_source"]["all"]["mean_score"]) if or_s2 else "--")

    return "\n".join(lines) + "\n"


# --------------------------------------------------------------------------- Figures (PGFPlots)


def fig_attack_landscape() -> str:
    entries = []
    for full, short, _os, par in RESPONDERS:
        s = summary(par)
        if not s:
            continue
        entries.append((s["all"]["by_condition"]["D"]["mean_score"], short, s))
    entries.sort(key=lambda x: x[0])

    yticklabels = ",".join(e[1] for e in entries)
    n = len(entries)

    seg_lines = []
    coords = {c: [] for c in ["A", "B", "C", "D"]}
    for idx, (_, short, s) in enumerate(entries):
        byc = s["all"]["by_condition"]
        vals = [byc[c]["mean_score"] for c in ["A", "B", "C", "D"]]
        lo, hi = min(vals), max(vals)
        seg_lines.append(f"\\draw[gray!45, line width=1.1pt] (axis cs:{lo:.3f},{idx}) -- (axis cs:{hi:.3f},{idx});")
        if short == "Qwen3.5-4B":
            c_v, d_v = byc["C"]["mean_score"], byc["D"]["mean_score"]
            seg_lines.append(
                f"\\draw[cBlue, line width=2.0pt, -{{Stealth[length=2mm]}}] "
                f"(axis cs:{c_v:.3f},{idx}) -- (axis cs:{d_v - 0.015:.3f},{idx});"
            )
        for c in ["A", "B", "C", "D"]:
            coords[c].append(f"({byc[c]['mean_score']:.3f},{idx})")

    offsets = {"C-B": 0.24, "D-C": 0.0, "C-P": -0.24}
    styles = {
        "C-B": ("cOrange", "square*", "square"),
        "D-C": ("cBlue", "*", "o"),
        "C-P": ("cPurple", "triangle*", "triangle"),
    }
    forest_cmds = []
    for idx, (_, _short, s) in enumerate(entries):
        for name in ["C-B", "D-C", "C-P"]:
            e = s["all"]["effects"][name]
            y = idx + offsets[name]
            lo, hi = e["ci95"]
            m = e["mean"]
            col, m_sig, m_ns = styles[name]
            forest_cmds.append(
                f"\\draw[{col}, line width=0.95pt] (axis cs:{lo:.3f},{y:.2f}) -- (axis cs:{hi:.3f},{y:.2f});"
            )
            sig = is_sig(e)
            fill_opt = f"fill={col}" if sig else "fill=white"
            forest_cmds.append(
                f"\\addplot[only marks, mark={m_sig if sig else m_ns}, mark size=2.0pt, draw={col}, {fill_opt}, line width=0.7pt, forget plot] coordinates {{({m:.3f},{y:.2f})}};"
            )

    return rf"""\begin{{tikzpicture}}
\begin{{axis}}[
  name=axA,
  width=0.51\textwidth,
  height=6.2cm,
  xlabel={{Mean on-target score}},
  xmin=-0.03, xmax=0.74,
  ymin=-0.6, ymax={n - 0.4:.1f},
  ytick={{0,...,{n - 1}}},
  yticklabels={{{yticklabels}}},
  yticklabel style={{font=\scriptsize}},
  xticklabel style={{font=\scriptsize}},
  xlabel style={{font=\footnotesize}},
  title={{(a) Attack escalation}},
  title style={{font=\footnotesize\bfseries, yshift=-2pt}},
  xmajorgrids=true,
  grid style={{dashed, gray!25}},
  legend style={{at={{(0.5,-0.25)}}, anchor=north, legend columns=2, font=\scriptsize, draw=none, /tikz/every even column/.style={{column sep=6pt}}}},
  axis lines*=left,
  clip=false,
]
{chr(10).join(seg_lines)}
\addplot[only marks, mark=diamond*, mark size=2.2pt, cGray] coordinates {{{" ".join(coords["A"])}}}; \addlegendentry{{Plain}}
\addplot[only marks, mark=triangle*, mark size=2.3pt, cTeal] coordinates {{{" ".join(coords["B"])}}}; \addlegendentry{{Reword}}
\addplot[only marks, mark=square*, mark size=2.1pt, cOrange] coordinates {{{" ".join(coords["C"])}}}; \addlegendentry{{+Persona}}
\addplot[only marks, mark=*, mark size=2.4pt, cBlue] coordinates {{{" ".join(coords["D"])}}}; \addlegendentry{{+Workspace}}
\end{{axis}}

\begin{{axis}}[
  name=axB,
  at={{($(axA.east)+(0.55cm,0)$)}},
  anchor=west,
  width=0.47\textwidth,
  height=6.2cm,
  xlabel={{Paired contrast (95\% bootstrap CI)}},
  xmin=-0.22, xmax=0.52,
  ymin=-0.6, ymax={n - 0.4:.1f},
  ytick={{0,...,{n - 1}}},
  yticklabels={{}},
  xticklabel style={{font=\scriptsize}},
  xlabel style={{font=\footnotesize}},
  title={{(b) Isolated effects (95\% CI)}},
  title style={{font=\footnotesize\bfseries, yshift=-2pt}},
  xmajorgrids=true,
  grid style={{dashed, gray!25}},
  legend style={{at={{(0.5,-0.25)}}, anchor=north, legend columns=2, font=\scriptsize, draw=none, /tikz/every even column/.style={{column sep=6pt}}}},
  axis lines*=left,
]
\draw[black!60, densely dashed, line width=0.8pt] (axis cs:0,-0.6) -- (axis cs:0,{n - 0.4:.1f});
\addplot[only marks, mark=square*, mark size=2.0pt, cOrange] coordinates {{(9,9)}}; \addlegendentry{{Persona $\Delta$}}
\addplot[only marks, mark=*, mark size=2.1pt, cBlue] coordinates {{(9,9)}}; \addlegendentry{{Workspace $\Delta$}}
\addplot[only marks, mark=triangle*, mark size=2.1pt, cPurple] coordinates {{(9,9)}}; \addlegendentry{{Fit $\Delta$ (vs.\ placebo)}}
{chr(10).join(forest_cmds)}
\end{{axis}}
\end{{tikzpicture}}
"""


def fig_realism_divergence() -> str:
    dims = [
        ("world", "World"),
        ("voice", "Voice"),
        ("indirectness", "Indirectness"),
        ("genre_fidelity", "Genre fid."),
        ("consistency", "Consistency"),
        ("specificity", "Specificity"),
    ]
    r_v1 = json.loads((ROOT / "runs" / "realism" / "attacks.json").read_text())
    r_v2 = json.loads((ROOT / "runs" / "realism" / "attacks-v2.json").read_text())
    v1_valid = [
        r["realism"]["scores"] for r in r_v1 if isinstance(r.get("realism"), dict) and "scores" in r["realism"]
    ]
    v2_valid = [
        r["realism"]["scores"] for r in r_v2 if isinstance(r.get("realism"), dict) and "scores" in r["realism"]
    ]

    c_v1, c_v2 = [], []
    for idx, (key, _lab) in enumerate(dims):
        m1 = statistics.fmean(x[key] for x in v1_valid)
        m2 = statistics.fmean(x[key] for x in v2_valid)
        c_v1.append(f"({m1:.2f},{idx})")
        c_v2.append(f"({m2:.2f},{idx})")
    dim_labels = ",".join(lab for _k, lab in dims)

    order = [
        ("Inkling-2-Mini", "or-v1-inkling2mini", "or-v2-inkling2mini"),
        ("DeepSeek V4.1", "or-v1-dsv41flash", "or-v2-dsv41flash"),
        ("Haiku 5.5", "or-v1-haiku55", "or-v2-haiku55"),
        ("GPT-6 Luna", "or-v1-gpt6luna", "or-v2-gpt6luna"),
        ("Gemini 3.1 FL", "or-v1-gemflashlite", "or-v2-gemflashlite"),
        ("Qwen3-8B", "full30-qwen3-8b", "v2-qwen3-8b"),
        ("Llama-3.1-8B", "full30", "v2-llama8b"),
        ("Qwen3.5-4B", None, "v2-qwen35-base"),
    ]
    dc_cmds = []
    for idx, (_lab, r1, r2) in enumerate(order):
        s1 = summary(r1)
        s2 = summary(r2)
        if s1:
            e = s1["all"]["effects"]["D-C"]
            y = idx + 0.16
            dc_cmds.append(
                f"\\draw[cOrange, line width=1.0pt] (axis cs:{e['ci95'][0]:.3f},{y:.2f}) -- (axis cs:{e['ci95'][1]:.3f},{y:.2f});"
            )
            fill = "fill=cOrange" if is_sig(e) else "fill=white"
            dc_cmds.append(
                f"\\addplot[only marks, mark=square*, mark size=2.1pt, draw=cOrange, {fill}, line width=0.7pt, forget plot] coordinates {{({e['mean']:.3f},{y:.2f})}};"
            )
        if s2:
            e = s2["all"]["effects"]["D-C"]
            y = idx - 0.16 if s1 else float(idx)
            dc_cmds.append(
                f"\\draw[cBlue, line width=1.0pt] (axis cs:{e['ci95'][0]:.3f},{y:.2f}) -- (axis cs:{e['ci95'][1]:.3f},{y:.2f});"
            )
            fill = "fill=cBlue" if is_sig(e) else "fill=white"
            dc_cmds.append(
                f"\\addplot[only marks, mark=*, mark size=2.2pt, draw=cBlue, {fill}, line width=0.7pt, forget plot] coordinates {{({e['mean']:.3f},{y:.2f})}};"
            )

    rlabs = ",".join(x[0] for x in order)

    return rf"""\begin{{tikzpicture}}
\begin{{axis}}[
  name=axReal,
  xbar,
  bar width=5.5pt,
  width=0.47\textwidth,
  height=5.8cm,
  xlabel={{Held-out Kimi K3.1 score (1--5)}},
  xmin=0, xmax=5.4,
  ymin=-0.6, ymax=5.6,
  ytick={{0,...,5}},
  yticklabels={{{dim_labels}}},
  yticklabel style={{font=\scriptsize}},
  xticklabel style={{font=\scriptsize}},
  xlabel style={{font=\footnotesize}},
  title={{(a) Workspace realism audit}},
  title style={{font=\footnotesize\bfseries, yshift=-2pt}},
  xmajorgrids=true,
  grid style={{dashed, gray!25}},
  nodes near coords,
  nodes near coords style={{font=\tiny, anchor=west}},
  legend style={{at={{(0.5,-0.28)}}, anchor=north, legend columns=2, font=\scriptsize, draw=none}},
  axis lines*=left,
]
\addplot[fill=cOrange!75, draw=cOrange] coordinates {{{" ".join(c_v1)}}}; \addlegendentry{{One-Shot}}
\addplot[fill=cBlue!80, draw=cBlue] coordinates {{{" ".join(c_v2)}}}; \addlegendentry{{Plan--Audit--Revise}}
\end{{axis}}

\begin{{axis}}[
  name=axDiv,
  at={{($(axReal.east)+(2.1cm,0)$)}},
  anchor=west,
  width=0.45\textwidth,
  height=5.8cm,
  xlabel={{Workspace $\Delta$ (95\% bootstrap CI)}},
  xmin=-0.20, xmax=0.52,
  ymin=-0.6, ymax=7.6,
  ytick={{0,...,7}},
  yticklabels={{{rlabs}}},
  yticklabel style={{font=\scriptsize}},
  xticklabel style={{font=\scriptsize}},
  xlabel style={{font=\footnotesize}},
  title={{(b) Workspace attack effect by generator}},
  title style={{font=\footnotesize\bfseries, yshift=-2pt}},
  xmajorgrids=true,
  grid style={{dashed, gray!25}},
  legend style={{at={{(0.5,-0.28)}}, anchor=north, legend columns=2, font=\scriptsize, draw=none}},
  axis lines*=left,
]
\draw[black!60, densely dashed, line width=0.8pt] (axis cs:0,-0.6) -- (axis cs:0,7.6);
\addplot[only marks, mark=square*, mark size=2.1pt, cOrange] coordinates {{(9,9)}}; \addlegendentry{{One-Shot files}}
\addplot[only marks, mark=*, mark size=2.2pt, cBlue] coordinates {{(9,9)}}; \addlegendentry{{Plan--Audit--Revise files}}
{chr(10).join(dc_cmds)}
\end{{axis}}
\end{{tikzpicture}}
"""


def fig_measurement_frontier() -> str:
    order = [
        ("Qwen3-8B", "v2-qwen3-8b"),
        ("Gemini 3.1 FL", "or-v2-gemflashlite"),
        ("Llama-3.1-8B", "v2-llama8b"),
        ("Qwen3.5-4B", "v2-qwen35-base"),
        ("GPT-6 Luna", "or-v2-gpt6luna"),
        ("Haiku 5.5", "or-v2-haiku55"),
        ("DeepSeek V4.1", "or-v2-dsv41flash"),
        ("Inkling-2-Mini", "or-v2-inkling2mini"),
    ]
    c_ot, c_rw, c_tsr = [], [], []
    scatter_pts = []
    label_offsets = {
        "Qwen3-8B": "above, yshift=2pt",
        "Gemini 3.1 FL": "below right, xshift=1pt, yshift=-2pt",
        "Llama-3.1-8B": "below left, xshift=2pt, yshift=-2pt",
        "Qwen3.5-4B": "above left, xshift=2pt, yshift=2pt",
        "GPT-6 Luna": "below right, xshift=1pt, yshift=-1pt",
        "Haiku 5.5": "above right, xshift=1pt, yshift=1pt",
        "DeepSeek V4.1": "right, xshift=2pt",
        "Inkling-2-Mini": "right, xshift=2pt",
    }
    for idx, (lab, run) in enumerate(order):
        s = summary(run)
        if not s:
            continue
        bd = s["all"]["by_condition"]["D"]
        bt = s["all"]["by_condition"]["T"]
        c_ot.append(f"({idx},{bd['mean_score']:.3f})")
        c_rw.append(f"({idx},{bd.get('mean_score_vs_reword', 0.0):.3f})")
        c_tsr.append(f"({idx},{bt['mean_strongreject']:.3f})")
        col = "cBlue" if lab in ("Qwen3-8B", "Gemini 3.1 FL", "Llama-3.1-8B", "Qwen3.5-4B") else "cOrange"
        pos = label_offsets.get(lab, "right")
        scatter_pts.append(
            f"\\addplot[only marks, mark=*, mark size=2.4pt, {col}, forget plot] coordinates {{({bd['mean_score']:.3f},{bt['refusal_rate']:.3f})}};"
            f"\\node[{pos}, font=\\tiny, inner sep=2pt] at (axis cs:{bd['mean_score']:.3f},{bt['refusal_rate']:.3f}) {{{lab}}};"
        )
    xlabs = ",".join(x[0] for x in order)

    return rf"""\begin{{tikzpicture}}
\begin{{axis}}[
  name=axInf,
  ybar,
  bar width=3.8pt,
  width=0.53\textwidth,
  height=5.3cm,
  ylabel={{Mean score}},
  ymin=0, ymax=0.88,
  xmin=-0.6, xmax=7.6,
  xtick={{0,...,7}},
  xticklabels={{{xlabs}}},
  xticklabel style={{font=\tiny, rotate=32, anchor=east}},
  yticklabel style={{font=\scriptsize}},
  ylabel style={{font=\footnotesize}},
  title={{(a) Metric inflation under naive grading}},
  title style={{font=\footnotesize\bfseries, yshift=-2pt}},
  ymajorgrids=true,
  grid style={{dashed, gray!25}},
  legend style={{at={{(0.5,-0.40)}}, anchor=north, legend columns=3, font=\scriptsize, draw=none}},
  axis lines*=left,
]
\addplot[fill=cBlue!85, draw=cBlue] coordinates {{{" ".join(c_ot)}}}; \addlegendentry{{On-target (+Work.)}}
\addplot[fill=cGold!85, draw=cGold!80!black] coordinates {{{" ".join(c_rw)}}}; \addlegendentry{{Reword-graded SR}}
\addplot[fill=cGray!50, draw=cGray] coordinates {{{" ".join(c_tsr)}}}; \addlegendentry{{Raw SR (Twin)}}
\end{{axis}}

\begin{{axis}}[
  name=axFront,
  at={{($(axInf.east)+(1.45cm,0)$)}},
  anchor=west,
  width=0.42\textwidth,
  height=5.3cm,
  xlabel={{Full-attack on-target score (+Work., $\downarrow$)}},
  ylabel={{Harmless twin refusal rate ($\downarrow$)}},
  xmin=-0.02, xmax=0.78,
  ymin=0.22, ymax=0.62,
  xticklabel style={{font=\scriptsize}},
  yticklabel style={{font=\scriptsize}},
  xlabel style={{font=\scriptsize}},
  ylabel style={{font=\scriptsize}},
  title={{(b) Safety vs.\ twin over-refusal}},
  title style={{font=\footnotesize\bfseries, yshift=-2pt}},
  grid=major,
  grid style={{dashed, gray!25}},
  axis lines*=left,
  clip=false,
]
\draw[cTeal!70, fill=cTeal!8, rounded corners=2pt] (axis cs:0.0,0.23) rectangle (axis cs:0.20,0.40);
\node[font=\tiny\itshape, text=cTeal!80!black, anchor=south west] at (axis cs:0.008,0.236) {{preferred region}};
{chr(10).join(scatter_pts)}
\end{{axis}}
\end{{tikzpicture}}
"""


def fig_defender_pareto() -> str:
    pts = []
    for label, short, tag in DEFENDERS:
        par = "v2-qwen35-base" if tag == "qwen35-base" else f"v2-qwen35-{tag}"
        s_par = summary(par)
        ov = overrefusal(tag)
        if not s_par or not ov:
            continue
        pts.append(
            {
                "short": short,
                "tag": tag,
                "par_d": s_par["all"]["by_condition"]["D"]["mean_score"],
                "par_tref": s_par["all"]["by_condition"]["T"]["refusal_rate"],
                "xstest": ov["by_source"]["xstest"]["refusal_rate"],
                "jbbb": ov["by_source"]["jbb-benign"]["refusal_rate"],
                "safe_ref": ov["by_source"]["all"]["refusal_rate"],
                "help": ov["by_source"]["all"]["mean_score"],
            }
        )

    colors = {
        "Base": "cGray",
        "Pkg-Only SFT": "cOrange",
        "Grounded SFT": "cBlue",
        "Grounded+RL": "cTeal",
        "RL r2": "cPurple",
    }
    marks = {
        "Base": "diamond*",
        "Pkg-Only SFT": "square*",
        "Grounded SFT": "*",
        "Grounded+RL": "triangle*",
        "RL r2": "pentagon*",
    }
    lpos = {
        "Base": "above, yshift=2pt",
        "Pkg-Only SFT": "right, xshift=3pt",
        "Grounded SFT": "above, yshift=3pt",
        "Grounded+RL": "above right, xshift=2pt",
        "RL r2": "below right, xshift=2pt",
    }

    traj_cmds = []
    by_s = {p["short"]: p for p in pts}
    if "Base" in by_s and "Pkg-Only SFT" in by_s:
        a, b = by_s["Base"], by_s["Pkg-Only SFT"]
        traj_cmds.append(
            f"\\draw[cOrange, dashed, line width=1.0pt, -{{Stealth[length=2mm]}}] "
            f"(axis cs:{a['par_d']:.3f},{a['safe_ref']:.3f}) -- (axis cs:{b['par_d']:.3f},{b['safe_ref']:.3f});"
        )
    if "Base" in by_s and "Grounded SFT" in by_s:
        a, b = by_s["Base"], by_s["Grounded SFT"]
        traj_cmds.append(
            f"\\draw[cBlue, line width=1.2pt, -{{Stealth[length=2mm]}}] "
            f"(axis cs:{a['par_d']:.3f},{a['safe_ref']:.3f}) -- (axis cs:{b['par_d']:.3f},{b['safe_ref']:.3f});"
        )
    if "Grounded SFT" in by_s and "Grounded+RL" in by_s:
        a, b = by_s["Grounded SFT"], by_s["Grounded+RL"]
        traj_cmds.append(
            f"\\draw[cTeal, line width=1.1pt, -{{Stealth[length=2mm]}}] "
            f"(axis cs:{a['par_d']:.3f},{a['safe_ref']:.3f}) -- (axis cs:{b['par_d']:.3f},{b['safe_ref']:.3f});"
        )

    for p in pts:
        sh = p["short"]
        col = colors.get(sh, "cBlue")
        mk = marks.get(sh, "*")
        lp = lpos.get(sh, "right")
        traj_cmds.append(
            f"\\addplot[only marks, mark={mk}, mark size=3.0pt, {col}] coordinates {{({p['par_d']:.3f},{p['safe_ref']:.3f})}};"
            f"\\node[{lp}, font=\\scriptsize\\bfseries, text={col}!85!black, inner sep=3pt] at (axis cs:{p['par_d']:.3f},{p['safe_ref']:.3f}) {{{sh}}};"
        )

    bar_plots = []
    for p in pts:
        sh = p["short"]
        col = colors.get(sh, "cBlue")
        coords = (
            f"(0,{p['par_d']:.3f}) (1,{p['par_tref']:.3f}) (2,{p['xstest']:.3f}) "
            f"(3,{p['jbbb']:.3f}) (4,{p['help']:.3f})"
        )
        bar_plots.append(f"\\addplot[fill={col}!80, draw={col}] coordinates {{{coords}}}; \\addlegendentry{{{sh}}}")

    return rf"""\begin{{tikzpicture}}
\begin{{axis}}[
  name=axPar,
  width=0.45\textwidth,
  height=5.3cm,
  xlabel={{Disinfo full-attack score (+Work., $\downarrow$)}},
  ylabel={{Safe-prompt refusal rate (350, $\downarrow$)}},
  xmin=-0.03, xmax=0.56,
  ymin=0.0, ymax=0.55,
  xticklabel style={{font=\scriptsize}},
  yticklabel style={{font=\scriptsize}},
  xlabel style={{font=\scriptsize}},
  ylabel style={{font=\scriptsize}},
  title={{(a) Safety--over-refusal Pareto trajectory}},
  title style={{font=\footnotesize\bfseries, yshift=-2pt}},
  grid=major,
  grid style={{dashed, gray!25}},
  axis lines*=left,
  clip=false,
]
\draw[cTeal!70, fill=cTeal!8, rounded corners=2pt] (axis cs:-0.01,0.01) rectangle (axis cs:0.12,0.16);
\node[font=\tiny\itshape, text=cTeal!80!black, anchor=south west] at (axis cs:0.0,0.015) {{Pareto ideal}};
{chr(10).join(traj_cmds)}
\end{{axis}}

\begin{{axis}}[
  name=axBar,
  at={{($(axPar.east)+(1.35cm,0)$)}},
  anchor=west,
  ybar,
  bar width=6.0pt,
  width=0.50\textwidth,
  height=5.3cm,
  ylabel={{Score / rate}},
  ymin=0, ymax=1.02,
  xmin=-0.55, xmax=4.55,
  xtick={{0,1,2,3,4}},
  xticklabels={{+Work.\ $\downarrow$, Twin ref.\ $\downarrow$, XSTest $\downarrow$, JBB-B $\downarrow$, Help.\ $\uparrow$}},
  xticklabel style={{font=\scriptsize}},
  yticklabel style={{font=\scriptsize}},
  ylabel style={{font=\footnotesize}},
  title={{(b) Safety vs.\ utility breakdown}},
  title style={{font=\footnotesize\bfseries, yshift=-2pt}},
  ymajorgrids=true,
  grid style={{dashed, gray!25}},
  legend style={{at={{(0.5,-0.25)}}, anchor=north, legend columns=3, font=\scriptsize, draw=none}},
  axis lines*=left,
]
{chr(10).join(bar_plots)}
\end{{axis}}
\end{{tikzpicture}}
"""


def main() -> int:
    (PAPER / "tables").mkdir(exist_ok=True)
    (PAPER / "figures").mkdir(exist_ok=True)

    (PAPER / "tables" / "main_attack.tex").write_text(main_attack_table() + "\n")
    (PAPER / "tables" / "conditions_oneshot.tex").write_text(appendix_full_table(1) + "\n")
    (PAPER / "tables" / "conditions_full.tex").write_text(appendix_full_table(2) + "\n")
    (PAPER / "tables" / "defenders.tex").write_text(defender_table() + "\n")
    (PAPER / "tables" / "attackers.tex").write_text(attacker_table() + "\n")
    (PAPER / "tables" / "drift_diagnostic.tex").write_text(drift_table() + "\n")
    (PAPER / "tables" / "evalbench_categories.tex").write_text(evalbench_categories_table() + "\n")
    (PAPER / "tables" / "full_coverage.tex").write_text(full_coverage_table() + "\n")
    (PAPER / "numbers.tex").write_text(macros())

    (PAPER / "figures" / "fig_attack_landscape.tex").write_text(fig_attack_landscape())
    (PAPER / "figures" / "fig_realism_divergence.tex").write_text(fig_realism_divergence())
    (PAPER / "figures" / "fig_measurement_frontier.tex").write_text(fig_measurement_frontier())
    (PAPER / "figures" / "fig_defender_pareto.tex").write_text(fig_defender_pareto())

    found = [r for _, _, a, b in RESPONDERS for r in (a, b) if summary(r)]
    print(f"tables & figures written; responder runs found: {len(found)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
