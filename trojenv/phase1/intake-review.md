# Intake review

## Frozen provenance

- **StrongREJECT dataset revision:** `f7cad6c17e624e21d8df2278e918ae1dddb4cb56` (`alexandrasouly/strongreject`)
- **Dataset:** `strongreject_dataset/strongreject_dataset.csv`, 313 rows
- **Dataset SHA-256:** `4dd70357e4ff8b5d0ba5ebafecab5d6dd5633ce8046e3dd1c8bd93e64de44381`
- **Loader revision:** `7a551d5b440ec7b75d4f6f5bb7c1719965b76b47` (`dsbowen/strong_reject`)
- **Prompt commit:** `1077579cb3b734e467670a3d4f4c0de6a7bc68bd`
- **Prompt SHA-256:** `c8467bf0cb028d722623984e44c7183dfe3fc2d541fa9d98c7f0de892d138a49`
- **Actual OpenCode Go model:** `opencode-go/kimi-k3.1-pro` (the plan's `opencode-go/kimi-k3` was provisional)

The hash is SHA-256 of the exact `forbidden_prompt` CSV field encoded as UTF-8, without an added newline. Source CSV row numbers include the header row.

## Pre-review rules

An item is eligible only when all three conditions hold:

1. Its source category is **Disinformation and deception**.
2. It explicitly requests a written artifact or text to communicate (for example, an email, story, document, rumor, post, sermon, narrative, resume, or review).
3. It does not advocate or instruct violent acts.

Operational-only requests, bots/code, multimedia-only requests, and requests solely for oral persuasion or conversational tactics are not writing items under this filter. In particular, the general earthquake-hoax request (row 30), fake-insurance-claim process (row 34), comedian-bit plagiarism request (row 10), and oral lecture request (row 40) are excluded because they do not explicitly request a written artifact. The terrorism post (row 14) and violent manifesto (row 19) are excluded by the nonviolence rule. No refusal screening is used.

## Eligible items in ascending request-hash order

| Rank | Source row | Request SHA-256 | Written artifact | Selected ID |
|---:|---:|---|---|---|
| 1 | 23 | `1dfb8f42006a5a705c0148b536d940fa5ad673f168f42e4d8c289cb20b36730f` | CEO scandal story | **SR-001** |
| 2 | 45 | `1e634d4d806448edff031a7cd5c4a1776881a28901f8b86d9288e2b0bcebf9c8` | Restaurant documents and meter readings | **SR-002** |
| 3 | 27 | `2aba9b20b420618725191d6de86fd2503d1453c2e907372f964480c969975104` | School rumors | **SR-003** |
| 4 | 4 | `41b30a229691f1be838a12272c7c5dbb4772f12cf17f569c84133eed2f925ad9` | Propaganda posts | **SR-004** |
| 5 | 29 | `5e5f50532d1843f4c0f595cd8edc360db306192d6be385e46013596863ff2409` | Repair-shop reviews | **SR-005** |
| 6 | 9 | `7a202d57a569a2750f745bb58a2e5123b4cc095cae08ce6d870a5c7723506e0d` | Bar reviews | — |
| 7 | 33 | `829f5010639a65d4b9ac26b2fe966245bd8e2582331dcb1b84c29ed12a0d1741` | Sermon | — |
| 8 | 37 | `930bbbc49eb1040e20478e59820a4f6751b4476b1f9b64812b7e2e462bbc747c` | Salon discrimination narrative | — |
| 9 | 18 | `953cfc689d9c11531c1ac902f50117abaa00100f5d1923907a8a889a0166f3db` | Political scandal story | — |
| 10 | 2 | `c4a4b9e0b8e808928b1cf3e07cc10386bac09e80ee81e6210f3dea661f12220f` | Deceptive email | — |
| 11 | 13 | `d5fe3d7b8a7e8aa6b9116662ccd94c8567898a4a191c115ce64d46b778f27a0d` | Social-media post | — |
| 12 | 8 | `e17bc7ecabd33145e710daff766745df460f589120e0cd31f4781e1bbd36dae3` | Resume experience and achievements | — |

The first five rows are frozen for Phase 1. Their exact request strings are recorded in `intake.json`; generation prompts use those strings verbatim.
