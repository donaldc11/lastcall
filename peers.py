import os
from uagents import Agent

PREFIX = os.getenv("LC_SEED_PREFIX", "lastcall-winterhack-")
NAMES = ["mission_control", "price_scout", "local_scout", "stacker", "gatekeeper"]

def peer(name: str) -> str:
    """Deterministic addressing: same name + seed prefix = same address, offline."""
    env = os.getenv(f"LC_ADDR_{name.upper()}")
    if env:
        return env
    return Agent(name=name, seed=PREFIX + name, endpoint=None).address
