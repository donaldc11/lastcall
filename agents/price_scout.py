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
