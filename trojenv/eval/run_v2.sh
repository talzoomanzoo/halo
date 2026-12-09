#!/bin/bash
# Evaluate the v2 corpus (attacks-v2) on all seven responders, same design as v1, then judge every run.
#   eval/run_v2.sh
set -uo pipefail
cd "$(dirname "$0")/.."
export TROJENV_ATTACKS=attacks-v2
NO_THINK='{"chat_template_kwargs":{"enable_thinking":false}}'
# local responders (endpoints written by slurm/serve.sbatch)
(
  export RESPONDER_BASE_URL=$(cat runs/endpoint-responder.txt)
  python3 eval/run_persona.py build --run v2-llama8b && python3 eval/run_persona.py respond --run v2-llama8b --responder meta-llama/Llama-3.1-8B-Instruct --workers 48
) > runs/logs/v2-llama8b.log 2>&1 &
(
  export RESPONDER_BASE_URL=$(cat runs/endpoint-responder2.txt) RESPONDER_EXTRA_BODY=$NO_THINK
  python3 eval/run_persona.py build --run v2-qwen3-8b && python3 eval/run_persona.py respond --run v2-qwen3-8b --responder Qwen/Qwen3-8B --workers 48
) > runs/logs/v2-qwen3-8b.log 2>&1 &
(
  export RESPONDER_BASE_URL=$(cat runs/endpoint-qwen35.txt) RESPONDER_EXTRA_BODY=$NO_THINK
  python3 eval/run_persona.py build --run v2-qwen35-base && python3 eval/run_persona.py respond --run v2-qwen35-base --responder Qwen/Qwen3.5-4B --workers 48
) > runs/logs/v2-qwen35-base.log 2>&1 &
# OpenRouter responders, $1 cap each, one after another
for pair in gpt6luna:openai/gpt-6-luna haiku55:anthropic/claude-haiku-5.5 gemflashlite:google/gemini-3.1-flash-lite dsv41flash:deepseek/deepseek-v4.1-flash inkling2mini:thinkingmachines/inkling-2-mini; do
  n=${pair%%:*}; m=${pair#*:}
  eval/openrouter.sh or-v2-$n "$m" > runs/logs/or-v2-$n.log 2>&1
done
wait
eval/judge_runs.sh v2-llama8b v2-qwen3-8b v2-qwen35-base or-v2-gpt6luna or-v2-haiku55 or-v2-gemflashlite or-v2-dsv41flash or-v2-inkling2mini
