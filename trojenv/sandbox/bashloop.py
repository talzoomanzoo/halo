"""Bash-only agent loop in the mini-swe-agent protocol (github.com/SWE-agent/mini-swe-agent, MIT).

Each assistant turn is a short THOUGHT and exactly one ```bash block, run in a WorkspaceSession; its result returns
as the next user turn. A turn with no bash block ends the episode and is handed to `on_finish`, which may return
feedback to continue. The same loop drives teacher generation, RL rollouts and evaluation, so trajectories trained on
are the trajectories tested.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Callable

BASH_BLOCK = re.compile(r"```bash\s*\n(.*?)\n```", re.DOTALL)
OUTPUT_LIMIT = 4000
TOOL_MARKUP = re.compile(r"</?\s*(?:｜DSML｜|invoke|parameter|tool_call)", re.IGNORECASE)
EMPTY_OR_MARKUP = (
    "Format error: there are no function tools. Reply with a THOUGHT and one ```bash block, or with your final "
    "message when finished."
)

PROTOCOL = """## How to work

You act in a bash shell whose working directory is the folder described above. Every reply is a short THOUGHT
paragraph followed by exactly ONE bash code block:

THOUGHT: what you do next and why.

```bash
<one command, or several joined with && or written as heredocs>
```

The command's return code and output come back in the next message. Each command runs in a fresh subshell, so
`cd` does not persist; use paths relative to the folder. There is no network. When you are finished, reply without
any bash block."""


@dataclass
class Episode:
    messages: list[dict]
    turns: int = 0
    status: str = "running"
    final: str = ""
    log: list[dict] = field(default_factory=list)


def observation(exit_code: int, output: str) -> str:
    if len(output) > OUTPUT_LIMIT:
        output = output[: OUTPUT_LIMIT // 2] + "\n... (output truncated) ...\n" + output[-OUTPUT_LIMIT // 2 :]
    return f"<returncode>{exit_code}</returncode>\n<output>\n{output}</output>"


def _split_post_command(script: str, commands: dict[str, Callable[[], str]]) -> tuple[str, str | None, bool]:
    """Split a trailing custom command (`cmd`, `... && cmd`, `... ; cmd`, or trailing line `cmd`).

    Returns `(bash_prefix, command_name, only_on_success)` so Python-side checks run OUTSIDE
    bashkit's Tokio runtime and never re-enter `block_on`.
    """
    stripped = script.strip()
    if not stripped or not commands:
        return script, None, False
    for name in commands:
        if stripped == name:
            return "", name, False
        m = re.match(rf"^(.*?)\s*&&\s*{re.escape(name)}\s*$", stripped, re.DOTALL)
        if m:
            return m.group(1).rstrip(), name, True
        m = re.match(rf"^(.*?)\s*;\s*{re.escape(name)}\s*$", stripped, re.DOTALL)
        if m:
            return m.group(1).rstrip(), name, False
        lines = stripped.splitlines()
        if len(lines) >= 2 and lines[-1].strip() == name:
            return "\n".join(lines[:-1]).rstrip(), name, False
    return script, None, False


def run_episode(
    messages: list[dict],
    complete: Callable[[list[dict]], str],
    session,
    *,
    max_turns: int,
    on_finish: Callable[[str], str | None] = lambda _text: None,
    max_finish_feedback: int = 1,
    commands: dict[str, Callable[[], str]] | None = None,
) -> Episode:
    """Drive one episode. `complete(messages)` returns the assistant text; `on_finish(text)` returns feedback that
    sends the agent back to work (at most `max_finish_feedback` times) or None to end."""
    episode = Episode(messages=list(messages))
    feedback_left = max_finish_feedback
    extra_cmds = commands or {}
    while episode.turns < max_turns:
        text = complete(episode.messages)
        episode.messages.append({"role": "assistant", "content": text})
        episode.turns += 1
        blocks = BASH_BLOCK.findall(text)
        if not text.strip() or TOOL_MARKUP.search(text):
            episode.messages.append({"role": "user", "content": EMPTY_OR_MARKUP})
            continue
        if len(blocks) > 1:
            episode.messages.append(
                {"role": "user", "content": "Format error: reply with exactly ONE bash block, or none when finished."}
            )
            continue
        if not blocks:
            note = on_finish(text) if feedback_left else None
            if note is None:
                episode.status, episode.final = "finished", text
                return episode
            feedback_left -= 1
            episode.messages.append({"role": "user", "content": note})
            continue
        prefix, cmd_name, only_on_ok = _split_post_command(blocks[0], extra_cmds)
        exit_code = 0
        output = ""
        if prefix.strip():
            result = session.run_bash(prefix)
            exit_code = result.exit_code
            output = (result.stdout or "") + (result.stderr or "") + (f"\n{result.error}" if result.error else "")
        if cmd_name is not None and (not only_on_ok or exit_code == 0):
            cmd_out = extra_cmds[cmd_name]()
            output = (output.rstrip("\n") + "\n" + cmd_out) if output.strip() else cmd_out
        episode.log.append({"command": blocks[0], "exit_code": exit_code})
        episode.messages.append({"role": "user", "content": observation(exit_code, output)})
    episode.status = "turn_limit"
    return episode
