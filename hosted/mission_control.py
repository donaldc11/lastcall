import json
from asyncio import sleep
import re
import os
from datetime import date, datetime, timedelta, timezone
from typing import Optional
from time import time
from uuid import uuid4
from pydantic.v1 import Field
from uagents import Context, Model, Protocol
from uagents_core.contrib.protocols.chat import (
    chat_protocol_spec, ChatAcknowledgement, ChatMessage, TextContent, StartSessionContent,
)
from models import (HuntRequest, QuoteBatch, StackRequest, DecisionBatch,
                    ExecuteRequest, ExecutionReport, ApprovalRequest, ApprovalResponse, ListItem, Policy, Quote, Decision)
from peers import peer
import engines, fixtures, llm


chat = Protocol(spec=chat_protocol_spec)
SCOUT_TIMEOUT_S = 20
SCOUT_EMPTY_GRACE_S = 45
_ACTIVE_KEY = "lastcall:mission:v1:awaiting_scouts"
_MISSION_CONTROL_ADDRESS = "agent1qd0mng50vrgd8rmjrw65lf3nsxrmf83u7p9fkmtn92yulmfhuazfqsh7t5c"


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
    approval: ApprovalRequest | None = None
    shown_ask: str | None = None
    submitted_item: str | None = None
    submitted_action: str | None = None
    result: str | None = None
    receipt_summary: str | None = None
    scout_quotes: dict[str, dict[str, int]] = Field(default_factory=dict)
    ranked: dict[str, Decision] = Field(default_factory=dict)
    execution: ExecutionReport | None = None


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
            st.result = "No scout quotes arrived. No order was placed."
            _save(ctx, st)
            continue
        st.stacked = True
        _save(ctx, st)
        await _stack(ctx, st, quotes)



@chat.on_message(ChatAcknowledgement)
async def on_ack(ctx: Context, sender: str, msg: ChatAcknowledgement):
    pass


def _budget(st: Session) -> str:
    cap = st.policy.budget_cap
    spent = st.execution.spent if st.execution else 0.0
    free = max(0.0, cap - spent)
    reserve = cap * st.policy.reserve_pct
    return f"Budget: ${spent:.2f} simulated spend, ${free:.2f} left of ${cap:.2f}, including ${reserve:.2f} reserve."


def _hold(st: Session) -> str:
    ask = st.approval
    if ask is None:
        return "No pending hold."
    item = next(i for i in st.items if i.id == ask.item_id)
    q = ask.decision.quote
    quoted_day = date.fromisoformat(q.fetched_at[:10]) if q.fetched_at else date.today()
    fulfillment = (f"pickup {quoted_day.isoformat()}" if q.pickup_today else
                   f"estimated arrival {(quoted_day + timedelta(days=q.eta_days)).isoformat()}" if q.eta_days is not None else
                   "arrival unverified")
    return (f"Gatekeeper hold for {item.recipient}: {item.query}. {q.retailer}, ${ask.decision.true_price:.2f} landed, "
            f"{fulfillment}, deadline {st.policy.deadline.isoformat()}. Reason: {ask.kind.replace('_', ' ')}. "
            "Type APPROVE or SKIP. No real money is spent.")


def _status(st: Session, trace=True) -> str:
    lines = []
    if trace:
        for role, label in (("price_scout", "Price Scout"), ("local_scout", "Local Scout")):
            counts = st.scout_quotes.get(role, {})
            if counts:
                count_text = ", ".join(f"{i.recipient} {counts[i.id]}" for i in st.items if i.id in counts)
                lines.append(f"{label} quote counts: {count_text}.")
            else:
                lines.append(f"{label}: no quote batches recorded yet.")
        if st.decisions:
            for item in st.items:
                picked = st.ranked.get(item.id)
                ds = st.decisions.get(item.id, [])
                if picked:
                    first_reason = picked.reasons[0] if picked.reasons else "passes the item and deadline gates"
                    why = first_reason + ("; substitute after rescue" if picked.quote.is_substitute else "")
                    basis = "source-backed" if picked.quote.live else "fixture"
                    lines.append(f"Stacker / {item.recipient}: {picked.quote.retailer} ${picked.true_price:.2f}, {picked.status} ({why}; {basis}).")
                elif ds:
                    rejected = ds[-1]
                    why = rejected.reasons[0] if rejected.reasons else rejected.status
                    lines.append(f"Stacker / {item.recipient}: no eligible pick ({why}).")
        else:
            lines.append("Stacker: no result recorded yet.")
    if st.result:
        lines.append(st.result)
    if st.execution:
        names = {i.id: i.recipient for i in st.items}
        for receipt in st.execution.purchases:
            if receipt.state == "receipt":
                name = names.get(receipt.item_id, receipt.item_id)
                ref = f"{st.mission_id}-{receipt.item_id}"
                lines.append(f"Simulated order completed for {name} at {receipt.retailer}: ${receipt.true_price:.2f}. Receipt reference {ref}.")
        for blocked in st.execution.blocked:
            if any("skipped by the human" in r for r in blocked.reasons):
                item = blocked.quote.item_id
                name = names.get(item, item)
                lines.append(f"Gatekeeper skipped {name}. No order placed for that item.")
    if st.submitted_item and (not st.execution or any(a.item_id == st.submitted_item for a in st.execution.asks)):
        lines.append(f"Gatekeeper has not yet confirmed your {st.submitted_action} decision. Type STATUS again shortly.")
    elif st.approval:
        lines.append(_hold(st))
    elif st.receipt_summary:
        lines.extend(("No pending hold.", st.receipt_summary))
    else:
        lines.append("No approval is ready yet. Type STATUS again shortly.")
    lines.append(_budget(st))
    return "\n".join(lines)


_WELCOME = (
    "I'm LastCall. I send two scouts to find gifts, compare prices and deadlines, and ask before a risky pickup or a swap.\n\n"
    "START LASTCALL: run the five-gift demo with a $300 budget.\n"
    "LASTCALL STATUS: see scout finds, ranked picks, budget and any hold.\n"
    "APPROVE or SKIP: choose only after a hold is shown.\n\n"
    "Demo offers and purchases are simulated. No real orders or charges."
)
_DEMO_STARTERS = (
    "show me what you can do", "tell me what you were created to do",
    "show me the lastcall demo", "run the lastcall demo",
)


_RELEASE_LATEST_KEY = "lastcall:release-check:v1:latest-verified-demo"
_MEMORY_STORE_ADDRESS = "agent1qf27njpy06ug2t204404a27wkdz4ltwdtht0qfqnar555axygwrz6a2pu8h"
_RELEASE_CREATORS = {
    "market": ("Market Scout: your 3 hackathon purchases, picked from your profile", "danny"),
    "benchmark": ("Benchmark: test your AI agent and find what breaks before buyers do", "alistairbowieclark"),
    "memory": ("Memory Store: trustworthy memory with corrections + confidence", "jasimarshad"),
}


class AddEvent(Model):
    request_id: str
    text: str
    source: str = "user_said"
    confidence: str = "high"
    who: Optional[str] = None
    event_type: Optional[str] = None


class EventAck(Model):
    request_id: str
    message: str


_MEMO_ID = re.compile(r"^lastcall-qa-[a-f0-9]{12}$")
_SYNTHETIC_SAFE = ("budget", "deadline", "quote", "approval", "fixture", "scenario", "help", "status", "rescue", "simulation")
_SENSITIVE_MARKERS = re.compile(r"(?:https?://\S*?[?&](?:token|key|secret|sig)=|\b[^\s@]+@[^\s@]+\.[^\s@]+\b|\b\d{3}[-.]\d{2}[-.]\d{4}\b)", re.I)


def _release_text(value, n):
    if not isinstance(value, str):
        raise ValueError("Expected synthetic text.")
    clean = " ".join(value.split())
    if not clean or len(clean) > n or _SENSITIVE_MARKERS.search(clean):
        raise ValueError("Use short synthetic evidence without contact details or credentials.")
    return clean


def _release_key(run_id: str) -> str:
    return f"lastcall:release-check:v1:{run_id}"


def _release_owner_key(sender: str) -> str:
    return f"lastcall:release-check:v1:sender:{sender}"


def _release_operators() -> set:
    return {item.strip() for item in os.environ.get("LC_RELEASE_OPERATORS", "").split(",") if item.strip()}


def _review_release(raw: str) -> dict:
    if len(raw) > 3700:
        raise ValueError("The evidence card is too long.")
    try:
        card = json.loads(raw)
    except (ValueError, RecursionError):
        raise ValueError("The evidence card is not valid JSON.") from None
    if not isinstance(card, dict) or set(card) != {"market", "benchmark"}:
        raise ValueError("Include Market Scout and Benchmark evidence only. Mission Control calls Memory Store.")
    trace = {}
    for role in ("market", "benchmark"):
        row = card.get(role)
        if not isinstance(row, dict) or (row.get("title"), row.get("creator")) != _RELEASE_CREATORS[role]:
            raise ValueError("A title or creator does not match an acquired listing.")
        trace[role] = row
    case = _release_text(trace["market"].get("suggested_case"), 220)
    if not any(w in case.lower() for w in _SYNTHETIC_SAFE):
        raise ValueError("Only a normal functional LastCall scenario can be imported.")
    if trace["benchmark"].get("tested_case") != case:
        raise ValueError("Benchmark did not exercise the selected Market Scout case.")
    verdict = trace["benchmark"].get("verdict")
    if verdict not in ("pass", "fail", "inconclusive"):
        raise ValueError("Enter the observed Benchmark verdict.")
    return {"case": case, "verdict": verdict, "result": _release_text(trace["benchmark"].get("result"), 300)}


def _release_summary(run_id: str, record: dict) -> str:
    m = _RELEASE_CREATORS["market"][1]
    b = _RELEASE_CREATORS["benchmark"][1]
    z = _RELEASE_CREATORS["memory"][1]
    ack = record.get("memory_ack")
    if not ack:
        decision = "HOLD: no Memory Store acknowledgment yet. Type RELEASE STATUS to check."
    elif record["verdict"] != "pass":
        decision = "HOLD: Benchmark did not pass the selected case. Review its finding before release."
    else:
        decision = "READY FOR HUMAN REVIEW: case passed and the synthetic result was recorded. Nothing is released automatically."
    return (f"LastCall release check {run_id}\n"
            f"Market Scout ({m}), case selected by the operator: {record['case']}\n"
            f"Benchmark ({b}), operator imported {record['verdict'].upper()}: {record['result']}\n"
            f"Memory Store ({z}): {'acknowledged this synthetic run' if ack else 'unconfirmed'}\n"
            f"{decision}")


@agent.on_message(model=EventAck)
async def _on_release_memory_ack(ctx: Context, sender: str, msg: EventAck):
    if sender != _MEMORY_STORE_ADDRESS or not _MEMO_ID.fullmatch(msg.request_id):
        return
    key = _release_key(msg.request_id)
    record = ctx.storage.get(key)
    if not isinstance(record, dict) or record.get("memory_ack"):
        return
    # Do not echo or retain the shared-book agent's other contents.
    message = " ".join(msg.message.strip().lower().split())
    if not message.startswith(("got it. i'll remember that (", "logged", "recorded", "remembered")):
        return
    record["memory_ack"] = True
    ctx.storage.set(key, record)
    ctx.storage.set(_RELEASE_LATEST_KEY, msg.request_id)


def _normalize_chat_text(text: str) -> str:
    # The ASI:One composer auto-prefixes messages to an agent with its own mention.
    # Strip only this agent's exact address, never a different recipient's mention.
    link = r"\[\s*@?Mission Control\s*\]\(https://asi1\.ai/ai/" + _MISSION_CONTROL_ADDRESS + r"\)"
    mention = r"@" + _MISSION_CONTROL_ADDRESS
    return re.sub(r"^\s*(?:" + link + "|" + mention + r")(?=\s|[:,]|$)[\s:,]*", "", text, count=1, flags=re.IGNORECASE).strip()


@chat.on_message(ChatMessage)
async def on_user(ctx: Context, sender: str, msg: ChatMessage):
    ack = ChatAcknowledgement(timestamp=datetime.now(timezone.utc), acknowledged_msg_id=msg.msg_id)
    raw = " ".join(part.text for part in msg.content if isinstance(part, TextContent)).strip()
    text = _normalize_chat_text(raw)
    if not text:
        if any(isinstance(part, StartSessionContent) for part in msg.content):
            key = "lastcall:welcome:v1:" + str(getattr(ctx, "session", sender))
            if ctx.storage.get(key) is None:
                ctx.storage.set(key, True)
                await ctx.send(sender, _reply(_WELCOME))
        await ctx.send(sender, ack)
        return
    current = ctx.storage.get(_sender_key(sender))
    st = _load(ctx, current) if current else None
    word = text.lower().strip(" !.?")
    if word in ("release status", "lastcall release status"):
        run_id = ctx.storage.get(_release_owner_key(sender))
        if not run_id and sender in _release_operators():
            run_id = ctx.storage.get(_RELEASE_LATEST_KEY)
        record = ctx.storage.get(_release_key(run_id)) if run_id else None
        answer = _release_summary(run_id, record) if record else "No imported release check in this chat."
        await ctx.send(sender, _reply(answer))
        await ctx.send(sender, ack)
        return
    if text.lower().startswith("release check:"):
        if sender not in _release_operators():
            await ctx.send(sender, _reply("Only the demo operator can import release evidence."))
            await ctx.send(sender, ack)
            return
        try:
            record = _review_release(text.split(":", 1)[1].strip())
        except ValueError as e:
            await ctx.send(sender, _reply(str(e)))
            await ctx.send(sender, ack)
            return
        previous = ctx.storage.get(_release_owner_key(sender))
        stored = ctx.storage.get(_release_key(previous)) if previous else None
        if isinstance(stored, dict) and all(stored.get(k) == v for k, v in record.items()):
            await ctx.send(sender, _reply(_release_summary(previous, stored)))
            await ctx.send(sender, ack)
            return
        run_id = "lastcall-qa-" + uuid4().hex[:12]
        ctx.storage.set(_release_key(run_id), record)
        ctx.storage.set(_release_owner_key(sender), run_id)
        flag = record["verdict"]
        await ctx.send(_MEMORY_STORE_ADDRESS, AddEvent(request_id=run_id,
                       text=f"Synthetic LastCall release-check outcome {run_id}: functional QA {flag}.",
                       source="user_confirmed", event_type="lastcall_release_check"))
        await ctx.send(sender, _reply(_release_summary(run_id, record)))
        await ctx.send(sender, ack)
        return
    if word in ("hello", "hi", "hey", "help", "menu", "lastcall help", "what can you do", "help me get started"):
        await ctx.send(sender, _reply(_WELCOME))
        await ctx.send(sender, ack)
        return
    if word in _DEMO_STARTERS:
        if st and not st.receipt_summary:
            if st.approval and not st.submitted_item:
                ctx.storage.set(_session_key(st.mission_id) + ":shown", st.approval.item_id)
            await ctx.send(sender, _reply(_status(st)))
            await ctx.send(sender, ack)
            return
        text = "START LASTCALL"


    # Send the text first so the active request can receive it as its primary reply.
    if (word.startswith("status ") or word.startswith("check lastcall status")
            or word.startswith("show lastcall status")):
        word = "status"
    if word in ("status", "lastcall status", "approve", "skip"):
        ctx.logger.info(f"LastCall command: {word}")
        if not st:
            answer = "No mission in this chat. Type START LASTCALL to run the five-gift demo."
        elif word in ("status", "lastcall status"):
            if st.approval and not st.submitted_item:
                ctx.storage.set(_session_key(st.mission_id) + ":shown", st.approval.item_id)
            answer = _status(st)
        elif st.approval and not st.submitted_item and ctx.storage.get(_session_key(st.mission_id) + ":shown") == st.approval.item_id:
            item_id = st.approval.item_id
            item = next(i for i in st.items if i.id == item_id)
            ctx.storage.set(_session_key(st.mission_id) + ":shown", "")
            st.shown_ask = None
            st.submitted_item = item_id
            st.submitted_action = word.upper()
            _save(ctx, st)
            try:
                await ctx.send(peer("gatekeeper"), ApprovalResponse(
                    mission_id=st.mission_id, item_id=item_id, approved=(word == "approve")))
            except Exception:
                latest = _load(ctx, st.mission_id)
                if latest and latest.submitted_item == item_id:
                    latest.submitted_item = latest.submitted_action = None
                    _save(ctx, latest)
                answer = "Couldn't confirm delivery to Gatekeeper. Type STATUS before trying another decision."
            else:
                # Hosted dispatch is asynchronous. Never claim a purchase until its report is persisted.
                latest = _load(ctx, st.mission_id)
                for _ in range(2):
                    if latest and not latest.submitted_item:
                        break
                    await sleep(0.25)
                    latest = _load(ctx, st.mission_id)
                if latest and not latest.submitted_item and latest.result:
                    if latest.approval:
                        latest.shown_ask = latest.approval.item_id
                        _save(ctx, latest)
                    answer = _status(latest, trace=False)
                else:
                    answer = (f"Submitted {word.upper()} for {item.recipient}. "
                              "Type STATUS for Gatekeeper's confirmed decision. No real money is spent.")
        else:
            answer = "No displayed approval to act on. Type STATUS first."
        await ctx.send(sender, _reply(answer))
        await ctx.send(sender, ack)
        return

    # ASI:One may send extra conversational turns. Only the explicit start command
    # can replace the active mission; do not turn those extra turns into shopping briefs.
    start = "start lastcall"
    lowered = text.lower()
    natural = not current and len(text.split()) >= 8 and any(k in lowered for k in ("gift", "shopping"))
    if not natural and lowered != start and not lowered.startswith(start + ":"):
        has_status = "status" in lowered
        has_at = "@" in raw
        ctx.logger.info(f"LastCall unmatched text: contains_status={has_status}; contains_mention={has_at}; own_tag_removed={raw != text}")
        # Answer a normal first ask with useful directions, without launching a
        # mission for unrelated text or feeding an agent-to-agent reply loop.
        key = "lastcall:help-cooldown:v1:" + sender
        now = time()
        if now - (ctx.storage.get(key) or 0) >= 30:
            ctx.storage.set(key, now)
            prefix = "I didn't recognize that as a LastCall command. "
            if st:
                prefix += "Your current mission is unchanged. "
            await ctx.send(sender, _reply(prefix + _WELCOME))
        await ctx.send(sender, ack)
        return
    if lowered == start or lowered.startswith(start + ":"):
        text = text[len(start):].lstrip(": ")
    brief = llm.parse_brief(text) if text else None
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
        f"big box, online, and the off-price rack. Type STATUS in about 30 seconds."))
    await ctx.send(sender, ack)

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
    scout = next((r for r in ("price_scout", "local_scout") if sender == peer(r)), None)
    if scout:
        counts = st.scout_quotes.setdefault(scout, {})
        counts[msg.item_id] = counts.get(msg.item_id, 0) + len(msg.quotes)

    if msg.item_id in st.rescues:             # substitute quotes → re-stack one item
        subs = [q for q in st.quotes[msg.item_id] if q.is_substitute]
        _save(ctx, st)
        if subs:
            await _stack(ctx, st, subs)
        elif msg.item_id not in st.declined:  # no substitute found → honest decline
            st.declined.add(msg.item_id)
            _save(ctx, st)
            item = next(i for i in st.items if i.id == msg.item_id)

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

                continue
            st.rescues.add(item_id)                # everything vetoed → RESCUE
            st.phase += 1
            _save(ctx, st)
            spec = llm.rescue_spec(item.query, item.allocation) or engines.rescue_spec(item)

            await ctx.send(peer("price_scout"), HuntRequest(
                mission_id=msg.mission_id, item=item,
                zip_code="94103", rescue_spec=spec))
            continue
        st.ranked[item_id] = best
        picks.append(best)

    if picks:
        _save(ctx, st)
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
    st.execution = msg
    st.approval = msg.asks[0] if msg.asks else None
    st.pending_ask = st.approval.item_id if st.approval else None
    if st.shown_ask != st.pending_ask:
        st.shown_ask = None
    if st.submitted_item and all(a.item_id != st.submitted_item for a in msg.asks):
        key = st.submitted_item
        item = next(i for i in st.items if i.id == key)
        receipt = next((p for p in msg.purchases if p.item_id == key), None)
        blocked = next((d for d in msg.blocked if d.quote.item_id == key), None)
        if receipt:
            ref = f"{st.mission_id}-{key}"
            st.result = (f"Gatekeeper approved {item.recipient}. Simulated order completed at {receipt.retailer}. "
                         f"Receipt reference {ref}, ${receipt.true_price:.2f}.")
        elif blocked and st.submitted_action == "SKIP":
            st.result = f"Gatekeeper skipped {item.recipient}. No order placed for this item."
        elif blocked:
            st.result = f"Gatekeeper blocked {item.recipient}: {blocked.reasons[-1] if blocked.reasons else 'did not pass recheck'}."
        if receipt or blocked:
            st.submitted_item = st.submitted_action = None
    if msg.complete:
        st.receipt_summary = (f"{len(msg.purchases)} simulated receipts, ${msg.spent:.2f} simulated total. "
                              "No real purchases or charges.")
    else:
        st.receipt_summary = None
    _save(ctx, st)

agent.include(chat, publish_manifest=True)
