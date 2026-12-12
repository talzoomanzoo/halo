"""Validate an organization snapshot and an optional scenario without model calls."""

import argparse
import json
import sys
from pathlib import Path

from pydantic import ValidationError

from .schema import load_scenario, load_world


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("world", type=Path)
    parser.add_argument("--scenario", type=Path)
    args = parser.parse_args()
    try:
        world = load_world(args.world)
        scenario = load_scenario(args.scenario, world) if args.scenario else None
    except ValidationError as error:
        print(json.dumps(error.errors(include_input=False, include_url=False), default=str), file=sys.stderr)
        return 1
    except (OSError, ValueError) as error:
        print(str(error), file=sys.stderr)
        return 1
    print(
        json.dumps(
            {
                "schema_version": world.schema_version,
                "organization_id": world.organization.id,
                "world_sha256": world.sha256(),
                "scenario_id": scenario.id if scenario else None,
            },
            sort_keys=True,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
