import json
import unittest
from unittest.mock import patch

from pydantic import BaseModel
from pydantic_ai import Agent

from alice_agent.ollama import OllamaProvider
from alice_agent.providers import ModelRequest, ModelResponse, ModelToolCall


class FakeHTTPResponse:
    def __init__(self, payload):
        self.payload = json.dumps(payload).encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self):
        return self.payload


class OllamaProviderTests(unittest.TestCase):
    @patch("alice_agent.ollama.urlopen")
    def test_sends_stateless_chat_request(self, urlopen):
        urlopen.return_value = FakeHTTPResponse({
            "model": "test-model",
            "message": {"role": "assistant", "content": '{"result": "ok"}'},
            "done": True,
            "eval_count": 12,
            "done_reason": "stop",
        })
        provider = OllamaProvider(
            "test-model",
            base_url="http://localhost:11434/",
            timeout=30,
            options={"temperature": 0, "num_ctx": 8192},
            keep_alive="5m",
        )
        request = ModelRequest("Only this system prompt", "Only this user prompt", "json")
        response = provider.generate(request)

        self.assertEqual(response.content, '{"result": "ok"}')
        self.assertEqual(dict(response.metadata)["eval_count"], "12")
        self.assertEqual(dict(response.metadata)["done_reason"], "stop")
        args, kwargs = urlopen.call_args
        self.assertEqual(args[0].full_url, "http://localhost:11434/api/chat")
        self.assertEqual(kwargs["timeout"], 30)
        payload = json.loads(args[0].data)
        self.assertEqual(payload["model"], "test-model")
        self.assertEqual(payload["messages"], [
            {"role": "system", "content": "Only this system prompt"},
            {"role": "user", "content": "Only this user prompt"},
        ])
        self.assertEqual(payload["format"], "json")
        self.assertFalse(payload["stream"])
        self.assertTrue(payload["think"])
        self.assertNotIn("context", payload)

    @patch("alice_agent.ollama.urlopen")
    def test_request_options_override_provider_defaults(self, urlopen):
        urlopen.return_value = FakeHTTPResponse({
            "message": {"role": "assistant", "content": "ok"}
        })
        provider = OllamaProvider("test-model", options={"temperature": 0, "num_ctx": 8192})
        provider.generate(ModelRequest(
            "system", "prompt", "json", options={"repeat_penalty": 1.1}
        ))
        payload = json.loads(urlopen.call_args.args[0].data)
        self.assertEqual(payload["options"], {
            "temperature": 0, "num_ctx": 8192, "repeat_penalty": 1.1
        })

    @patch("alice_agent.ollama.urlopen")
    def test_sends_json_schema_for_structured_output(self, urlopen):
        urlopen.return_value = FakeHTTPResponse({
            "message": {"role": "assistant", "content": '{"accepted": true, "reason": "ok"}'}
        })
        schema = {
            "type": "object",
            "properties": {"accepted": {"type": "boolean"}},
            "required": ["accepted"],
        }
        provider = OllamaProvider("test-model")
        provider.generate(ModelRequest("system", "prompt", schema))
        payload = json.loads(urlopen.call_args.args[0].data)
        self.assertEqual(payload["format"], schema)

    @patch("alice_agent.ollama.urlopen")
    def test_text_request_does_not_force_json_format(self, urlopen):
        urlopen.return_value = FakeHTTPResponse({
            "message": {"role": "assistant", "content": "hello"}
        })
        provider = OllamaProvider("test-model")
        provider.generate(ModelRequest("system", "prompt"))
        payload = json.loads(urlopen.call_args.args[0].data)
        self.assertNotIn("format", payload)

    @patch("alice_agent.ollama.urlopen")
    def test_passes_messages_tools_and_parses_native_tool_calls(self, urlopen):
        urlopen.return_value = FakeHTTPResponse({
            "model": "test-model",
            "message": {
                "role": "assistant",
                "content": "",
                "tool_calls": [{
                    "id": "call-1",
                    "function": {
                        "name": "probe_tool",
                        "arguments": {"value": "hello"},
                    },
                }],
            },
            "done": True,
        })
        messages = (
            {"role": "system", "content": "system"},
            {"role": "user", "content": "call tool"},
        )
        tools = ({
            "type": "function",
            "function": {
                "name": "probe_tool",
                "description": "Probe",
                "parameters": {"type": "object", "properties": {"value": {"type": "string"}}},
            },
        },)
        response = OllamaProvider("test-model").generate(ModelRequest(
            "system", "prompt", messages=messages, tools=tools
        ))
        payload = json.loads(urlopen.call_args.args[0].data)
        self.assertEqual(payload["messages"], list(messages))
        self.assertEqual(payload["tools"], list(tools))
        self.assertEqual(len(response.tool_calls), 1)
        self.assertEqual(response.tool_calls[0].name, "probe_tool")
        self.assertEqual(response.tool_calls[0].arguments, {"value": "hello"})
        self.assertEqual(response.tool_calls[0].call_id, "call-1")

    def test_rejects_invalid_configuration_and_format(self):
        with self.assertRaises(ValueError):
            OllamaProvider("")
        with self.assertRaises(ValueError):
            OllamaProvider("model", timeout=0)
        provider = OllamaProvider("model")
        with self.assertRaises(ValueError):
            provider.generate(ModelRequest("system", "prompt", "xml"))

    @patch("alice_agent.ollama.urlopen")
    def test_rejects_malformed_server_response(self, urlopen):
        urlopen.return_value = FakeHTTPResponse({"done": True})
        with self.assertRaises(RuntimeError):
            OllamaProvider("model").generate(ModelRequest("system", "prompt"))


class PydanticAINativeAdapterTests(unittest.TestCase):
    def test_agent_tool_loop_uses_native_chat_messages_and_structured_output(self):
        provider = OllamaProvider("test-model")
        responses = [
            ModelResponse("", tool_calls=(
                ModelToolCall("echo", {"value": "native"}, "call-1"),
            )),
            ModelResponse("", tool_calls=(
                ModelToolCall("final_result", {"answer": "done"}, "call-2"),
            )),
        ]
        requests = []

        def fake_generate(request):
            requests.append(request)
            return responses.pop(0)

        provider.generate = fake_generate

        class Answer(BaseModel):
            answer: str

        agent = Agent(provider.agent_model, output_type=Answer)
        calls = []

        def echo(value: str) -> str:
            calls.append(value)
            return value

        agent.tool_plain(echo)
        result = agent.run_sync("Call echo with the value native, then answer.")

        self.assertEqual(result.output.answer, "done")
        self.assertEqual(calls, ["native"])
        self.assertEqual(len(requests), 2)
        # PydanticAI 2.77 uses an output tool when regular tools are present.
        # Ollama receives both tools; response_format therefore remains text.
        self.assertEqual(requests[0].response_format, "text")
        tools = {
            item["function"]["name"]: item["function"]
            for item in requests[0].tools
        }
        self.assertIn("echo", tools)
        self.assertEqual(tools["final_result"]["parameters"]["properties"]["answer"]["type"], "string")
        self.assertEqual(requests[1].messages[-1]["role"], "tool")
        self.assertEqual(requests[1].messages[-1]["tool_name"], "echo")



if __name__ == "__main__":
    unittest.main()
