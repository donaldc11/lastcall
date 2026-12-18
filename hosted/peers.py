# peers.py — HOSTED VERSION. No Agent() anywhere: the parser rejects
# instantiation, and Agentverse assigns addresses itself.
import os

NAMES = ["mission_control", "price_scout", "local_scout", "stacker", "gatekeeper"]

def peer(name: str) -> str:
    """Real peer address from the environment — set LC_ADDR_<NAME> in
    Agent Settings → Environment variables on EVERY agent."""
    addr = os.getenv(f"LC_ADDR_{name.upper()}")     # e.g. LC_ADDR_STACKER=agent1q...
    if not addr:
        raise RuntimeError(
            f"LC_ADDR_{name.upper()} not set — wire the hosted addresses first")
    return addr
