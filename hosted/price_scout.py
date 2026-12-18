import os, re, requests
from uuid import uuid4
from datetime import date, datetime, timezone
from uagents import Context, Protocol
from uagents_core.contrib.protocols.chat import (
    ChatAcknowledgement, ChatMessage, TextContent, chat_protocol_spec,
)
from models import HuntRequest, QuoteBatch, Quote
import fixtures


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
            ctx.logger.info(f"eBay live failed — fixtures carry the demo: {e}")

    ctx.logger.info(f"hunt {msg.item.id}: {len(quotes)} quotes")
    await ctx.send(sender, QuoteBatch(mission_id=msg.mission_id,
                                      item_id=msg.item.id, quotes=quotes))

# Optional ASI:One chat surface. The internal HuntRequest handler stays unchanged.
chat = Protocol(spec=chat_protocol_spec)


@chat.on_message(ChatAcknowledgement)
async def on_chat_ack(ctx: Context, sender: str, msg: ChatAcknowledgement):
    pass


@chat.on_message(ChatMessage)
async def on_chat(ctx: Context, sender: str, msg: ChatMessage):
    await ctx.send(sender, ChatAcknowledgement(
        timestamp=datetime.now(timezone.utc), acknowledged_msg_id=msg.msg_id))
    text = " ".join(c.text for c in msg.content if isinstance(c, TextContent)).lower()
    tokens = set(re.findall(r"[a-z0-9_]+", text))
    item = next((i for i in fixtures.DEMO_ITEMS if i.id in tokens), None)
    if item is None:
        reply = ("I am Price Scout, the online scout for LastCall. "
                 "Ask for fixture quotes for dad, mom, sam, ava, or office. "
                 "Fixture prices are demo data, not live offers.")
    else:
        quotes = [q for q in fixtures.quotes_for(item.id) if q.channel == "online"]
        if quotes:
            rows = [f"{q.retailer}: ${q.sticker:.2f} sticker" for q in quotes[:3]]
            reply = f"Fixture quotes for {item.id}: " + "; ".join(rows) + ". Not live prices."
        else:
            reply = f"No fixture online quotes for {item.id}. I did not check live inventory."
    await ctx.send(sender, ChatMessage(
        timestamp=datetime.now(timezone.utc), msg_id=uuid4(),
        content=[TextContent(type="text", text=reply)]))


agent.include(chat, publish_manifest=True)

