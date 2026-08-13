import json
from contextlib import contextmanager
from datetime import datetime
from types import SimpleNamespace

from src import agent
from src.models import Resource, VerificationEvent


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
    assert responses.calls[0]["reasoning"] == {"effort": "high"}
    assert responses.calls[0]["store"] is False
    assert responses.calls[1]["input"][-1] == {
        "type": "function_call_output",
        "call_id": "call_123",
        "output": tool_result,
    }


def test_search_reports_scoped_panel_and_capacity_with_disclaimers(monkeypatch):
    resource = Resource(
        id=42,
        name="Serenity Recovery",
        category="residential",
        address="123 Main Street",
        city="San Jose",
        postal_code="95112",
        phone="4082001000",
        services=["residential"],
        insurance=["Drug Medi-Cal"],
    )
    events = [
        VerificationEvent(
            resource_id=42,
            field="medi_cal_panel_status",
            value="accepting",
            method="directory_import",
            source="County directory",
            source_url="https://files.santaclaracounty.gov/directory.pdf",
            observed_at=datetime(2026, 6, 15),
            created_at=datetime(2026, 7, 1),
        ),
        VerificationEvent(
            resource_id=42,
            field="available_capacity",
            value="4",
            method="capacity_dashboard_import",
            source="County dashboard",
            source_url="https://app.powerbigov.us/view?r=fixture",
            observed_at=datetime(2026, 7, 18),
            created_at=datetime(2026, 7, 19),
        ),
    ]

    @contextmanager
    def fake_session():
        yield object()

    monkeypatch.setattr(agent, "get_session", fake_session)
    monkeypatch.setattr(agent, "fetch_pairs", lambda session: [(resource, events)])

    result = agent.run_search("residential")
    record = result["resources"][0]

    assert record["accepting_new_patients"] is None
    assert record["drug_medi_cal_panel_status"] == "accepting"
    assert record["panel_status_as_of"] == "2026-06-15"
    assert record["reported_available_capacity"] == "4"
    assert record["capacity_as_of"] == "2026-07-18"
    assert "does not confirm admission" in record["capacity_disclaimer"]
    assert record["state"] == "CA"
    assert record["verification_state"] == "unknown"
