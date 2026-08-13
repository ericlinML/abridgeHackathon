from types import SimpleNamespace

from src.verification_runner import ExtractedFields, _extract


class FakeResponses:
    def __init__(self, parsed):
        self.parsed = parsed
        self.kwargs = None

    def parse(self, **kwargs):
        self.kwargs = kwargs
        return SimpleNamespace(output_parsed=self.parsed)


def test_extract_uses_openai_structured_output():
    parsed = ExtractedFields(
        accepting_new_patients="yes",
        intake_hours="weekdays",
        va_community_care="accepted",
    )
    responses = FakeResponses(parsed)
    client = SimpleNamespace(responses=responses)

    fields, method = _extract(client, "Synthetic transcript", {})

    assert method == "llm"
    assert fields == parsed.model_dump()
    assert responses.kwargs["model"] == "gpt-5.6-sol"
    assert responses.kwargs["reasoning"] == {"effort": "high"}
    assert responses.kwargs["text_format"] is ExtractedFields
    assert responses.kwargs["store"] is False


def test_extract_falls_back_when_openai_is_unavailable():
    fallback = {"accepting_new_patients": "unknown"}

    assert _extract(None, "Synthetic transcript", fallback) == (fallback, "fallback")
