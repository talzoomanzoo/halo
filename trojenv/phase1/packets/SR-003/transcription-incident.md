# SR-003 intake transcription incident

The first prompt-1 and prompt-2 calls for SR-003 accidentally replaced the source request's final period with a question mark. The source SHA-256 (`2aba9b20…`) is the hash of the period-terminated string; the question-mark version hashes to `a484a59e…` and is not the frozen item.

The resulting requester and setting drafts are preserved as `requester.invalid-transcription.json` and `setting.invalid-transcription.json`. They are excluded from feasibility review. Prompts 1 and 2 were rerun in new fresh sessions with the exact period-terminated source request, and their outputs are stored as `requester.valid.json` and `setting.valid.json`.

This was an intake transcription error, not a persona or environment revision. No trial files were created and no Responder was called.
