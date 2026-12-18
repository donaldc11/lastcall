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
