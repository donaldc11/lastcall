import os, json, requests
from dotenv import load_dotenv
load_dotenv()

ASI1_URL = "https://api.asi1.ai/v1/chat/completions"

BRIEF_SYSTEM = """You parse last-minute gift missions into JSON.
Return exactly: {"zip_code": str, "budget_cap": number, "deadline": "YYYY-MM-DD",
"items": [{"id": str, "recipient": str, "query": str, "allocation": number, "priority": 1|2|3}]}
Split the budget across items sensibly; priority 1 = must-have. No prose."""

RESCUE_SYSTEM = """You write substitute product specs for a failed gift.
Return exactly: {"category": str, "must_have": [str], "price_ceiling": number,
"gift_fit": str}. Same emotional job as the original — never a downgrade to junk."""

def _chat(system: str, user: str) -> str | None:
    key = os.getenv("ASI1_API_KEY")
    if not key:
        return None
    try:
        r = requests.post(ASI1_URL,
            headers={"Authorization": f"Bearer {key}"},
            json={"model": "asi1-mini", "temperature": 0.2,
                  "response_format": {"type": "json_object"},
                  "messages": [{"role": "system", "content": system},
                               {"role": "user", "content": user}]},
            timeout=20)
        r.raise_for_status()
        return r.json()["choices"][0]["message"]["content"]
    except Exception:
        return None            # demo never depends on the network

def parse_brief(text: str) -> dict | None:
    raw = _chat(BRIEF_SYSTEM, text)
    if not raw:
        return None
    try:
        return json.loads(raw)
    except Exception:
        return None

def rescue_spec(item_query: str, allocation: float) -> dict | None:
    raw = _chat(RESCUE_SYSTEM, f"Failed gift: {item_query}. Budget: ${allocation}.")
    if not raw:
        return None
    try:
        return json.loads(raw)
    except Exception:
        return None
