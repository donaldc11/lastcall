import os, requests
from datetime import date, datetime, timezone
from uagents import Context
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
