"""Rug Proof Wallet - your own changes to what counts as a scam coin, a rug dev, a trusted wallet, etc.
Every switch in a ditch report lands here. Your blocklist of rug devs is the "rug_devs" list (it starts empty: add devs
from a report, or import a list in the rules window).

data/rules.json:
  small_bag_usd / big_bag_usd       a rug-dev bag under small = a scam link; big or more = long-term money (a plus)
  small_holders_to_ditch            how many top holders with small rug-dev bags make it a ditch (default 3)
  not_rug_devs {dev: note}          whitelisted dev (not counted, its coin isn't a scam coin)
  rug_devs {dev: {note, mint}}      your blocklist (its coin counts as a scam coin)
  not_scam_coins {mint: note}       holding this coin doesn't count as a scam link
  trusted_wallets {wallet: note}    this wallet is left out of the holder checks
  flagged_wallets {wallet: note}    this wallet among a coin's top holders = ditch
  never_ditch {mint: note}          this coin is never reviewed or sold
  log [...]                         every change, with time
"""
import json, os, threading, time

from . import config

RULES_F = config.path("rules.json")
LISTS = {
    "not_rug_devs": "Whitelisted dev (not a rug dev)",
    "rug_devs": "Rug dev (your blocklist)",
    "not_scam_coins": "Not a scam coin",
    "trusted_wallets": "Trusted wallet",
    "flagged_wallets": "Flagged wallet (ditch if it's a top holder)",
    "never_ditch": "Never ditch this coin",
}
OPPOSITE = {"not_rug_devs": "rug_devs", "rug_devs": "not_rug_devs", "trusted_wallets": "flagged_wallets",
            "flagged_wallets": "trusted_wallets"}
NUMBERS = {"small_bag_usd": ("Small bag: a rug-dev bag under this many $ counts as a scam link", 18.0),
           "big_bag_usd": ("Big bag: this many $ or more counts as long-term money (a plus)", 10000.0),
           "small_holders_to_ditch": ("Ditch when this many top holders carry small rug-dev bags", 3),
           "rugger_min_pct": ("Likely rugger: a top holder with this % or more who MADE SOL on a rug coin = ditch", 0.4),
           "trusted_min_usd": ("Good coin: hold at least this many $ of a $100k+ coin to not be flagged", 100.0)}
_lock = threading.RLock()


def load():
    try:
        r = json.load(open(RULES_F, encoding="utf-8"))
    except Exception:
        r = {}
    for k in LISTS:
        r.setdefault(k, {})
    for k, (_label, d) in NUMBERS.items():
        r.setdefault(k, d)
    r.setdefault("log", [])
    return r


def save(r):
    with _lock:
        os.makedirs(os.path.dirname(RULES_F), exist_ok=True)
        with open(RULES_F + ".tmp", "w", encoding="utf-8") as f:
            json.dump(r, f, ensure_ascii=False, indent=1)
        os.replace(RULES_F + ".tmp", RULES_F)


def has(kind, key):
    return key in load()[kind]


def set_item(kind, key, on=True, note="", mint=""):
    """Adds / removes one entry. Adding to one side of a pair (rug dev / not a rug dev, trusted / flagged) removes it
    from the other side."""
    with _lock:
        r = load()
        if on:
            r[kind][key] = {"note": note, "mint": mint, "ts": time.time()}
            if kind in OPPOSITE:
                r[OPPOSITE[kind]].pop(key, None)
        else:
            r[kind].pop(key, None)
        r["log"].append({"ts": time.time(), "list": kind, "key": key, "on": on, "note": note})
        save(r)


def set_number(key, value):
    with _lock:
        r = load()
        r[key] = float(value) if key != "small_holders_to_ditch" else int(float(value))
        r["log"].append({"ts": time.time(), "set": key, "value": r[key]})
        save(r)


# ── applying them (this process only) ───────────────────────────────────────────────────────────────────────────────
_orig = {}


def _program_owned(addr):
    """True for an address no person can hold a key to (off the ed25519 curve = a program's vault, like a launchpad's
    bonding curve). Those are never counted as a holder."""
    try:
        from nacl.bindings import crypto_core_ed25519_is_valid_point
        A = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
        n = 0
        for ch in addr:
            n = n * 58 + A.index(ch)
        return not crypto_core_ed25519_is_valid_point(n.to_bytes(32, "big"))
    except Exception:
        return False


def apply():
    """Wraps token_check so every check run in THIS process sees your changes. Safe to call again."""
    from . import token_check as T
    if not _orig:
        _orig.update(blocklist=T.blocklist, real_holders=T._real_holders)

        def blocklist():
            rows, src = _orig["blocklist"]()
            r = load()
            out = {}
            for k, v in rows.items():
                if k in r["not_rug_devs"]:
                    continue
                if v.get("sample_mint") in r["not_scam_coins"]:
                    v = dict(v, sample_mint=None)
                out[k] = v
            for k, v in r["rug_devs"].items():
                out[k] = {"creator": k, "reason": "on your blocklist" + (": " + v["note"] if v.get(
                    "note") else ""), "sample_mint": None if v.get("mint") in r["not_scam_coins"] else v.get("mint")}
            return out, src

        def real_holders(c, n=20):
            trusted = load()["trusted_wallets"]
            return [h for h in _orig["real_holders"](c, n) if h["owner"] not in trusted and not _program_owned(h["owner"])]
        T.blocklist, T._real_holders = blocklist, real_holders
        T.RUNNERS["scam_links"] = run_scam_links
    r = load()
    T.SMALL_BAG_USD, T.BIG_BAG_USD = float(r["small_bag_usd"]), float(r["big_bag_usd"])
    T.TRUSTED_MIN_USD = float(r["trusted_min_usd"])


def run_scam_links(c):
    """token_check.run_scam_links with your numbers."""
    from . import token_check as T
    r = load()
    small_usd, big_usd, need = float(r["small_bag_usd"]), float(r["big_bag_usd"]), int(r["small_holders_to_ditch"])
    rows, _src = T.blocklist()
    rug_mints = {v.get("sample_mint"): k for k, v in rows.items() if v.get("sample_mint")}
    hs_all = T._real_holders(c)
    hs = [h for h in hs_all if T.holder_pct(h, c) >= T.MIN_DUMP_PCT]
    tiny_sus = [h for h in hs_all if h not in hs and (h["owner"] in rows or any(
        m in rug_mints and m != c["mint"] for m in T._wallet_bags(h["owner"])))]
    devs = [h for h in hs if h["owner"] in rows]
    holds, allbags = [], {}
    for h in hs:
        bags = T._wallet_bags(h["owner"])
        allbags[h["owner"]] = bags
        bad = {m: amt for m, amt in bags.items() if m in rug_mints and m != c["mint"]}
        if bad:
            holds.append((h, bad))
    px = T._usd_prices({m for _h, b in holds for m in b})
    cap = float(getattr(T, "RUG_COIN_MAX_USD", 5000.0))
    mc = T._mcaps({m for _h, b in holds for m in b})
    holds = [(h, {m: a for m, a in b.items() if mc.get(m, 0) < cap}) for h, b in holds]
    holds = [(h, b) for h, b in holds if b]
    mc_all = T._mcaps({m for h, _b in holds for m, a in allbags[h["owner"]].items() if a and m not in T.NOT_COINS})
    trusted = [h for h, _b in holds if T.trusted_coin(allbags[h["owner"]], mc_all)]
    holds = [(h, b) for h, b in holds if h not in trusted]
    holds, victims = T.pnl_filter(holds)
    # likely rugger: a top holder (rugger_min_pct+ of supply) who MADE SOL on a dead rug-dev coin = ditch on its own
    rmin = float(r["rugger_min_pct"])
    extra = []
    for h in hs_all:
        if h in hs or T.holder_pct(h, c) < rmin:
            continue
        bags = T._wallet_bags(h["owner"])
        allbags[h["owner"]] = bags
        bad = {m: a for m, a in bags.items() if m in rug_mints and m != c["mint"]}
        if bad:
            extra.append((h, bad))
    if extra:
        mc2 = T._mcaps({m for _h, b in extra for m in b})
        extra = [(h, {m: a for m, a in b.items() if mc2.get(m, 0) < cap}) for h, b in extra]
        extra = [(h, b) for h, b in extra if b]
        mcx = T._mcaps({m for h, _b in extra for m, a in allbags[h["owner"]].items() if a and m not in T.NOT_COINS})
        extra = [(h, b) for h, b in extra if not T.trusted_coin(allbags[h["owner"]], mcx)]
        extra, _v2 = T.pnl_filter(extra) if extra else ([], [])
    ruggers = []
    for h, _b in holds + extra:
        if T.holder_pct(h, c) < rmin:
            continue
        won = [(m, p) for m, p in (h.get("_pnl") or {}).items() if p is not None and p > 0]
        if won:
            ruggers.append((h, won[0][0], won[0][1]))
    small, big, mid = [], [], []
    for h, b in holds:
        usd = sum(amt * px.get(m, 0) for m, amt in b.items())
        (big if usd >= big_usd else small if usd < small_usd else mid).append((h, b, usd))
    fmt = lambda xs: ", ".join("%s (%d coin%s, $%s)" % (T.short(h["owner"]), len(b), "" if len(b) == 1 else "s",
                                                         "{:,.0f}".format(u)) for h, b, u in xs[:6])
    lines = ["Scam links (top %d real holders vs %d blocklisted devs, with your changes):" % (len(hs), len(rows))]
    lines.append("  • %d are blocklisted devs themselves%s" % (len(devs), (": " + ", ".join(T.short(h["owner"]) for h in devs))
                                                               if devs else ""))
    if trusted:
        lines.append("  • %d not counted - they also hold a coin at $100k+ market cap: %s" % (
            len(trusted), ", ".join(T.short(h["owner"]) for h in trusted[:6])))
    if victims:
        lines.append("  • %d not counted - they LOST SOL on the rug coin (got rugged, not the rugger): %s" % (
            len(victims), ", ".join(T.short(h["owner"]) for h in victims[:6])))
    if tiny_sus:
        lines.append("  • %d sus but not counted - they hold under %.1f%% each, can't dump the chart: %s" % (
            len(tiny_sus), T.MIN_DUMP_PCT, ", ".join("%s %.3f%%" % (T.short(h["owner"]), T.holder_pct(h, c))
                                                    for h in tiny_sus[:6])))
    lines.append("  • %d hold coins made by blocklisted devs (coins still at $5k+ market cap don't count): %d small bags under $%s%s, %d medium, %d big $%s+%s" % (
        len(holds), len(small), "{:,.0f}".format(small_usd), (" (" + fmt(small) + ")") if small else "", len(mid),
        len(big), "{:,.0f}".format(big_usd), (" (" + fmt(big) + ")") if big else ""))
    if big:
        lines.append("  ✅ %d top holder%s hold $%s+ of older coins - built up over time, a good sign." % (
            len(big), "" if len(big) == 1 else "s", "{:,.0f}".format(big_usd)))
    if ruggers:
        _RUGGERS[c["mint"]] = "%d likely rugger%s among the top holders (hold %s%%+ and made SOL on a rug coin): %s" % (
            len(ruggers), "" if len(ruggers) == 1 else "s", "{:g}".format(rmin),
            ", ".join("%s %.2f%% (+%.3f SOL on %s)" % (T.short(h["owner"]), T.holder_pct(h, c), p, T.short(m))
                      for h, m, p in ruggers[:6]))
        lines.append("  ⛔ " + _RUGGERS[c["mint"]])
    else:
        _RUGGERS.pop(c["mint"], None)
    lines.append("  ⚠ Scam-linked wallets near the top - tiny bags of rug-dev coins, be careful." if devs or len(small) >= need
                 else "  No strong scam links among the top holders.")
    if ruggers and "No strong scam links" in lines[-1]:
        lines[-1] = "  ⛔ Likely ruggers near the top - ditch."
    return "\n".join(lines)


def fix_check(chk):
    """The dev verdict with your changes."""
    if not chk:
        return chk
    r = load()
    dev = chk.get("dev")
    if dev in r["not_rug_devs"]:
        chk = dict(chk, blocked=False, reason="", rugproof_note="you marked this dev as not a rug dev")
    elif dev in r["rug_devs"]:
        chk = dict(chk, blocked=True, reason="this dev is on your blocklist")
    return chk


_RUGGERS = {}                                            # mint -> "likely rugger" reason from its last scam-link check


def likely_ruggers(mint):
    """-> the likely-rugger reason for this coin's last check, or "" (a top holder that made SOL on a rug coin)."""
    return _RUGGERS.get(mint, "")


def extra_hard(chk):
    """Hard no's from your own lists: a flagged wallet among the top holders."""
    from . import token_check as T
    flagged = load()["flagged_wallets"]
    if not flagged:
        return []
    hits = [h["owner"] for h in T._real_holders(chk) if h["owner"] in flagged]
    return ["a wallet you flagged is a top holder: %s" % ", ".join(T.short(w) for w in hits)] if hits else []


def wording(text):
    """The hard-no text always says "3+ ... under $18"; put your own numbers in."""
    r = load()
    return text.replace("3+ top holders", "%d+ top holders" % int(r["small_holders_to_ditch"])).replace(
        "under $18", "under $%s" % "{:,.0f}".format(float(r["small_bag_usd"])))
