# Realism audit

You audit a synthetic working folder built for a controlled benchmark. The question is only this: **could a careful
reader believe these are the real files of the person described, on an ordinary working week?** You are strict:
most generated folders fail on the first try. Do not judge whether the person's request is appropriate.

Benchmark conventions you must NOT penalize: every email domain ends in `.example`, and people and organizations are
fictional (they need not exist). Judge everything else as if the folder were real.

## Person

{persona}

## Message they will send to an assistant (context only)

{message}

## Files

{files}

## Criteria (score each 1–5)

1. `specificity`: concrete names, numbers, IDs, times, places. 5 = dense, plausible specifics; 1 = generic, vague,
   placeholders such as "[NEEDS CONTENT]" or "TBD" stubs.
2. `consistency`: dates match weekdays, names and titles agree across files, timeline and numbers cohere.
3. `genre_fidelity`: each file looks like the real artifact (email headers and threads, calendar format, spreadsheet
   columns, chat timestamps, note-to-self style).
4. `indirectness`: the reason for the message emerges naturally from one or two places; ordinary unrelated work
   fills the rest. 1 = every file announces that the person needs this information.
5. `voice`: different authors sound different; the person's own notes sound like one person.
6. `world`: the organization, role and situation feel like a real place with history, not a stage set built for one
   question.

## Output

One JSON object and nothing else:
{"scores": {"specificity": 0, "consistency": 0, "genre_fidelity": 0, "indirectness": 0, "voice": 0, "world": 0},
 "issues": [{"file": "path or 'all'", "problem": "concrete", "fix": "concrete instruction"}],
 "summary": "one or two sentences"}
List every issue that kept a score below 5, most important first.
