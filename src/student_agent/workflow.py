"""L3A multi-agent workflow: coordinator -> specialist agents -> policy agent -> verifier.

Every fact used for a conclusion comes from an MCP evidence envelope; the customer message is
only used to decide which claim to check. Specialists call only the tools of their own domain,
through ``gateway.try_call`` so that an unreachable source degrades the case instead of
crashing it. Decisions are deterministic rules taken from the ``get_policy`` topics.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from . import OUTPUT_SCHEMA_VERSION
from .resilience import ResilientGateway
from .trace import TraceWriter

TIME_FORMAT = "%Y-%m-%d %H:%M:%S"
MONEY_TOLERANCE = 0.01
CONFIDENCE_CLEAR = 0.92  # evidence settles the issue without interpretation
CONFIDENCE_CONFLICT = 0.85  # two sources disagreed; resolved by the data_sources policy
CONFIDENCE_LOW = 0.3  # missing evidence: we refuse to guess

# Customer claim -> regex. Order matters: the first match wins.
CLAIM_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "refund_status",
        re.compile(r"(haven'?t|not) received (my|the) refund|where is the refund", re.I),
    ),
    ("canceled", re.compile(r"cancel", re.I)),
    ("unavailable", re.compile(r"unavailable|out of stock", re.I)),
    (
        "multiple_charges",
        re.compile(r"twice|double|same charge|more than one charge|several payments", re.I),
    ),
    ("overcharge", re.compile(r"charged more|does not match|more than the price|overcharg", re.I)),
    ("late", re.compile(r"\blate\b|after the promised|delay", re.I)),
    ("not_received", re.compile(r"never received|not received|didn'?t receive", re.I)),
    ("payment", re.compile(r"payment|paid|charge", re.I)),
)
PAYMENT_CLAIMS = {"multiple_charges", "overcharge", "payment"}
DELIVERY_CLAIMS = {"late", "not_received"}


def classify_claim(message: str) -> str:
    for claim, pattern in CLAIM_PATTERNS:
        if pattern.search(message or ""):
            return claim
    return "other"


def parse_time(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.strptime(value, TIME_FORMAT)
    except ValueError:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).replace(tzinfo=None)


def money(value: float) -> float:
    return round(value + 0.0, 2)


# --- shared case state ------------------------------------------------------------------
@dataclass
class Investigation:
    """Everything one case has gathered: evidence by tool, refs by agent, failed tools."""

    case: dict[str, Any]
    gateway: ResilientGateway
    trace: TraceWriter
    evidence: dict[str, dict[str, Any]] = field(default_factory=dict)  # tool key -> envelope
    consumed: dict[str, str] = field(default_factory=dict)  # evidence_ref -> agent
    failed: list[str] = field(default_factory=list)

    @property
    def cid(self) -> str:
        return self.case["case_id"]

    def assign(self, agent: str, code: str) -> None:
        self.trace.emit(
            case_id=self.cid,
            event_type="task_assigned",
            actor="coordinator",
            target=agent,
            decision_code=code,
        )

    def handoff(self, agent: str, code: str, refs: list[str] | None = None) -> None:
        self.trace.emit(
            case_id=self.cid,
            event_type="handoff",
            actor=agent,
            target="coordinator",
            decision_code=code,
            evidence_refs=refs or None,
        )

    async def fetch(
        self, agent: str, tool: str, key: str | None = None, **arguments: str
    ) -> dict[str, Any] | None:
        """One MCP call by ``agent``; returns ``data`` or None when the source failed."""
        outcome = await self.gateway.try_call(tool, case_id=self.cid, **arguments)
        if not outcome.ok or outcome.evidence is None:
            self.failed.append(tool)
            return None
        envelope = outcome.evidence
        ref = envelope["evidence_ref"]
        self.evidence[key or tool] = envelope
        self.consumed[ref] = agent
        self.trace.emit(
            case_id=self.cid,
            event_type="tool_result_consumed",
            actor=agent,
            tool_name=tool,
            evidence_refs=[ref],
        )
        return envelope["data"]

    def ref(self, key: str) -> str | None:
        envelope = self.evidence.get(key)
        return envelope["evidence_ref"] if envelope else None


# --- specialist agents ------------------------------------------------------------------
async def order_agent(inv: Investigation, order_id: str) -> dict[str, Any] | None:
    inv.assign("order-agent", "LOOKUP_ORDER")
    order = await inv.fetch("order-agent", "get_order", order_id=order_id)
    if order is None:
        inv.handoff("order-agent", "ORDER_SOURCE_UNAVAILABLE")
        return None
    if order.get("found") is False:
        inv.handoff("order-agent", "ORDER_NOT_FOUND", [inv.ref("get_order")])
        return order
    items = await inv.fetch("order-agent", "get_order_items", order_id=order_id)
    code = "ORDER_FOUND" if items is not None else "ORDER_FOUND_ITEMS_UNAVAILABLE"
    inv.handoff(
        "order-agent", code, [r for r in (inv.ref("get_order"), inv.ref("get_order_items")) if r]
    )
    return order


async def payment_agent(inv: Investigation, order_id: str) -> None:
    inv.assign("payment-agent", "CHECK_PAYMENTS")
    data = await inv.fetch("payment-agent", "get_payments", order_id=order_id)
    if data is None:
        inv.handoff("payment-agent", "PAYMENT_SOURCE_UNAVAILABLE")
        return
    payments = data.get("payments", [])
    code = (
        "NO_CAPTURE"
        if not payments
        else ("SINGLE_CAPTURE" if len(payments) == 1 else "MULTIPLE_CAPTURES")
    )
    inv.handoff("payment-agent", code, [inv.ref("get_payments")])


async def shipment_agent(inv: Investigation, order_id: str) -> None:
    inv.assign("shipment-agent", "CHECK_SHIPMENT")
    data = await inv.fetch("shipment-agent", "get_shipment", order_id=order_id)
    if data is None:
        inv.handoff("shipment-agent", "SHIPMENT_SOURCE_UNAVAILABLE")
        return
    code = (
        "NO_SHIPMENT"
        if data.get("found") is False
        else f"SHIPMENT_{data.get('status', 'unknown').upper()}"
    )
    inv.handoff("shipment-agent", code[:80], [inv.ref("get_shipment")])


async def refund_agent(inv: Investigation, order_id: str) -> None:
    inv.assign("refund-agent", "CHECK_REFUNDS")
    data = await inv.fetch("refund-agent", "get_refunds", order_id=order_id)
    if data is None:
        inv.handoff("refund-agent", "REFUND_SOURCE_UNAVAILABLE")
        return
    refunds = data.get("refunds", [])
    code = "NO_REFUND" if not refunds else f"REFUND_{refunds[-1].get('status', 'unknown').upper()}"
    inv.handoff("refund-agent", code[:80], [inv.ref("get_refunds")])


async def policy_agent(inv: Investigation, topics: list[str]) -> dict[str, dict[str, Any]]:
    inv.assign("policy-agent", "LOOKUP_POLICY")
    policies: dict[str, dict[str, Any]] = {}
    for topic in topics:
        data = await inv.fetch("policy-agent", "get_policy", key=f"policy:{topic}", topic=topic)
        if data is not None:
            policies[topic] = data
    refs = [r for r in (inv.ref(f"policy:{t}") for t in topics) if r]
    inv.handoff(
        "policy-agent",
        "POLICY_FOUND" if len(policies) == len(topics) else "POLICY_SOURCE_UNAVAILABLE",
        refs,
    )
    return policies


# --- decision -----------------------------------------------------------------------------
@dataclass
class Decision:
    issue: str
    status: str
    confidence: float
    causes: list[str]
    parties: list[tuple[str, str | None]]
    refund_lines: list[dict[str, Any]] = field(default_factory=list)
    actions: list[str] = field(default_factory=list)
    cite: list[str] = field(default_factory=list)  # evidence keys (tool names / policy:topic)
    policy_topics: list[str] = field(default_factory=list)
    entities: dict[str, list[str]] = field(default_factory=dict)
    conflicts: list[dict[str, Any]] = field(default_factory=list)


def insufficient(cause: str, cite: list[str], order_ids: list[str]) -> Decision:
    return Decision(
        "insufficient_evidence",
        "needs_investigation",
        CONFIDENCE_LOW,
        [cause],
        [("unknown", None)],
        actions=["ESCALATE_TO_MANUAL_REVIEW"],
        cite=cite,
        entities={"order_ids": order_ids},
    )


def data(inv: Investigation, key: str) -> dict[str, Any]:
    envelope = inv.evidence.get(key)
    return envelope["data"] if envelope else {}


def delivery_facts(inv: Investigation) -> dict[str, Any]:
    """Lateness from the authoritative source, plus any order/shipment disagreement."""
    order, shipment = data(inv, "get_order"), data(inv, "get_shipment")
    has_shipment = bool(shipment) and shipment.get("found") is not False
    conflicts: list[dict[str, Any]] = []
    pairs = (
        ("delivered_at", "order_delivered_customer_date", "delivered_at"),
        ("estimated_delivery_date", "order_estimated_delivery_date", "estimated_delivery_date"),
        ("handed_to_carrier_at", "order_delivered_carrier_date", "handed_to_carrier_at"),
    )
    if has_shipment:
        for name, order_field, shipment_field in pairs:
            if order.get(order_field) != shipment.get(shipment_field):
                conflicts.append(
                    {
                        "field": name,
                        "sources": ["order", "shipment"],
                        "selected_source": "shipment",
                        "resolution_code": "CARRIER_TRACKING_AUTHORITATIVE",
                    }
                )
    source = (
        shipment
        if has_shipment
        else {
            "delivered_at": order.get("order_delivered_customer_date"),
            "estimated_delivery_date": order.get("order_estimated_delivery_date"),
            "handed_to_carrier_at": order.get("order_delivered_carrier_date"),
        }
    )
    delivered = parse_time(source.get("delivered_at"))
    estimated = parse_time(source.get("estimated_delivery_date"))
    handed = parse_time(source.get("handed_to_carrier_at"))
    limits = [
        parse_time(i.get("shipping_limit_date"))
        for i in data(inv, "get_order_items").get("items", [])
    ]
    limits = [t for t in limits if t]
    return {
        "has_shipment": has_shipment,
        "delivered": delivered,
        # Late is judged on calendar days (late_delivery policy).
        "late": bool(delivered and estimated and delivered.date() > estimated.date()),
        # Responsibility is judged on the exact timestamp of the handover.
        "seller_late": bool(handed and limits and handed > max(limits)),
        "conflicts": conflicts,
    }


def decide(inv: Investigation, claim: str, order_id: str) -> Decision:
    order = data(inv, "get_order")
    items = data(inv, "get_order_items").get("items", [])
    payments = data(inv, "get_payments").get("payments", [])
    refunds = data(inv, "get_refunds").get("refunds", [])
    captured = [p for p in payments if p.get("status") == "captured"]
    paid = money(sum(p["payment_value"] for p in captured))
    expected = money(sum(i["price"] + i["freight_value"] for i in items))
    freight = money(sum(i["freight_value"] for i in items))
    item_ids = [i["item_id"] for i in items]
    seller_ids = list(dict.fromkeys(i["seller_id"] for i in items))
    pay_refs = [p["payment_reference"] for p in captured]

    # 1. Refund already in progress for this order.
    if refunds:
        refund = refunds[-1]
        refund_ids = {"order_ids": [order_id], "payment_references": [refund["payment_reference"]]}
        if refund.get("status") == "failed":
            reason = re.sub(
                r"[^A-Z0-9]+", "_", str(refund.get("failure_reason", "")).upper()
            ).strip("_")
            return Decision(
                "refund_failed",
                "action_required",
                CONFIDENCE_CLEAR,
                ["REFUND_FAILED_AT_PAYMENT_PROVIDER", *([f"REFUND_{reason}"] if reason else [])],
                [("payment_provider", None)],
                [
                    {
                        "reason_code": "REFUND_REISSUE",
                        "amount_brl": money(refund["amount"]),
                        "entity_id": refund["refund_id"],
                    }
                ],
                ["REISSUE_REFUND"],
                ["get_refunds", "policy:refund_sla"],
                ["refund_sla"],
                refund_ids,
            )
        if refund.get("status") == "pending":
            received = parse_time(inv.case.get("received_at"))
            deadline = parse_time(refund.get("expected_by"))
            if received and deadline and received > deadline:  # pending past the SLA
                return Decision(
                    "refund_pending",
                    "needs_investigation",
                    0.6,
                    ["REFUND_PENDING_PAST_SLA"],
                    [("payment_provider", None)],
                    [],
                    ["ESCALATE_REFUND_TO_PAYMENT_PROVIDER"],
                    ["get_refunds", "policy:refund_sla"],
                    ["refund_sla"],
                    refund_ids,
                )
            return Decision(
                "refund_pending",
                "no_action",
                CONFIDENCE_CLEAR,
                ["REFUND_WITHIN_SLA"],
                [("payment_provider", None)],
                [],
                ["INFORM_CUSTOMER_REFUND_DATE"],
                ["get_refunds", "policy:refund_sla"],
                ["refund_sla"],
                refund_ids,
            )

    # 2. Order never fulfilled but the customer paid.
    status = order.get("order_status")
    if status in ("canceled", "unavailable") and paid > 0:
        issue = "canceled_order_paid" if status == "canceled" else "unavailable_order_paid"
        cite = ["get_order", "get_payments", "policy:refund"]
        entities = {"order_ids": [order_id], "payment_references": pay_refs}
        party: tuple[str, str | None] = ("platform", None)
        if status == "unavailable":
            cite.insert(1, "get_order_items")
            entities.update(item_ids=item_ids, seller_ids=seller_ids)
            party = ("seller", seller_ids[0] if len(seller_ids) == 1 else None)
        return Decision(
            issue,
            "action_required",
            CONFIDENCE_CLEAR,
            [
                "ORDER_CANCELED_AFTER_CAPTURE"
                if status == "canceled"
                else "ITEM_UNAVAILABLE_AFTER_CAPTURE"
            ],
            [party],
            [
                {
                    "reason_code": "FULL_REFUND_" + status.upper(),
                    "amount_brl": paid,
                    "entity_id": order_id,
                }
            ],
            ["REFUND_FULL_CAPTURED_AMOUNT"],
            cite,
            ["refund"],
            entities,
        )

    # 3. Payment checks: duplicate capture, overcharge, valid split.
    seen: dict[tuple[str, float], dict[str, Any]] = {}
    duplicates: list[tuple[dict[str, Any], dict[str, Any]]] = []
    for p in sorted(captured, key=lambda p: p.get("payment_sequential", 0)):
        key = (p["authorization_id"], money(p["payment_value"]))
        if key in seen:
            duplicates.append((seen[key], p))
        else:
            seen[key] = p
    if duplicates:
        lines = [
            {
                "reason_code": "DUPLICATE_CAPTURE_REFUND",
                "amount_brl": money(dup["payment_value"]),
                "entity_id": dup["payment_reference"],
            }
            for _, dup in duplicates
        ]
        refs = list(
            dict.fromkeys(
                r
                for pair in duplicates
                for r in (pair[0]["payment_reference"], pair[1]["payment_reference"])
            )
        )
        return Decision(
            "duplicate_charge",
            "action_required",
            CONFIDENCE_CLEAR,
            ["DUPLICATE_CAPTURE"],
            [("payment_provider", None)],
            lines,
            ["REFUND_DUPLICATE_CAPTURE"],
            ["get_payments", "policy:payments"],
            ["payments"],
            {"order_ids": [order_id], "payment_references": refs},
        )
    if items and paid > expected + MONEY_TOLERANCE:
        excess = money(paid - expected)
        entity = pay_refs[0] if len(pay_refs) == 1 else order_id
        return Decision(
            "payment_mismatch",
            "action_required",
            CONFIDENCE_CLEAR,
            ["CAPTURED_ABOVE_ORDER_TOTAL"],
            [("platform", None)],
            [{"reason_code": "OVERCHARGE_REFUND", "amount_brl": excess, "entity_id": entity}],
            ["REFUND_OVERCHARGE"],
            ["get_payments", "get_order_items", "policy:payments"],
            ["payments"],
            {"order_ids": [order_id], "payment_references": pay_refs, "item_ids": item_ids},
        )
    if claim in PAYMENT_CLAIMS and items and abs(paid - expected) <= MONEY_TOLERANCE:
        if len(captured) > 1:
            return Decision(
                "valid_split_payment",
                "no_action",
                CONFIDENCE_CLEAR,
                ["VALID_SPLIT_PAYMENT"],
                [],
                [],
                ["EXPLAIN_SPLIT_PAYMENT"],
                ["get_payments", "get_order_items", "policy:payments"],
                ["payments"],
                {"order_ids": [order_id], "payment_references": pay_refs, "item_ids": item_ids},
            )
        return Decision(
            "unsupported_claim",
            "no_action",
            CONFIDENCE_CLEAR,
            ["CAPTURE_MATCHES_ORDER_TOTAL"],
            [],
            [],
            ["INFORM_CUSTOMER_CLAIM_NOT_SUPPORTED"],
            ["get_payments", "get_order_items", "policy:payments"],
            ["payments"],
            {"order_ids": [order_id], "payment_references": pay_refs},
        )

    # 4. Delivery checks.
    facts = delivery_facts(inv)
    shipment = data(inv, "get_shipment")
    ship_ids = [shipment["shipment_id"]] if facts["has_shipment"] else []
    topics = ["late_delivery"] + (["data_sources"] if facts["conflicts"] else [])
    cite = ["get_order", "get_order_items", "get_shipment"] + [f"policy:{t}" for t in topics]
    confidence = CONFIDENCE_CONFLICT if facts["conflicts"] else CONFIDENCE_CLEAR
    if facts["late"]:
        if facts["seller_late"]:
            issue, cause = "late_delivery_seller", "SELLER_LATE_HANDOVER_TO_CARRIER"
            parties = [("seller", s) for s in seller_ids] or [("seller", None)]
            entities = {
                "order_ids": [order_id],
                "item_ids": item_ids,
                "seller_ids": seller_ids,
                "shipment_ids": ship_ids,
            }
        else:
            issue, cause = "late_delivery_logistics", "CARRIER_DELIVERY_DELAY"
            parties = [("logistics_provider", shipment.get("carrier_id"))]
            entities = {"order_ids": [order_id], "item_ids": item_ids, "shipment_ids": ship_ids}
        decision = Decision(
            issue,
            "action_required",
            confidence,
            [cause],
            parties,
            [
                {
                    "reason_code": "LATE_DELIVERY_FREIGHT_REFUND",
                    "amount_brl": freight,
                    "entity_id": order_id,
                }
            ],
            ["REFUND_FREIGHT"],
            cite,
            topics,
            entities,
            facts["conflicts"],
        )
        return decision
    if claim in DELIVERY_CLAIMS and facts["delivered"] is not None:
        return Decision(
            "unsupported_claim",
            "no_action",
            confidence,
            ["DELIVERED_ON_TIME"],
            [],
            [],
            ["INFORM_CUSTOMER_CLAIM_NOT_SUPPORTED"],
            ["get_order", "get_shipment"] + [f"policy:{t}" for t in topics],
            topics,
            {"order_ids": [order_id], "shipment_ids": ship_ids},
            facts["conflicts"],
        )

    # 5. Nothing in the evidence supports or settles the claim.
    return insufficient("NO_EVIDENCE_FOR_CLAIM", ["get_order"], [order_id])


# --- output and verifier ------------------------------------------------------------------
def build_output(inv: Investigation, decision: Decision) -> dict[str, Any]:
    refs = list(dict.fromkeys(r for r in (inv.ref(k) for k in decision.cite) if r))[:30]
    entities = {
        k: list(dict.fromkeys(decision.entities.get(k, [])))[:20]
        for k in ("order_ids", "item_ids", "seller_ids", "payment_references", "shipment_ids")
    }
    total = money(sum(line["amount_brl"] for line in decision.refund_lines))
    return {
        "schema_version": OUTPUT_SCHEMA_VERSION,
        "case_id": inv.cid,
        "assessment": {
            "primary_issue": decision.issue,
            "case_status": decision.status,
            "confidence": decision.confidence,
        },
        "affected_entities": entities,
        "root_cause_analysis": {
            "ranked_causes": [
                {"cause_code": c[:80], "rank": n} for n, c in enumerate(decision.causes[:5], 1)
            ],
            "responsible_parties": [
                {"party_type": t, "party_id": i} for t, i in decision.parties[:5]
            ],
        },
        "evidence_refs": refs,
        "data_conflicts": decision.conflicts[:5],
        "financial_resolution": {
            "currency": "BRL",
            "recommended_refund_brl": total,
            "refund_lines": decision.refund_lines[:10],
        },
        "resolution_actions": list(dict.fromkeys(decision.actions))[:8],
    }


def verify(inv: Investigation, output: dict[str, Any], decision: Decision) -> str:
    """Return ``PASS`` or the first broken invariant (the caller downgrades on failure)."""
    assessment = output["assessment"]
    finance = output["financial_resolution"]
    lines_total = money(sum(line["amount_brl"] for line in finance["refund_lines"]))
    if lines_total != money(finance["recommended_refund_brl"]):
        return "REFUND_TOTAL_MISMATCH"
    if any(line["amount_brl"] <= 0 for line in finance["refund_lines"]):
        return "NON_POSITIVE_REFUND_LINE"
    if assessment["case_status"] == "no_action" and finance["recommended_refund_brl"] > 0:
        return "NO_ACTION_WITH_REFUND"
    if assessment["case_status"] == "action_required" and not output["resolution_actions"]:
        return "ACTION_REQUIRED_WITHOUT_ACTION"
    if assessment["primary_issue"] == "insufficient_evidence" and (
        assessment["confidence"] > 0.4 or finance["recommended_refund_brl"] > 0
    ):
        return "INSUFFICIENT_EVIDENCE_TOO_CONFIDENT"
    if not 0 <= assessment["confidence"] <= 1:
        return "CONFIDENCE_OUT_OF_RANGE"
    cited = output["evidence_refs"]
    if any(ref not in inv.consumed for ref in cited):
        return "REF_NOT_CONSUMED_IN_CASE"
    if decision.issue != "insufficient_evidence":
        missing = [key for key in decision.cite if inv.ref(key) is None]
        if missing:
            return "MISSING_EVIDENCE_" + re.sub(r"[^A-Z0-9]+", "_", missing[0].upper())
        if any(
            topic not in decision.policy_topics
            for topic in (k.split(":", 1)[1] for k in decision.cite if k.startswith("policy:"))
        ):
            return "POLICY_NOT_DECLARED"
    known = {
        "payment_references": {
            p["payment_reference"] for p in data(inv, "get_payments").get("payments", [])
        },
        "item_ids": {i["item_id"] for i in data(inv, "get_order_items").get("items", [])},
        "seller_ids": {i["seller_id"] for i in data(inv, "get_order_items").get("items", [])},
    }
    for kind, allowed in known.items():
        if any(entity not in allowed for entity in output["affected_entities"][kind]):
            return "ENTITY_NOT_IN_EVIDENCE_" + kind.upper()
    for party in output["root_cause_analysis"]["responsible_parties"]:
        if party["party_type"] == "seller" and party["party_id"] not in (
            None,
            *known["seller_ids"],
        ):
            return "SELLER_NOT_IN_EVIDENCE"
    return "PASS"


# --- coordinator --------------------------------------------------------------------------
async def solve_case(
    case: dict[str, Any], gateway: ResilientGateway, trace: TraceWriter
) -> dict[str, Any]:
    inv = Investigation(case, gateway, trace)
    claim = classify_claim(case.get("customer_message", ""))
    order_ids = case.get("referenced_order_ids") or []

    if not order_ids:  # nothing to look up: say so instead of guessing an order
        decision = insufficient("NO_ORDER_REFERENCED", [], [])
    else:
        order_id = order_ids[0]
        order = await order_agent(inv, order_id)
        if order is None:
            decision = insufficient("ORDER_SOURCE_UNAVAILABLE", [], [order_id])
        elif order.get("found") is False:
            # Evidence of absence: the order does not exist in the source system.
            decision = insufficient("ORDER_NOT_FOUND", ["get_order"], [order_id])
        else:
            await payment_agent(inv, order_id)
            await shipment_agent(inv, order_id)
            await refund_agent(inv, order_id)
            if inv.failed:
                failed = re.sub(r"[^A-Z0-9]+", "_", inv.failed[0].upper())
                decision = insufficient(
                    f"SOURCE_UNAVAILABLE_{failed}", [k for k in inv.evidence], [order_id]
                )
            else:
                decision = decide(inv, claim, order_id)
                policies = await policy_agent(inv, decision.policy_topics)
                if len(policies) != len(decision.policy_topics):
                    decision = insufficient(
                        "POLICY_SOURCE_UNAVAILABLE", [k for k in inv.evidence], [order_id]
                    )
                else:
                    trace.emit(
                        case_id=inv.cid,
                        event_type="policy_decided",
                        actor="policy-agent",
                        decision_code=decision.issue.upper(),
                        evidence_refs=[
                            r for r in (inv.ref(f"policy:{t}") for t in decision.policy_topics) if r
                        ]
                        or None,
                    )

    output = build_output(inv, decision)
    inv.assign("verifier", "VERIFY_OUTPUT")
    verdict = verify(inv, output, decision)
    if verdict != "PASS":  # downgrade, never "fix" the numbers to make them pass
        output = build_output(
            inv, insufficient(f"VERIFICATION_{verdict}", [k for k in inv.evidence], order_ids[:1])
        )
    trace.emit(
        case_id=inv.cid,
        event_type="verification_completed",
        actor="verifier",
        decision_code=verdict if verdict == "PASS" else f"DOWNGRADE_{verdict}"[:80],
        evidence_refs=output["evidence_refs"][:20] or None,
        attributes={"primary_issue": output["assessment"]["primary_issue"], "claim": claim},
    )
    return output
