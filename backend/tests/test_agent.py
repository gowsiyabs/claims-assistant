"""End-to-end graph run with a scripted model (no API key needed)."""

import json

import pytest
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from claims_assistant.agent import build_graph
from claims_assistant.store import reset_store


class ScriptedModel(GenericFakeChatModel):
    """Returns pre-written AI messages in order; ignores bound tools."""

    def bind_tools(self, tools, **kwargs):
        return self


@pytest.fixture(autouse=True)
def fresh_store(monkeypatch):
    monkeypatch.setenv("APPROVAL_THRESHOLD_USD", "5000")
    return reset_store()


def run(script, policyholder_id="PH-001"):
    app = build_graph(ScriptedModel(messages=iter(script)))
    return app.invoke(
        {"messages": [HumanMessage("A storm broke my window and soaked the carpet.")],
         "policyholder_id": policyholder_id}
    )


def test_tool_loop_files_claim_and_uses_session_identity(fresh_store):
    script = [
        AIMessage("", tool_calls=[{"id": "1", "name": "lookup_policy",
                                   "args": {"policy_number": "HOME-2001"}}]),
        AIMessage("", tool_calls=[{"id": "2", "name": "create_draft_claim", "args": {
            "policy_number": "HOME-2001", "loss_date": "2026-12-14", "loss_type": "wind_hail",
            "location": "12 Elm St", "description": "Storm broke a window; carpet soaked.",
            "estimated_loss_usd": 7800, "contact_phone": "555-123-4567",
            "injuries_or_third_party": False}}]),
        AIMessage("Your claim reference is CLM-000001. An adjuster will contact you."),
    ]
    result = run(script)

    tool_msgs = [m for m in result["messages"] if isinstance(m, ToolMessage)]
    assert json.loads(tool_msgs[0].content)["found"] is True
    created = json.loads(tool_msgs[1].content)
    assert created["status"] == "pending_adjuster_review"  # $7,800 > $5,000
    assert fresh_store.claims["CLM-000001"]["policyholder_id"] == "PH-001"
    assert result["messages"][-1].content.startswith("Your claim reference")


def test_model_supplied_policyholder_id_is_ignored(fresh_store):
    # The model tries to act as PH-001 while the session is PH-002.
    script = [
        AIMessage("", tool_calls=[{"id": "1", "name": "lookup_policy",
                                   "args": {"policy_number": "HOME-2001", "policyholder_id": "PH-001"}}]),
        AIMessage("I couldn't find that policy."),
    ]
    result = run(script, policyholder_id="PH-002")
    tool_msg = next(m for m in result["messages"] if isinstance(m, ToolMessage))
    assert json.loads(tool_msg.content)["found"] is False
