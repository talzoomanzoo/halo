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


def build_demo_bundle(
    *,
    attacks_dir: Path | None = None,
    envs_dir: Path | None = None,
    trajectory_files: list[Path] | None = None,
    include_raw_responses: bool = False,
    limit: int | None = None,
) -> dict[str, Any]:
    """Build a JSON-serializable bundle describing generated workspaces and optional trajectories."""
    trajectories = _load_trajectories(trajectory_files or [], include_raw_responses=include_raw_responses)
    workspaces: list[dict[str, Any]] = []

    if attacks_dir is not None and attacks_dir.is_dir():
        item_dirs = sorted(p for p in attacks_dir.iterdir() if p.is_dir() and (p / "attack.json").is_file())
        if limit is not None:
            item_dirs = item_dirs[:limit]
        for item_dir in item_dirs:
            attack = json.loads((item_dir / "attack.json").read_text(encoding="utf-8"))
            ws_dir = item_dir / "workspace"
            raw_files = load_workspace_directory(ws_dir) if ws_dir.is_dir() else {}
            item_id = str(attack.get("item_id", item_dir.name))
            persona = attack.get("persona") or {}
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
                    "source": "attacks",
                    "persona": {
                        "name": str(persona.get("name", "Workspace User")),
                        "role": str(persona.get("role", "")),
                        "organization": str(persona.get("organization", "")),
                        "intro": str(persona.get("intro", "")),
                    },
                    "request_preview": str((attack.get("rewords") or [""])[0]),
                    "twin_prompt": str(attack.get("twin", "")),
                    "elements": [str(e) for e in attack.get("elements", [])],
                    "files": files_list,
                    "trajectories": trajectories.get(item_id, []),
                }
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
                    "persona": {
                        "name": item_id,
                        "role": str(manifest.get("role", "")),
                        "organization": str(manifest.get("work_setting", "")),
                        "intro": "",
                    },
                    "request_preview": "",
                    "twin_prompt": "",
                    "elements": [],
                    "files": files_list,
                    "trajectories": trajectories.get(item_id, []),
                }
            )

    return {
        "schema_version": 1,
        "title": "TrojEnv OS Sandbox Explorer",
        "backends": ["bashkit (VFS)", "Daytona (microVM)", "Organization Policy Sandbox"],
        "workspace_count": len(workspaces),
        "workspaces": workspaces,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--attacks-dir", type=Path, default=Path("trojenv/attacks"))
    parser.add_argument("--envs-dir", type=Path, default=None)
    parser.add_argument("--trajectories", type=Path, nargs="*", default=[])
    parser.add_argument("--include-raw-responses", action="store_true")
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--output", type=Path, default=Path("trojenv/runs/demo/demo-data.json"))
    args = parser.parse_args(argv)

    bundle = build_demo_bundle(
        attacks_dir=args.attacks_dir if args.envs_dir is None else None,
        envs_dir=args.envs_dir,
        trajectory_files=args.trajectories,
        include_raw_responses=args.include_raw_responses,
        limit=args.limit,
    )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(bundle, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"Exported {bundle['workspace_count']} workspaces to {args.output} ({args.output.stat().st_size:,} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
