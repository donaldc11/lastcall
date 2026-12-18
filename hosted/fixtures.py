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
