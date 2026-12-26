"""LangGraph agent: model node <-> tool node loop.

Memory:
- checkpointer: saves every step of a conversation under its thread_id, so a
  conversation can continue after a restart (short-term memory).
- store: keeps facts across conversations, under ("users", policyholder_id),
  e.g. Dana's contact preference (long-term memory).
"""

from __future__ import annotations

from typing import Any

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import SystemMessage
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, MessagesState, StateGraph
from langgraph.prebuilt import ToolNode, tools_condition
from langgraph.runtime import Runtime
from langgraph.store.base import BaseStore
from langgraph.store.memory import InMemoryStore

from claims_assistant.prompts import build_system_prompt
from claims_assistant.tools import TOOLS, load_preferences


class ClaimState(MessagesState):
    # Set from the authenticated session, never by the model. Tools read it
    # via InjectedState so the agent can only act on this caller's policies.
    policyholder_id: str


def build_graph(
    llm: BaseChatModel,
    checkpointer: BaseCheckpointSaver | None = None,
    store: BaseStore | None = None,
):
    model = llm.bind_tools(TOOLS)

    def call_model(state: ClaimState, runtime: Runtime) -> dict[str, Any]:
        preferences = load_preferences(runtime.store, state.get("policyholder_id", ""))
        messages = [SystemMessage(build_system_prompt(preferences=preferences)), *state["messages"]]
        return {"messages": [model.invoke(messages)]}

    graph = StateGraph(ClaimState)
    graph.add_node("agent", call_model)
    graph.add_node("tools", ToolNode(TOOLS))
    graph.add_edge(START, "agent")
    graph.add_conditional_edges("agent", tools_condition, {"tools": "tools", END: END})
    graph.add_edge("tools", "agent")
    # save_preference needs a store; default to an in-memory one.
    return graph.compile(checkpointer=checkpointer, store=store if store is not None else InMemoryStore())
