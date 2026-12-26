"""HTTP API for the claims assistant. The chat page lives in /frontend.

    uvicorn claims_assistant.api:app --reload

Endpoints:
    POST /chat               send one message, get the agent's reply
    GET  /chat/{thread_id}   messages so far in a conversation (to redraw the page)
    GET  /records            claims and escalations created so far (demo only)
    GET  /health             for Render's health check

Identity: in production the policyholder id comes from your login system
(a session cookie or JWT). This demo takes it from the X-Policyholder-Id
header so you can switch between policyholders. Either way it is set by the
server, never by the model (see agent.ClaimState).

Persistence: with DATABASE_URL set, conversations (checkpointer) and saved
preferences (store) live in Neon Postgres and survive restarts. Without it,
everything is in memory.
"""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import FastAPI, Header, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, HumanMessage
from pydantic import BaseModel, Field

from claims_assistant.agent import build_graph
from claims_assistant.config import get_database_url, get_frontend_origins
from claims_assistant.store import get_store


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=4000)
    thread_id: str | None = Field(
        default=None, description="Omit to start a new conversation; send back the returned id to continue it."
    )


class ChatResponse(BaseModel):
    thread_id: str
    reply: str


class ChatMessage(BaseModel):
    role: str  # "user" | "assistant"
    content: str


class ChatHistory(BaseModel):
    thread_id: str
    messages: list[ChatMessage]


POLICYHOLDER_HEADER = Header(description="Authenticated policyholder (demo: PH-001, PH-002, PH-003)")


def create_app(
    llm: BaseChatModel | None = None,
    checkpointer: Any | None = None,
    store: Any | None = None,
) -> FastAPI:
    """Build the API. Tests pass a scripted model; by default it uses GLM and,
    if DATABASE_URL is set, Neon for memory."""
    if llm is None:
        from claims_assistant.llm import get_llm

        llm = get_llm()
    if checkpointer is None or store is None:
        from claims_assistant.db import make_persistence

        default_checkpointer, default_store = make_persistence()
        checkpointer = default_checkpointer if checkpointer is None else checkpointer
        store = default_store if store is None else store

    graph = build_graph(llm, checkpointer=checkpointer, store=store)

    app = FastAPI(title="Claims Assistant API")
    app.add_middleware(
        CORSMiddleware,
        allow_origins=get_frontend_origins(),
        allow_methods=["GET", "POST"],
        allow_headers=["Content-Type", "X-Policyholder-Id"],
    )

    def config_for(thread_id: str) -> dict:
        return {"configurable": {"thread_id": thread_id}}

    def check_owner(thread_id: str, policyholder_id: str) -> bool:
        """True if the thread exists. 403 if it belongs to someone else.

        The owner is read from the saved conversation state, so the check
        still works after a restart.
        """
        values = graph.get_state(config_for(thread_id)).values
        owner = values.get("policyholder_id") if values else None
        if owner is not None and owner != policyholder_id:
            raise HTTPException(status_code=403, detail="This conversation belongs to another policyholder.")
        return owner is not None

    @app.get("/", include_in_schema=False)
    def root() -> dict:
        return {"service": "claims-assistant-api", "docs": "/docs"}

    @app.get("/health")
    def health() -> dict:
        return {"status": "ok", "database": bool(get_database_url())}

    @app.post("/chat", response_model=ChatResponse)
    def chat(req: ChatRequest, x_policyholder_id: str = POLICYHOLDER_HEADER) -> ChatResponse:
        thread_id = req.thread_id or str(uuid.uuid4())
        check_owner(thread_id, x_policyholder_id)

        result = graph.invoke(
            {"messages": [HumanMessage(req.message)], "policyholder_id": x_policyholder_id},
            config_for(thread_id),
        )
        last = result["messages"][-1]
        reply = last.content if isinstance(last, AIMessage) else ""
        return ChatResponse(thread_id=thread_id, reply=str(reply))

    @app.get("/chat/{thread_id}", response_model=ChatHistory)
    def history(thread_id: str, x_policyholder_id: str = POLICYHOLDER_HEADER) -> ChatHistory:
        if not check_owner(thread_id, x_policyholder_id):
            raise HTTPException(status_code=404, detail="No conversation with that id.")
        messages = []
        for m in graph.get_state(config_for(thread_id)).values.get("messages", []):
            # Show only what the people saw: user text and the agent's text replies.
            if isinstance(m, HumanMessage):
                messages.append(ChatMessage(role="user", content=str(m.content)))
            elif isinstance(m, AIMessage) and m.content:
                messages.append(ChatMessage(role="assistant", content=str(m.content)))
        return ChatHistory(thread_id=thread_id, messages=messages)

    @app.get("/records")
    def records() -> dict:
        """Demo only: shows what the agent created. A real system would not expose this."""
        repo = get_store()
        return {"claims": repo.list_claims(), "escalations": repo.list_escalations()}

    return app


def __getattr__(name: str):
    # Build the real app lazily so importing this module (e.g. in tests)
    # doesn't need GLM settings. uvicorn's "claims_assistant.api:app" triggers this.
    if name == "app":
        globals()["app"] = create_app()
        return globals()["app"]
    raise AttributeError(name)
