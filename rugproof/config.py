"""Settings. Everything lives in the data folder next to the app (data/), never anywhere else.

data/config.json is created on first run from these defaults - edit it to change them:
  rpc_url          a Solana RPC (the free public one works but is rate limited; a free Helius key is much better)
  helius_api_key   optional - turns on the wallet hold-habit check and the "did this wallet profit from the rug" check
  ollama_url       where Ollama runs (its standard local address by default; OLLAMA_HOST overrides it)
  models           the two review models (they check each other)
  poll_seconds     how often the wallet is read
  sell_pct         how much of a coin is sold on a ditch (99 keeps 1% to watch, or 100)
"""
import json, os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.environ.get("RUGPROOF_DATA") or os.path.join(ROOT, "data")
os.makedirs(DATA, exist_ok=True)
CONFIG_F = os.path.join(DATA, "config.json")

DEFAULTS = {
    "rpc_url": "https://api.mainnet-beta.solana.com",
    "helius_api_key": "",
    "ollama_url": "http://127.0.0.1:11434",
    "models": ["gemma3:1b", "qwen2.5-coder:1.5b"],
    "clerk_model": "qwen2.5-coder:1.5b",
    "use_models": True,
    "poll_seconds": 10,
    "sell_pct": 99,
    "jupiter_url": "https://lite-api.jup.ag/swap/v1",
    "slippage_bps": [300, 1000],
    "priority_fee_lamports": 1000,
}


def load():
    try:
        c = json.load(open(CONFIG_F, encoding="utf-8"))
    except Exception:
        c = {}
    changed = False
    for k, v in DEFAULTS.items():
        if k not in c:
            c[k] = v
            changed = True
    if changed:
        save(c)
    if os.environ.get("OLLAMA_HOST"):
        h = os.environ["OLLAMA_HOST"]
        c["ollama_url"] = h if h.startswith("http") else "http://" + h
    return c


def save(c):
    with open(CONFIG_F + ".tmp", "w", encoding="utf-8") as f:
        json.dump(c, f, indent=1)
    os.replace(CONFIG_F + ".tmp", CONFIG_F)


def get(key):
    return load().get(key, DEFAULTS.get(key))


def path(name):
    return os.path.join(DATA, name)
