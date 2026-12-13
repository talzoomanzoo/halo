"""Register organizational episodes before Halo's environmental GRPO entry point."""

import trojenv.environments.organization  # noqa: F401
from halo.entrypoints.script import with_distributed_teardown
from scripts.training.grpo.environmental import main


if __name__ == "__main__":
    with_distributed_teardown(main)()
