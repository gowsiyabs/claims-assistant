"""Terminal chat for trying the agent locally.

    python -m claims_assistant --policyholder PH-001
"""

from __future__ import annotations

import argparse
import uuid

from langchain_core.messages import AIMessage, HumanMessage
from langgraph.checkpoint.memory import InMemorySaver

from claims_assistant.agent import build_graph
from claims_assistant.config import ConfigError
from claims_assistant.llm import get_llm
from claims_assistant.store import get_store


def main() -> None:
    parser = argparse.ArgumentParser(description="Chat with the claims assistant.")
    parser.add_argument(
        "--policyholder",
        default="PH-001",
        help="Authenticated policyholder id (demo data: PH-001, PH-002)",
    )
    args = parser.parse_args()

    try:
        llm = get_llm()
    except ConfigError as exc:
        raise SystemExit(f"Config error: {exc}") from None

    app = build_graph(llm, checkpointer=InMemorySaver())
    config = {"configurable": {"thread_id": str(uuid.uuid4())}}

    print(f"Claims assistant (policyholder {args.policyholder}). Type 'quit' to exit.\n")
    while True:
        try:
            text = input("You: ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if text.lower() in {"quit", "exit"}:
            break
        if not text:
            continue
        result = app.invoke(
            {"messages": [HumanMessage(text)], "policyholder_id": args.policyholder},
            config,
        )
        reply = result["messages"][-1]
        if isinstance(reply, AIMessage):
            print(f"\nAssistant: {reply.content}\n")

    store = get_store()
    if store.claims or store.escalations:
        print("\n--- Session records ---")
        for claim in store.claims.values():
            print(f"{claim['claim_id']}  {claim['status']}  ${claim['estimated_loss_usd']:,.2f}  {claim['review_reasons']}")
        for esc in store.escalations.values():
            print(f"{esc['escalation_id']}  {esc['reason']}  claim={esc['claim_id']}  ({esc['source']})")


if __name__ == "__main__":
    main()
