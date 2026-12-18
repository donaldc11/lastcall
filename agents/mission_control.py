from datetime import date
from uagents import Agent, Context, Protocol
from uagents_core.contrib.protocols.chat import (
    chat_protocol_spec, ChatMessage, TextContent, StartSessionContent, EndSessionContent)
from models import (HuntRequest, QuoteBatch, StackRequest, DecisionBatch,
                    ExecuteRequest, ExecutionReport, ApprovalResponse, Mission, ListItem, Policy)
from peers import peer, PREFIX
import engines, fixtures, llm

agent = Agent(name="mission_control", seed=PREFIX + "mission_control",
              port=8000, mailbox=True)          # mailbox → ASI:One discoverable

chat = Protocol(spec=chat_protocol_spec, replica=True)
_sessions: dict[str, dict] = {}    # sender → mission state

def _reply(text: str) -> ChatMessage:
    return ChatMessage(text_content=[TextContent(type="text", content=text)])

@chat.on_message(ChatMessage)
async def on_user(ctx: Context, sender: str, msg: ChatMessage):
    text = " ".join(getattr(c, "content", "") for c in msg.text_content).strip()
    if not text:
        return
    if sender not in _sessions:
        await ctx.send(sender, ChatMessage(text_content=[StartSessionContent()]))

    brief = llm.parse_brief(text)     # None → deterministic fallback below
    if brief:
        items = [ListItem(**i) for i in brief["items"]]
        policy = Policy(budget_cap=brief["budget_cap"], deadline=date.fromisoformat(brief["deadline"]))
        zip_code = brief.get("zip_code", "94103")
    else:
        items, policy, zip_code = fixtures.DEMO_ITEMS, fixtures.DEMO_POLICY, "94103"

    mission_id = f"m-{len(_sessions)}-{sender[:6]}"
    _sessions[sender] = {"mission_id": mission_id, "items": items, "policy": policy,
                         "quotes": {}, "decisions": {}, "sender": sender, "rescues": set()}
    await ctx.send(sender, _reply(
        f"🎯 Mission accepted: {len(items)} gifts, ${policy.budget_cap:.0f} cap, "
        f"everything in hand by {policy.deadline.isoformat()}. Hunting now — "
        f"big box, online, and the off-price rack."))

    for it in items:
        for scout in ("price_scout", "local_scout"):
            await ctx.send(peer(scout), HuntRequest(mission_id=mission_id, item=it, zip_code=zip_code))

@agent.on_message(model=QuoteBatch)
async def on_quotes(ctx: Context, sender: str, msg: QuoteBatch):
    st = next((s for s in _sessions.values() if s["mission_id"] == msg.mission_id), None)
    if not st:
        return
    st["quotes"].setdefault(msg.item_id, []).extend(msg.quotes)
    expected = 2 * len(st["items"])
    got = sum(len(v) > 0 for v in st["quotes"].values())
    if len(st["quotes"]) >= len(st["items"]) and got >= 1:
        await ctx.send(peer("stacker"), StackRequest(
            mission_id=msg.mission_id, quotes=[q for v in st["quotes"].values() for q in v]))

@agent.on_message(model=DecisionBatch)
async def on_decisions(ctx: Context, sender: str, msg: DecisionBatch):
    st = next((s for s in _sessions.values() if s["mission_id"] == msg.mission_id), None)
    if not st:
        return
    by_item: dict[str, list] = {}
    for d in msg.decisions:
        by_item.setdefault(d.quote.item_id, []).append(d)

    picks = []
    for item_id, ds in by_item.items():
        best = engines.best_for_item(ds)
        if best is None:                       # everything vetoed → RESCUE
            item = next(i for i in st["items"] if i.id == item_id)
            if item_id not in st["rescues"]:
                st["rescues"].add(item_id)
                spec = llm.rescue_spec(item.query, item.allocation) or engines.rescue_spec(item)
                await ctx.send(sender, _reply(
                    f"🔄 {item.recipient}'s pick can't make it — finding a stand-in "
                    f"that's in budget and lands by {st['policy'].deadline.isoformat()}…"))
                await ctx.send(peer("price_scout"), HuntRequest(
                    mission_id=msg.mission_id, item=item,
                    zip_code="94103", rescue_spec=spec))
            continue
        picks.append(best)

    if picks:
        await ctx.send(peer("gatekeeper"), ExecuteRequest(
            mission_id=msg.mission_id, picks=picks, policy=st["policy"]))

@agent.on_message(model=ExecutionReport)
async def on_report(ctx: Context, sender: str, msg: ExecutionReport):
    st = next((s for s in _sessions.values() if s["mission_id"] == msg.mission_id), None)
    if not st:
        return
    user = st["sender"]
    for a in msg.asks:
        await ctx.send(user, _reply(f"⏸ {a.text}  — reply APPROVE or SKIP"))
    if msg.complete:
        await ctx.send(user, _reply(engines.format_report(
            msg.purchases, msg.asks, msg.blocked, msg.spent, msg.saved,
            st["policy"].budget_cap)))
        await ctx.send(user, ChatMessage(text_content=[EndSessionContent()]))

@chat.on_message(ChatMessage)  # approvals arrive as plain chat text
async def on_approval_text(ctx: Context, sender: str, msg: ChatMessage):
    text = " ".join(getattr(c, "content", "") for c in msg.text_content).strip().lower()
    st = _sessions.get(sender)
    if not st or text not in ("approve", "skip"):
        return
    pending = st.get("pending_ask")
    if pending:
        await ctx.send(peer("gatekeeper"), ApprovalResponse(
            mission_id=st["mission_id"], item_id=pending, approved=(text == "approve")))

agent.include(chat, publish_manifest=True)
