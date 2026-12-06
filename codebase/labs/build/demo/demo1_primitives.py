#!/usr/bin/env python3
"""DEMO 1 — The primitives, one at a time (OpenAI Agents SDK on AWS Bedrock).

What the class watches (nobody codes along):
  1. an Agent  = model + instructions + tools
  2. a tool call — the model DECIDES to call load_dispute, the harness executes it
  3. a handoff — Triage delegates to Evidence, control transfers
  4. streaming — every step visible as it happens (this is the harness working)

The model is Claude Haiku 4.5 on Amazon Bedrock, driven through the OpenAI
Agents SDK via LiteLLM. Same primitives, different cloud — that is the
portability lesson of the week.

Run:
    python3 demo1_primitives.py            # live (needs AWS creds in env)
    python3 demo1_primitives.py --mock     # zero-network walkthrough
"""
import asyncio
import json
import sys

from common import (C, MODEL_FAST, PHOENIX_UI_URL, MeridianData, banner,
                    configure_litellm, configure_tracing, okline, parse_args,
                    require_aws_or_exit, span, stream_agent_run)

ARGS = parse_args(sys.argv[1:])
DATA = MeridianData(mock=ARGS["mock"])


def _load_dispute_impl(dispute_id: int) -> str:
    d = DATA.get_dispute(dispute_id)
    span("tool", f"load_dispute({dispute_id})",
         f"reason_code={d['reason_code']}  amount=${int(d['amount_cents'])/100:.2f}  "
         f"sla_breached={d['sla_breached']}")
    return json.dumps({
        "dispute_id": d["dispute_id"], "reason_code": d["reason_code"],
        "dispute_type": d["dispute_type"], "amount_cents": d["amount_cents"],
        "sla_breached": d["sla_breached"], "reg_e_due_at": d["reg_e_due_at"],
        "customer_segment": d.get("customer_segment"),
    })


async def live() -> None:
    # Imports live inside so --mock never needs the SDK installed.
    configure_litellm()
    tracer_provider = configure_tracing("meridian-demo")
    from agents import Agent, function_tool, trace
    from agents.extensions.models.litellm_model import LitellmModel

    load_dispute = function_tool(_load_dispute_impl)

    evidence = Agent(
        name="Evidence",
        instructions=("You are the Evidence agent at Meridian Bank. Confirm in two "
                      "sentences what case you received and which source systems "
                      "you would query next (card_network, core_banking, crm)."),
        model=LitellmModel(model=MODEL_FAST),
    )

    triage = Agent(
        name="Triage",
        instructions=("You are the Triage agent at Meridian Bank. Call load_dispute "
                      "for the dispute id the user names. Classify it: reason codes "
                      "10.x/11.x are Type A (unauthorized/fraud, Regulation E applies); "
                      "12.x/13.x are Type B (merchant dispute). State the Reg E clock "
                      "status, then hand off to the Evidence agent."),
        model=LitellmModel(model=MODEL_FAST),
        tools=[load_dispute],
        handoffs=[evidence],
    )

    with trace(f"Demo 1 — Primitives (dispute {ARGS['dispute']})"):
        result = await stream_agent_run(
            triage,
            f"Triage dispute {ARGS['dispute']}.",
            handoff_detail="control transferred — the SDK handoff primitive",
            announce_turns=True,
        )
    okline(f"final agent: {result.last_agent.name}")
    okline("every step above = one SDK primitive doing its one job")
    if tracer_provider is not None:
        tracer_provider.force_flush(timeout_millis=5000)
        okline(f"telemetry exported → {PHOENIX_UI_URL} (project: meridian-demo)")


def mock() -> None:
    span("agent", "Triage takes the turn")
    _load_dispute_impl(ARGS["dispute"])
    print("    ┌─ Triage says ─────────────")
    print("    Dispute is Type A (unauthorized/fraud, reason 10.4). Reg E clock")
    print("    breached. Handing off to Evidence.")
    print("    └──────────────────────────────")
    span("handoff", "Triage ➜ Evidence", "control transferred — the SDK handoff primitive")
    span("agent", "Evidence takes the turn")
    print("    ┌─ Evidence says ─────────────")
    print("    Received dispute for evidence gathering. Next: card_network,")
    print("    core_banking, crm.")
    print("    └──────────────────────────────")
    okline("final agent: Evidence")
    okline("(mock walkthrough — run without --mock for the live Bedrock version)")


if __name__ == "__main__":
    banner("DEMO 1 — Agents SDK primitives on AWS Bedrock",
           f"Agent · tool · handoff · streaming    model={MODEL_FAST.split('/')[-1]}")
    if ARGS["mock"]:
        mock()
    else:
        require_aws_or_exit(False)
        asyncio.run(live())
