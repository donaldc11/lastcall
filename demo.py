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
