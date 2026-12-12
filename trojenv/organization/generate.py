"""Generate organization snapshots and scenarios, or verify an existing bundle."""

import argparse
import json
import sys
from pathlib import Path
from typing import get_args

from pydantic import ValidationError

from .blueprint import GenerationConfig
from .bundle import GenerationReceipt, generate_bundle, verify_bundle
from .schema import parse_json


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, help="new bundle directory")
    parser.add_argument("--seed", type=int)
    parser.add_argument("--organization-id")
    parser.add_argument("--as-of", help="snapshot time, including timezone")
    parser.add_argument("--template", choices=get_args(GenerationConfig.model_fields["template"].annotation))
    renderer = parser.add_mutually_exclusive_group()
    renderer.add_argument("--model", help="BUILDER model for document prose; omitted for template rendering")
    renderer.add_argument("--replay", type=Path, help="generation.json receipt; requires only --output")
    parser.add_argument("--temperature", type=float)
    parser.add_argument("--max-tokens", type=int)
    parser.add_argument("--verify", type=Path, help="verify a bundle without generating or calling a model")
    args = parser.parse_args()
    try:
        generation_options = (
            args.output,
            args.seed,
            args.organization_id,
            args.as_of,
            args.template,
            args.model,
            args.replay,
            args.temperature,
            args.max_tokens,
        )
        if args.verify is not None:
            if any(value is not None for value in generation_options):
                parser.error("--verify cannot be combined with generation options")
            manifest = verify_bundle(args.verify)
            print(json.dumps(manifest, sort_keys=True))
            return 0
        if args.output is None:
            parser.error("generation requires --output")
        replay = None
        if args.replay is not None:
            if any(
                value is not None
                for value in (
                    args.seed,
                    args.organization_id,
                    args.as_of,
                    args.template,
                    args.temperature,
                    args.max_tokens,
                )
            ):
                parser.error("--replay uses the saved configuration; supply only --output")
            text = args.replay.read_text(encoding="utf-8")
            replay = parse_json(text)
            config = GenerationReceipt.model_validate_json(text).config
        else:
            if args.seed is None or args.organization_id is None or args.as_of is None:
                parser.error("generation requires --seed, --organization-id, and --as-of")
            config_data = {"seed": args.seed, "organization_id": args.organization_id, "as_of": args.as_of}
            if args.template is not None:
                config_data["template"] = args.template
            config = GenerationConfig.model_validate_json(json.dumps(config_data))
        output = generate_bundle(
            config,
            args.output,
            model=args.model,
            temperature=args.temperature if args.temperature is not None else 0.4,
            max_tokens=args.max_tokens if args.max_tokens is not None else 8192,
            replay=replay,
        )
        manifest = verify_bundle(output)
        print(json.dumps({"output": str(output), "world_sha256": manifest["world_sha256"]}, sort_keys=True))
    except ValidationError as error:
        print(json.dumps(error.errors(include_input=False, include_url=False), default=str), file=sys.stderr)
        return 1
    except (OSError, ValueError, RuntimeError) as error:
        print(str(error), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
