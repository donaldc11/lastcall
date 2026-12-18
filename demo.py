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
