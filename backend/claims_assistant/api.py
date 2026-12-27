"""HTTP API for the claims assistant. The chat page lives in /frontend.

    uvicorn claims_assistant.api:app --reload

Endpoints:
    POST /auth/register, /auth/login, /auth/forgot-password/questions, /auth/reset-password
    GET  /auth/security-questions, /me     (see auth.py)
    POST /chat               send one message, get the agent's reply
    GET  /chat/{thread_id}   messages so far in a conversation (to redraw the page)
    GET  /records            the signed-in policyholder's claims and escalations
    GET  /health             for Render's health check

Identity: every chat call needs `Authorization: Bearer <token>` from
/auth/login. The policyholder id is read from that token on the server and
put into the graph state; it never comes from the browser or the model (see
agent.ClaimState).

Persistence: with DATABASE_URL set, conversations (checkpointer) and saved
preferences (store) live in Neon Postgres and survive restarts. Without it,
everything is in memory.
"""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, HumanMessage
from pydantic import BaseModel, Field
from slowapi import Limiter
from slowapi.errors import RateLimitExceeded
from slowapi.util import get_remote_address

from claims_assistant.agent import build_graph
from claims_assistant.auth import Auth, seed_demo_users
from claims_assistant.config import get_database_url, get_frontend_origins, get_jwt_secret, get_token_minutes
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
    auth = Auth(get_jwt_secret(), get_token_minutes())
    _seed_demo_users_in_memory()

    app = FastAPI(title="Claims Assistant API")
    app.add_middleware(
        CORSMiddleware,
        allow_origins=get_frontend_origins(),
        allow_methods=["GET", "POST"],
        allow_headers=["Content-Type", "Authorization"],
    )

    # Attempt limits per IP for the auth routes. One limiter per app, so
    # each test starts with fresh counts. On Render, uvicorn's --proxy-headers
    # makes the client IP the real one, not Render's proxy.
    limiter = Limiter(key_func=get_remote_address)
    app.state.limiter = limiter

    @app.exception_handler(RateLimitExceeded)
    def too_many_requests(request: Request, exc: RateLimitExceeded) -> JSONResponse:
        return JSONResponse({"detail": "Too many attempts. Wait a minute and try again."}, status_code=429)

    app.include_router(auth.router(limiter))
    POLICYHOLDER = Depends(auth.current_policyholder)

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
    def chat(req: ChatRequest, policyholder_id: str = POLICYHOLDER) -> ChatResponse:
        thread_id = req.thread_id or str(uuid.uuid4())
        check_owner(thread_id, policyholder_id)

        result = graph.invoke(
            {"messages": [HumanMessage(req.message)], "policyholder_id": policyholder_id},
            config_for(thread_id),
        )
        last = result["messages"][-1]
        reply = last.content if isinstance(last, AIMessage) else ""
        return ChatResponse(thread_id=thread_id, reply=str(reply))

    @app.get("/chat/{thread_id}", response_model=ChatHistory)
    def history(thread_id: str, policyholder_id: str = POLICYHOLDER) -> ChatHistory:
        if not check_owner(thread_id, policyholder_id):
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
    def records(policyholder_id: str = POLICYHOLDER) -> dict:
        """The signed-in policyholder's own claims and escalations."""
        repo = get_store()
        return {
            "claims": [c for c in repo.list_claims() if c["policyholder_id"] == policyholder_id],
            "escalations": [e for e in repo.list_escalations() if e["policyholder_id"] == policyholder_id],
        }

    return app


def _seed_demo_users_in_memory() -> None:
    """Without a database, users vanish on restart, so recreate the demo
    accounts on start-up when DEMO_PASSWORD is set. With Neon, they are
    created once by `python -m claims_assistant.db_init`."""
    import os

    password = os.getenv("DEMO_PASSWORD", "").strip()
    if get_database_url() or not password:
        return
    seed_demo_users(
        get_store(),
        password,
        os.getenv("DEMO_SECURITY_ANSWER_1", ""),
        os.getenv("DEMO_SECURITY_ANSWER_2", ""),
    )


def __getattr__(name: str):
    # Build the real app lazily so importing this module (e.g. in tests)
    # doesn't need GLM settings. uvicorn's "claims_assistant.api:app" triggers this.
    if name == "app":
        globals()["app"] = create_app()
        return globals()["app"]
    raise AttributeError(name)
