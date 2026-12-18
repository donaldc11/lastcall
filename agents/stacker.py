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
