"""The writing rules of the customer's guide, as the AI and the no-AI fallback apply them."""

import json

import httpx
import pytest
import respx

from app.research.analysis.ai_service import LENGTH_WORDS, PITCH_SYSTEM, AIService
from app.research.analysis.heuristic import template_pitch
from app.services.pitch import LENGTHS, render, variables

URL = "https://api.deepseek.com/chat/completions"
DRAFT = {k: "نص" for k in (
    "short_intro", "email_subject", "email_body", "whatsapp_message", "follow_up", "proposal_summary"
)}


def test_every_length_has_a_word_range_within_50_to_125():
    assert set(LENGTH_WORDS) == set(LENGTHS)
    assert all(50 <= low < high <= 125 for low, high in LENGTH_WORDS.values())


@pytest.mark.parametrize("length", LENGTHS)
async def test_the_ai_is_given_the_word_range_and_the_rules(monkeypatch, length):
    from app.core.config import get_settings

    monkeypatch.setattr(get_settings(), "ai_provider", "deepseek")
    reply = {
        "choices": [{"message": {"role": "assistant", "content": json.dumps(DRAFT)}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 1, "completion_tokens": 1},
    }
    with respx.mock(assert_all_called=True) as mock:
        route = mock.post(URL).mock(return_value=httpx.Response(200, json=reply))
        await AIService({"deepseek": {"api_key": "sk-test"}}).generate_pitch(
            context={"company": "Smile"}, language="ar", tone="professional", length=length, sender="Ahmed",
        )
    system, user = (m["content"] for m in json.loads(route.calls[0].request.content)["messages"])
    low, high = LENGTH_WORDS[length]
    assert f"Length: {length} ({low}-{high} words in email_body)" in user
    assert "Identify the sender as Ahmed." in system
    assert "3 to 6 words" in system and "exactly one request" in system and "No links" in system


def test_the_prompt_keeps_literal_variables_after_formatting():
    text = PITCH_SYSTEM.format(sender="Ahmed")
    assert "{{variables}}" in text and "{sender}" not in text


@pytest.mark.parametrize(("language", "country"), [("ar", "EG"), ("ar", "SA"), ("en", "SA")])
@pytest.mark.parametrize("observations", [[], ["Bookings are taken by phone only"]])
def test_the_fallback_email_follows_the_guide(language, country, observations):
    context = {"company": "Smile", "service_name": "CRM", "country": country, "observations": observations}
    draft = template_pitch(context, language)
    body, subject = draft["email_body"], draft["email_subject"]
    assert "إلغاء" in body or "unsubscribe" in body
    assert 50 <= len(body.rsplit("\n\n", 1)[0].split()) <= 125  # without the opt-out line
    assert 3 <= len(subject.split()) <= 6
    assert body.count("?") + body.count("؟") == 1
    assert "http" not in body and not any(ch.isdigit() for ch in body + subject)
    assert "مشابهة" not in body and "similar" not in body  # no claim about other clients
    assert "إحنا" not in body


def test_a_greeting_reads_well_when_the_decision_maker_is_unknown():
    values = variables({"company": "سمايل", "service_name": "تصميم المواقع"}, "أحمد")
    assert render("السلام عليكم {{decision_maker_name}}،\n\nهل {{service}} ضمن أولوياتكم؟", values) == (
        "السلام عليكم،\n\nهل تصميم المواقع ضمن أولوياتكم؟"
    )
