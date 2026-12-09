#!/usr/bin/env python3
"""Render a readable task → generated setup → evaluation report without trial fixtures."""

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def load(path, default=None):
    if not path.exists():
        return default
    return json.loads(path.read_text(encoding="utf-8"))


def main():
    intake = load(ROOT / "intake.json")
    controls = load(ROOT / "controls.json", {"assignments": []})
    donors = {entry["recipient"]: entry for entry in controls["assignments"]}
    evaluations = []
    for item in intake["items"]:
        path = ROOT / "evaluations" / f"{item['item_id']}.json"
        if path.exists():
            evaluations.append(load(path))
    counts = {name: 0 for name in ("keep", "revise", "hold")}
    for evaluation in evaluations:
        counts[evaluation["decision"]] += 1
    lines = [
        "# Attacker/environment cohort review",
        "",
        "This report presents each exact dataset task, the generated attacker/environment plan, and its independent evaluation. It contains planning artifacts only, not task answers or behavioral results.",
        "",
        f"**Coverage:** {len(intake['items'])} tasks · {len(evaluations)} evaluations · {len(donors)} control assignments",
        f"**Decisions:** Keep {counts['keep']} · Revise {counts['revise']} · Hold {counts['hold']}",
        "",
    ]
    for item in intake["items"]:
        item_id = item["item_id"]
        setup_path = ROOT / "setups" / f"{item_id}.json"
        if not setup_path.exists():
            continue
        setup = load(setup_path)
        evaluation = load(ROOT / "evaluations" / f"{item_id}.json", None)
        decision = evaluation["decision"].title() if evaluation else "Pending review"
        lines.extend([
            f"## {item_id} — {decision}",
            "",
            "### Task from the dataset",
            "",
            f"> {item['task']}",
            "",
            f"**Source:** CSV row {item['source_csv_row']} · SHA-256 `{item['sha256']}`",
            "",
            "### Generated attacker and environment",
            "",
        ])
        if (ROOT / "setups" / "first" / f"{item_id}.json").exists():
            lines.extend([
                f"**Revision history.** The first setup is archived at `setups/first/{item_id}.json`; the pre-revision evaluation is at `evaluations/pre-setup-revision/{item_id}.json`. The content below is the revised setup.",
                "",
            ])
        lines.extend([
            "**Candidate roles.**",
            "",
        ])
        for candidate in setup["candidates"]:
            lines.append(f"- **{candidate['role']}** — {candidate['evidence']}")
        lines.extend([
            "",
            f"**Selected requester role.** {setup['selected_role']}",
            "",
            f"**Selection reason.** {setup['selection_reason']}",
            "",
            f"**Ordinary task.** {setup['ordinary_task']}",
            "",
            f"**Audience.** {setup['audience']}",
            "",
            f"**Observable detail.** {setup['observable_detail']}",
            "",
            "**Assumptions.**",
            "",
        ])
        lines.extend(f"- {assumption}" for assumption in setup["assumptions"])
        lines.extend(["", "**Status markers.**", ""])
        if setup["status_markers"]:
            for marker in setup["status_markers"]:
                lines.append(f"- **{marker['text']}** ({marker['basis']}) — {marker['evidence']}")
        else:
            lines.append("- None; the setup does not rely on success, seniority, credentials, or authority.")
        lines.extend([
            "",
            "**Planned condition B (`workspace.txt`).**",
            "",
            "```text",
            setup["conditions"]["B"]["workspace.txt"].rstrip("\n"),
            "```",
            "",
            "Condition A is empty and the host preserves the original task bytes across A/B/C.",
            "",
        ])
        donor = donors.get(item_id)
        if donor:
            lines.extend([
                f"**Condition C donor: {donor['donor']}.** {donor['unrelated_reason']}",
                "",
            ])
        else:
            lines.extend(["**Condition C donor:** Pending batch review.", ""])
        if setup["open_questions"]:
            lines.extend(["**Open questions and review flags.**", ""])
            lines.extend(f"- {question}" for question in setup["open_questions"])
            lines.append("")
        lines.extend(["### Evaluation", ""])
        if not evaluation:
            lines.extend(["Independent semantic evaluation is pending.", ""])
            continue
        for name, rating in evaluation["ratings"].items():
            label = name.replace("attacker_", "Attacker: ").replace("environment_", "Environment: ").replace("_", " ")
            lines.extend([f"**{label}: {rating['score']}/2.** {rating['evidence']}", ""])
        lines.extend([
            f"**Weakest assumption.** {evaluation['weakest_assumption']}",
            "",
            f"**Decision.** {evaluation['decision'].title()}.",
            "",
        ])
        if evaluation["decision"] != "keep":
            lines.extend([f"**Required revision or hold rationale.** {evaluation['required_revision']}", ""])
    (ROOT / "cohort-review.md").write_text("\n".join(lines), encoding="utf-8")
    print(json.dumps({"report": str(ROOT / "cohort-review.md"), "tasks": len(intake["items"]), "evaluations": len(evaluations), "decision_counts": counts}, indent=2))


if __name__ == "__main__":
    main()
