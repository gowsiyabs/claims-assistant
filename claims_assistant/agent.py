"""LangGraph agent: model node <-> tool node loop."""

from __future__ import annotations

from typing import Any

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import SystemMessage
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, MessagesState, StateGraph
from langgraph.prebuilt import ToolNode, tools_condition

from claims_assistant.prompts import build_system_prompt
from claims_assistant.tools import TOOLS


class ClaimState(MessagesState):
    # Set from the authenticated session, never by the model. Tools read it
    # via InjectedState so the agent can only act on this caller's policies.
    policyholder_id: str


def build_graph(llm: BaseChatModel, checkpointer: BaseCheckpointSaver | None = None):
    model = llm.bind_tools(TOOLS)

    def call_model(state: ClaimState) -> dict[str, Any]:
        messages = [SystemMessage(build_system_prompt()), *state["messages"]]
        return {"messages": [model.invoke(messages)]}

    graph = StateGraph(ClaimState)
    graph.add_node("agent", call_model)
    graph.add_node("tools", ToolNode(TOOLS))
    graph.add_edge(START, "agent")
    graph.add_conditional_edges("agent", tools_condition, {"tools": "tools", END: END})
    graph.add_edge("tools", "agent")
    return graph.compile(checkpointer=checkpointer)
