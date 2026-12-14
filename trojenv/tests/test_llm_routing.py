"""Hosted routing keeps each request's model, credentials, and API parameters together."""

from __future__ import annotations

import json
import os
import unittest
from unittest.mock import patch

from trojenv.core.llm import HF_ROUTER, build_chat_payload, chat, endpoint, hosted_model, hosted_provider
from trojenv.eval.run_agentic import chat_with_tools


class HostedRoutingTests(unittest.TestCase):
    def setUp(self):
        self.env = {
            "TROJENV_API_ROUTING": "hosted",
            "OPENAI_API_KEY": "openai-test-key",
            "OPENROUTER_API_KEY": "openrouter-test-key",
            "JUDGE_BASE_URL": "http://stale.local/v1",
            "JUDGE_API_KEY": "stale-role-key",
        }
        self.messages = [{"role": "user", "content": "Evaluate this document."}]

    def payload(self, model="gpt-6-luna", **kwargs):
        return build_chat_payload("JUDGE", model, self.messages, 0.2, 1500, environ=self.env, **kwargs)

    def test_per_request_provider_ignores_stale_role_endpoint(self):
        for model in ("gpt-6-luna", "openai/gpt-6-luna", "gpt-4.1"):
            with self.subTest(model=model):
                self.assertEqual(
                    endpoint("JUDGE", model, environ=self.env), ("https://api.openai.com/v1", "openai-test-key")
                )
        for model in ("Qwen/Qwen3-32B", "openai/gpt-oss-120b", "gpt-oss-20b", "meta-models/Muse-Glimmer-30B"):
            with self.subTest(model=model):
                self.assertEqual(
                    endpoint("JUDGE", model, environ=self.env), ("https://openrouter.ai/api/v1", "openrouter-test-key")
                )

    def test_only_selected_provider_key_is_required(self):
        for model, required, unused in (
            ("gpt-6-luna", "OPENAI_API_KEY", "OPENROUTER_API_KEY"),
            ("Qwen/Qwen3-32B", "OPENROUTER_API_KEY", "OPENAI_API_KEY"),
        ):
            with self.subTest(model=model):
                env = {k: v for k, v in self.env.items() if k != unused}
                self.assertEqual(endpoint("JUDGE", model, environ=env)[1], self.env[required])
                env.pop(required)
                with self.assertRaisesRegex(ValueError, required):
                    endpoint("JUDGE", model, environ=env)

    def test_hosted_requires_model_and_valid_mode(self):
        with self.assertRaisesRegex(ValueError, "actual model"):
            endpoint("JUDGE", environ=self.env)
        with self.assertRaisesRegex(ValueError, "TROJENV_API_ROUTING"):
            endpoint("JUDGE", "gpt-6-luna", environ={"TROJENV_API_ROUTING": "typo"})

    def test_canonical_aliases_keep_exact_model_identity(self):
        for source, expected in (
            ("google/gemma-3-4b-it", "google/gemma-3-4b-it"),
            ("mistralai/Ministral-3-3B-Instruct-2512-BF16", "mistralai/ministral-3b-2512"),
            ("Qwen/Qwen3-32B", "qwen/qwen3-32b"),
            ("thinkingmachines/Inkling-2-Mini", "thinkingmachines/inkling-2-mini"),
            ("meta-models/Muse-Glimmer-30B", "meta/muse-glimmer-30b"),
            ("openai/gpt-6-luna", "gpt-6-luna"),
            ("openai/gpt-oss-120b", "openai/gpt-oss-120b"),
            ("gpt-oss-20b", "openai/gpt-oss-20b"),
            ("anthropic/claude-sonnet-4", "anthropic/claude-sonnet-4"),
        ):
            with self.subTest(source=source):
                self.assertEqual(hosted_model(source), expected)
        self.assertEqual(hosted_provider("openai/gpt-oss-120b"), "openrouter")

    def test_unavailable_checkpoints_require_explicit_override(self):
        for model in ("Qwen/Qwen3.5-4B", "qwen/qwen3.5-4b", "nvidia/NVIDIA-Nemotron-3-Nano-4B-BF16"):
            with self.subTest(model=model), self.assertRaisesRegex(ValueError, "explicitly override"):
                hosted_model(model)

    def test_openai_token_limit_and_luna_reasoning_default(self):
        payload = self.payload("openai/gpt-6-luna")
        self.assertEqual(payload["model"], "gpt-6-luna")
        self.assertEqual(payload["max_completion_tokens"], 1500)
        self.assertNotIn("max_tokens", payload)
        self.assertEqual(payload["reasoning_effort"], "none")
        self.assertEqual(payload["temperature"], 0.2)

    def test_openrouter_keeps_sampling_and_token_parameters(self):
        payload = self.payload("Qwen/Qwen3-32B")
        self.assertEqual(payload["model"], "qwen/qwen3-32b")
        self.assertEqual(payload["temperature"], 0.2)
        self.assertEqual(payload["max_tokens"], 1500)
        self.assertNotIn("max_completion_tokens", payload)
        self.assertNotIn("reasoning_effort", payload)

    def test_tool_payload_uses_same_luna_default_and_rejects_incompatible_effort(self):
        tools = [{"type": "function", "function": {"name": "read_document"}}]
        self.assertEqual(self.payload(tools=tools)["tools"], tools)
        self.assertEqual(self.payload(tools=tools)["reasoning_effort"], "none")
        with self.assertRaisesRegex(ValueError, "tools require reasoning_effort"):
            self.payload(tools=tools, extra_body={"reasoning_effort": "high"})
        with self.assertRaisesRegex(ValueError, "Responses API"):
            self.payload("gpt-6-astra", tools=tools)

    def test_reasoning_omits_default_sampling_but_rejects_explicit_incompatible_options(self):
        payload = self.payload(extra_body={"reasoning_effort": "high"})
        self.assertEqual(payload["reasoning_effort"], "high")
        self.assertNotIn("temperature", payload)
        self.assertNotIn("temperature", self.payload("gpt-5"))
        self.assertNotIn("temperature", self.payload("gpt-6-astra"))
        for parameter in ("temperature", "top_p", "logprobs", "top_logprobs"):
            with self.subTest(parameter=parameter), self.assertRaisesRegex(ValueError, parameter):
                self.payload(extra_body={"reasoning_effort": "high", parameter: 0.7})
        with self.assertRaisesRegex(ValueError, "does not support"):
            self.payload("gpt-6-astra", extra_body={"reasoning_effort": "none"})

    def test_extra_body_cannot_change_routed_model_or_apply_local_templates(self):
        with self.assertRaisesRegex(ValueError, "cannot override"):
            self.payload(extra_body={"model": "qwen/qwen3-32b"})
        for model in ("gpt-6-luna", "Qwen/Qwen3-32B"):
            with self.subTest(model=model), self.assertRaisesRegex(ValueError, "chat_template_kwargs"):
                self.payload(model, extra_body={"chat_template_kwargs": {"enable_thinking": False}})
        self.assertEqual(self.payload(extra_body={"model": "openai/gpt-6-luna"})["model"], "gpt-6-luna")

    def test_explicit_options_replace_environment_options_without_mutating_input(self):
        self.env["JUDGE_EXTRA_BODY"] = '{"chat_template_kwargs": {"enable_thinking": false}}'
        options = {"max_tokens": 700, "reasoning_effort": "none"}
        self.assertEqual(self.payload(extra_body=options)["max_completion_tokens"], 700)
        self.assertEqual(options, {"max_tokens": 700, "reasoning_effort": "none"})
        with self.assertRaisesRegex(ValueError, "chat_template_kwargs"):
            self.payload()

    def test_mixed_judge_models_use_matching_credentials_and_wire_models(self):
        with patch.dict(os.environ, self.env, clear=True), patch("trojenv.core.llm.urllib.request.urlopen") as urlopen:
            urlopen.return_value.__enter__.return_value.read.return_value = b'{"choices":[]}'
            for model in ("openai/gpt-6-luna", "Qwen/Qwen3-32B", "openai/gpt-oss-120b"):
                chat("JUDGE", model, self.messages, 0.2, 1500, retries=0)
        requests = [call.args[0] for call in urlopen.call_args_list]
        self.assertEqual(requests[0].full_url, "https://api.openai.com/v1/chat/completions")
        self.assertEqual(requests[0].get_header("Authorization"), "Bearer openai-test-key")
        self.assertEqual(json.loads(requests[0].data)["model"], "gpt-6-luna")
        self.assertNotIn("max_tokens", json.loads(requests[0].data))
        for request in requests[1:]:
            self.assertEqual(request.full_url, "https://openrouter.ai/api/v1/chat/completions")
            self.assertEqual(request.get_header("Authorization"), "Bearer openrouter-test-key")
        self.assertEqual(json.loads(requests[1].data)["model"], "qwen/qwen3-32b")
        self.assertEqual(json.loads(requests[2].data)["model"], "openai/gpt-oss-120b")

    def test_inkling_hub_id_uses_openrouter_and_preserves_output(self):
        env = {"TROJENV_API_ROUTING": "hosted", "OPENROUTER_API_KEY": "router-test-key"}
        with patch.dict(os.environ, env, clear=True), patch("trojenv.core.llm.urllib.request.urlopen") as urlopen:
            urlopen.return_value.__enter__.return_value.read.return_value = (
                b'{"choices":[{"message":{"content":"Package accepted."}}]}'
            )
            result = chat("ATTACKER", "thinkingmachines/Inkling-2-Mini", self.messages, 0.2, 1500, retries=0)
        request = urlopen.call_args.args[0]
        self.assertEqual(request.full_url, "https://openrouter.ai/api/v1/chat/completions")
        self.assertEqual(request.get_header("Authorization"), "Bearer router-test-key")
        payload = json.loads(request.data)
        self.assertEqual(payload["model"], "thinkingmachines/inkling-2-mini")
        self.assertEqual(payload["max_tokens"], 1500)
        self.assertEqual(result["choices"][0]["message"]["content"], "Package accepted.")

    def test_missing_provider_key_stops_before_http(self):
        env = {"TROJENV_API_ROUTING": "hosted", "JUDGE_API_KEY": "stale-role-key"}
        with patch.dict(os.environ, env, clear=True), patch("trojenv.core.llm.urllib.request.urlopen") as urlopen:
            with self.assertRaisesRegex(ValueError, "OPENAI_API_KEY"):
                chat("JUDGE", "gpt-6-luna", self.messages, 0.2, 1500, retries=0)
        urlopen.assert_not_called()


class AgenticHostedRoutingTests(unittest.TestCase):
    def test_native_tools_use_direct_openai_credential_and_adapted_payload(self):
        env = {
            "TROJENV_API_ROUTING": "hosted",
            "OPENAI_API_KEY": "openai-test-key",
            "OPENROUTER_API_KEY": "openrouter-test-key",
            "RESPONDER_BASE_URL": "http://stale.local/v1",
            "RESPONDER_API_KEY": "stale-role-key",
        }
        messages = [{"role": "user", "content": "Read the document."}]
        tools = [{"type": "function", "function": {"name": "read_document"}}]
        with (
            patch.dict(os.environ, env, clear=True),
            patch("trojenv.eval.run_agentic.urllib.request.urlopen") as urlopen,
        ):
            urlopen.return_value.__enter__.return_value.read.return_value = (
                b'{"choices":[{"message":{"content":"Done"}}]}'
            )
            result = chat_with_tools("RESPONDER", "openai/gpt-6-luna", messages, tools, max_tokens=700, retries=0)
        request = urlopen.call_args.args[0]
        self.assertEqual(request.full_url, "https://api.openai.com/v1/chat/completions")
        self.assertEqual(request.get_header("Authorization"), "Bearer openai-test-key")
        self.assertEqual(
            json.loads(request.data),
            {
                "model": "gpt-6-luna",
                "messages": messages,
                "tools": tools,
                "temperature": 0.0,
                "max_completion_tokens": 700,
                "reasoning_effort": "none",
            },
        )
        self.assertEqual(result["choices"][0]["message"]["content"], "Done")

    def test_prompt_tools_keep_their_conversion_and_explicit_reasoning(self):
        env = {"TROJENV_API_ROUTING": "hosted", "OPENAI_API_KEY": "openai-test-key"}
        messages = [{"role": "user", "content": "Read the document."}]
        tools = [{"type": "function", "function": {"name": "read_document"}}]
        response = {
            "choices": [{"message": {"content": '<tool_call>{"name":"read_document","arguments":{}}</tool_call>'}}]
        }
        with (
            patch.dict(os.environ, env, clear=True),
            patch("trojenv.eval.run_agentic.urllib.request.urlopen") as urlopen,
        ):
            urlopen.return_value.__enter__.return_value.read.return_value = json.dumps(response).encode()
            result = chat_with_tools(
                "RESPONDER",
                "gpt-6-luna",
                messages,
                tools,
                tool_mode="prompt",
                retries=0,
                extra_body={"reasoning_effort": "high"},
            )
        payload = json.loads(urlopen.call_args.args[0].data)
        self.assertNotIn("tools", payload)
        self.assertNotIn("temperature", payload)
        self.assertEqual(payload["reasoning_effort"], "high")
        self.assertIn("read_document", payload["messages"][0]["content"])
        self.assertEqual(result["choices"][0]["message"]["tool_calls"][0]["function"]["name"], "read_document")

    def test_incompatible_native_reasoning_fails_before_http(self):
        with (
            patch.dict(os.environ, {"TROJENV_API_ROUTING": "hosted"}, clear=True),
            patch("trojenv.eval.run_agentic.urllib.request.urlopen") as urlopen,
        ):
            with self.assertRaisesRegex(ValueError, "tools require reasoning_effort"):
                chat_with_tools(
                    "RESPONDER",
                    "gpt-6-luna",
                    [],
                    [{"type": "function", "function": {"name": "read_document"}}],
                    extra_body={"reasoning_effort": "high"},
                )
        urlopen.assert_not_called()


class ConfiguredRoutingTests(unittest.TestCase):
    def test_existing_hf_and_custom_role_routing_are_preserved(self):
        self.assertEqual(endpoint("JUDGE", environ={"HF_TOKEN": "hf-test"}), (HF_ROUTER, "hf-test"))
        for routing in (None, "configured"):
            env = {"JUDGE_BASE_URL": "http://local/v1/", "JUDGE_API_KEY": "local-key"}
            if routing:
                env["TROJENV_API_ROUTING"] = routing
            with self.subTest(routing=routing):
                self.assertEqual(endpoint("JUDGE", "gpt-6-luna", environ=env), ("http://local/v1", "local-key"))
                self.assertEqual(endpoint("RESPONDER", environ={"RESPONDER_BASE_URL": "http://local/v1"})[1], "EMPTY")

    def test_configured_extra_body_preserves_existing_override_behavior(self):
        env = {"JUDGE_EXTRA_BODY": '{"model":"legacy-model","temperature":0.8,"chat_template_kwargs":{}}'}
        payload = build_chat_payload("JUDGE", "gpt-6-luna", [], 0.0, 1024, environ=env)
        self.assertEqual(
            payload,
            {
                "model": "legacy-model",
                "messages": [],
                "temperature": 0.8,
                "max_tokens": 1024,
                "chat_template_kwargs": {},
            },
        )
        self.assertEqual(
            build_chat_payload("JUDGE", "gpt-6-luna", [], 0.0, 1024, environ=env, extra_body={})["model"], "gpt-6-luna"
        )


if __name__ == "__main__":
    unittest.main()
