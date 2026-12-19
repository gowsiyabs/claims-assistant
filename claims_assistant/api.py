"""HTTP API for the claims assistant, plus a simple chat page.

    uvicorn claims_assistant.api:app --reload
    then open http://127.0.0.1:8000

Endpoints:
    POST /chat     send one message, get the agent's reply
    GET  /records  claims and escalations created so far (demo only)
    GET  /         the chat page (static/index.html)

Identity: in production the policyholder id comes from your login system
(a session cookie or JWT). This demo takes it from the X-Policyholder-Id
header so you can switch between PH-001 and PH-002. Either way it is set by
the server, never by the model (see agent.ClaimState).
"""

from __future__ import annotations

import threading
import uuid
from pathlib import Path

from fastapi import FastAPI, Header, HTTPException
from fastapi.responses import FileResponse
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, HumanMessage
from langgraph.checkpoint.memory import InMemorySaver
from pydantic import BaseModel, Field

from claims_assistant.agent import build_graph
from claims_assistant.store import get_store

STATIC_DIR = Path(__file__).parent / "static"


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=4000)
    thread_id: str | None = Field(
        default=None, description="Omit to start a new conversation; send back the returned id to continue it."
    )


class ChatResponse(BaseModel):
    thread_id: str
    reply: str


def create_app(llm: BaseChatModel | None = None) -> FastAPI:
    """Build the API. Tests pass a scripted model; by default it uses GLM from .env."""
    if llm is None:
        from claims_assistant.llm import get_llm

        llm = get_llm()

    graph = build_graph(llm, checkpointer=InMemorySaver())
    # Which policyholder owns each conversation, so a thread can't be reused
    # by someone else to read its history.
    thread_owner: dict[str, str] = {}
    lock = threading.Lock()

    app = FastAPI(title="Claims Assistant API")

    @app.get("/", include_in_schema=False)
    def index() -> FileResponse:
        return FileResponse(STATIC_DIR / "index.html")

    @app.post("/chat", response_model=ChatResponse)
    def chat(
        req: ChatRequest,
        x_policyholder_id: str = Header(description="Authenticated policyholder (demo: PH-001 or PH-002)"),
    ) -> ChatResponse:
        thread_id = req.thread_id or str(uuid.uuid4())
        with lock:
            owner = thread_owner.setdefault(thread_id, x_policyholder_id)
        if owner != x_policyholder_id:
            raise HTTPException(status_code=403, detail="This conversation belongs to another policyholder.")

        result = graph.invoke(
            {"messages": [HumanMessage(req.message)], "policyholder_id": x_policyholder_id},
            {"configurable": {"thread_id": thread_id}},
        )
        last = result["messages"][-1]
        reply = last.content if isinstance(last, AIMessage) else ""
        return ChatResponse(thread_id=thread_id, reply=str(reply))

    @app.get("/records")
    def records() -> dict:
        """Demo only: shows what the agent created. A real system would not expose this."""
        store = get_store()
        return {"claims": list(store.claims.values()), "escalations": list(store.escalations.values())}

    return app


def __getattr__(name: str):
    # Build the real app lazily so importing this module (e.g. in tests)
    # doesn't need GLM settings. uvicorn's "claims_assistant.api:app" triggers this.
    if name == "app":
        globals()["app"] = create_app()
        return globals()["app"]
    raise AttributeError(name)
