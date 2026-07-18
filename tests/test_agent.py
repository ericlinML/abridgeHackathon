import json
from types import SimpleNamespace

from src import agent


class FakeResponses:
    def __init__(self, responses):
        self._responses = iter(responses)
        self.calls = []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        return next(self._responses)


def test_get_client_uses_openai_api_key(monkeypatch):
    sentinel = object()
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.setattr(agent, "OpenAI", lambda: sentinel)

    assert agent.get_client() is None

    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    assert agent.get_client() is sentinel


def test_chat_turn_executes_openai_function_call(monkeypatch):
    tool_call = SimpleNamespace(
        type="function_call",
        name="search_resources",
        arguments=json.dumps(
            {"service_category": "MOUD", "city": "", "insurance": ""}
        ),
        call_id="call_123",
    )
    responses = FakeResponses(
        [
            SimpleNamespace(output=[tool_call], output_text=""),
            SimpleNamespace(output=[], output_text="7 resources found."),
        ]
    )
    client = SimpleNamespace(responses=responses)
    tool_result = json.dumps({"count": 7})
    monkeypatch.setitem(
        agent.TOOL_FUNCTIONS,
        "search_resources",
        lambda **kwargs: tool_result,
    )
    narrated = []

    reply = agent.chat_turn(
        client,
        [{"role": "user", "content": "Find MOUD resources."}],
        lambda name, arguments: narrated.append((name, arguments)),
    )

    assert reply == "7 resources found."
    assert narrated == [
        (
            "search_resources",
            {"service_category": "MOUD", "city": "", "insurance": ""},
        )
    ]
    assert len(responses.calls) == 2
    assert responses.calls[0]["model"] == "gpt-5.6-sol"
    assert responses.calls[0]["store"] is False
    assert responses.calls[1]["input"][-1] == {
        "type": "function_call_output",
        "call_id": "call_123",
        "output": tool_result,
    }
