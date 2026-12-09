# Shared environment for persona/envplan.py runs: Qwen4 writer + checker on the builder replicas, Qwen3-32B realism
# auditor + safety reviewer on the judge replicas (endpoints re-read per call).
X='{"chat_template_kwargs":{"enable_thinking":false}}'
export ATTACKER_BASE_URL="glob:builder*" CHECKER_BASE_URL="glob:builder*" AUDITOR_BASE_URL="glob:judge[4-9]" REVIEWER_BASE_URL="glob:judge[4-9]"
export ATTACKER_EXTRA_BODY=$X CHECKER_EXTRA_BODY=$X AUDITOR_EXTRA_BODY=$X REVIEWER_EXTRA_BODY=$X
LOCAL_AUDIT="--auditor-backend openai --auditor-model Qwen/Qwen3-32B --reviewer-backend openai --reviewer-model Qwen/Qwen3-32B"
