from pathlib import Path
from types import SimpleNamespace

import pytest

pytest.importorskip("anthropic")

from tendermatch.assess import Assessment, assess
from tendermatch.matching import match_notices
from tendermatch.profile import Profile
from tendermatch.sources import jsonfile

SAMPLE = Path(__file__).resolve().parent.parent / "examples" / "sample_notices.json"


class FakeMessages:
    def __init__(self, result):
        self.result, self.kwargs = result, None

    def parse(self, **kwargs):
        self.kwargs = kwargs
        return self.result


def _client(result):
    messages = FakeMessages(result)
    return SimpleNamespace(beta=SimpleNamespace(messages=messages)), messages


def _match():
    profile = Profile.load("health-tech-ai")
    return match_notices(jsonfile.load(SAMPLE), profile)[0], profile


def test_assess_sends_notice_and_returns_parsed_output():
    parsed = Assessment(summary="s", fit_score=80, verdict="review", reasons=[], requirements=[],
                        risks=[], questions_for_buyer=[])
    client, messages = _client(SimpleNamespace(stop_reason="end_turn", parsed_output=parsed))
    match, profile = _match()
    assert assess(match, profile, client=client) is parsed
    assert messages.kwargs["output_format"] is Assessment
    assert messages.kwargs["model"] == "claude-opus-5-5"
    assert "sepsis" in messages.kwargs["messages"][0]["content"]


def test_assess_raises_on_refusal():
    client, _ = _client(SimpleNamespace(stop_reason="refusal", parsed_output=None))
    match, profile = _match()
    with pytest.raises(RuntimeError):
        assess(match, profile, client=client)
