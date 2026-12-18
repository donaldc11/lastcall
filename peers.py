import os
from uagents import Agent

PREFIX = os.getenv("LC_SEED_PREFIX", "lastcall-winterhack-")
NAMES = ["mission_control", "price_scout", "local_scout", "stacker", "gatekeeper"]

def peer(name: str) -> str:
    """Hosted-first addressing. Agentverse assigns seeds/addresses itself and
    IGNORES Agent(seed=...) — so on hosted agents the real peer address must
    come from the environment (set LC_ADDR_<NAME> in the deploy UI). The
    seed-derived fallback serves local Bureau/demo runs only."""
    env = os.getenv(f"LC_ADDR_{name.upper()}")          # e.g. LC_ADDR_STACKER=agent1q...
    if env:
        return env
    return Agent(name=name, seed=PREFIX + name, endpoint=None).address  # LOCAL ONLY
