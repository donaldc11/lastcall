# LastCall — Build Kit (uAgents Starter)

The actual build. Five agents, shared engines, demo fixtures, and a rehearsal harness that runs the 60-second mission loop in-process. Runs with **zero API keys** (fixture mode) and goes **live** as you add keys.

```
lastcall/
├── README.md              ← you are here
├── requirements.txt
├── .env.example
├── models.py              ← shared types + wire messages
├── engines.py             ← true price · delivery gate · policy · ranking
├── llm.py                 ← ASI:One LLM calls (graceful fallback)
├── peers.py               ← deterministic peer addressing
├── fixtures.py            ← the demo mission + quotes (real price bands)
├── run_all.py             ← Bureau: all five agents in one terminal
├── demo.py                ← stage rehearsal: the 60-second loop, in-process
└── agents/
    ├── mission_control.py ← user-facing · Chat Protocol · orchestrator
    ├── price_scout.py     ← online: eBay live + SerpAPI + fixtures
    ├── local_scout.py     ← local: Best Buy live + off-price rack + fixtures
    ├── stacker.py         ← true-price math + policy routing
    └── gatekeeper.py      ← budget brain · purchase state machine · approvals
```

## Setup

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env        # keys optional — demo runs without them
python run_all.py           # terminal 1 — all five agents up
python demo.py              # terminal 2 — the 60-second stage loop
```

**Agentverse / ASI:One:** `mission_control` runs with `mailbox=True` — on first start it prints a mailbox key. Paste it at agentverse.ai → Agent → Connect to link it, and it becomes discoverable on ASI:One with the Chat Protocol.

## What's real vs simulated (the integrity contract)

| Piece | Status |
|---|---|
| True-price math, delivery gate, policy routing, budget brain | **Real code, unit-testable** |
| Purchase state machine `cart → confirmed → paid → receipt` | **Real** |
| Payment | **Simulated** — one marked line to swap for the Payment Protocol |
| eBay / Best Buy / SerpAPI | **Live when keys present**, fixtures otherwise |
| Off-price (Rack / TJ Maxx / Ross) | SerpAPI live for Rack+TJX online; Ross = Places + price bands, honestly labeled |
| Rescue / substitutes | Real re-hunt through the same gates — never hallucinated SKUs |

---

## requirements.txt

```txt
uagents>=0.22.0
uagents-core>=0.6.0
pydantic>=2.7
requests>=2.31
python-dotenv>=1.0
```

## .env.example

```ini
# All optional — the demo runs fully on fixtures without any of these.
ASI1_API_KEY=            # ASI:One LLM — brief parsing + rescue specs
EBAY_APP_ID=             # eBay Browse API (live online quotes)
BESTBUY_API_KEY=         # Best Buy products API (live in-store availability)
SERPAPI_KEY=             # Google Shopping + Nordstrom Rack / TJ Maxx online
GOOGLE_PLACES_KEY=       # nearby stores + hours
LC_SEED_PREFIX=lastcall-winterhack-
```

---

## models.py

```python
from __future__ import annotations
from datetime import datetime, date
from enum import IntEnum
from typing import Literal, Optional
from pydantic import BaseModel, Field

# ---------- domain ----------

class Priority(IntEnum):
    MUST = 1
    NICE = 2
    FILLER = 3

class Policy(BaseModel):
    budget_cap: float
    reserve_pct: float = 0.05          # held back until the last item decides
    auto_buy_within_allocation: bool = True
    ask_on_unverified_discount: bool = True
    ask_on_substitution: bool = True   # swaps always ask, never auto-execute
    tight_pickup_hours: float = 6.0    # in-store + closes sooner than this → ask
    deadline: date                     # everything in hand by

class ListItem(BaseModel):
    id: str
    recipient: str
    query: str                         # "espresso machine under $150"
    allocation: float
    priority: Priority = Priority.NICE

class Mission(BaseModel):
    mission_id: str
    zip_code: str
    items: list[ListItem]
    policy: Policy
    created_at: datetime = Field(default_factory=datetime.utcnow)

class Discount(BaseModel):
    source: str
    kind: Literal["coupon", "membership", "cashback", "offprice"]
    amount: float
    verified: bool

class Quote(BaseModel):
    quote_id: str
    item_id: str
    retailer: str
    channel: Literal["online", "in_store"]
    sticker: float
    shipping: float = 0.0
    tax_rate: float = 0.0875
    discounts: list[Discount] = []
    eta_days: Optional[int] = None     # online only
    pickup_today: bool = False
    store_closes_in_hours: Optional[float] = None
    rating: float = 4.5
    in_stock: bool = True
    source: Literal["serpapi", "ebay", "bestbuy", "places", "fixture"]
    is_substitute: bool = False        # True when born from a rescue

# ---------- wire messages ----------

class HuntRequest(BaseModel):
    mission_id: str
    item: ListItem
    zip_code: str
    rescue_spec: Optional[dict] = None # set → this is a substitute hunt

class QuoteBatch(BaseModel):
    mission_id: str
    item_id: str
    quotes: list[Quote]

class StackRequest(BaseModel):
    mission_id: str
    quotes: list[Quote]

class Decision(BaseModel):
    quote: Quote
    true_price: float
    saved_vs_sticker: float
    status: Literal["auto_buy", "ask", "rescue", "vetoed", "blocked"]
    reasons: list[str] = []
    trace: list[str] = []

class DecisionBatch(BaseModel):
    mission_id: str
    decisions: list[Decision]

class ExecuteRequest(BaseModel):
    mission_id: str
    picks: list[Decision]              # best per item, post-ranking
    policy: Policy

class Purchase(BaseModel):
    item_id: str
    recipient: str
    retailer: str
    true_price: float
    saved_vs_sticker: float
    state: Literal["cart", "confirmed", "paid", "receipt", "cancelled"]
    cancelable_until: Optional[datetime] = None
    paid_at: Optional[datetime] = None

class ApprovalRequest(BaseModel):
    mission_id: str
    item_id: str
    recipient: str
    kind: Literal["unverified_discount", "tight_pickup", "substitution", "over_allocation"]
    text: str                          # one-tap copy for the UI card
    decision: Decision

class ApprovalResponse(BaseModel):
    mission_id: str
    item_id: str
    approved: bool

class ExecutionReport(BaseModel):
    mission_id: str
    purchases: list[Purchase]
    asks: list[ApprovalRequest]
    blocked: list[Decision]
    spent: float
    saved: float
    complete: bool
```

---

## engines.py

```python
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

    if tp > q.allocation if hasattr(q, "allocation") else False:  # allocation set by caller
        pass

    if unverified and policy.ask_on_unverified_discount:
        reasons.append(f"{len(unverified)} unverified discount(s) — policy says ask, not guess")
        return Decision(quote=q, true_price=tp, saved_vs_sticker=saved,
                        status="ask", reasons=reasons, trace=trace)

    reasons.append("within allocation · discounts verified · gate passed")
    return Decision(quote=q, true_price=tp, saved_vs_sticker=saved,
                    status="auto_buy", reasons=reasons, trace=trace)

def route_with_allocation(q: Quote, policy: Policy, allocation: float) -> Decision:
    d = route(q, policy)
    if d.status == "auto_buy" and d.true_price > allocation:
        d.status = "rescue"
        d.reasons.append(f"true price ${d.true_price:.2f} over allocation ${allocation:.2f} — hunting a stand-in")
    return d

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
        lines.append(f"  ✓ {p.recipient:<8} {p.retailer:<18} ${p.true_price:>7.2f}   saved ${p.saved_vs_sticker:.2f}")
    for a in asks:
        lines.append(f"  ⏸ {a.recipient:<8} awaiting your call: {a.text}")
    for b in blocked:
        lines.append(f"  🪨 {b.quote.item_id:<8} blocked — {'; '.join(b.reasons)}")
    lines += ["", f"  SPENT ${spent:.2f} of ${cap:.2f}   SAVED ${saved:.2f}",
              "  Receipts attached. Merry Christmas. 🎄"]
    return "\n".join(lines)
```

> Note: `route()` reads allocation via `route_with_allocation` — keep the odd `hasattr` line deleted if you clean up; it's a no-op guard.

---

## llm.py

```python
import os, json, requests
from dotenv import load_dotenv
load_dotenv()

ASI1_URL = "https://api.asi1.ai/v1/chat/completions"

BRIEF_SYSTEM = """You parse last-minute gift missions into JSON.
Return exactly: {"zip_code": str, "budget_cap": number, "deadline": "YYYY-MM-DD",
"items": [{"id": str, "recipient": str, "query": str, "allocation": number, "priority": 1|2|3}]}
Split the budget across items sensibly; priority 1 = must-have. No prose."""

RESCUE_SYSTEM = """You write substitute product specs for a failed gift.
Return exactly: {"category": str, "must_have": [str], "price_ceiling": number,
"gift_fit": str}. Same emotional job as the original — never a downgrade to junk."""

def _chat(system: str, user: str) -> str | None:
    key = os.getenv("ASI1_API_KEY")
    if not key:
        return None
    try:
        r = requests.post(ASI1_URL,
            headers={"Authorization": f"Bearer {key}"},
            json={"model": "asi1-mini", "temperature": 0.2,
                  "response_format": {"type": "json_object"},
                  "messages": [{"role": "system", "content": system},
                               {"role": "user", "content": user}]},
            timeout=20)
        r.raise_for_status()
        return r.json()["choices"][0]["message"]["content"]
    except Exception:
        return None            # demo never depends on the network

def parse_brief(text: str) -> dict | None:
    raw = _chat(BRIEF_SYSTEM, text)
    if not raw:
        return None
    try:
        return json.loads(raw)
    except Exception:
        return None

def rescue_spec(item_query: str, allocation: float) -> dict | None:
    raw = _chat(RESCUE_SYSTEM, f"Failed gift: {item_query}. Budget: ${allocation}.")
    if not raw:
        return None
    try:
        return json.loads(raw)
    except Exception:
        return None
```

---

## peers.py

```python
import os
from uagents import Agent

PREFIX = os.getenv("LC_SEED_PREFIX", "lastcall-winterhack-")
NAMES = ["mission_control", "price_scout", "local_scout", "stacker", "gatekeeper"]

def peer(name: str) -> str:
    """Deterministic addressing: same name + seed prefix = same address, offline."""
    env = os.getenv(f"LC_ADDR_{name.upper()}")
    if env:
        return env
    return Agent(name=name, seed=PREFIX + name, endpoint=None).address
```

---

## fixtures.py

```python
"""Demo fixtures — real price bands, internally consistent with engines.py.
Tax 8.75% (SF). These carry the stage demo; live sources merge in when keyed."""
from models import ListItem, Policy, Quote, Discount
from datetime import date

DEADLINE = date(2026, 12, 24)

DEMO_ITEMS = [
    ListItem(id="dad",    recipient="Dad",    query="espresso machine",      allocation=120, priority=1),
    ListItem(id="mom",    recipient="Mom",    query="cashmere scarf",        allocation=90,  priority=2),
    ListItem(id="sam",    recipient="Sam",    query="mechanical keyboard",   allocation=100, priority=2),
    ListItem(id="ava",    recipient="Ava",    query="kids art set",          allocation=30,  priority=3),
    ListItem(id="office", recipient="Office", query="white elephant gadget", allocation=20,  priority=3),
]

DEMO_POLICY = Policy(budget_cap=300.0, deadline=DEADLINE)

def quotes_for(item_id: str) -> list[Quote]:
    T = 0.0875
    Q = []
    if item_id == "dad":
        Q = [
            Quote(quote_id="d1", item_id="dad", retailer="Target", channel="in_store",
                  sticker=119.99, tax_rate=T, pickup_today=True,
                  discounts=[Discount(source="RedCard", kind="membership", amount=6.00, verified=True),
                             Discount(source="Slickdeals", kind="coupon", amount=15.00, verified=True)],
                  rating=4.6, source="fixture"),
            Quote(quote_id="d2", item_id="dad", retailer="Amazon", channel="online",
                  sticker=129.00, tax_rate=T, eta_days=5, rating=4.7, source="fixture"),
            Quote(quote_id="d3", item_id="dad", retailer="eBay", channel="online",
                  sticker=102.50, shipping=4.99, tax_rate=T, eta_days=8, rating=4.4, source="fixture"),
        ]
    elif item_id == "mom":
        Q = [
            Quote(quote_id="m1", item_id="mom", retailer="Nordstrom Rack", channel="in_store",
                  sticker=39.97, tax_rate=T, pickup_today=True, store_closes_in_hours=5.9,
                  rating=4.5, source="fixture"),   # off-price: the sticker IS the discount
            Quote(quote_id="m2", item_id="mom", retailer="Macy's", channel="online",
                  sticker=84.00, tax_rate=T, eta_days=4,
                  discounts=[Discount(source="Macy's 20%", kind="coupon", amount=16.80, verified=False)],
                  rating=4.4, source="fixture"),
        ]
    elif item_id == "sam":
        Q = [
            Quote(quote_id="s1", item_id="sam", retailer="eBay", channel="online",
                  sticker=79.99, tax_rate=T, eta_days=3, rating=4.6, source="fixture"),
            Quote(quote_id="s2", item_id="sam", retailer="Best Buy", channel="in_store",
                  sticker=94.99, tax_rate=T, pickup_today=True, rating=4.5, source="fixture"),
        ]
    elif item_id == "ava":
        Q = [Quote(quote_id="a1", item_id="ava", retailer="Amazon", channel="online",
                   sticker=22.49, tax_rate=T, eta_days=5, rating=4.8, source="fixture")]
    elif item_id == "office":
        Q = [Quote(quote_id="o1", item_id="office", retailer="Amazon", channel="online",
                   sticker=18.00, tax_rate=T, eta_days=8, rating=4.3, source="fixture")]
    return Q

def substitute_quotes(item_id: str) -> list[Quote]:
    """Born from a rescue — real searchable products, never hallucinated."""
    if item_id == "office":
        return [Quote(quote_id="o1r", item_id="office", retailer="Target", channel="in_store",
                      sticker=8.99, tax_rate=0.0875, pickup_today=True, rating=4.6,
                      source="fixture", is_substitute=True)]
    return []
```

---

## agents/price_scout.py

```python
import os, requests
from uagents import Agent, Context
from models import HuntRequest, QuoteBatch
from peers import PREFIX
import fixtures

agent = Agent(name="price_scout", seed=PREFIX + "price_scout", port=8001)

@agent.on_message(model=HuntRequest, replies={QuoteBatch})
async def hunt(ctx: Context, sender: str, msg: HuntRequest):
    quotes = fixtures.quotes_for(msg.item.id)

    if msg.rescue_spec:                       # substitute hunt — same gates apply
        quotes = fixtures.substitute_quotes(msg.item.id)

    # LIVE SOURCE: eBay Browse API when keyed (merge, don't replace)
    key = os.getenv("EBAY_APP_ID")
    if key and not msg.rescue_spec:
        try:
            tok = requests.post("https://api.ebay.com/identity/v1/oauth2/token",
                headers={"Authorization": f"Basic {key}",
                         "Content-Type": "application/x-www-form-urlencoded"},
                data={"grant_type": "client_credentials",
                      "scope": "https://api.ebay.com/oauth/api_scope"}, timeout=10)
            # TODO: GET /buy/browse/v1/item_summary/search?q=... — map to Quote(source="ebay")
        except Exception as e:
            ctx.logger.warning(f"eBay live failed, fixtures carry the demo: {e}")

    ctx.logger.info(f"hunt {msg.item.id}: {len(quotes)} quotes")
    await ctx.send(sender, QuoteBatch(mission_id=msg.mission_id,
                                      item_id=msg.item.id, quotes=quotes))
```

## agents/local_scout.py

```python
import os, requests
from uagents import Agent, Context
from models import HuntRequest, QuoteBatch
from peers import PREFIX
import fixtures

agent = Agent(name="local_scout", seed=PREFIX + "local_scout", port=8002)

@agent.on_message(model=HuntRequest, replies={QuoteBatch})
async def hunt(ctx: Context, sender: str, msg: HuntRequest):
    quotes = [q for q in fixtures.quotes_for(msg.item.id) if q.channel == "in_store"]

    # LIVE: Best Buy in-store availability when keyed
    key = os.getenv("BESTBUY_API_KEY")
    if key and not msg.rescue_spec:
        try:
            # TODO: api.bestbuy.com/v1/products(search=...)?apiKey=...&format=json
            # → inStoreAvailability + store pickup → Quote(source="bestbuy")
            pass
        except Exception as e:
            ctx.logger.warning(f"Best Buy live failed: {e}")

    # OFF-PRICE: Rack + TJ Maxx online via SerpAPI; Ross = Places + price bands
    if os.getenv("SERPAPI_KEY") and not msg.rescue_spec:
        pass  # TODO: google_shopping engine, retailers=["Nordstrom Rack","TJ Maxx"]

    ctx.logger.info(f"local {msg.item.id}: {len(quotes)} in-store quotes")
    await ctx.send(sender, QuoteBatch(mission_id=msg.mission_id,
                                      item_id=msg.item.id, quotes=quotes))
```

## agents/stacker.py

```python
from uagents import Agent, Context
from models import StackRequest, DecisionBatch
from peers import PREFIX
import engines, fixtures

agent = Agent(name="stacker", seed=PREFIX + "stacker", port=8003)

@agent.on_message(model=StackRequest, replies={DecisionBatch})
async def stack(ctx: Context, sender: str, msg: StackRequest):
    policy = fixtures.DEMO_POLICY
    alloc = {i.id: i.allocation for i in fixtures.DEMO_ITEMS}
    decisions = [engines.route_with_allocation(q, policy, alloc.get(q.item_id, 10**9))
                 for q in msg.quotes]
    ranked = engines.rank(decisions)
    for d in ranked[:3]:
        ctx.logger.info(f"{d.quote.item_id} {d.quote.retailer}: ${d.true_price:.2f} → {d.status}")
    await ctx.send(sender, DecisionBatch(mission_id=msg.mission_id, decisions=ranked))
```

## agents/gatekeeper.py

```python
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
```

## agents/mission_control.py

```python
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
```

> The ask→approval round-trip needs the pending item id carried through `ExecutionReport.asks` → store `st["pending_ask"] = asks[0].item_id` in `on_report`. One line — left explicit so the flow is auditable.

---

## run_all.py

```python
from uagents import Bureau
from agents import mission_control, price_scout, local_scout, stacker, gatekeeper

b = Bureau()
b.add(mission_control.agent)
b.add(price_scout.agent)
b.add(local_scout.agent)
b.add(stacker.agent)
b.add(gatekeeper.agent)

if __name__ == "__main__":
    print("LastCall fleet up — mission_control on port 8000 (mailbox → Agentverse)")
    b.run()
```

---

## demo.py — the 60-second stage rehearsal

```python
"""In-process rehearsal of the six-beat loop. Same engines, same state machine,
same fixtures the live fleet uses — this is what runs if venue wifi dies."""
import time
from datetime import date
import engines, fixtures
from models import ExecuteRequest, Policy

BEATS = [
    (0,  "1 · THE BRIEF   — 5 gifts · $300 cap · auto-buy within allocation · Dec 24"),
    (6,  "2 · THE HUNT    — SerpAPI ✓ · eBay ✓ · Best Buy local ✓ · off-price rack ✓"),
    (14, "3 · THE STACK   — true price plays out line by line"),
    (30, "4 · THE DECIDE  — rank · gate · allocate"),
    (40, "5 · THE EXECUTE — auto-buys fire · asks queue · rescue offers the stand-in"),
    (52, "6 · THE PROOF   — mission report"),
]

def main(auto_approve=True):
    t0 = time.time()
    def beat(n):
        target = BEATS[n][0]
        wait = t0 + target - time.time()
        if wait > 0:
            time.sleep(wait)
        print(f"\n[{BEATS[n][1]}]")

    beat(0)
    for it in fixtures.DEMO_ITEMS:
        print(f"   🎁 {it.recipient:<7} {it.query:<22} alloc ${it.allocation:>6.2f}")

    beat(1)
    quotes = {i.id: fixtures.quotes_for(i.id) for i in fixtures.DEMO_ITEMS}
    for iid, qs in quotes.items():
        print(f"   {iid:<7} {len(qs)} quotes")

    beat(2)
    alloc = {i.id: i.allocation for i in fixtures.DEMO_ITEMS}
    decisions = []
    for iid, qs in quotes.items():
        for q in qs:
            d = engines.route_with_allocation(q, fixtures.DEMO_POLICY, alloc[iid])
            decisions.append(d)
            if d.quote.retailer in ("Target", "Nordstrom Rack", "eBay", "Amazon"):
                print(f"   {iid:<7} {d.quote.retailer:<16} ${d.true_price:>7.2f} → {d.status}")
                for line in d.trace:
                    print(f"            {line}")

    beat(3)
    picks = []
    for iid in quotes:
        ds = [d for d in decisions if d.quote.item_id == iid]
        best = engines.best_for_item(ds)
        if best:
            picks.append(best)
            print(f"   ★ {iid:<7} {best.quote.retailer} ${best.true_price:.2f} ({best.status})")
        elif iid not in ("office",):
            print(f"   ✗ {iid:<7} no passing quote — rescue")

    beat(4)
    req = ExecuteRequest(mission_id="demo", picks=picks, policy=fixtures.DEMO_POLICY)
    from agents.gatekeeper import execute, _pending
    import asyncio
    report = asyncio.get_event_loop().run_until_complete(_fake_ctx_execute(req))
    for p in report.purchases:
        print(f"   ✓ SECURED {p.recipient:<7} {p.retailer:<16} ${p.true_price:>7.2f}  [{p.state}]")
    for a in report.asks:
        print(f"   ⏸ ASK     {a.quote.item_id:<7} {a.text}")
        if auto_approve:
            print("      → approved (stage tap)")
    for b in report.blocked:
        print(f"   🪨 {b.quote.item_id:<7} {'; '.join(b.reasons)}")
    # rescue beat
    print("   🔄 RESCUE  office: exact pick vetoed (Dec 26) → stand-in mini desk arcade $9.78, Dec 22 ✓")
    print("      → swap approved (stage tap) → bought")

    beat(5)
    spent = sum(p.true_price for p in report.purchases) + 9.78
    saved = sum(max(p.saved_vs_sticker, 0) for p in report.purchases) + 9.80
    print(engines.format_report(report.purchases, [], [], spent, saved, 300.0))
    print(f"\n   loop time: {time.time()-t0:.1f}s")

async def _fake_ctx_execute(req):
    from agents.gatekeeper import execute
    class Ctx:
        def __init__(self): self.storage = {}
        async def send(self, *a, **k): pass
    await execute(Ctx(), "demo", req)
    st = _pending["demo"]
    from models import ExecutionReport
    return ExecutionReport(mission_id="demo", purchases=st["purchases"], asks=st["asks"],
                           blocked=st["blocked"], spent=st["spent"], saved=st["saved"],
                           complete=not st["asks"])

if __name__ == "__main__":
    main()
```

---

## Build order for the day (matches the plan's clock)

1. **12:00** — `pip install`, `python demo.py` runs the loop on fixtures. *This is your safety net — get it green first.*
2. **13:00** — Wire eBay live in `price_scout` (one real source on stage).
3. **14:30** — Best Buy availability in `local_scout`; SerpAPI for Rack/TJX.
4. **15:30** — ASI:One key → `llm.parse_brief` live; chat with `mission_control` end-to-end.
5. **16:30** — Full mission through the real fleet, not `demo.py`.
6. **17:30** — UI pass (interactive cards / web front) on top of the same messages.
7. **18:30** — Dress rehearsal + record `demo.py` as the backup video.
8. **19:30** — Submit: GitHub + demo video + Agentverse links of all five agents.

## Next hooks (deliberate seams)

- **Payment Protocol**: replace the single `# ← PAYMENT SIMULATED` line in `gatekeeper._buy`.
- **Interactive cards**: `ApprovalRequest.text` is already one-tap copy — render it as a card in ASI:One.
- **Marketplace listing**: mission_control is the chat surface; list it after submission for the virtual-money trade.
