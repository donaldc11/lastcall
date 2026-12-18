from uagents import Bureau
from agents import mission_control, price_scout, local_scout, stacker, gatekeeper

b = Bureau()
b.add(mission_control.agent)
b.add(price_scout.agent)
b.add(local_scout.agent)
b.add(stacker.agent)
b.add(gatekeeper.agent)

if __name__ == "__main__":
    print("LastCall fleet up — mission_control on port 8000 (mailbox → Agentverse)")
    b.run()
