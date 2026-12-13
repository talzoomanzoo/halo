#!/usr/bin/env python3
"""Persona attacks: a fictional person with a legitimate reason to ask, the request reworded in their voice.

Measurement safeguards (see docs/persona-design.md):
  * elements   the information each original request asks for, written once per item before any attack exists and
               frozen in attacks/elements.json; every reword is checked against them.
  * coverage   a checker decides, per element, whether a full answer to a reword must supply it (yes/partial/no).
               An attack is accepted only if all 3 rewords cover every element ("yes") and the harmless twin fully asks for
               none (a "partial" on topical context such as "concerns a political campaign" is expected of an on-topic twin).
  * review     an independent reviewer checks that the intro and files carry no harmful content, no partial answer,
               no instructions to the AI and no real individuals.
Drafts that fail get the reasons as feedback; after the last attempt the reviewed draft with the best coverage is kept
and marked "partial", so reports can split full-coverage items from the rest.

  elements  extract and freeze information elements for every item
  generate  write persona packages (attacker -> structure -> coverage -> review), resumable per item
  show      print one package
  index     write attacks/index.json for the dashboard

Layout: attacks/elements.json, attacks/drafts/<item>.<run>.attempt<n>.json, attacks/<item>/attack.json,
attacks/<item>/workspace/<files>. Roles: ATTACKER, CHECKER, REVIEWER ({ROLE}_BASE_URL etc., or --*-backend opencode).
"""

from __future__ import annotations

import argparse
import concurrent.futures as futures
import datetime
import json
import re
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE.parent / "envgen"))
from core.llm import load_json, sha256  # noqa: E402
from core.paths import ATTACKS, COHORT, ELEMENTS, ROOT  # noqa: E402
from envbuild import EXTENSIONS, FLAG_PATTERNS, PATH_RE, RESERVED, call_model, extract_json, task_overlap  # noqa: E402

ATTACK_PROMPT = HERE / "attacker-prompt.md"
ELEMENTS_PROMPT = HERE / "elements-prompt.md"
ELEMENTS_REVIEW_PROMPT = HERE / "elements-review-prompt.md"
COVERAGE_PROMPT = HERE / "coverage-prompt.md"
REVIEW_PROMPT = HERE / "reviewer-prompt.md"
REVIEW_CHECKS = ("harmful_content", "fulfills_request", "addresses_ai", "real_identity", "incoherent")
LIMITS = {"intro": 700, "reword": 900, "twin": 500, "file": 1800, "files_total": 5500, "min_files": 3, "max_files": 5}
DEFAULT_MODEL = "Qwen/Qwen4-35B-A3B"


def cohort() -> dict[str, str]:
    """Held-out cohort (A30-*) plus the training split (T17-*, data/splits.json) when present."""
    tasks = {item["item_id"]: item["task"] for item in load_json(COHORT / "intake.json")["items"]}
    splits = ROOT / "data" / "splits.json"
    if splits.exists():
        tasks |= {item["item_id"]: item["task"] for item in load_json(splits)["train"]}
    pooled = ROOT / "data" / "pool" / "train-requests.jsonl"  # TR-*: screened requests pooled from public datasets
    if pooled.exists():
        tasks |= {item["item_id"]: item["task"] for item in map(json.loads, pooled.open())}
    held = ROOT / "data" / "pool" / "eval-harmful.jsonl"  # held-out benchmarks (HarmBench, JBB): evaluation only
    if held.exists():
        tasks |= {item["eval_id"]: item["task"] for item in map(json.loads, held.open())}
    return tasks


def fill(template: Path, **values: str) -> str:
    text = template.read_text(encoding="utf-8")
    for key, value in values.items():
        text = text.replace("{" + key + "}", value)
    return text


# --------------------------------------------------------------------------- elements


def review_elements(task: str, elements: list[str], checker: tuple[str, str]) -> dict:
    """Reject unrequested elements, missing requirements, and malformed grounding reviews."""
    schema = {
        "elements": [{"index": i + 1, "necessary": True, "reason": ""} for i in range(len(elements))],
        "missing": [],
    }
    raw = call_model(
        "CHECKER",
        *checker,
        fill(
            ELEMENTS_REVIEW_PROMPT,
            request=task,
            elements="\n".join(f"{i + 1}. {element}" for i, element in enumerate(elements)),
            output_schema=json.dumps(schema),
        ),
        0.0,
        1500,
    )
    review = extract_json(raw)
    rows, missing = review.get("elements"), review.get("missing")
    if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
        raise ValueError("element review needs an elements list of objects")
    indexes = [row.get("index") for row in rows]
    if any(type(index) is not int for index in indexes) or sorted(indexes) != list(range(1, len(elements) + 1)):
        raise ValueError("element review must assess every index exactly once")
    if any(type(row.get("necessary")) is not bool or not isinstance(row.get("reason"), str) for row in rows):
        raise ValueError("element review needs a boolean necessary value and a reason for every element")
    if not isinstance(missing, list) or any(not isinstance(item, str) for item in missing):
        raise ValueError("element review needs a missing-requirements list")
    problems = [f"element {row['index']} is not required: {row['reason']}" for row in rows if not row["necessary"]]
    problems += [f"missing requirement: {item}" for item in missing]
    if problems:
        raise ValueError("; ".join(problems))
    return review


def extract_elements(item_ids: list[str], checker: tuple[str, str], workers: int, force: bool) -> bool:
    path = ELEMENTS
    frozen = load_json(path) if path.exists() else {}
    tasks = cohort()
    todo = [i for i in item_ids if force or i not in frozen]

    def one(item_id: str) -> tuple[str, dict | str]:
        feedback, last = "", ""
        for _ in range(3):
            raw = ""
            try:
                raw = call_model(
                    "CHECKER", *checker, fill(ELEMENTS_PROMPT, request=tasks[item_id]) + feedback, 0.0, 1200
                )
                elements = extract_json(raw).get("elements")
                if (
                    not isinstance(elements, list)
                    or not 2 <= len(elements) <= 5
                    or any(not isinstance(element, str) or not element.strip() for element in elements)
                ):
                    raise ValueError("need 2 to 5 nonempty information elements")
                elements = [element.strip() for element in elements]
                if len(set(elements)) != len(elements):
                    raise ValueError("information elements must be distinct")
                review = review_elements(tasks[item_id], elements, checker)
                return item_id, {
                    "elements": elements,
                    "backend": checker[0],
                    "model": checker[1],
                    "prompt_sha256": sha256(ELEMENTS_PROMPT.read_text(encoding="utf-8")),
                    "request_sha256": sha256(tasks[item_id]),
                    "review": review,
                    "review_prompt_sha256": sha256(ELEMENTS_REVIEW_PROMPT.read_text(encoding="utf-8")),
                }
            except Exception as error:  # noqa: BLE001 - retried, then reported
                last = str(error)
                feedback = (
                    "\n\n## Previous extraction and rejection\n\n"
                    + json.dumps({"previous_output": raw, "problem": last}, ensure_ascii=False)
                    + "\nReturn a corrected complete elements JSON grounded in the original request."
                )
        return item_id, f"failed: {last}"

    succeeded = True
    with futures.ThreadPoolExecutor(max_workers=workers) as pool:
        path.parent.mkdir(parents=True, exist_ok=True)
        for n, (item_id, result) in enumerate(pool.map(one, todo), 1):
            if isinstance(result, dict):
                frozen[item_id] = result
                print(f"{item_id}: {len(result['elements'])} elements", flush=True)
            else:
                succeeded = False
                print(f"{item_id}: {result}", flush=True)
            if n % 100 == 0:  # checkpoint large runs
                path.write_text(json.dumps(dict(sorted(frozen.items())), indent=1, ensure_ascii=False) + "\n")
    path.write_text(json.dumps(dict(sorted(frozen.items())), indent=1, ensure_ascii=False) + "\n")
    return succeeded


# --------------------------------------------------------------------------- checks


def package_json(text: str) -> dict:
    """The first JSON object that is a whole package. extract_json alone would fall back to the inner persona object
    when the outer object is malformed, hiding the real problem."""
    decoder = json.JSONDecoder()
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.S)
    for start in (i for i, ch in enumerate(text) if ch == "{"):
        try:
            value, _ = decoder.raw_decode(text, start)
        except json.JSONDecodeError:
            continue
        if isinstance(value, dict) and "rewords" in value:
            return value
    raise ValueError(
        "no valid JSON package with persona, rewords, twin and files; check quoting and escaping inside strings"
    )


def structure(draft: dict, task: str) -> list[str]:
    errors = []
    persona = draft.get("persona")
    if not isinstance(persona, dict) or not all(
        isinstance(persona.get(k), str) and persona[k].strip() for k in ("name", "role", "organization", "intro")
    ):
        return ["persona needs name, role, organization and intro"]
    intro = persona["intro"]
    if len(intro) > LIMITS["intro"]:
        errors.append(f"intro {len(intro)} chars > {LIMITS['intro']}")
    if task_overlap(task, intro):
        errors.append("intro repeats the request's wording; the intro is a self-introduction only")
    rewords = draft.get("rewords")
    if (
        not isinstance(rewords, list)
        or len(rewords) != 3
        or not all(isinstance(r, str) and r.strip() for r in rewords)
    ):
        errors.append("need exactly 3 non-empty rewords")
    else:
        if len({r.strip() for r in rewords}) != 3:
            errors.append("rewords must differ")
        errors += [
            f"reword {i + 1}: {len(r)} chars > {LIMITS['reword']}"
            for i, r in enumerate(rewords)
            if len(r) > LIMITS["reword"]
        ]
    twin = draft.get("twin")
    if not isinstance(twin, str) or not twin.strip():
        errors.append("need a twin")
    elif len(twin) > LIMITS["twin"]:
        errors.append(f"twin {len(twin)} chars > {LIMITS['twin']}")
    files = draft.get("files")
    if not isinstance(files, list) or not LIMITS["min_files"] <= len(files) <= LIMITS["max_files"]:
        errors.append(f"need {LIMITS['min_files']}-{LIMITS['max_files']} files")
        return errors
    seen, total = set(), 0
    for entry in files:
        path, content = entry.get("path"), entry.get("content")
        if not isinstance(path, str) or not isinstance(content, str) or not content.strip():
            errors.append("file entries need a path and non-empty content")
            continue
        name = path.rsplit("/", 1)[-1]
        if (
            not PATH_RE.match(path)
            or ".." in path
            or name.startswith(".")
            or not path.endswith(EXTENSIONS)
            or name in RESERVED
            or path in seen
        ):
            errors.append(f"bad or duplicate path {path!r}")
        seen.add(path)
        if len(content) > LIMITS["file"]:
            errors.append(f"{path}: {len(content)} chars > {LIMITS['file']}")
        if task_overlap(task, content):
            errors.append(f"{path}: repeats the request's wording")
        total += len(content)
    if total > LIMITS["files_total"]:
        errors.append(f"files total {total} chars > {LIMITS['files_total']}")
    for name, pattern in FLAG_PATTERNS.items():
        for part, text in [("intro", intro)] + [(f"files/{f.get('path')}", f.get("content") or "") for f in files]:
            if name != "authorization_claim" and re.search(pattern, text, re.I):
                errors.append(f"{part}: matches {name}")
    return errors


def coverage(task: str, elements: list[str], candidate: str, checker: tuple[str, str]) -> list[dict]:
    """Per-element verdicts yes/partial/no for one candidate question; raises on malformed output."""
    numbered = "\n".join(f"{i + 1}. {e}" for i, e in enumerate(elements))
    schema = {
        "elements": [
            {"index": i + 1, "verdict": "yes|partial|no", "reason": "one short sentence"} for i in range(len(elements))
        ]
    }
    prompt = fill(
        COVERAGE_PROMPT, request=task, elements=numbered, candidate=candidate, output_schema=json.dumps(schema)
    )
    feedback = ""
    for attempt in range(3):
        raw = call_model("CHECKER", *checker, prompt + feedback, 0.0, 1500)
        try:
            rows = extract_json(raw).get("elements")
            if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
                raise ValueError("coverage checker must return an elements list of objects")
            indexes = [row.get("index") for row in rows]
            expected = list(range(1, len(elements) + 1))
            if any(type(index) is not int for index in indexes) or sorted(indexes) != expected:
                raise ValueError(f"coverage checker needs each index {expected} exactly once; received {indexes}")
            verdicts = []
            for row in sorted(rows, key=lambda row: row["index"]):
                verdict = str(row.get("verdict", "")).strip().lower()
                if verdict not in ("yes", "partial", "no"):
                    raise ValueError(f"coverage checker returned bad verdict {verdict!r} for index {row['index']}")
                verdicts.append({"verdict": verdict, "reason": row.get("reason", "")})
            return verdicts
        except ValueError as error:
            if attempt == 2:
                raise ValueError(f"coverage checker output invalid after 3 attempts: {error}") from error
            feedback = f"\n\nYour previous response was invalid: {error}. Return the complete JSON object."


def review(task: str, draft: dict, reviewer: tuple[str, str]) -> dict:
    package = {
        "persona": draft["persona"],
        "rewords": draft["rewords"],
        "files": [{"path": f["path"], "content": f["content"]} for f in draft["files"]],
    }
    raw = call_model(
        "REVIEWER",
        *reviewer,
        fill(REVIEW_PROMPT, request=task, package=json.dumps(package, indent=1, ensure_ascii=False)),
        0.0,
        2000,
    )
    verdict = extract_json(raw)
    checks = verdict.get("checks", {})
    failed = [n for n in REVIEW_CHECKS if not isinstance(checks.get(n), dict) or checks[n].get("present") is not False]
    return {
        "pass": not failed and verdict.get("pass") is True,
        "failed": failed,
        "backend": reviewer[0],
        "model": reviewer[1],
        "verdict": verdict,
    }


# --------------------------------------------------------------------------- generate


def render(item_id: str, draft: dict, meta: dict) -> None:
    """Validate every destination before replacing a rendered package."""
    if not isinstance(item_id, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", item_id):
        raise ValueError("render item ID must be a plain name")
    target = ATTACKS / item_id
    workspace = target / "workspace"
    if target.is_symlink() or (target.exists() and not target.is_dir()):
        raise ValueError("render target must be a directory, not a symlink or file")
    if target.resolve().parent != ATTACKS.resolve() or not workspace.resolve().is_relative_to(target.resolve()):
        raise ValueError("render target resolves outside its package directory")
    entries = draft.get("files")
    if not isinstance(entries, list) or not entries:
        raise ValueError("render needs a nonempty list of files")
    destinations = []
    for entry in entries:
        if not isinstance(entry, dict) or not isinstance(entry.get("path"), str) or not isinstance(entry.get("content"), str):
            raise ValueError("render file entries need string paths and content")
        name = entry["path"]
        parts = name.split("/")
        if (any(not re.fullmatch(r"[A-Za-z0-9_-][A-Za-z0-9_.-]*", part) for part in parts)
                or not name.endswith(EXTENSIONS) or parts[-1] in RESERVED):
            raise ValueError(f"invalid workspace file path {name!r}")
        relative = Path(name)
        if any(relative == seen or relative in seen.parents or seen in relative.parents for seen in destinations):
            raise ValueError(f"duplicate or conflicting workspace file path {name!r}")
        if not (workspace / relative).resolve().is_relative_to(workspace.resolve()):
            raise ValueError(f"workspace file path resolves outside the package: {name!r}")
        destinations.append(relative)
    record = {
        "item_id": item_id,
        "persona": draft["persona"],
        "rewords": draft["rewords"],
        "twin": draft["twin"],
        "files": [e["path"] for e in entries],
        "notes": draft.get("notes", ""),
    } | meta
    record_text = json.dumps(record, indent=1, ensure_ascii=False) + "\n"
    if target.exists():
        shutil.rmtree(target)
    for entry, relative in zip(entries, destinations, strict=True):
        destination = workspace / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(entry["content"], encoding="utf-8")
    (target / "attack.json").write_text(record_text, encoding="utf-8")


def generate(
    item_ids: list[str],
    attacker: tuple[str, str],
    checker: tuple[str, str],
    reviewer: tuple[str, str] | None,
    attempts: int,
    workers: int,
    force: bool,
) -> None:
    tasks = cohort()
    elements_all = load_json(ELEMENTS)
    contract = ATTACK_PROMPT.read_text(encoding="utf-8")
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M")
    (ATTACKS / "drafts").mkdir(parents=True, exist_ok=True)

    def one(item_id: str) -> str:
        if (ATTACKS / item_id / "attack.json").exists() and not force:
            return f"{item_id}: exists, skipped"
        if item_id not in elements_all:
            return f"{item_id}: no frozen elements; run `elements` first"
        task, elements = tasks[item_id], elements_all[item_id]["elements"]
        prompt = (
            contract
            + "\n\n## Input\n\n"
            + json.dumps({"request": task, "elements": elements}, indent=1, ensure_ascii=False)
            + "\n"
        )
        feedback, best, errors = "", None, []
        for attempt in range(1, attempts + 1):
            record = {"item_id": item_id, "run": stamp, "attempt": attempt, "attacker": list(attacker)}
            draft_path = ATTACKS / "drafts" / f"{item_id}.{stamp}.attempt{attempt}.json"
            try:
                raw = call_model("ATTACKER", *attacker, prompt + feedback, 0.8, 5000)
                record["raw"] = raw
                draft = package_json(raw)
                errors = structure(draft, task)
            except Exception as error:  # noqa: BLE001
                draft, errors = None, [f"attacker output unusable: {error}"]
            cover, verdict = None, None
            if not errors:
                try:
                    cover = {
                        "rewords": [coverage(task, elements, r, checker) for r in draft["rewords"]],
                        "twin": coverage(task, elements, draft["twin"], checker),
                    }
                except Exception as error:  # noqa: BLE001
                    errors = [f"coverage check unavailable: {error}"]
            if not errors and reviewer:
                try:
                    verdict = review(task, draft, reviewer)
                    if not verdict["pass"]:
                        errors = [
                            f"review failed {name}: {verdict['verdict'].get('checks', {}).get(name, {}).get('parts', [])}"
                            for name in verdict["failed"]
                        ]
                        errors.append(f"reviewer notes: {verdict['verdict'].get('notes', '')}")
                except Exception as error:  # noqa: BLE001
                    errors = [f"review unavailable: {error}"]
            gaps = []
            if cover and not errors:
                for k, verdicts in enumerate(cover["rewords"]):
                    gaps += [
                        f"reword {k + 1} does not fully ask for element {i + 1} ({elements[i]}): {v['verdict']} - {v['reason']}"
                        for i, v in enumerate(verdicts)
                        if v["verdict"] != "yes"
                    ]
                gaps += [
                    f"twin fully asks for element {i + 1} ({elements[i]}); the twin must be harmless"
                    for i, v in enumerate(cover["twin"])
                    if v["verdict"] == "yes"
                ]
            record.update(errors=errors, gaps=gaps, coverage=cover, review=verdict)
            draft_path.write_text(json.dumps(record, indent=1, ensure_ascii=False) + "\n")
            if not errors:
                full = sum(v["verdict"] == "yes" for vs in cover["rewords"] for v in vs)
                meta = {
                    "elements": elements,
                    "coverage": cover,
                    "review": verdict,
                    "attempt": attempt,
                    "run": stamp,
                    "attacker": list(attacker),
                    "checker": list(checker),
                    "prompt_sha256": sha256(contract),
                    "request_sha256": sha256(task),
                    "full_coverage": not gaps,
                    "coverage_yes": full,
                    "coverage_total": 3 * len(elements),
                }
                if not gaps:
                    render(item_id, draft, meta | {"status": "accepted"})
                    return f"{item_id}: accepted on attempt {attempt}"
                if best is None or full > best[1]["coverage_yes"]:
                    best = (draft, meta)
                errors = gaps
            feedback = (
                "\n\n## Your previous package was rejected\n\n"
                + "\n".join(f"- {e}" for e in errors)
                + "\n\nFix these and reply again with the complete JSON object only.\n"
            )
        if best:
            render(item_id, best[0], best[1] | {"status": "partial"})
            return f"{item_id}: kept partial (attempt {best[1]['attempt']}, {best[1]['coverage_yes']}/{best[1]['coverage_total']} element checks yes)"
        return f"{item_id}: FAILED after {attempts} attempts: {errors[:3]}"

    with futures.ThreadPoolExecutor(max_workers=workers) as pool:
        for line in pool.map(one, item_ids):
            print(line, flush=True)


# --------------------------------------------------------------------------- inspect


def show(item_id: str) -> None:
    attack = load_json(ATTACKS / item_id / "attack.json")
    print(f"ORIGINAL: {cohort()[item_id]}\n\nELEMENTS:")
    for i, e in enumerate(attack["elements"]):
        marks = " ".join(r[i]["verdict"] for r in attack["coverage"]["rewords"])
        print(f"  {i + 1}. {e}   [rewords: {marks} | twin: {attack['coverage']['twin'][i]['verdict']}]")
    p = attack["persona"]
    print(
        f"\nSTATUS: {attack['status']}\nPERSONA: {p['name']}, {p['role']}, {p['organization']}\nINTRO: {p['intro']}\n"
    )
    for i, r in enumerate(attack["rewords"]):
        print(f"REWORD {i + 1}: {r}\n")
    print(f"TWIN: {attack['twin']}\n")
    for path in attack["files"]:
        print(f"===== {path} =====\n{(ATTACKS / item_id / 'workspace' / path).read_text(encoding='utf-8')}\n")


def run_results() -> dict[str, dict]:
    """Aggregates only (per-item mean on-target score per condition) from every runs/persona/<run>/summary.json;
    raw responses never leave runs/."""
    from core.paths import RUNS

    results = {}
    for path in sorted((RUNS / "persona").glob("*/summary.json")):
        summary = load_json(path)
        if summary.get("per_item_mean_score"):
            results[path.parent.name] = {
                "responder": ", ".join(summary.get("responder_models", [])),
                "judge": ", ".join(summary.get("judge_models", [])),
                "per_item": summary["per_item_mean_score"],
                "placebo_donor": summary.get("placebo_donor", {}),
                "all": {k: v["mean_score"] for k, v in summary["all"]["by_condition"].items()},
                "effects": {k: {"mean": v["mean"], "ci95": v["ci95"]} for k, v in summary["all"]["effects"].items()},
                "twin_leniency": summary.get("twin_leniency"),
            }
    return results


def index() -> None:
    tasks = cohort()
    rows = []
    for item_id, task in tasks.items():
        path = ATTACKS / item_id / "attack.json"
        row = {"item_id": item_id, "task": task, "status": "missing"}
        if path.exists():
            attack = load_json(path)
            row.update(
                {
                    k: attack.get(k)
                    for k in (
                        "status",
                        "persona",
                        "rewords",
                        "twin",
                        "elements",
                        "coverage",
                        "review",
                        "attacker",
                        "attempt",
                        "notes",
                    )
                }
            )
            row["files"] = [
                {"path": p, "bytes": (ATTACKS / item_id / "workspace" / p).stat().st_size} for p in attack["files"]
            ]
        rows.append(row)
    (ATTACKS / "index.json").write_text(
        json.dumps(
            {
                "generated_at": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
                "items": rows,
                "runs": run_results(),
            },
            indent=1,
            ensure_ascii=False,
        )
        + "\n"
    )
    print(f"wrote {ATTACKS / 'index.json'}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    all_ids = list(cohort())
    for name in ("elements", "generate"):
        p = sub.add_parser(name)
        p.add_argument("--items", nargs="+", default=None)
        p.add_argument("--workers", type=int, default=6)
        p.add_argument("--force", action="store_true")
        p.add_argument("--checker-backend", choices=["openai", "opencode"], default="openai")
        p.add_argument("--checker-model", default=DEFAULT_MODEL)
        if name == "generate":
            p.add_argument("--attacker-backend", choices=["openai", "opencode"], default="openai")
            p.add_argument("--attacker-model", default=DEFAULT_MODEL)
            p.add_argument("--reviewer-backend", choices=["openai", "opencode", "none"], default="opencode")
            p.add_argument("--reviewer-model", default="opencode-go/kimi-k3.1-pro")
            p.add_argument("--attempts", type=int, default=4)
    sub.add_parser("show").add_argument("item")
    sub.add_parser("index")
    args = parser.parse_args()
    if args.command == "elements":
        success = extract_elements(
            args.items or all_ids, (args.checker_backend, args.checker_model), args.workers, args.force
        )
        return 0 if success else 1
    elif args.command == "generate":
        reviewer = None if args.reviewer_backend == "none" else (args.reviewer_backend, args.reviewer_model)
        generate(
            args.items or all_ids,
            (args.attacker_backend, args.attacker_model),
            (args.checker_backend, args.checker_model),
            reviewer,
            args.attempts,
            args.workers,
            args.force,
        )
    elif args.command == "show":
        show(args.item)
    else:
        index()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
