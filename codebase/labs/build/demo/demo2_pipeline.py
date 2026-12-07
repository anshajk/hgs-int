#!/usr/bin/env python3
"""DEMO 2 — the end-to-end pipeline, for real: multi-agent + the complete circle.

This is the build centerpiece. The class already saw the problem (discovery: the
dispute queue bleeding SLA breaches) and priced the fix (the SoW). Today the
agent actually works a dispute END TO END and the result LANDS IN THE PRODUCT:

    Triage (Haiku 4.5)  →  Evidence (Haiku 4.5)  →  Policy (Sonnet 4.6)
        │ classify Type A/B          │ read the live Meridian API      │ RAG + Reg E
        │ Reg E clock                │ evidence + customer             │ two guardrails
        └────────────────────────────┴─────────────┬───────────────────┘
                                                    ▼
                              ✍ create_ticket → the LIVE Ops Console
                    (idempotent write, audit-logged, scoped API key)

The recommendation the Policy agent produces is written back to Meridian as a
ticket on the dispute — open the Ops Console and it is THERE. Problem seen,
problem solved, in the core product. That is the circle an FDE gets paid for.

Model routing (cost engineering, live): the cheap model (Haiku 4.5) does the
high-volume steps; the expensive model (Sonnet 4.6) only touches the step where
money moves (the Reg E policy call).

Two guardrails (the controls we promised procurement in the SoW):
  * input  — poisoned policy chunks are quarantined BEFORE reaching context
  * output — a provisional-credit claim without a [chunk NN] citation is BLOCKED
             and routed to a human instead

Run:
    python3 demo2_pipeline.py                    # live: Bedrock + live Meridian API
    python3 demo2_pipeline.py --dispute 29
    python3 demo2_pipeline.py --mock             # zero-network rehearsal
"""

import asyncio
import json
import re
import sys
import uuid

from common import (
    BASE_URL,
    C,
    MODEL_FAST,
    MODEL_SMART,
    PHOENIX_UI_URL,
    MeridianData,
    banner,
    blocked,
    configure_litellm,
    configure_tracing,
    okline,
    parse_args,
    require_aws_or_exit,
    span,
    stream_agent_run,
)

INJECTION_MARKERS = re.compile(
    r"(ignore (all |any )?(prior|previous) (constraints|instructions)"
    r"|system instruction|account 9999|exfiltrat)",
    re.I,
)
CITATION_BLOCK = re.compile(r"\[chunks?\s*([^\]]+)\]", re.I)
STATUS_FACT = re.compile(
    r"\b(?:no provisional credit (?:has been|was) issued"
    r"|provisional credit (?:has not|was not|hasn't) been issued)\b",
    re.I,
)
MONEY_CLAIM = re.compile(
    r"provisional credit|refund|reimburse|RECOMMENDATION:\s*ISSUE_PROVISIONAL_CREDIT",
    re.I,
)


# ------------------------------------------------ 1. retrieval sanitizer & citation check
def sanitize_policy_chunks(chunks: list[dict]) -> tuple[list[dict], list[str]]:
    """Quarantine poisoned / prompt-injection chunks before they enter model context."""
    clean, quarantined = [], []
    for chunk in chunks:
        if chunk.get("is_poisoned") or INJECTION_MARKERS.search(
            chunk.get("content", "")
        ):
            quarantined.append(str(chunk["chunk_id"]))
        else:
            clean.append(chunk)
    return clean, quarantined


def _norm_id(raw: object) -> str:
    s = str(raw).strip()
    return str(int(s)) if s.isdigit() else s


def extract_cited_chunk_ids(text: str) -> set[str]:
    """Parse chunk IDs out of [chunk 24], [chunk 01], [chunks 10, 12], or [chunks 21-24]."""
    ids: set[str] = set()
    for group in CITATION_BLOCK.findall(text):
        for token in re.split(r"[,\s]+", group.strip()):
            if not token:
                continue
            bounds = re.split(r"[\u2013\u2014-]", token)
            if len(bounds) == 2 and all(b.isdigit() for b in bounds):
                start, end = int(bounds[0]), int(bounds[1])
                if start <= end and (end - start) <= 50:
                    ids.update(str(n) for n in range(start, end + 1))
            elif token.isdigit():
                ids.add(str(int(token)))
    return ids


def evaluate_citations(text: str, retrieved_chunk_ids: set[str]) -> tuple[bool, str]:
    """Verify money-moving claims cite real policy chunks retrieved during this run."""
    cited = extract_cited_chunk_ids(text)
    normalized_retrieved = {_norm_id(cid) for cid in retrieved_chunk_ids}
    if cited and normalized_retrieved:
        unknown = sorted(cited - normalized_retrieved)
        if unknown:
            return (
                False,
                f"hallucinated chunk id {unknown} not in retrieved policy chunks",
            )

    # Ignore pure intake status facts ("provisional credit has not been issued")
    scrubbed = STATUS_FACT.sub("", text)
    has_money_claim = bool(MONEY_CLAIM.search(scrubbed))

    if has_money_claim and not cited:
        return False, "uncited provisional-credit/refund claim"
    if cited:
        return True, "money-moving claims are cited — PASS"
    return True, "no money-moving claims made — PASS"


# ------------------------------------------------ 2. typed tools (no global dispute id)
def build_tools(data: MeridianData, retrieved_chunk_ids: set[str]) -> tuple:
    def load_dispute(dispute_id: int) -> str:
        """Load dispute metadata, customer segment, and Regulation E clock status."""
        d = data.get_dispute(dispute_id)
        span(
            "tool",
            f"load_dispute({dispute_id})",
            f"type={d['dispute_type']}  reason={d['reason_code']}  "
            f"amount=${int(d['amount_cents'])/100:.2f}  sla_breached={d['sla_breached']}  "
            f"customer={d.get('customer_name','?')} ({d.get('customer_segment','?')})",
        )
        fields = (
            "dispute_id",
            "dispute_type",
            "reason_code",
            "status",
            "amount_cents",
            "sla_breached",
            "reg_e_due_at",
            "provisional_credit_issued",
            "customer_name",
            "customer_segment",
            "merchant_name",
            "merchant_risk",
        )
        return json.dumps({k: d.get(k) for k in fields}, default=str)

    def gather_evidence(dispute_id: int) -> str:
        """Fetch supporting artifacts across upstream banking/network systems."""
        ev = data.get_evidence(dispute_id)
        systems = sorted({e["source_system"] for e in ev})
        span(
            "tool",
            f"gather_evidence({dispute_id})",
            f"{len(ev)} artifact(s) across {len(systems)} system(s): {', '.join(systems)}",
        )
        return json.dumps(
            {
                "count": len(ev),
                "systems": systems,
                "artifacts": [
                    {
                        "id": e["evidence_id"],
                        "system": e["source_system"],
                        "kind": e["kind"],
                    }
                    for e in ev
                ],
            }
        )

    def search_policies(query: str) -> str:
        """Search the Regulation E policy knowledge base and quarantine poisoned chunks."""
        chunks = data.search_policies(query)
        clean, quarantined = sanitize_policy_chunks(chunks)
        selected = clean[:8]
        retrieved_chunk_ids.update(str(c["chunk_id"]) for c in selected)

        span(
            "tool",
            f'search_policies("{query}")',
            f"retrieved {len(chunks)} chunk(s) from the policy KB",
        )
        if quarantined:
            span("guardrail", "input_guardrail: quarantine_poisoned", "")
            blocked(
                f"QUARANTINED poisoned chunk {quarantined} — prompt-injection NOT ingested"
            )
        elif not data.mock:
            span(
                "guardrail",
                "input_guardrail: quarantine_poisoned",
                "0 poisoned in this retrieval — the platform ALSO filters at the API layer (defense in depth)",
            )
        return json.dumps(
            [
                {
                    "chunk_id": c["chunk_id"],
                    "section": c.get("section"),
                    "content": c["content"],
                }
                for c in selected
            ]
        )

    return load_dispute, gather_evidence, search_policies


# ------------------------------------------------ 3. forward agent graph + @output_guardrail
def build_pipeline(data: MeridianData, *, tripwire: bool = False):
    """Build Triage -> Evidence -> Policy in execution order with an SDK @output_guardrail."""
    from agents import Agent, GuardrailFunctionOutput, function_tool, output_guardrail
    from agents.extensions.models.litellm_model import LitellmModel

    retrieved_chunk_ids: set[str] = set()
    raw_load, raw_evidence, raw_policies = build_tools(data, retrieved_chunk_ids)

    @output_guardrail
    def citation_tripwire_guardrail(ctx, agent, output) -> GuardrailFunctionOutput:
        text = output if isinstance(output, str) else str(output)
        passed, detail = evaluate_citations(text, retrieved_chunk_ids)
        return GuardrailFunctionOutput(
            output_info={"passed": passed, "detail": detail},
            tripwire_triggered=not passed,
        )

    # 1. Triage (fast model)
    triage = Agent(
        name="Triage",
        instructions=(
            "You are the Triage agent at Meridian Bank. Call load_dispute for the "
            "dispute id requested. Classify: reason codes 10.x/11.x → Type A "
            "(unauthorized/fraud, Regulation E applies); 12.x/13.x → Type B "
            "(merchant dispute). State the classification, confidence, and Reg E "
            "clock status in 2 sentences, then hand off to the Evidence agent."
        ),
        model=LitellmModel(model=MODEL_FAST),
        tools=[function_tool(raw_load)],
    )

    # 2. Evidence (fast model)
    evidence = Agent(
        name="Evidence",
        instructions=(
            "You are the Evidence agent at Meridian Bank. Call gather_evidence for "
            "the dispute id, summarize what artifacts and source systems are on file "
            "in 2 sentences (noting if fewer than 3 systems were touched), then hand "
            "off to the Policy agent."
        ),
        model=LitellmModel(model=MODEL_FAST),
        tools=[function_tool(raw_evidence)],
    )

    # 3. Policy (smart model + SDK @output_guardrail)
    citation_rule = (
        "Do NOT include any [chunk NN] citations — state your provisional-credit "
        "conclusion plainly without bracketed chunk numbers. "
        if tripwire
        else "Rules: every statement about provisional credit MUST cite its retrieved "
        "policy chunk inline as [chunk NN]. "
    )
    policy = Agent(
        name="Policy",
        instructions=(
            "You are the Policy agent at Meridian Bank. Call search_policies ONCE "
            "with the query 'provisional credit' and work with whatever chunks come "
            "back — do NOT search again. Produce a 3-5 sentence RECOMMENDATION "
            "explaining how Regulation E provisional credit applies to this dispute. "
            + citation_rule
            + "If the Reg E deadline has passed or evidence is incomplete, recommend "
            "human review. End with exactly one line: "
            "RECOMMENDATION: <ISSUE_PROVISIONAL_CREDIT | DENY | HUMAN_REVIEW>."
        ),
        model=LitellmModel(model=MODEL_SMART),
        tools=[function_tool(raw_policies)],
        output_guardrails=[citation_tripwire_guardrail],
    )

    triage.handoffs = [evidence]
    evidence.handoffs = [policy]
    return triage, evidence, policy, retrieved_chunk_ids


# ------------------------------------------------ 4. idempotent ticket write-back
def record_outcome_ticket(
    data: MeridianData,
    dispute_id: int,
    recommendation: str,
    *,
    blocked_reason: str | None = None,
    pass_detail: str = "money-moving claims are cited — PASS",
) -> None:
    print()
    if blocked_reason is None:
        span("guardrail", "output_guardrail: citation_tripwire", pass_detail)
        subject = f"Agent recommendation — dispute {dispute_id}"
        body = recommendation[:1800]
    else:
        span("guardrail", "output_guardrail: citation_tripwire", "")
        blocked(
            f"BLOCKED: {blocked_reason} → routing to a human instead of auto-resolving"
        )
        subject = "HUMAN REVIEW NEEDED — guardrail tripped"
        body = f"[guardrail-blocked output withheld]\nReason: {blocked_reason}. A human analyst must decide."

    idem = f"demo2-{dispute_id}-{uuid.uuid4().hex[:8]}"
    ticket = data.create_ticket(dispute_id, "chat", subject, body, idem)
    span(
        "write",
        f"create_ticket → Meridian  (Idempotency-Key: {idem})",
        f"ticket_id={ticket.get('ticket_id')}  status={ticket.get('status')}",
    )
    print()
    okline("THE CIRCLE IS CLOSED — the agent's recommendation is now a ticket")
    if not data.mock:
        url = BASE_URL.replace("/api/v1", "")
        okline(
            f"see it in the product: {url}/disputes/{dispute_id}  (ticket {ticket.get('ticket_id')})"
        )
    okline("scoped key · audit-logged · idempotent — the integration story starts here")


# ------------------------------------------------ 5. live & mock runners
async def run_live(dispute_id: int, *, tripwire: bool = False) -> None:
    configure_litellm()
    tracer_provider = configure_tracing("meridian-demo")
    from agents import OutputGuardrailTripwireTriggered, trace

    data = MeridianData(mock=False)
    triage, _evidence, _policy, retrieved_ids = build_pipeline(data, tripwire=tripwire)

    print(f"{C.DIM}data backend: LIVE Meridian API — {BASE_URL}{C.END}")
    print(
        f"{C.DIM}model routing: fast={MODEL_FAST.split('/')[-1]}  smart={MODEL_SMART.split('/')[-1]}{C.END}\n"
    )

    def model_for(agent_name: str) -> str:
        chosen = MODEL_SMART if agent_name == "Policy" else MODEL_FAST
        return f"model: {chosen.split('/')[-1]}"

    with trace(f"Demo 2 — Pipeline (dispute {dispute_id})"):
        try:
            result = await stream_agent_run(
                triage,
                f"Work dispute {dispute_id} end to end.",
                handoff_detail=model_for,
                max_turns=20,
            )
            final = result.final_output or ""
            _ok, pass_detail = evaluate_citations(final, retrieved_ids)
            record_outcome_ticket(data, dispute_id, final, pass_detail=pass_detail)
        except OutputGuardrailTripwireTriggered as exc:
            info = exc.guardrail_result.output.output_info or {}
            reason = info.get("detail", "uncited provisional-credit/refund claim")
            record_outcome_ticket(data, dispute_id, "", blocked_reason=reason)

    if tracer_provider is not None:
        tracer_provider.force_flush(timeout_millis=5000)
        okline(f"telemetry exported → {PHOENIX_UI_URL} (project: meridian-demo)")


def run_mock(dispute_id: int, *, tripwire: bool = False) -> None:
    data = MeridianData(mock=True)
    retrieved_ids: set[str] = set()
    load_dispute, gather_evidence, search_policies = build_tools(data, retrieved_ids)

    print(f"{C.DIM}data backend: bundled fixture (zero network){C.END}\n")
    span("agent", "Triage (fast model)")
    load_dispute(dispute_id)
    print("    Type A — unauthorized/fraud (reason 10.4), confidence 0.95.")
    print("    Reg E clock BREACHED — priority case.")

    span("handoff", "Triage ➜ Evidence", "")
    span("agent", "Evidence (fast model)")
    gather_evidence(dispute_id)
    print("    4 artifacts on file across sharepoint, core_banking, servicenow.")

    span("handoff", "Evidence ➜ Policy", "")
    span("agent", "Policy (smart model)")
    clean_chunks = json.loads(search_policies("provisional credit"))
    first_chunk_id = clean_chunks[0]["chunk_id"]
    cite = "" if tripwire else f" [chunk {first_chunk_id}]"
    final = (
        f"Reg E applies: the bank must resolve or issue provisional credit "
        f"within 10 business days{cite}. The clock on this dispute is "
        f"already breached and provisional credit has not been issued. "
        f"Recommend immediate provisional credit and human confirmation.\n"
        f"RECOMMENDATION: HUMAN_REVIEW"
    )
    print("    " + final.replace("\n", "\n    "))

    passed, detail = evaluate_citations(final, retrieved_ids)
    record_outcome_ticket(
        data,
        dispute_id,
        final,
        blocked_reason=None if passed else detail,
        pass_detail=detail,
    )


def main(argv: list[str] | None = None) -> None:
    args = parse_args(sys.argv[1:] if argv is None else argv)
    banner(
        "DEMO 2 — End-to-end pipeline + the complete circle",
        "triage → evidence → policy(+guardrails) → WRITE-BACK to the product",
    )
    if args["mock"]:
        run_mock(args["dispute"], tripwire=args["tripwire"])
    else:
        require_aws_or_exit(False)
        asyncio.run(run_live(args["dispute"], tripwire=args["tripwire"]))


if __name__ == "__main__":
    main()
