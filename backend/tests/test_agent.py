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


class RecordingModel(ScriptedModel):
    """ScriptedModel that also records the messages (incl. system prompt) it was sent."""

    seen: list = []

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        self.seen.append(messages)
        return super()._generate(messages, stop=stop, run_manager=run_manager, **kwargs)


def test_saved_preference_is_remembered_in_a_new_thread():
    from langgraph.checkpoint.memory import InMemorySaver
    from langgraph.store.memory import InMemoryStore

    saver, store = InMemorySaver(), InMemoryStore()
    model = RecordingModel(messages=iter([
        # Thread 1: Dana states her preference; the model saves it.
        AIMessage("", tool_calls=[{"id": "1", "name": "save_preference",
                                   "args": {"key": "contact_method", "value": "email"}}]),
        AIMessage("Noted, we'll email you."),
        # Thread 2: a brand-new conversation.
        AIMessage("Hi Dana, I'll keep using email."),
    ]))
    app = build_graph(model, checkpointer=saver, store=store)

    app.invoke({"messages": [HumanMessage("Please contact me by email.")], "policyholder_id": "PH-003"},
               {"configurable": {"thread_id": "t1"}})
    assert store.get(("users", "PH-003"), "contact_method").value == {"value": "email"}

    app.invoke({"messages": [HumanMessage("Hi again")], "policyholder_id": "PH-003"},
               {"configurable": {"thread_id": "t2"}})
    system_prompt = model.seen[-1][0].content
    assert "contact_method: email" in system_prompt
    assert len(model.seen[-1]) == 2  # system + "Hi again": no history from thread 1


def test_preferences_are_per_policyholder():
    from langgraph.store.memory import InMemoryStore

    store = InMemoryStore()
    store.put(("users", "PH-003"), "contact_method", {"value": "email"})
    model = RecordingModel(messages=iter([AIMessage("Hello")]))
    build_graph(model, store=store).invoke(
        {"messages": [HumanMessage("hi")], "policyholder_id": "PH-001"}
    )
    assert "contact_method" not in model.seen[-1][0].content
