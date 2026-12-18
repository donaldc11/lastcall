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
