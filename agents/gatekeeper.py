from datetime import datetime, timedelta
from uagents import Agent, Context
from models import (ExecuteRequest, ApprovalRequest, ApprovalResponse,
                    ExecutionReport, Purchase, Decision)
from engines import delivery_check
from peers import PREFIX

agent = Agent(name="gatekeeper", seed=PREFIX + "gatekeeper", port=8004)

_pending: dict[str, dict] = {}    # mission_id → mission state
_decided: set[str] = set()        # "mission_id:item_id" — each decision accepted ONCE

def _buy(d: Decision) -> Purchase:
    """Real state machine. Payment is the ONE simulated line — swap in the
    Payment Protocol (or a retailer API) there and everything else stands."""
    p = Purchase(item_id=d.quote.item_id, recipient=d.quote.item_id,
                 retailer=d.quote.retailer, true_price=d.true_price,
                 saved_vs_sticker=d.saved_vs_sticker,
                 saved_vs_field=d.saved_vs_field, state="cart")
    p.state = "confirmed"                                   # order placed
    p.state = "paid"                                        # ← PAYMENT SIMULATED
    p.paid_at = datetime.utcnow()
    p.cancelable_until = p.paid_at + timedelta(minutes=15)  # undo window
    p.state = "receipt"                                     # simulated receipt
    return p

def _ask_kind(d: Decision, policy) -> str:
    if d.quote.is_substitute:
        return "substitution"
    if any(not x.verified for x in d.quote.discounts):
        return "unverified_discount"
    if d.quote.channel == "in_store" and d.quote.store_closes_in_hours is not None \
            and d.quote.store_closes_in_hours < policy.tight_pickup_hours:
        return "tight_pickup"
    return "over_allocation"

def _ask_text(d: Decision) -> str:
    q = d.quote
    eta = "pickup today" if q.pickup_today else f"eta {q.eta_days}d"
    return f"{q.retailer} · {q.channel} · true ${d.true_price:.2f} · {eta} — approve or skip?"

def _recheck(d: Decision, st: dict) -> tuple[bool, str]:
    """The gates re-run AT APPROVAL TIME: allocation · remaining cap · deadline."""
    policy = st["policy"]
    reserve = policy.budget_cap * policy.reserve_pct
    item_alloc = st["allocations"].get(d.quote.item_id, float("inf"))
    if d.true_price > item_alloc:
        return False, f"${d.true_price:.2f} over allocation ${item_alloc:.2f}"
    if st["spent"] + d.true_price > policy.budget_cap - reserve:
        return False, "would breach the remaining cap"
    ok, why = delivery_check(d.quote, policy.deadline)
    if not ok:
        return False, why
    return True, "gates re-passed at approval"

@agent.on_message(model=ExecuteRequest, replies={ExecutionReport})
async def execute(ctx: Context, sender: str, msg: ExecuteRequest):
    st = _pending.setdefault(msg.mission_id,
        {"picks": msg.picks, "policy": msg.policy, "allocations": msg.allocations,
         "purchases": [], "asks": [], "blocked": [], "spent": 0.0, "saved": 0.0})
    reserve = msg.policy.budget_cap * msg.policy.reserve_pct

    for d in msg.picks:
        key = f"{msg.mission_id}:{d.quote.item_id}"
        if d.status == "auto_buy":
            if key in _decided:                 # replay / double-fire → no double spend
                continue
            _decided.add(key)
            if st["spent"] + d.true_price <= msg.policy.budget_cap - reserve:
                p = _buy(d)
                st["purchases"].append(p)
                st["spent"] += p.true_price
                st["saved"] += max(d.saved_vs_field, 0.0)
            else:
                d.status = "blocked"
                d.reasons.append("would breach the cap — reporting, not overspending")
                st["blocked"].append(d)
        elif d.status == "ask":
            st["asks"].append(ApprovalRequest(  # ApprovalRequest objects, not Decisions
                mission_id=msg.mission_id, item_id=d.quote.item_id,
                recipient=d.quote.item_id, kind=_ask_kind(d, msg.policy),
                text=_ask_text(d), decision=d))
        elif d.status in ("vetoed", "rescue", "blocked"):
            st["blocked"].append(d)

    await ctx.send(sender, _report(msg.mission_id, st))

@agent.on_message(model=ApprovalResponse)
async def on_approval(ctx: Context, sender: str, msg: ApprovalResponse):
    st = _pending.get(msg.mission_id)
    if not st:
        return
    key = f"{msg.mission_id}:{msg.item_id}"
    if key in _decided:                         # double tap / stale retry → logged no-op
        ctx.logger.warning(f"duplicate decision for {key} — ignored")
        return
    _decided.add(key)
    ask = next((a for a in st["asks"] if a.item_id == msg.item_id), None)
    st["asks"] = [a for a in st["asks"] if a.item_id != msg.item_id]
    if ask is None:
        return
    if msg.approved:
        ok, why = _recheck(ask.decision, st)    # allocation · cap · deadline, NOW
        if ok:
            p = _buy(ask.decision)
            st["purchases"].append(p)
            st["spent"] += p.true_price
            st["saved"] += max(ask.decision.saved_vs_field, 0.0)
        else:
            ask.decision.status = "blocked"
            ask.decision.reasons.append(why)
            st["blocked"].append(ask.decision)
    else:
        ask.decision.status = "vetoed"
        ask.decision.reasons.append("skipped by the human — reported, not claimed")
        st["blocked"].append(ask.decision)
    await ctx.send(sender, _report(msg.mission_id, st))

def _report(mission_id: str, st: dict) -> ExecutionReport:
    return ExecutionReport(
        mission_id=mission_id, purchases=st["purchases"], asks=st["asks"],
        blocked=st["blocked"], spent=st["spent"], saved=st["saved"],
        complete=not st["asks"])

def reset() -> None:
    """Demo/test hook: clear every mission — zero carryover spend between runs."""
    _pending.clear()
    _decided.clear()

# HOSTED: _pending/_decided are module state — they die between invocations.
# Move both into ctx.storage (JSON-serialised), keyed by mission_id;
# reset() clears those keys instead.
