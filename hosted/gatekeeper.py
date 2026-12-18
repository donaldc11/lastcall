import json
from datetime import datetime, timedelta
from uagents import Context, Model
from pydantic.v1 import Field
from models import (ExecuteRequest, ApprovalRequest, ApprovalResponse,
                    ExecutionReport, Purchase, Decision, Policy)
from engines import delivery_check


class GateState(Model):
    policy: Policy
    allocations: dict[str, float]
    purchases: list[Purchase] = Field(default_factory=list)
    asks: list[ApprovalRequest] = Field(default_factory=list)
    blocked: list[Decision] = Field(default_factory=list)
    decided: set[str] = Field(default_factory=set)
    spent: float = 0.0
    saved: float = 0.0


def _key(mission_id: str) -> str:
    return f"lastcall:gate:v1:{mission_id}"


def _load(ctx: Context, mission_id: str):
    stored = ctx.storage.get(_key(mission_id))
    return GateState.model_validate(stored) if stored is not None else None


def _save(ctx: Context, mission_id: str, state: GateState) -> None:
    # The wire SDK encodes dates and sets in its JSON dump.
    ctx.storage.set(_key(mission_id), json.loads(state.model_dump_json()))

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

def _recheck(d: Decision, st: GateState) -> tuple[bool, str]:
    """The gates re-run AT APPROVAL TIME: allocation · remaining cap · deadline."""
    policy = st.policy
    reserve = policy.budget_cap * policy.reserve_pct
    item_alloc = st.allocations.get(d.quote.item_id, float("inf"))
    if d.true_price > item_alloc:
        return False, f"${d.true_price:.2f} over allocation ${item_alloc:.2f}"
    if st.spent + d.true_price > policy.budget_cap - reserve:
        return False, "would breach the remaining cap"
    ok, why = delivery_check(d.quote, policy.deadline)
    if not ok:
        return False, why
    return True, "gates re-passed at approval"

@agent.on_message(model=ExecuteRequest, replies={ExecutionReport})
async def execute(ctx: Context, sender: str, msg: ExecuteRequest):
    st = _load(ctx, msg.mission_id)
    if st is None:
        st = GateState(policy=msg.policy, allocations=msg.allocations)
    reserve = msg.policy.budget_cap * msg.policy.reserve_pct

    for d in msg.picks:
        key = d.quote.item_id
        if d.status == "auto_buy":
            if key in st.decided:                 # replay / double-fire → no double spend
                continue
            st.decided.add(key)
            if st.spent + d.true_price <= msg.policy.budget_cap - reserve:
                p = _buy(d)
                st.purchases.append(p)
                st.spent += p.true_price
                st.saved += max(d.saved_vs_field, 0.0)
            else:
                d.status = "blocked"
                d.reasons.append("would breach the cap — reporting, not overspending")
                st.blocked.append(d)
        elif d.status == "ask":
            if key in st.decided or any(a.item_id == key for a in st.asks):
                continue
            st.asks.append(ApprovalRequest(  # ApprovalRequest objects, not Decisions
                mission_id=msg.mission_id, item_id=d.quote.item_id,
                recipient=d.quote.item_id, kind=_ask_kind(d, msg.policy),
                text=_ask_text(d), decision=d))
        elif d.status in ("vetoed", "rescue", "blocked"):
            st.blocked.append(d)

    _save(ctx, msg.mission_id, st)
    await ctx.send(sender, _report(msg.mission_id, st))

@agent.on_message(model=ApprovalResponse)
async def on_approval(ctx: Context, sender: str, msg: ApprovalResponse):
    st = _load(ctx, msg.mission_id)
    if not st:
        return
    key = msg.item_id
    if key in st.decided:                         # double tap / stale retry → logged no-op
        ctx.logger.info(f"duplicate decision for {key} — ignored")
        return
    ask = next((a for a in st.asks if a.item_id == msg.item_id), None)
    if ask is None:
        return
    st.decided.add(key)
    st.asks = [a for a in st.asks if a.item_id != msg.item_id]
    if msg.approved:
        ok, why = _recheck(ask.decision, st)    # allocation · cap · deadline, NOW
        if ok:
            p = _buy(ask.decision)
            st.purchases.append(p)
            st.spent += p.true_price
            st.saved += max(ask.decision.saved_vs_field, 0.0)
        else:
            ask.decision.status = "blocked"
            ask.decision.reasons.append(why)
            st.blocked.append(ask.decision)
    else:
        ask.decision.status = "vetoed"
        ask.decision.reasons.append("skipped by the human — reported, not claimed")
        st.blocked.append(ask.decision)
    _save(ctx, msg.mission_id, st)
    await ctx.send(sender, _report(msg.mission_id, st))

def _report(mission_id: str, st: GateState) -> ExecutionReport:
    return ExecutionReport(
        mission_id=mission_id, purchases=st.purchases, asks=st.asks,
        blocked=st.blocked, spent=st.spent, saved=st.saved,
        complete=not st.asks)
