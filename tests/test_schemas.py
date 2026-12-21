from app.schemas import AskRequest, AskResponse, Intent

import pytest
from pydantic import ValidationError


def test_intent_defaults_and_parsing_from_llm_style_json():
    intent = Intent.model_validate(
        {
            "measure": "revenue",
            "group_by": ["country"],
            "period": {"kind": "last_month"},
            "filters": [{"field": "country", "value": "Germany"}],
        }
    )
    assert intent.request_kind == "data_question"
    assert intent.ambiguous is False and intent.needs_free_form is False
    assert intent.period.kind == "last_month"
    assert Intent().measure is None


def test_intent_rejects_unknown_measure():
    with pytest.raises(ValidationError):
        Intent.model_validate({"measure": "profit"})


def test_ask_request_bounds():
    AskRequest(question="What was revenue last month?")
    with pytest.raises(ValidationError):
        AskRequest(question="")
    with pytest.raises(ValidationError):
        AskRequest(question="x" * 501)


def test_ask_response_round_trips_as_json():
    r = AskResponse(status="clarify", question="How are sales doing?", clarifying_question="Which period?")
    assert AskResponse.model_validate_json(r.model_dump_json()) == r
    assert r.rows == [] and r.columns == []
