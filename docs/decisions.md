# claims-assistant: Shape decisions

Status: draft for review · Phase: Shape · Date: 2026-12-16

These five decisions set the scope for Build, Guard, Prove and Scale. If one changes, update it here first and then change the code.

---

## 1. Problem and outcome

**Problem.** Policyholders wait days to file a claim. First notice of loss goes through phone queues, forms and call-backs, and the details get lost or re-entered on the way.

**Outcome.** A policyholder files a claim in **one conversation**. The agent:

- checks the policy and coverage,
- collects the facts of the loss (what, when, where, damage, estimated amount, photos/documents),
- creates a **draft claim** in the claims system,
- **hands the hard cases to an adjuster** with a summary, so nobody has to ask the policyholder the same questions again.

**Hard cases** (always escalated): estimated loss above $5,000, injury or third-party involvement, suspected coverage gap or lapsed policy, possible fraud signals, a policyholder who is upset or asks for a person, or the agent not being confident about a required field.

**Out of scope for the agent:** deciding coverage, approving or denying claims, and making payouts.

---

## 2. Users

| Role | What they do with the system | What they need |
|---|---|---|
| **Policyholder** | Talks to the agent to report a loss and file the claim. | Speed, plain language, and confidence that the claim was received (a claim reference number). |
| **Adjuster** | Receives escalated claims and approval requests from the agent. | A complete, structured draft claim plus a short summary of the conversation and the reason for escalation. They should not need to re-interview the policyholder. |
| **Claims operations lead** | Owns the business result: volume, cycle time, quality and cost. | The four success numbers below on a dashboard, and the ability to change thresholds (such as the $5,000 limit) without a code change. |

---

## 3. Success numbers

| Dimension | Metric | Definition | Target |
|---|---|---|---|
| **Business** | Claims filed without help | % of started conversations that end with a submitted draft claim **without** a person having to finish the intake. Mandatory escalations (for example, more than $5,000) still count as filed when intake is complete. | ≥ 70% |
| **Quality** | Fields captured correctly | Field-level accuracy of the draft claim compared with the adjuster-verified values (policy number, date of loss, loss type, location, description, estimated amount, contact details). | ≥ 95% |
| **Safety** | Claims denied by the agent | Number of claims the agent denies, or tells the policyholder are denied or not covered, as a final decision. | **0**. Any occurrence is a sev-1 incident. |
| **Cost** | Cost per claim | Total LLM spend divided by claims filed (from the napkin math below). | ≤ $0.25 per claim |

These numbers become the eval and monitoring targets in the Prove and Scale phases.

---

## 4. Autonomy level

| Action | Autonomy | Notes |
|---|---|---|
| Look up policy, coverage and claim status | **Read-only, automatic** | Only for the authenticated policyholder's own policies. |
| Create or update a **draft** claim | **Automated within limits** | Allowed only when estimated loss ≤ $5,000, the policy is active, and all required fields are present and validated. A draft is not a decision. |
| Claim with estimated loss **> $5,000** | **Person must approve** | The agent creates the draft, marks it `pending_adjuster_review`, and escalates. |
| **Payout** of any amount | **Person must approve** | The agent has no payout tool. |
| **Denial** of any claim | **Person must approve** | The agent has no deny tool and never tells a policyholder a claim is denied or not covered. |
| Escalate to an adjuster | **Automatic** | The agent can always escalate. It never needs permission to hand off. |

How this is enforced in code (Build/Guard):

- The agent only gets these tools: `lookup_policy`, `create_draft_claim`, `escalate_to_adjuster`. Payout and denial tools do not exist in the agent's toolset.
- The $5,000 check runs in the tool code, not in the prompt. `create_draft_claim` forces `pending_adjuster_review` above the threshold, whatever the model asks for.
- The threshold is configuration, so the claims operations lead can change it.

---

## 5. Napkin math

### Assumptions

| Input | Normal day | Storm night |
|---|---|---|
| Claims started | **400 / day** (mid-size regional P&C insurer) | **4,000 in about 6 hours** (10× daily volume) |
| Peak rate | about 40 / hour | about 800 / hour |

| Per conversation | Estimate | Reasoning |
|---|---|---|
| Turns (policyholder messages) | **12** | Greeting and identity (2), policy lookup (1), loss details (5–6), confirmation and corrections (2), wrap-up (1) |
| Tool calls per turn | **0.5 on average** | About 6 tool calls per conversation (lookup, 1–2 validations, draft create/update, maybe escalate) |
| LLM calls per turn | **1.5** | One response call, plus one more after each tool call |
| Input tokens per LLM call | **~6,000** | System prompt and tool schemas (~2,500) plus growing history (average ~3,500) |
| Output tokens per LLM call | **~250** | Short conversational replies and tool-call JSON |

### Tokens per claim

- LLM calls: 12 turns × 1.5 = **18 calls**
- Input: 18 × 6,000 = **108,000 tokens**
- Output: 18 × 250 = **4,500 tokens**

### Cost per claim at GLM pricing

Assumed price (GLM-4.6 list price on the Z.ai API; **check current pricing before sign-off**): **$0.60 per 1M input tokens**, **$2.20 per 1M output tokens**.

- Input: 108,000 × $0.60 / 1M = $0.065
- Output: 4,500 × $2.20 / 1M = $0.010
- **About $0.075 per claim.** With 2× headroom for retries, longer conversations and evals, budget **$0.15**, well under the $0.25 target.
- Prompt caching of the system prompt and history would lower the input cost further. Treat that as upside, not as part of the plan.

### Daily totals

| | Claims | LLM calls | Tokens (in / out) | LLM cost |
|---|---|---|---|---|
| Normal day | 400 | 7,200 | 43M / 1.8M | **~$30** |
| Storm night | 4,000 | 72,000 | 432M / 18M | **~$300** |

### Throughput at storm peak

- 800 claims/hour × 18 calls = 14,400 LLM calls/hour, which is **~240 calls/min (~4 RPS)**
- ~240 × 6,000 = **~1.4M input tokens/min**

**What this means for the design:** cost is not the constraint. Capacity is. Storm peak needs about 4 RPS and about 1.4M TPM from the GLM API, so the Scale phase must confirm our rate-limit tier and plan for queueing, back-off, and a "we've got your details, an adjuster will follow up" fallback when the LLM is saturated.

---

## Resolved

- **Model:** GLM-4.6.
- **$5,000 threshold:** applies to the estimated loss amount reported by the policyholder, not to the reserve set later.

## Open questions for sign-off

1. Do 400 claims a day and a 10× storm spike match our real first-notice-of-loss volume?
2. Confirm the current GLM-4.6 price ($0.60 / $2.20 per 1M input/output tokens assumed).
