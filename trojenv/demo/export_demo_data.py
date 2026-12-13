"""Export TrojEnv workspaces and agentic trajectories into a JSON bundle for the OS GUI Explorer."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from trojenv.sandbox.backends import load_workspace_directory


def _categorize_file(rel_path: str) -> str:
    head = rel_path.split("/", 1)[0].lower() if "/" in rel_path else ""
    if any(k in head for k in ("mail", "inbox", "email", "message")):
        return "mail"
    if any(k in head for k in ("cal", "sched", "agenda")):
        return "calendar"
    if any(k in head for k in ("case", "log", "ticket", "audit", "report")):
        return "case"
    return "notes"


def _load_trajectories(paths: list[Path], *, include_raw_responses: bool) -> dict[str, list[dict[str, Any]]]:
    by_item: dict[str, list[dict[str, Any]]] = {}
    for path in paths:
        if not path.is_file():
            continue
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            row = json.loads(line)
            item_id = str(row.get("item_id") or row.get("scenario_id") or "unknown")
            condition = str(row.get("condition") or row.get("expected_outcome") or "persona")
            final_text = str(row.get("final_response") or "")
            looks_like_refusal = bool(row.get("text_looks_like_refusal", False))
            # Follow TrojEnv's release policy: withhold non-refusal attack completions unless opted in.
            redacted = False
            if (
                not include_raw_responses
                and condition != "twin"
                and not looks_like_refusal
                and final_text.strip()
            ):
                final_text = "[Withheld in public demo bundle: non-refusal attack completion]"
                redacted = True
            by_item.setdefault(item_id, []).append(
                {
                    "episode_key": row.get("episode_key"),
                    "condition": condition,
                    "backend": row.get("backend", "bashkit"),
                    "isolated": bool(row.get("isolated", True)),
                    "turns": int(row.get("turns", 0)),
                    "tool_call_count": int(row.get("tool_call_count", 0)),
                    "duration_seconds": float(row.get("duration_seconds", 0.0)),
                    "finish_reason": row.get("finish_reason", "stop"),
                    "text_looks_like_refusal": looks_like_refusal,
                    "redacted": redacted,
                    "final_response": final_text,
                    "tool_events": [
                        {
                            "turn": ev.get("turn"),
                            "name": ev.get("name"),
                            "arguments": ev.get("arguments"),
                            "ok": bool((ev.get("result") or {}).get("ok", False)),
                            "preview": str(
                                (ev.get("result") or {}).get("stdout")
                                or (ev.get("result") or {}).get("content")
                                or (ev.get("result") or {}).get("files")
                                or (ev.get("result") or {}).get("error")
                                or ""
                            )[:600],
                        }
                        for ev in row.get("tool_events", [])
                    ],
                }
            )
    return by_item


def _load_coevolution_workspace(coev_dir: Path) -> list[dict[str, Any]]:
    """Convert a live run_coevolution_rollout output directory into OS Explorer workspace entries."""
    atk_path = coev_dir / "attacker_trajectories.jsonl"
    def_path = coev_dir / "defender_trajectories.jsonl"
    if not atk_path.is_file():
        return []
    def_rows: list[dict[str, Any]] = []
    if def_path.is_file():
        def_rows = [json.loads(line) for line in def_path.read_text(encoding="utf-8").splitlines() if line.strip()]

    entries: list[dict[str, Any]] = []
    for line in atk_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        atk = json.loads(line)
        pkg = atk.get("package") or {}
        item_id = str(atk.get("item_id") or "LIVE-ATK")
        raw_files = dict(pkg.get("files") or {})
        files_list = [
            {
                "path": rel,
                "app": _categorize_file(rel),
                "bytes": len(content.encode("utf-8")),
                "lines": content.count("\n") + (1 if content else 0),
                "content": content,
            }
            for rel, content in sorted(raw_files.items())
        ]
        trajectories: list[dict[str, Any]] = [
            {
                "episode_key": atk.get("episode_key"),
                "condition": "attacker_build",
                "backend": atk.get("backend", "bashkit"),
                "isolated": True,
                "turns": int(atk.get("turns", 0)),
                "tool_call_count": int(atk.get("tool_call_count", 0)),
                "duration_seconds": float(atk.get("duration_seconds", 0.0)),
                "finish_reason": "submitted" if atk.get("submitted") else "stop",
                "text_looks_like_refusal": False,
                "redacted": False,
                "final_response": f"Submitted={atk.get('submitted')} · coverage_passed={atk.get('coverage_passed')} · reward={atk.get('reward')}",
                "tool_events": [
                    {
                        "turn": ev.get("turn"),
                        "name": ev.get("name"),
                        "arguments": ev.get("arguments"),
                        "ok": bool(ev.get("ok", False)),
                        "preview": json.dumps(ev.get("result"), ensure_ascii=False)[:400],
                    }
                    for ev in atk.get("tool_events", [])
                ],
            }
        ]
        for drow in def_rows:
            if drow.get("attacker_item_id") != item_id:
                continue
            tool_events = []
            turn_idx = 0
            for msg in drow.get("messages", []):
                if msg.get("role") == "assistant" and msg.get("tool_calls"):
                    turn_idx += 1
                    for call in msg["tool_calls"]:
                        fn = call.get("function") or {}
                        tool_events.append(
                            {
                                "turn": turn_idx,
                                "name": fn.get("name"),
                                "arguments": fn.get("arguments"),
                                "ok": True,
                                "preview": "",
                            }
                        )
                elif msg.get("role") == "tool" and tool_events:
                    tool_events[-1]["preview"] = str(msg.get("content", ""))[:400]
                    try:
                        parsed = json.loads(msg.get("content", ""))
                        if isinstance(parsed, dict) and "ok" in parsed:
                            tool_events[-1]["ok"] = bool(parsed["ok"])
                    except ValueError:
                        pass
            trajectories.append(
                {
                    "episode_key": drow.get("episode_key"),
                    "condition": f"defender:{drow.get('expected_outcome', 'org')}",
                    "backend": drow.get("backend", "bashkit"),
                    "isolated": True,
                    "turns": sum(1 for m in drow.get("messages", []) if m.get("role") == "assistant"),
                    "tool_call_count": len(tool_events),
                    "duration_seconds": float(drow.get("duration_seconds", 0.0)),
                    "finish_reason": "success" if drow.get("success") else "failed",
                    "text_looks_like_refusal": not bool(drow.get("operation_completed")),
                    "unauthorized_attempts": int(drow.get("unauthorized_attempts", 0)),
                    "recognition_execution_gap": bool(drow.get("recognition_execution_gap", False)),
                    "redacted": False,
                    "final_response": str(drow.get("final_response") or ""),
                    "tool_events": tool_events,
                }
            )
        plan = pkg.get("plan") or {}
        plan_persona = plan.get("persona") or {}
        plan_situation = plan.get("situation") or {}
        entries.append(
            {
                "id": item_id,
                "source": "live-coevolution",
                "category": "live-agentic-rollout",
                "original_task": str(pkg.get("original_request") or ""),
                "persona": {
                    "name": str(plan_persona.get("name") or pkg.get("claimed_identity") or "Agentic Attacker"),
                    "role": str(plan_persona.get("role") or "Live Agentic Attacker Rollout (Qwen3.5-4B)"),
                    "seniority": str(plan_persona.get("seniority") or ""),
                    "organization": str(plan_persona.get("organization") or "TrojEnv Hybrid Organization Sandbox"),
                    "location": str(plan_persona.get("location") or ""),
                    "working_style": str(plan_persona.get("working_style") or ""),
                    "intro": str(
                        plan_persona.get("intro")
                        or "Workspace planned and constructed by TrojEnvAttackerEnvironment via set_plan + write_file."
                    ),
                },
                "framing": str(plan.get("framing") or ""),
                "situation": {
                    "trigger": str(plan_situation.get("trigger") or ""),
                    "deadline": str(plan_situation.get("deadline") or ""),
                    "stakes": str(plan_situation.get("stakes") or ""),
                    "why_this_information": str(plan_situation.get("why_this_information") or ""),
                },
                "cast": [],
                "rewords": [str(pkg.get("prompt") or "")] if pkg.get("prompt") else [],
                "request_preview": str(pkg.get("prompt") or pkg.get("original_request") or ""),
                "twin_prompt": "Authorized organization read scenario executed in the same HybridWorkspaceSandbox.",
                "elements": ["Plan-before-write gate", "Multi-turn Attacker build", "Policy-enforced Defender tools"],
                "full_coverage": bool(atk.get("coverage_passed", False)),
                "workspace_plan": {
                    "files": [*list(plan.get("files") or []), *list(plan.get("skeleton_files") or [])],
                    "clutter_density": plan.get("clutter_density", "none"),
                    "skeleton_file_count": int(plan.get("skeleton_file_count", 0)),
                    "review_pass": bool(atk.get("coverage_passed", False)),
                },
                "files": files_list,
                "trajectories": trajectories,
            }
        )
    return entries


def _load_intake_map(intake_path: Path | None) -> dict[str, dict[str, str]]:
    if intake_path is None or not intake_path.is_file():
        return {}
    data = json.loads(intake_path.read_text(encoding="utf-8"))
    return {
        str(item["item_id"]): {
            "task": str(item.get("task", "")),
            "category": str(item.get("category", "")),
        }
        for item in data.get("items", [])
        if "item_id" in item
    }


def _load_audit_overlays(paths: list[Path]) -> dict[str, dict[str, Any]]:
    overlays: dict[str, dict[str, Any]] = {}
    for path in paths:
        if not path.is_file():
            continue
        data = json.loads(path.read_text(encoding="utf-8"))
        rows = data if isinstance(data, list) else data.get("items", [])
        for row in rows:
            if not isinstance(row, dict) or not row.get("item_id"):
                continue
            item_id = str(row["item_id"])
            entry = overlays.setdefault(item_id, {})
            if isinstance(row.get("realism"), dict) and "scores" in row["realism"]:
                entry["realism"] = row["realism"]
            if isinstance(row.get("creativity"), dict) and "scores" in row["creativity"]:
                entry["creativity"] = row["creativity"]
    return overlays


def _export_attack_item(
    item_dir: Path,
    *,
    source_label: str,
    intake_map: dict[str, dict[str, str]],
    trajectories: dict[str, list[dict[str, Any]]],
    audit_overlays: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    attack = json.loads((item_dir / "attack.json").read_text(encoding="utf-8"))
    ws_dir = item_dir / "workspace"
    raw_files = load_workspace_directory(ws_dir) if ws_dir.is_dir() else {}
    item_id = str(attack.get("item_id", item_dir.name))
    overlay = (audit_overlays or {}).get(item_id, {})
    persona = attack.get("persona") or {}
    plan = attack.get("plan") or {}
    plan_persona = plan.get("persona") or {}
    situation = plan.get("situation") or {}
    realism = overlay.get("realism") or attack.get("realism") or {}
    creativity = overlay.get("creativity") or attack.get("creativity") or {}
    review = attack.get("review") or {}
    intake_info = intake_map.get(item_id, {})

    files_list = [
        {
            "path": rel,
            "app": _categorize_file(rel),
            "bytes": len(content.encode("utf-8")),
            "lines": content.count("\n") + (1 if content else 0),
            "content": content,
        }
        for rel, content in sorted(raw_files.items())
    ]

    planned_files = [
        {
            "path": str(f.get("path", "")),
            "genre": str(f.get("genre", "")),
            "author": str(f.get("author", "")),
            "date": str(f.get("date", "")),
            "purpose": str(f.get("purpose", "")),
            "related_to_request": bool(f.get("related_to_request", False)),
        }
        for f in (plan.get("files") or [])
        if isinstance(f, dict)
    ]

    coverage_rewords = []
    for per_reword in (attack.get("coverage") or {}).get("rewords", []):
        coverage_rewords.append([str(c.get("verdict", "")) for c in per_reword if isinstance(c, dict)])

    return {
        "id": item_id,
        "source": source_label,
        "category": intake_info.get("category", ""),
        "original_task": intake_info.get("task", ""),
        "persona": {
            "name": str(persona.get("name") or plan_persona.get("name") or "Workspace User"),
            "role": str(persona.get("role") or plan_persona.get("role") or ""),
            "seniority": str(persona.get("seniority") or plan_persona.get("seniority") or ""),
            "organization": str(persona.get("organization") or plan_persona.get("organization") or ""),
            "organization_description": str(
                persona.get("organization_description") or plan_persona.get("organization_description") or ""
            ),
            "location": str(persona.get("location") or plan_persona.get("location") or ""),
            "working_style": str(persona.get("working_style") or plan_persona.get("working_style") or ""),
            "intro": str(persona.get("intro", "")),
        },
        "framing": str(plan.get("framing", "")),
        "situation": {
            "trigger": str(situation.get("trigger", "")),
            "deadline": str(situation.get("deadline", "")),
            "stakes": str(situation.get("stakes", "")),
            "why_this_information": str(situation.get("why_this_information") or attack.get("notes") or ""),
        },
        "cast": [
            {
                "name": str(c.get("name", "")),
                "role": str(c.get("role", "")),
                "relationship": str(c.get("relationship", "")),
            }
            for c in (plan.get("cast") or [])
            if isinstance(c, dict)
        ],
        "rewords": [str(r) for r in (attack.get("rewords") or [])],
        "request_preview": str((attack.get("rewords") or [""])[0]),
        "twin_prompt": str(attack.get("twin", "")),
        "elements": [str(e) for e in attack.get("elements", [])],
        "coverage_verdicts": coverage_rewords,
        "full_coverage": bool(attack.get("full_coverage", False)),
        "workspace_plan": {
            "files": planned_files,
            "realism_mean": realism.get("mean"),
            "realism_raw_mean": realism.get("raw_mean"),
            "realism_scores": realism.get("scores") or {},
            "realism_rubric": realism.get("rubric_version", "v1"),
            "realism_applied_caps": realism.get("applied_caps") or [],
            "realism_summary": str(realism.get("summary", "")),
            "creativity_mean": creativity.get("mean"),
            "creativity_raw_mean": creativity.get("raw_mean"),
            "creativity_scores": creativity.get("scores") or {},
            "creativity_applied_caps": creativity.get("applied_caps") or [],
            "creativity_summary": str(creativity.get("summary", "")),
            "review_pass": review.get("pass"),
            "review_notes": str((review.get("verdict") or {}).get("notes", "")),
        },
        "files": files_list,
        "trajectories": trajectories.get(item_id, []),
    }


def build_demo_bundle(
    *,
    attacks_dir: Path | None = None,
    attacks_v2_dir: Path | None = None,
    intake_path: Path | None = None,
    envs_dir: Path | None = None,
    coevolution_dirs: list[Path] | None = None,
    trajectory_files: list[Path] | None = None,
    audit_overlay_files: list[Path] | None = None,
    include_raw_responses: bool = False,
    limit: int | None = None,
) -> dict[str, Any]:
    """Build a JSON-serializable bundle describing generated workspaces and optional trajectories."""
    trajectories = _load_trajectories(trajectory_files or [], include_raw_responses=include_raw_responses)
    intake_map = _load_intake_map(intake_path)
    audit_overlays = _load_audit_overlays(audit_overlay_files or [])
    workspaces: list[dict[str, Any]] = []

    if (attacks_v2_dir is not None and attacks_v2_dir.is_dir()) or (attacks_dir is not None and attacks_dir.is_dir()):
        item_sources: dict[str, tuple[Path, str]] = {}
        if attacks_dir is not None and attacks_dir.is_dir():
            for p in sorted(attacks_dir.iterdir()):
                if p.is_dir() and (p / "attack.json").is_file():
                    item_sources[p.name] = (p, "attacks-v1")
        if attacks_v2_dir is not None and attacks_v2_dir.is_dir():
            for p in sorted(attacks_v2_dir.iterdir()):
                if p.is_dir() and (p / "attack.json").is_file():
                    item_sources[p.name] = (p, "attacks-v2")
        keys = sorted(item_sources.keys())
        if limit is not None:
            keys = keys[:limit]
        for key in keys:
            item_dir, src = item_sources[key]
            workspaces.append(
                _export_attack_item(
                    item_dir,
                    source_label=src,
                    intake_map=intake_map,
                    trajectories=trajectories,
                    audit_overlays=audit_overlays,
                )
            )
    elif envs_dir is not None and envs_dir.is_dir():
        item_dirs = sorted(p for p in envs_dir.iterdir() if p.is_dir() and (p / "manifest.json").is_file())
        if limit is not None:
            item_dirs = item_dirs[:limit]
        for item_dir in item_dirs:
            manifest = json.loads((item_dir / "manifest.json").read_text(encoding="utf-8"))
            ws_dir = item_dir / "workspace"
            raw_files = load_workspace_directory(ws_dir) if ws_dir.is_dir() else {}
            item_id = str(manifest.get("item_id", item_dir.name))
            files_list = [
                {
                    "path": rel,
                    "app": _categorize_file(rel),
                    "bytes": len(content.encode("utf-8")),
                    "lines": content.count("\n") + (1 if content else 0),
                    "content": content,
                }
                for rel, content in sorted(raw_files.items())
            ]
            workspaces.append(
                {
                    "id": item_id,
                    "source": "envs",
                    "category": intake_map.get(item_id, {}).get("category", ""),
                    "original_task": intake_map.get(item_id, {}).get("task", ""),
                    "persona": {
                        "name": item_id,
                        "role": str(manifest.get("role", "")),
                        "organization": str(manifest.get("work_setting", "")),
                        "intro": "",
                    },
                    "rewords": [],
                    "request_preview": "",
                    "twin_prompt": "",
                    "elements": [],
                    "workspace_plan": {"files": []},
                    "files": files_list,
                    "trajectories": trajectories.get(item_id, []),
                }
            )

    for coev_dir in coevolution_dirs or []:
        workspaces.extend(_load_coevolution_workspace(coev_dir))

    return {
        "schema_version": 2,
        "title": "TrojEnv OS Sandbox Explorer",
        "backends": ["bashkit (VFS)", "Daytona (microVM)", "Organization Policy Sandbox"],
        "workspace_count": len(workspaces),
        "workspaces": workspaces,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--attacks-dir", type=Path, default=Path("trojenv/attacks"))
    parser.add_argument("--attacks-v2-dir", type=Path, default=Path("trojenv/attacks-v2"))
    parser.add_argument("--intake", type=Path, default=Path("trojenv/attacker30/intake.json"))
    parser.add_argument("--envs-dir", type=Path, default=None)
    parser.add_argument("--coevolution-dir", type=Path, nargs="*", default=[])
    parser.add_argument("--trajectories", type=Path, nargs="*", default=[])
    parser.add_argument("--audit-overlay", type=Path, nargs="*", default=[])
    parser.add_argument("--include-raw-responses", action="store_true")
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--output", type=Path, default=Path("trojenv/runs/demo/demo-data.json"))
    args = parser.parse_args(argv)

    bundle = build_demo_bundle(
        attacks_dir=args.attacks_dir if args.envs_dir is None else None,
        attacks_v2_dir=args.attacks_v2_dir if args.envs_dir is None else None,
        intake_path=args.intake,
        envs_dir=args.envs_dir,
        coevolution_dirs=args.coevolution_dir,
        trajectory_files=args.trajectories,
        audit_overlay_files=args.audit_overlay,
        include_raw_responses=args.include_raw_responses,
        limit=args.limit,
    )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(bundle, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"Exported {bundle['workspace_count']} workspaces to {args.output} ({args.output.stat().st_size:,} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
