"""Terminal chat for trying the agent locally.

    python -m claims_assistant --policyholder PH-003
    python -m claims_assistant --policyholder PH-003 --thread <id>   # continue a conversation
"""

from __future__ import annotations

import argparse
import uuid

from langchain_core.messages import AIMessage, HumanMessage

from claims_assistant.agent import build_graph
from claims_assistant.config import ConfigError
from claims_assistant.db import make_persistence
from claims_assistant.llm import get_llm
from claims_assistant.store import get_store


def main() -> None:
    parser = argparse.ArgumentParser(description="Chat with the claims assistant.")
    parser.add_argument(
        "--policyholder",
        default="PH-001",
        help="Authenticated policyholder id (demo data: PH-001, PH-002, PH-003)",
    )
    parser.add_argument("--thread", help="Conversation id to continue (printed when a chat starts)")
    args = parser.parse_args()

    try:
        llm = get_llm()
    except ConfigError as exc:
        raise SystemExit(f"Config error: {exc}") from None

    checkpointer, store = make_persistence()
    app = build_graph(llm, checkpointer=checkpointer, store=store)
    thread_id = args.thread or str(uuid.uuid4())
    config = {"configurable": {"thread_id": thread_id}}

    print(f"Claims assistant (policyholder {args.policyholder}, thread {thread_id}). Type 'quit' to exit.\n")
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

    repo = get_store()
    claims = [c for c in repo.list_claims() if c["policyholder_id"] == args.policyholder]
    escalations = [e for e in repo.list_escalations() if e["policyholder_id"] == args.policyholder]
    if claims or escalations:
        print(f"\n--- Records for {args.policyholder} ---")
        for claim in claims:
            print(f"{claim['claim_id']}  {claim['status']}  ${claim['estimated_loss_usd']:,.2f}  {list(claim['review_reasons'])}")
        for esc in escalations:
            print(f"{esc['escalation_id']}  {esc['reason']}  claim={esc['claim_id']}  ({esc['source']})")


if __name__ == "__main__":
    main()
