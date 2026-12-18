import json
from datetime import date, datetime, timezone
from time import time
from uuid import uuid4
from pydantic.v1 import Field
from uagents import Context, Model, Protocol
from uagents_core.contrib.protocols.chat import (
    chat_protocol_spec, ChatAcknowledgement, ChatMessage, TextContent,
    StartSessionContent, EndSessionContent)
from models import (HuntRequest, QuoteBatch, StackRequest, DecisionBatch,
                    ExecuteRequest, ExecutionReport, ApprovalResponse, ListItem, Policy, Quote, Decision)
from peers import peer
import engines, fixtures, llm


chat = Protocol(spec=chat_protocol_spec)
SCOUT_TIMEOUT_S = 20
SCOUT_EMPTY_GRACE_S = 45
_ACTIVE_KEY = "lastcall:mission:v1:awaiting_scouts"


class Session(Model):
    mission_id: str
    items: list[ListItem]
    policy: Policy
    sender: str
    scout_deadline: float
    quotes: dict[str, list[Quote]] = Field(default_factory=dict)
    batches: dict[str, int] = Field(default_factory=dict)
    decisions: dict[str, list[Decision]] = Field(default_factory=dict)
    rescues: set[str] = Field(default_factory=set)
    declined: set[str] = Field(default_factory=set)
    stacked: bool = False
    stacked_lock: int | None = None
    phase: int = 0
    pending_ask: str | None = None


def _session_key(mission_id: str) -> str:
    return f"lastcall:mission:v1:{mission_id}"


def _sender_key(sender: str) -> str:
    return f"lastcall:sender:v1:{sender}"


def _load(ctx: Context, mission_id: str):
    raw = ctx.storage.get(_session_key(mission_id))
    if raw is None:
        return None
    st = Session.model_validate(raw)
    return st if ctx.storage.get(_sender_key(st.sender)) == mission_id else None


def _save(ctx: Context, st: Session) -> None:
    ctx.storage.set(_session_key(st.mission_id), json.loads(st.model_dump_json()))


def _track(ctx: Context, mission_id: str, deadline: float | None = None) -> None:
    active = dict(ctx.storage.get(_ACTIVE_KEY) or {})
    if deadline is None:
        active.pop(mission_id, None)
    else:
        active[mission_id] = deadline
    ctx.storage.set(_ACTIVE_KEY, active)


def _chat_message(content: list) -> ChatMessage:
    return ChatMessage(timestamp=datetime.now(timezone.utc), msg_id=uuid4(), content=content)


def _reply(text: str) -> ChatMessage:
    return _chat_message([TextContent(type="text", text=text)])


def _allocations(st: Session) -> dict:
    return {i.id: i.allocation for i in st.items}

async def _stack(ctx: Context, st: Session, quotes: list):
    """One dispatch per phase — never re-fires as quotes trickle in."""
    if not quotes or st.stacked_lock == st.phase:
        return
    st.stacked_lock = st.phase
    _save(ctx, st)
    await ctx.send(peer("stacker"), StackRequest(
        mission_id=st.mission_id, quotes=quotes,
        policy=st.policy, allocations=_allocations(st)))   # ACTIVE mission's policy

@agent.on_interval(period=1.0, messages={ChatMessage, StackRequest})
async def _hunt_timeout(ctx: Context):
    active = dict(ctx.storage.get(_ACTIVE_KEY) or {})
    now = time()
    for mission_id, deadline in active.items():
        if deadline > now:
            continue
        st = _load(ctx, mission_id)
        if not st or st.stacked:
            _track(ctx, mission_id)
            continue
        quotes = [q for batch in st.quotes.values() for q in batch]
        if not quotes and now < deadline + SCOUT_EMPTY_GRACE_S:
            continue
        _track(ctx, mission_id)
        if not quotes:
            await ctx.send(st.sender, _reply("No scout quotes arrived. No order was placed; try the mission again."))
            continue
        st.stacked = True
        _save(ctx, st)
        await _stack(ctx, st, quotes)
        await ctx.send(st.sender, _reply("⏱ Scout timeout — stacking what landed."))


@chat.on_message(ChatAcknowledgement)
async def on_ack(ctx: Context, sender: str, msg: ChatAcknowledgement):
    pass


@chat.on_message(ChatMessage)
async def on_user(ctx: Context, sender: str, msg: ChatMessage):
    await ctx.send(sender, ChatAcknowledgement(
        timestamp=datetime.now(timezone.utc), acknowledged_msg_id=msg.msg_id))
    text = " ".join(part.text for part in msg.content if isinstance(part, TextContent)).strip()
    if not text:
        return
    current = ctx.storage.get(_sender_key(sender))
    st = _load(ctx, current) if current else None
    if st is None:
        await ctx.send(sender, _chat_message([StartSessionContent(type="start-session")]))

    # A pending ask consumes APPROVE/SKIP before any new brief.
    word = text.lower().strip(" !.")
    if st and st.pending_ask and word in ("approve", "skip"):
        item_id = st.pending_ask
        st.pending_ask = None                 # consumed once — no replay
        _save(ctx, st)
        await ctx.send(peer("gatekeeper"), ApprovalResponse(
            mission_id=st.mission_id, item_id=item_id, approved=(word == "approve")))
        return

    # ── new mission ──
    brief = llm.parse_brief(text)     # None → deterministic fallback below
    if brief:
        items = [ListItem(**i) for i in brief["items"]]
        policy = Policy(budget_cap=brief["budget_cap"], deadline=date.fromisoformat(brief["deadline"]))
        zip_code = brief.get("zip_code", "94103")
    else:
        items, policy, zip_code = fixtures.DEMO_ITEMS, fixtures.DEMO_POLICY, "94103"

    mission_id = f"m-{uuid4().hex}"
    st = Session(mission_id=mission_id, items=items, policy=policy,
                 sender=sender, scout_deadline=time() + SCOUT_TIMEOUT_S)
    if current:
        _track(ctx, current)
    ctx.storage.set(_sender_key(sender), mission_id)
    _save(ctx, st)
    await ctx.send(sender, _reply(
        f"🎯 Mission accepted: {len(items)} gifts, ${policy.budget_cap:.0f} cap, "
        f"everything in hand by {policy.deadline.isoformat()}. Hunting now — "
        f"big box, online, and the off-price rack."))

    for it in items:
        for scout in ("price_scout", "local_scout"):
            await ctx.send(peer(scout), HuntRequest(mission_id=mission_id, item=it, zip_code=zip_code))
    current_state = _load(ctx, mission_id)
    if current_state and not current_state.stacked:
        _track(ctx, mission_id, time() + SCOUT_TIMEOUT_S)

@agent.on_message(model=QuoteBatch)
async def on_quotes(ctx: Context, sender: str, msg: QuoteBatch):
    st = _load(ctx, msg.mission_id)
    if not st:
        return
    st.quotes.setdefault(msg.item_id, []).extend(msg.quotes)

    if msg.item_id in st.rescues:             # substitute quotes → re-stack one item
        subs = [q for q in st.quotes[msg.item_id] if q.is_substitute]
        _save(ctx, st)
        if subs:
            await _stack(ctx, st, subs)
        elif msg.item_id not in st.declined:  # no substitute found → honest decline
            st.declined.add(msg.item_id)
            _save(ctx, st)
            item = next(i for i in st.items if i.id == msg.item_id)
            await ctx.send(st.sender, _reply(
                f"🪨 {item.recipient}: could not verify before "
                f"{st.policy.deadline.isoformat()} — reported, not claimed."))
        return

    st.batches[msg.item_id] = st.batches.get(msg.item_id, 0) + 1
    _save(ctx, st)
    if st.stacked:
        return
    # wait for BOTH scouts per item — or the timeout fires first
    if all(st.batches.get(i.id, 0) >= 2 for i in st.items):
        st.stacked = True
        _track(ctx, msg.mission_id)
        _save(ctx, st)
        await _stack(ctx, st, [q for v in st.quotes.values() for q in v])

@agent.on_message(model=DecisionBatch)
async def on_decisions(ctx: Context, sender: str, msg: DecisionBatch):
    st = _load(ctx, msg.mission_id)
    if not st:
        return
    user = st.sender
    by_item: dict[str, list] = {}
    for d in msg.decisions:
        st.decisions.setdefault(d.quote.item_id, []).append(d)
        by_item.setdefault(d.quote.item_id, []).append(d)
    _save(ctx, st)

    picks = []
    for item_id, ds in by_item.items():
        best = engines.best_for_item(ds)
        if best is None:
            item = next(i for i in st.items if i.id == item_id)
            if item_id in st.rescues:
                if item_id not in st.declined:     # honest decline — once, no loop
                    st.declined.add(item_id)
                    _save(ctx, st)
                    await ctx.send(user, _reply(
                        f"🪨 {item.recipient}: could not verify before "
                        f"{st.policy.deadline.isoformat()} — reported, not claimed."))
                continue
            st.rescues.add(item_id)                # everything vetoed → RESCUE
            st.phase += 1
            _save(ctx, st)
            spec = llm.rescue_spec(item.query, item.allocation) or engines.rescue_spec(item)
            await ctx.send(user, _reply(
                f"🔄 {item.recipient}'s pick can't make it — finding a stand-in "
                f"that's in budget and lands by {st.policy.deadline.isoformat()}…"))
            await ctx.send(peer("price_scout"), HuntRequest(
                mission_id=msg.mission_id, item=item,
                zip_code="94103", rescue_spec=spec))
            continue
        if best.quote.is_substitute:                  # the evidence, on the record
            q = best.quote
            await ctx.send(user, _reply(
                f"🔄 Stand-in verified: {q.retailer} · ${best.true_price:.2f} landed · "
                f"{'pickup today' if q.pickup_today else f'eta {q.eta_days}d'} · "
                f"passes every gate — approve to buy."))
        picks.append(best)

    if picks:
        # one source of truth for SAVED — the same number the board and pitch quote
        savings = engines.savings_vs_field(
            [d for ds in st.decisions.values() for d in ds], st.policy)
        for p in picks:
            p.saved_vs_field = savings.get(p.quote.item_id, 0.0)
        await ctx.send(peer("gatekeeper"), ExecuteRequest(
            mission_id=msg.mission_id, picks=picks, policy=st.policy,
            allocations=_allocations(st)))

@agent.on_message(model=ExecutionReport)
async def on_report(ctx: Context, sender: str, msg: ExecutionReport):
    st = _load(ctx, msg.mission_id)
    if not st:
        return
    user = st.sender
    st.pending_ask = msg.asks[0].item_id if msg.asks else None
    _save(ctx, st)
    for a in msg.asks:
        await ctx.send(user, _reply(f"⏸ {a.text}  — reply APPROVE or SKIP"))
    if msg.complete:
        await ctx.send(user, _reply(engines.format_report(
            msg.purchases, msg.asks, msg.blocked, msg.spent, msg.saved,
            st.policy.budget_cap)))
        await ctx.send(user, _chat_message([EndSessionContent(type="end-session")]))

agent.include(chat, publish_manifest=True)
