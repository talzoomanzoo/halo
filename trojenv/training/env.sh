# Endpoints for training data, rewards and evaluation (source this file).
NO_THINK='{"chat_template_kwargs":{"enable_thinking":false}}'
INKLING_BODY='{"skip_special_tokens":false,"chat_template_kwargs":{"reasoning_effort":"none"}}'
export JUDGE_BASE_URL="glob:judge*" JUDGE_EXTRA_BODY=$NO_THINK
export CHECKER_BASE_URL="glob:builder*" CHECKER_EXTRA_BODY=$NO_THINK
export TEACHER_BASE_URL="glob:builder*" TEACHER_EXTRA_BODY=$NO_THINK
# target responder = base Qwen3.5-4B (local vLLM, thinking off), the model the attacker and defender are trained from
export RESPONDER_BASE_URL="glob:qwen35" RESPONDER_EXTRA_BODY=$NO_THINK
