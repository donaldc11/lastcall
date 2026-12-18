from __future__ import annotations
from datetime import date, timedelta
from models import Quote, Decision, ListItem, Policy

STATUS_ORDER = {"auto_buy": 0, "ask": 1, "rescue": 2, "vetoed": 3, "blocked": 4}

def true_price(q: Quote) -> tuple[float, list[str]]:
    """true = sticker + tax + shipping − membership − coupons − cashback"""
    trace = [f"sticker ${q.sticker:.2f}"]
    total = q.sticker
    if q.channel == "online" and q.shipping:
        total += q.shipping
        trace.append(f"shipping +${q.shipping:.2f}")
    tax = round(q.sticker * q.tax_rate, 2)
    total += tax
    trace.append(f"tax +${tax:.2f}")
    for d in sorted(q.discounts, key=lambda d: -d.amount):
        total -= d.amount
        tag = "verified" if d.verified else "PROBABLE"
        trace.append(f"{d.kind} −${d.amount:.2f} ({d.source}, {tag})")
    return round(max(total, 0.0), 2), trace

def delivery_check(q: Quote, deadline: date) -> tuple[bool, str]:
    if q.channel == "in_store":
        if q.pickup_today:
            return True, "pickup today — no shipping gate"
        return False, "no pickup today"
    if q.eta_days is None:
        return False, "no delivery estimate — cannot verify Christmas"
    arrival = date.today() + timedelta(days=q.eta_days)
    buffer = (deadline - arrival).days
    if buffer >= 0:
        return True, f"arrives {arrival.isoformat()} — {buffer}d of buffer"
    return False, f"VETO: arrives {arrival.isoformat()} — after the deadline"

def route(q: Quote, policy: Policy) -> Decision:
    """The policy engine: auto-buy / ask / rescue / veto — never silent."""
    tp, trace = true_price(q)
    trace.insert(0, "LIVE quote" if q.live else "FIXTURE quote")
    saved = round(q.sticker - tp, 2)
    reasons: list[str] = []

    if not q.in_stock:
        return Decision(quote=q, true_price=tp, saved_vs_sticker=saved,
                        status="vetoed", reasons=["out of stock"], trace=trace)

    ok, why = delivery_check(q, policy.deadline)
    reasons.append(why)
    if not ok:
        return Decision(quote=q, true_price=tp, saved_vs_sticker=saved,
                        status="vetoed", reasons=reasons, trace=trace)

    unverified = [d for d in q.discounts if not d.verified]

    if q.channel == "in_store" and q.store_closes_in_hours is not None \
            and q.store_closes_in_hours < policy.tight_pickup_hours:
        reasons.append(f"pickup window tight — store closes in {q.store_closes_in_hours:.1f}h")
        return Decision(quote=q, true_price=tp, saved_vs_sticker=saved,
                        status="ask", reasons=reasons, trace=trace)

    if unverified and policy.ask_on_unverified_discount:
        reasons.append(f"{len(unverified)} unverified discount(s) — policy says ask, not guess")
        return Decision(quote=q, true_price=tp, saved_vs_sticker=saved,
                        status="ask", reasons=reasons, trace=trace)

    reasons.append("within allocation · discounts verified · gate passed")
    return Decision(quote=q, true_price=tp, saved_vs_sticker=saved,
                    status="auto_buy", reasons=reasons, trace=trace)

def route_with_allocation(q: Quote, policy: Policy, allocation: float) -> Decision:
    d = route(q, policy)
    if d.status == "auto_buy":
        if q.is_substitute and policy.ask_on_substitution:
            d.status = "ask"
            d.reasons.append("substitution — policy says the human taps this one")
        elif d.true_price > allocation:
            d.status = "rescue"
            d.reasons.append(f"true price ${d.true_price:.2f} over allocation ${allocation:.2f} — hunting a stand-in")
    return d

def savings_vs_field(decisions: list[Decision], policy: Policy) -> dict[str, float]:
    """One source of truth for 'SAVED': the winning true price minus the best
    alternative that could also have made the deadline — or, for a rescue, the
    vetoed original. Board, report and pitch all quote this number."""
    by_item: dict[str, list[Decision]] = {}
    for d in decisions:
        by_item.setdefault(d.quote.item_id, []).append(d)
    out: dict[str, float] = {}
    for iid, ds in by_item.items():
        winners = [d for d in ds if d.status in ("auto_buy", "ask")]
        if not winners:
            continue
        best = min(d.true_price for d in winners)
        alts = [d.true_price for d in ds
                if d not in winners and delivery_check(d.quote, policy.deadline)[0]]
        if not alts:                       # rescue: the vetoed original is the baseline
            alts = [d.true_price for d in ds if d.status == "vetoed"]
        out[iid] = round(max(alts) - best, 2) if alts else 0.0
    return out

def rank(decisions: list[Decision]) -> list[Decision]:
    return sorted(decisions, key=lambda d: (STATUS_ORDER[d.status], d.true_price))

def best_for_item(decisions: list[Decision]) -> Decision | None:
    live = [d for d in decisions if d.status in ("auto_buy", "ask")]
    return rank(live)[0] if live else None

def rescue_spec(item: ListItem) -> dict:
    """LLM in prod (llm.rescue_spec); deterministic fallback here."""
    return {
        "category": item.query,
        "must_have": [],
        "price_ceiling": item.allocation,
        "gift_fit": "same category, comparable specs, still exciting to unwrap",
    }

def format_report(purchases, asks, blocked, spent, saved, cap) -> str:
    lines = ["🎁 MISSION REPORT", ""]
    for p in purchases:
        lines.append(f"  ✓ {p.recipient:<8} {p.retailer:<18} ${p.true_price:>7.2f}   "
                     f"beat the field by ${p.saved_vs_field:.2f}")
    for a in asks:
        lines.append(f"  ⏸ {a.recipient:<8} awaiting your call: {a.text}")
    for b in blocked:
        lines.append(f"  🪨 {b.quote.item_id:<8} blocked — {'; '.join(b.reasons)}")
    lines += ["", f"  SPENT ${spent:.2f} of ${cap:.2f}   SAVED ${saved:.2f} vs the deals we beat",
              "  Simulated receipts — no real purchases. Merry Christmas. 🎄"]
    return "\n".join(lines)
