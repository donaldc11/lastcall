# LastCall for Agentverse Hosted Agents

This is the hosted bundle. Keep the repository's local rehearsal files separate.

| Agent | Paste into that project's main agent file | Add as separate project files |
| --- | --- | --- |
| Price Scout | `price_scout.py` | `models.py`, `fixtures.py` |
| Local Scout | `local_scout.py` | `models.py`, `fixtures.py` |
| Stacker | `stacker.py` | `models.py`, `engines.py` |
| Gatekeeper | `gatekeeper.py` | `models.py`, `engines.py` |
| Mission Control | `mission_control.py` | `models.py`, `engines.py`, `fixtures.py`, `llm.py`, `peers.py` |

Launch the four worker agents, then set `LC_ADDR_PRICE_SCOUT`, `LC_ADDR_LOCAL_SCOUT`, `LC_ADDR_STACKER`, and `LC_ADDR_GATEKEEPER` to their real Agentverse addresses in Mission Control before running it. Keep API keys out of source. Fixture mode needs no added retailer API keys and never places a real order.

Locally checked using the uAgents SDK with the hosted agent object supplied to each file. All five registered; fixture approve-both and skip-both, JSON persistence across callbacks, duplicate approval handling, and scout timeout passed. The Agentverse web environment itself was not deployed or tested.
