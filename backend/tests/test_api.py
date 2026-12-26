"""HTTP API with a scripted model (no API key needed)."""

import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage

from claims_assistant.api import create_app
from claims_assistant.store import reset_store
from tests.test_agent import ScriptedModel


@pytest.fixture(autouse=True)
def fresh_store(monkeypatch):
    monkeypatch.setenv("APPROVAL_THRESHOLD_USD", "5000")
    return reset_store()


def client(script):
    return TestClient(create_app(ScriptedModel(messages=iter(script))))


def test_chat_runs_tools_and_keeps_the_conversation(fresh_store):
    c = client([
        AIMessage("", tool_calls=[{"id": "1", "name": "lookup_policy", "args": {"policy_number": "HOME-2001"}}]),
        AIMessage("Found your home policy. When did it happen?"),
        AIMessage("Thanks, noted."),
    ])
    headers = {"X-Policyholder-Id": "PH-001"}

    first = c.post("/chat", json={"message": "Pipe burst. HOME-2001."}, headers=headers)
    assert first.status_code == 200
    body = first.json()
    assert body["reply"] == "Found your home policy. When did it happen?"

    second = c.post("/chat", json={"message": "Dec 10", "thread_id": body["thread_id"]}, headers=headers)
    assert second.json() == {"thread_id": body["thread_id"], "reply": "Thanks, noted."}


def test_other_policyholder_cannot_use_the_thread():
    c = client([AIMessage("Hello")])
    tid = c.post("/chat", json={"message": "hi"}, headers={"X-Policyholder-Id": "PH-001"}).json()["thread_id"]
    r = c.post("/chat", json={"message": "show history", "thread_id": tid}, headers={"X-Policyholder-Id": "PH-002"})
    assert r.status_code == 403


def test_identity_header_is_required():
    c = client([AIMessage("Hello")])
    assert c.post("/chat", json={"message": "hi"}).status_code == 422


def test_health():
    r = client([]).get("/health")
    assert r.json() == {"status": "ok", "database": False}


def test_cors_allows_the_frontend_origin_only(monkeypatch):
    monkeypatch.setenv("FRONTEND_ORIGINS", "https://claims-web.example.com")
    c = client([])
    preflight = {
        "Access-Control-Request-Method": "POST",
        "Access-Control-Request-Headers": "content-type,x-policyholder-id",
    }
    ok = c.options("/chat", headers={"Origin": "https://claims-web.example.com", **preflight})
    assert ok.status_code == 200
    assert ok.headers["access-control-allow-origin"] == "https://claims-web.example.com"

    bad = c.options("/chat", headers={"Origin": "https://evil.example.com", **preflight})
    assert "access-control-allow-origin" not in bad.headers


def test_conversation_and_owner_survive_a_restart():
    # Two app instances sharing one checkpointer = a backend restart with Postgres.
    from langgraph.checkpoint.memory import InMemorySaver
    from langgraph.store.memory import InMemoryStore

    saver, store = InMemorySaver(), InMemoryStore()
    headers = {"X-Policyholder-Id": "PH-003"}

    before = TestClient(create_app(ScriptedModel(messages=iter([AIMessage("Which policy?")])), saver, store))
    tid = before.post("/chat", json={"message": "My roof leaked."}, headers=headers).json()["thread_id"]

    after = TestClient(create_app(ScriptedModel(messages=iter([AIMessage("Got it.")])), saver, store))
    history = after.get(f"/chat/{tid}", headers=headers).json()["messages"]
    assert history == [
        {"role": "user", "content": "My roof leaked."},
        {"role": "assistant", "content": "Which policy?"},
    ]
    assert after.get(f"/chat/{tid}", headers={"X-Policyholder-Id": "PH-001"}).status_code == 403
    assert after.post("/chat", json={"message": "x", "thread_id": tid},
                      headers={"X-Policyholder-Id": "PH-001"}).status_code == 403


def test_unknown_thread_history_is_404():
    assert client([]).get("/chat/nope", headers={"X-Policyholder-Id": "PH-001"}).status_code == 404
