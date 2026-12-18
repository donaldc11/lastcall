from datetime import datetime, timedelta
from uagents import Agent, Context
from models import ExecuteRequest, ApprovalResponse, ExecutionReport, Purchase
from peers import PREFIX

agent = Agent(name="gatekeeper", seed=PREFIX + "gatekeeper", port=8004)

_pending: dict[str, dict] = {}   # mission_id → {picks, policy, purchases, asks, blocked}

def _buy(d) -> Purchase:
    """Real state machine. Payment is the ONE simulated line — swap in the
    Payment Protocol (or a retailer API) there and everything else stands."""
    p = Purchase(item_id=d.quote.item_id, recipient=d.quote.item_id,
                 retailer=d.quote.retailer, true_price=d.true_price,
                 saved_vs_sticker=d.saved_vs_sticker, state="cart")
    p.state = "confirmed"                                   # order placed
    p.state = "paid"                                        # ← PAYMENT SIMULATED
    p.paid_at = datetime.utcnow()
    p.cancelable_until = p.paid_at + timedelta(minutes=15)  # undo window
    p.state = "receipt"
    return p

@agent.on_message(model=ExecuteRequest, replies={ExecutionReport})
async def execute(ctx: Context, sender: str, msg: ExecuteRequest):
    st = _pending.setdefault(msg.mission_id,
        {"picks": msg.picks, "policy": msg.policy, "purchases": [],
         "asks": [], "blocked": [], "spent": 0.0, "saved": 0.0})
    reserve = msg.policy.budget_cap * msg.policy.reserve_pct

    for d in msg.picks:
        if d.status == "auto_buy":
            if st["spent"] + d.true_price <= msg.policy.budget_cap - reserve:
                p = _buy(d)
                st["purchases"].append(p)
                st["spent"] += p.true_price
                st["saved"] += max(d.saved_vs_sticker, 0.0)
            else:
                d.status = "blocked"
                d.reasons.append("would breach the cap — reporting, not overspending")
                st["blocked"].append(d)
        elif d.status == "ask":
            st["asks"].append(d)
        elif d.status in ("vetoed", "rescue", "blocked"):
            st["blocked"].append(d)

    await ctx.send(sender, ExecutionReport(
        mission_id=msg.mission_id, purchases=st["purchases"], asks=st["asks"],
        blocked=st["blocked"], spent=st["spent"], saved=st["saved"],
        complete=not st["asks"]))

@agent.on_message(model=ApprovalResponse)
async def on_approval(ctx: Context, sender: str, msg: ApprovalResponse):
    st = _pending.get(msg.mission_id)
    if not st:
        return
    st["asks"] = [a for a in st["asks"] if a.quote.item_id != msg.item_id]
    if msg.approved:
        d = next((a for a in st["asks"] if a.quote.item_id == msg.item_id), None) \
            or next((p for p in st["picks"] if p.quote.item_id == msg.item_id), None)
        if d:
            p = _buy(d)
            st["purchases"].append(p)
            st["spent"] += p.true_price
            st["saved"] += max(d.saved_vs_sticker, 0.0)
    await ctx.send(sender, ExecutionReport(
        mission_id=msg.mission_id, purchases=st["purchases"], asks=st["asks"],
        blocked=st["blocked"], spent=st["spent"], saved=st["saved"],
        complete=not st["asks"]))
