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
    quotes = [q for q in fixtures.quotes_for(msg.item.id) if q.channel == "in_store"]

    # LIVE: Best Buy in-store availability when keyed
    key = os.getenv("BESTBUY_API_KEY")
    if key and not msg.rescue_spec:
        try:
            # TODO: api.bestbuy.com/v1/products(search=...)?apiKey=...&format=json
            # → inStoreAvailability + store pickup → Quote(source="bestbuy")
            pass
        except Exception as e:
            ctx.logger.info(f"Best Buy live failed: {e}")

    # OFF-PRICE: Rack + TJ Maxx online via SerpAPI; Ross = Places + price bands
    if os.getenv("SERPAPI_KEY") and not msg.rescue_spec:
        pass  # TODO: google_shopping engine, retailers=["Nordstrom Rack","TJ Maxx"]

    ctx.logger.info(f"local {msg.item.id}: {len(quotes)} in-store quotes")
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
        reply = ("I am Local Scout, the local pickup scout for LastCall. "
                 "Ask for fixture quotes for dad, mom, sam, ava, or office. "
                 "Fixture prices are demo data, not live offers.")
    else:
        quotes = [q for q in fixtures.quotes_for(item.id) if q.channel == "in_store"]
        if quotes:
            rows = [f"{q.retailer}: ${q.sticker:.2f} sticker" for q in quotes[:3]]
            reply = f"Fixture quotes for {item.id}: " + "; ".join(rows) + ". Not live prices."
        else:
            reply = f"No fixture local pickup quotes for {item.id}. I did not check live inventory."
    await ctx.send(sender, ChatMessage(
        timestamp=datetime.now(timezone.utc), msg_id=uuid4(),
        content=[TextContent(type="text", text=reply)]))


agent.include(chat, publish_manifest=True)

