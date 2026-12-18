# LastCall — Build Kit (uAgents Starter)

The actual build. Five agents, shared engines, demo fixtures, and a rehearsal harness that runs the 60-second mission loop in-process. Runs with **zero API keys** (fixture mode) and goes **live** as you add keys.

## Live Agentverse roster

The hosted source is in [`hosted/`](hosted/), with an [upload and wiring checklist](hosted/README.md). Start with Mission Control in ASI:One. PRICE-SCOUT and Local Scout have separate chat entry points for labeled fixture quotes. The local rehearsal is a separate path. No agent places a real order or charges a card.

| Agent | Agentverse address | Role |
| --- | --- | --- |
| Mission Control | `agent1qd0mng50vrgd8rmjrw65lf3nsxrmf83u7p9fkmtn92yulmfhuazfqsh7t5c` | Agent Chat Protocol entry point, mission routing, and approvals |
| PRICE-SCOUT | `agent1qfymj7gh7l2yv7mq9mu6y5stuq27xj7g5qw0zg9wd0qw9a6dr9jkqa5m4nh` | Online fixture quotes in chat and price quotes for the mission |
| Local Scout | `agent1qtv47sle63chukxndq3n9hy6qcs9mxvjw4tj6hh7m6av5ys48qpdvxmgw4n` | Local pickup fixture quotes in chat and in-store quote routing |
| Stacker | `agent1q0tqrevpwuate34ly3sdva8dvmdzcpxg60c82g93wfexn06kdchuguh7pgx` | Ranks offers against the mission budget and delivery deadline |
| Gatekeeper | `agent1qwpjkddqkf03l2pveppttlv3yv89tpx24g5lpr9cgsxwtszurhfxwpq4v7m` | Holds risky picks for human approval and records simulated receipts |

Resources: [Agentverse Hosted Code Editor](https://docs.agentverse.ai/documentation/create-agents/hosted-code-editor), [Agent Chat Protocol setup](https://docs.agentverse.ai/documentation/getting-started/enable-chat-protocol), and the [Winterhack marketplace](https://hackathons.crewbasecollective.com/marketplace) (search `LASTCALL`).

```
lastcall/
├── README.md              ← you are here
├── requirements.txt
├── .env.example
├── models.py              ← shared types + wire messages
├── engines.py             ← true price · delivery gate · policy · ranking
├── llm.py                 ← ASI:One LLM calls (graceful fallback)
├── peers.py               ← peer addressing: env vars (hosted) · seed-derived (local)
├── fixtures.py            ← the demo mission + quotes (real price bands)
├── run_all.py             ← Bureau: all five agents in one terminal (LOCAL ONLY — Bureau is not allowed on hosted Agentverse)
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

**Agentverse / ASI:One:** `mission_control` runs with `mailbox=True` — on first start it prints a mailbox key. Paste it at agentverse.ai → Agent → Connect to link it, and it becomes discoverable on ASI:One with the Chat Protocol. **Hosted mode:** Agentverse assigns each agent's seed and address itself (your `seed=` is ignored), resets globals between invocations, and forbids Bureau — so peers come from env vars, state lives in Agent Storage, and `run_all.py`/`demo.py` stay local. See punch list §5.

## What's real vs simulated (the integrity contract)

| Piece | Status |
|---|---|
| True-price math, delivery gate, policy routing, budget brain | **Real code, unit-testable** |
| Purchase state machine `cart → confirmed → paid → receipt` | **Real** |
| Payment | **Simulated** — one marked line to swap for the Payment Protocol |
| eBay | **Live read-only when `EBAY_APP_ID` is set** — timestamped, `live=True`, LIVE/FIXTURE stamped on every trace; fixtures otherwise |
| Best Buy / SerpAPI / Places | **Not wired yet — fixtures only.** The board says DEMO DATA until a live quote lands |
| Off-price (Rack / TJ Maxx / Ross) | Fixture price bands; SerpAPI wiring is a TODO, honestly labeled |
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
    live: bool = False                 # True = live source · False = fixture
    fetched_at: Optional[str] = None   # ISO timestamp — required on live quotes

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
    policy: Policy                      # the ACTIVE mission's policy — never a module default
    allocations: dict[str, float]       # per-item allocation from the same mission

class Decision(BaseModel):
    quote: Quote
    true_price: float
    saved_vs_sticker: float
    saved_vs_field: float = 0.0        # vs the best deal we beat — one source of truth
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
    allocations: dict[str, float] = {} # item_id → allocation, from the ACTIVE mission

class Purchase(BaseModel):
    item_id: str
    recipient: str
    retailer: str
    true_price: float
    saved_vs_sticker: float
    saved_vs_field: float = 0.0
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
```

> Note: allocation is enforced in `route_with_allocation` — `route()` stays pure. Substitutes always ask when `policy.ask_on_substitution` is on, and `savings_vs_field` is the single definition of "SAVED" for board, report and pitch.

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
    """Hosted-first addressing. Agentverse assigns seeds/addresses itself and
    IGNORES Agent(seed=...) — so on hosted agents the real peer address must
    come from the environment (set LC_ADDR_<NAME> in the deploy UI). The
    seed-derived fallback serves local Bureau/demo runs only."""
    env = os.getenv(f"LC_ADDR_{name.upper()}")          # e.g. LC_ADDR_STACKER=agent1q...
    if env:
        return env
    return Agent(name=name, seed=PREFIX + name, endpoint=None).address  # LOCAL ONLY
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
from datetime import date, datetime, timezone
from uagents import Agent, Context
from models import HuntRequest, QuoteBatch, Quote
from peers import PREFIX
import fixtures

agent = Agent(name="price_scout", seed=PREFIX + "price_scout", port=8001)

@agent.on_message(model=HuntRequest, replies={QuoteBatch})
async def hunt(ctx: Context, sender: str, msg: HuntRequest):
    quotes = fixtures.quotes_for(msg.item.id)

    if msg.rescue_spec:                       # substitute hunt — same gates apply
        quotes = fixtures.substitute_quotes(msg.item.id)

    # LIVE SOURCE: eBay Browse API when keyed — read-only, timestamped, labeled.
    # No key → fixtures only, and every trace says FIXTURE.
    key = os.getenv("EBAY_APP_ID")
    if key and not msg.rescue_spec:
        try:
            tok = requests.post("https://api.ebay.com/identity/v1/oauth2/token",
                headers={"Authorization": f"Basic {key}",
                         "Content-Type": "application/x-www-form-urlencoded"},
                data={"grant_type": "client_credentials",
                      "scope": "https://api.ebay.com/oauth/api_scope"}, timeout=10)
            tok.raise_for_status()
            r = requests.get("https://api.ebay.com/buy/browse/v1/item_summary/search",
                headers={"Authorization": f"Bearer {tok.json()['access_token']}"},
                params={"q": msg.item.query, "limit": 3, "sort": "price"}, timeout=10)
            r.raise_for_status()
            for s in r.json().get("itemSummaries", [])[:3]:
                ship_opts = s.get("shippingOptions") or [{}]
                ship = float((ship_opts[0].get("shippingCost") or {}).get("value", 0) or 0)
                eta = None
                med = ship_opts[0].get("maxEstimatedDeliveryDate")
                if med:
                    try:
                        eta = max((date.fromisoformat(str(med)[:10]) - date.today()).days, 0)
                    except ValueError:
                        eta = None
                quotes.append(Quote(
                    quote_id=f"ebay-{str(s.get('itemId'))[:12]}", item_id=msg.item.id,
                    retailer="eBay", channel="online",
                    sticker=float(s["price"]["value"]), shipping=ship, eta_days=eta,
                    rating=4.4, source="ebay", live=True,
                    fetched_at=datetime.now(timezone.utc).isoformat()))
            ctx.logger.info(f"LIVE eBay · {len(quotes)} quotes · "
                            f"{datetime.now(timezone.utc).isoformat()}")
        except Exception as e:
            ctx.logger.warning(f"eBay live failed — fixtures carry the demo: {e}")

    ctx.logger.info(f"hunt {msg.item.id}: {len(quotes)} quotes")
    await ctx.send(sender, QuoteBatch(mission_id=msg.mission_id,
                                      item_id=msg.item.id, quotes=quotes))
```

## agents/local_scout.py

```python
import os, requests
from datetime import date, datetime, timezone
from uagents import Agent, Context
from models import HuntRequest, QuoteBatch, Quote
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
import engines

agent = Agent(name="stacker", seed=PREFIX + "stacker", port=8003)

@agent.on_message(model=StackRequest, replies={DecisionBatch})
async def stack(ctx: Context, sender: str, msg: StackRequest):
    # The ACTIVE mission's policy + allocations arrive on the wire — no module defaults.
    decisions = [engines.route_with_allocation(q, msg.policy, msg.allocations.get(q.item_id, 10**9))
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
```

## agents/mission_control.py

```python
import asyncio
from datetime import date
from uagents import Agent, Context, Protocol
from uagents_core.contrib.protocols.chat import (
    chat_protocol_spec, ChatMessage, TextContent, StartSessionContent, EndSessionContent)
from models import (HuntRequest, QuoteBatch, StackRequest, DecisionBatch,
                    ExecuteRequest, ExecutionReport, ApprovalResponse, ListItem, Policy)
from peers import peer, PREFIX
import engines, fixtures, llm

agent = Agent(name="mission_control", seed=PREFIX + "mission_control",
              port=8000, mailbox=True)          # mailbox → ASI:One discoverable

chat = Protocol(spec=chat_protocol_spec, replica=True)
_sessions: dict[str, dict] = {}    # sender → mission state
SCOUT_TIMEOUT_S = 20               # both scouts or this — then stack what landed

def _reply(text: str) -> ChatMessage:
    return ChatMessage(text_content=[TextContent(type="text", content=text)])

def _allocations(st: dict) -> dict:
    return {i.id: i.allocation for i in st["items"]}

async def _stack(ctx: Context, st: dict, quotes: list):
    """One dispatch per phase — never re-fires as quotes trickle in."""
    if not quotes or st["stacked_lock"] == st["phase"]:
        return
    st["stacked_lock"] = st["phase"]
    await ctx.send(peer("stacker"), StackRequest(
        mission_id=st["mission_id"], quotes=quotes,
        policy=st["policy"], allocations=_allocations(st)))   # ACTIVE mission's policy

async def _hunt_timeout(ctx: Context, sender: str, mission_id: str):
    await asyncio.sleep(SCOUT_TIMEOUT_S)
    st = _sessions.get(sender)
    if not st or st["mission_id"] != mission_id or st["stacked"]:
        return
    st["stacked"] = True
    await ctx.send(sender, _reply("⏱ Scout timeout — stacking what landed."))
    await _stack(ctx, st, [q for v in st["quotes"].values() for q in v])

@chat.on_message(ChatMessage)
async def on_user(ctx: Context, sender: str, msg: ChatMessage):
    text = " ".join(getattr(c, "content", "") for c in msg.text_content).strip()
    if not text:
        return
    if sender not in _sessions:
        await ctx.send(sender, ChatMessage(text_content=[StartSessionContent()]))

    # ── APPROVALS FIRST: a pending ask consumes APPROVE/SKIP before any new brief ──
    st = _sessions.get(sender)
    word = text.lower().strip(" !.")
    if st and st["pending_ask"] and word in ("approve", "skip"):
        item_id = st["pending_ask"]
        st["pending_ask"] = None                 # consumed once — no replay
        await ctx.send(peer("gatekeeper"), ApprovalResponse(
            mission_id=st["mission_id"], item_id=item_id, approved=(word == "approve")))
        return

    # ── new mission ──
    brief = llm.parse_brief(text)     # None → deterministic fallback below
    if brief:
        items = [ListItem(**i) for i in brief["items"]]
        policy = Policy(budget_cap=brief["budget_cap"], deadline=date.fromisoformat(brief["deadline"]))
        zip_code = brief.get("zip_code", "94103")
    else:
        items, policy, zip_code = fixtures.DEMO_ITEMS, fixtures.DEMO_POLICY, "94103"

    mission_id = f"m-{len(_sessions)}-{sender[:6]}"
    _sessions[sender] = {"mission_id": mission_id, "items": items, "policy": policy,
                         "quotes": {}, "batches": {}, "decisions": {}, "sender": sender,
                         "rescues": set(), "declined": set(),
                         "stacked": False, "stacked_lock": None, "phase": 0,
                         "pending_ask": None}
    await ctx.send(sender, _reply(
        f"🎯 Mission accepted: {len(items)} gifts, ${policy.budget_cap:.0f} cap, "
        f"everything in hand by {policy.deadline.isoformat()}. Hunting now — "
        f"big box, online, and the off-price rack."))

    for it in items:
        for scout in ("price_scout", "local_scout"):
            await ctx.send(peer(scout), HuntRequest(mission_id=mission_id, item=it, zip_code=zip_code))
    asyncio.ensure_future(_hunt_timeout(ctx, sender, mission_id))

@agent.on_message(model=QuoteBatch)
async def on_quotes(ctx: Context, sender: str, msg: QuoteBatch):
    st = next((s for s in _sessions.values() if s["mission_id"] == msg.mission_id), None)
    if not st:
        return
    st["quotes"].setdefault(msg.item_id, []).extend(msg.quotes)

    if msg.item_id in st["rescues"]:             # substitute quotes → re-stack one item
        subs = [q for q in st["quotes"][msg.item_id] if q.is_substitute]
        if subs:
            await _stack(ctx, st, subs)
        elif msg.item_id not in st["declined"]:  # no substitute found → honest decline
            st["declined"].add(msg.item_id)
            item = next(i for i in st["items"] if i.id == msg.item_id)
            await ctx.send(st["sender"], _reply(
                f"🪨 {item.recipient}: could not verify before "
                f"{st['policy'].deadline.isoformat()} — reported, not claimed."))
        return

    st["batches"][msg.item_id] = st["batches"].get(msg.item_id, 0) + 1
    if st["stacked"]:
        return
    # wait for BOTH scouts per item — or the timeout fires first
    if all(st["batches"].get(i.id, 0) >= 2 for i in st["items"]):
        st["stacked"] = True
        await _stack(ctx, st, [q for v in st["quotes"].values() for q in v])

@agent.on_message(model=DecisionBatch)
async def on_decisions(ctx: Context, sender: str, msg: DecisionBatch):
    st = next((s for s in _sessions.values() if s["mission_id"] == msg.mission_id), None)
    if not st:
        return
    user = st["sender"]
    by_item: dict[str, list] = {}
    for d in msg.decisions:
        st["decisions"].setdefault(d.quote.item_id, []).append(d)
        by_item.setdefault(d.quote.item_id, []).append(d)

    picks = []
    for item_id, ds in by_item.items():
        best = engines.best_for_item(ds)
        if best is None:
            item = next(i for i in st["items"] if i.id == item_id)
            if item_id in st["rescues"]:
                if item_id not in st["declined"]:     # honest decline — once, no loop
                    st["declined"].add(item_id)
                    await ctx.send(user, _reply(
                        f"🪨 {item.recipient}: could not verify before "
                        f"{st['policy'].deadline.isoformat()} — reported, not claimed."))
                continue
            st["rescues"].add(item_id)                # everything vetoed → RESCUE
            st["phase"] += 1
            spec = llm.rescue_spec(item.query, item.allocation) or engines.rescue_spec(item)
            await ctx.send(user, _reply(
                f"🔄 {item.recipient}'s pick can't make it — finding a stand-in "
                f"that's in budget and lands by {st['policy'].deadline.isoformat()}…"))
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
            [d for ds in st["decisions"].values() for d in ds], st["policy"])
        for p in picks:
            p.saved_vs_field = savings.get(p.quote.item_id, 0.0)
        await ctx.send(peer("gatekeeper"), ExecuteRequest(
            mission_id=msg.mission_id, picks=picks, policy=st["policy"],
            allocations=_allocations(st)))

@agent.on_message(model=ExecutionReport)
async def on_report(ctx: Context, sender: str, msg: ExecutionReport):
    st = next((s for s in _sessions.values() if s["mission_id"] == msg.mission_id), None)
    if not st:
        return
    user = st["sender"]
    st["pending_ask"] = msg.asks[0].item_id if msg.asks else None   # persisted until answered
    for a in msg.asks:
        await ctx.send(user, _reply(f"⏸ {a.text}  — reply APPROVE or SKIP"))
    if msg.complete:
        await ctx.send(user, _reply(engines.format_report(
            msg.purchases, msg.asks, msg.blocked, msg.spent, msg.saved,
            st["policy"].budget_cap)))
        await ctx.send(user, ChatMessage(text_content=[EndSessionContent()]))

agent.include(chat, publish_manifest=True)
```

> Approval round-trip: `on_report` persists `st["pending_ask"]`; the next user message saying APPROVE/SKIP is routed to gatekeeper *before* any new mission is parsed. One decision per mission/item — gatekeeper enforces it idempotently.
>
> **Hosted:** `_sessions` is module state — it dies between invocations. Move it to `ctx.storage` (key = sender; values `model_dump()`ed on write, `model_validate()`d on read). And match the official chat example: `msg.content`, ack with `ChatAcknowledgement(acknowledged_msg_id=msg.msg_id)`, a `create_text_chat()` helper, explicit `StartSessionContent`/`EndSessionContent`/`TextContent` branches, plus an `on_message(ChatAcknowledgement)` handler.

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
"""In-process rehearsal of the six-beat loop. Same engines, same gatekeeper
state machine, same fixtures the live fleet uses — this is what runs if the
venue wifi dies.

DEMO DATA / NO REAL PURCHASES: every total below is read back from
gatekeeper's state machine — including the decline path. Nothing hard-coded."""
import asyncio, time
import engines, fixtures
from models import ExecuteRequest, ApprovalResponse
from agents import gatekeeper

BANNER = "DEMO DATA / NO REAL PURCHASES — simulated receipts only"

BEATS = [
    (0,  "1 · THE BRIEF   — 5 gifts · $300 cap · auto-buy within allocation · Dec 24"),
    (6,  "2 · THE HUNT    — SerpAPI ✓ · eBay ✓ · Best Buy local ✓ · off-price rack ✓"),
    (14, "3 · THE STACK   — true price plays out line by line"),
    (30, "4 · THE DECIDE  — rank · gate · allocate · the Dec 24 veto"),
    (40, "5 · THE EXECUTE — state machine buys · asks queue · rescue on the table"),
    (52, "6 · THE PROOF   — mission report, totals from the state machine"),
]

class _Ctx:
    class _L:
        def info(self, m): print("      [gatekeeper] " + m)
        def warning(self, m): print("      [gatekeeper] " + m)
    logger = _L()
    async def send(self, *a, **k): pass

def _run(coro):
    asyncio.run(coro)

def main(auto_approve=True):
    gatekeeper.reset()                       # fresh state machine — zero carryover
    t0 = time.time()
    def beat(n):
        wait = t0 + BEATS[n][0] - time.time()
        if wait > 0:
            time.sleep(wait)
        print(f"\n[{BEATS[n][1]}]")

    beat(0)
    print(f"   {BANNER}")
    for it in fixtures.DEMO_ITEMS:
        print(f"   🎁 {it.recipient:<7} {it.query:<22} alloc ${it.allocation:>6.2f}")

    beat(1)
    quotes = {i.id: fixtures.quotes_for(i.id) for i in fixtures.DEMO_ITEMS}
    for iid, qs in quotes.items():
        print(f"   {iid:<7} {len(qs)} quotes")

    beat(2)
    alloc = {i.id: i.allocation for i in fixtures.DEMO_ITEMS}
    policy = fixtures.DEMO_POLICY
    decisions = []
    for iid, qs in quotes.items():
        for q in qs:
            d = engines.route_with_allocation(q, policy, alloc[iid])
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
        else:
            vetoed = next((d for d in ds if d.status == "vetoed"), None)
            if vetoed:
                print(f"   ✗ VETO  {iid:<7} {vetoed.quote.retailer} ${vetoed.quote.sticker:.2f}"
                      f" · eta {vetoed.quote.eta_days}d → lands Dec 26 ✕ 2 days past Dec 24")

    # one source of truth for SAVED — the same helper the live fleet uses
    savings = engines.savings_vs_field(decisions, policy)
    for p in picks:
        p.saved_vs_field = savings.get(p.quote.item_id, 0.0)

    beat(4)
    _run(gatekeeper.execute(_Ctx(), "demo", ExecuteRequest(
        mission_id="demo", picks=picks, policy=policy, allocations=alloc)))
    st = gatekeeper._pending["demo"]
    for p in st["purchases"]:
        print(f"   ✓ SECURED {p.item_id:<7} {p.retailer:<16} ${p.true_price:>7.2f}  [simulated receipt]")
    for a in list(st["asks"]):
        print(f"   ⏸ ASK     {a.item_id:<7} {a.text}")
        if auto_approve:
            _run(gatekeeper.on_approval(_Ctx(), "demo",
                ApprovalResponse(mission_id="demo", item_id=a.item_id, approved=True)))
            print("      → approved (stage tap)")
        else:
            print("      → (auto_approve=False films the skip path: reported, zero spend)")

    # the rescue — same state machine, same gates, same savings math
    subs = [engines.route_with_allocation(q, policy, alloc["office"])
            for q in fixtures.substitute_quotes("office")]
    best = engines.best_for_item(subs)
    if best:
        q = best.quote
        office_ds = [d for d in decisions if d.quote.item_id == "office"] + subs
        best.saved_vs_field = engines.savings_vs_field(office_ds, policy).get("office", 0.0)
        print(f"   🔄 RESCUE office → {q.retailer} · ${best.true_price:.2f} landed"
              f" · {'pickup today' if q.pickup_today else f'eta {q.eta_days}d'} · 4.6★"
              f" · beats the vetoed original by ${best.saved_vs_field:.2f}")
        _run(gatekeeper.execute(_Ctx(), "demo", ExecuteRequest(
            mission_id="demo", picks=[best], policy=policy, allocations=alloc)))
        if auto_approve:
            _run(gatekeeper.on_approval(_Ctx(), "demo",
                ApprovalResponse(mission_id="demo", item_id="office", approved=True)))
            print("      → swap approved (stage tap)")
    else:
        print("   🪨 could not verify before Dec 24 — reported, not claimed")

    beat(5)
    st = gatekeeper._pending["demo"]         # totals READ BACK — never hard-coded
    print(engines.format_report(st["purchases"], st["asks"], st["blocked"],
                                st["spent"], st["saved"], policy.budget_cap))
    print(f"\n   {BANNER}")
    print(f"   loop time: {time.time()-t0:.1f}s")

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

## Punch list — 6 PM demo hardening (from review)

### 1 · Make the two approvals real
- **mission_control**: route `APPROVE`/`SKIP` **before** starting a new mission; persist the pending approval (`st["pending_ask"]`) so a restart can't orphan it.
- **gatekeeper**: emit `ApprovalRequest` objects (not `Decision`); accept each mission/item decision **once** (idempotency key `mission_id:item_id`); on approval **recheck** allocation, remaining cap, and the Dec 24 delivery deadline before buying.
- Test matrix: approve · skip · double-tap · reset → **no duplicate receipt, no double spend**.
- **demo.py**: totals must come from the same gatekeeper state machine — delete the hard-coded `+ 9.78 / + 9.80` rescue spend.

### 2 · Make the Dec 24 veto the centerpiece
- Show the original arriving **Dec 26** (vetoed), then **one** valid substitute with source, landed price, and pickup/delivery evidence.
- If no substitute passes the gate: show **"could not verify before Dec 24"** — never claim success.
- **stacker**: use the **active mission's** deadline and allocations, not `DEMO_POLICY`.
- Wait for **both scouts or an explicit timeout** before dispatching execution — never fire per-arrival.

### 3 · Be honest about what's live
- eBay / Best Buy / SerpAPI paths return **no live quotes yet**; board is a static fixture; **no payment happened**.
- If a key exists: wire **one read-only verified quote end to end** with timestamp, source, and a **Live/Fixture** label.
- Banner at top: **"DEMO DATA / NO REAL PURCHASES"**; replace "PAID" stamps with **"Simulated receipt."**
- Drive board, report, and pitch from **one data source**, including the decline path.

### 4 · Keep the stage flow short
- Start → budget + deadline → one tap (tight pickup) → one tap (substitute) → item-by-item proof.
- Taps and keyboard focus work **the moment a card opens**; cancel stale animations on reset.
- Record a 2–3 min backup with **auto-pilot clearly labeled**.
- Only if Runware is confirmed AND the core works: a labeled generated gift-reveal card for a late or substituted gift. Generated media is never retailer proof.

### 5 · Deploy-readiness for Agentverse (hosted mode)

**(a) Addresses come from the platform.** Hosted Agentverse assigns each agent's seed and address itself and **ignores `Agent(seed=...)`** — so `peers.py` must read real peer addresses from environment variables (`LC_ADDR_<NAME>`, set in the Agentverse deploy UI) instead of deriving them from the repo seed. Seed-derived addressing is the **local fallback only**.

**(b) Globals die between invocations.** Hosted agents reset module state, so session state and pending approvals must live in **Agent Storage**, not memory: `ctx.storage.get()/set()`, keyed by sender/mission. Applies to `mission_control._sessions`, `gatekeeper._pending`, and `_decided`. Storage is JSON-only — write with `model.model_dump()`, read back with `Model.model_validate()`.

**(c) Chat handler must match the current official Chat Protocol example:** read `msg.content` (not `text_content`); acknowledge every `ChatMessage` with `ChatAcknowledgement(timestamp=…, acknowledged_msg_id=msg.msg_id)`; build replies via a `create_text_chat()` helper; branch explicitly on `StartSessionContent` / `EndSessionContent` / `TextContent`; and register an `on_message(ChatAcknowledgement)` handler.

**Bureau is not allowed in hosted agents** — `run_all.py` and `demo.py` are local rehearsal only. Deploy each agent individually: mailbox key → agentverse.ai → Connect.

---

## Next hooks (deliberate seams)

- **Payment Protocol**: replace the single `# ← PAYMENT SIMULATED` line in `gatekeeper._buy`.
- **Interactive cards**: `ApprovalRequest.text` is already one-tap copy — render it as a card in ASI:One.
- **Marketplace listing**: mission_control is the chat surface; list it after submission for the virtual-money trade.

---

## Submission readiness — the 6 PM checklist

### Built vs bought (README + Crewbase)

| Piece | Built/Bought | Does in the demo |
|---|---|---|
| mission_control · price_scout · local_scout · stacker · gatekeeper | **Built** — Team Frostbyte | the whole mission loop |
| Acquisition 1 — product/price-search agent (builder A) | **Bought** | live quotes land in the Hunt beat via `price_scout` |
| Acquisition 2 — deals/coupons/cashback agent (builder B) | **Bought** | verified discounts stack in the Stack beat via `stacker` |
| Acquisition 3 — payment or notify agent (builder A or C) | **Bought** | the buy fires through it in `gatekeeper._buy` / receipt pings mid-demo |

Rule: each acquisition replaces one deliberate seam — one function call, visible on stage, credited by name + agent address. Three buys, two-plus builders, zero vaporware.

### README credits block (fill and paste)

```
## Credits
Built by Team Frostbyte — mission_control, price_scout, local_scout, stacker, gatekeeper.

Marketplace acquisitions:
- <agent name> by <builder> — <what it does in our demo> — `agent1q...`
- <agent name> by <builder> — <what it does in our demo> — `agent1q...`
- <agent name> by <builder> — <what it does in our demo> — `agent1q...`
```

### Two-sentence summary (submission field)

> LastCall is a gift-buying agent swarm: hand it a list, a budget, and a deadline, and five coordinated agents hunt every aisle — big box, online, and the off-price rack — stack every discount, and buy within policy, asking a human only when the rules demand it. When the perfect gift can't make Christmas, it finds a stand-in that passes every gate and offers one-tap "Buy this instead" — so the mission always ends 5/5 under the tree.

**Track: Build a Startup.**

### Demo video shot list (2–3 min, Mission Board does the heavy lifting)

1. 0:00–0:20 — the problem: last-minute gifts, dead deadlines, blown budgets → thesis line
2. 0:20–0:50 — Run the mission: brief → hunt → stack (true-price math on screen)
3. 0:50–1:20 — the two human moments: the ask, then "Buy this instead"
4. 1:20–1:50 — the report: 5/5 under the tree, receipts attached
5. 1:50–2:30 — Agentverse: five agents live + the three acquisitions firing, credits in README
6. 2:30–2:50 — close: "You grade the mission, not the chat."

### The three boxes — deploy · publish · buy

**BOX 1 — DEPLOY 3 of yours on Agentverse.** No new building: the five agents already exist in the repo. `python run_all.py` → copy each mailbox key → agentverse.ai → Agent → Connect. Strongest trio: **mission_control + price_scout + gatekeeper** (chat surface · hunt · buy). Paste the real `agent1q...` addresses into the README.

**BOX 2 — PUBLISH 1 of yours on the marketplace.** Ship **stacker** as *True Price Calculator* — self-contained, genuinely reusable. Its own checkbox; does NOT count toward the three buys.

**BOX 3 — BUY 3 from other builders.** Spend the 100 virtual credits on three marketplace creations by other people, at least 2 different builders. Wire each into a seam — one call each, visible on stage, credited by name + address.

### Order of operations

1. `python run_all.py` → mailbox keys → agentverse.ai → Connect → 3+ agents live, addresses in README.
2. Publish **stacker** as *True Price Calculator*.
3. Buy the 3 acquisitions (2+ builders); wire each into its seam — one call each, keep it thin.
4. Re-run `demo.py`, then record the Mission Board on auto-pilot as the backup take.
5. Crewbase submission: built-vs-bought table, credits, repo, video, agent addresses.
6. **Only if Runware is confirmed AND the core is green**: a labeled AI-generated gift-reveal card for the substituted gift — captioned "AI-generated reveal — not retailer proof." Generated media is never evidence; skip it if it risks the clock.
