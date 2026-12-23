"""Token check: paste a Solana token address -> the dev wallet, whether that dev is on your blocklist, and a numbered
menu of deeper checks (volume, holders, dev holding, rug devs among holders, scam links, hold habits, big holders,
dev funding, OG check, narrative). Facts only, no model: every line comes from the chain or DexScreener.

    python -m rugproof.token_check <mint>            (prints the reply)
    python -m rugproof.token_check <mint> 1 2 3      (runs options)
"""
import json, os, re, sys, threading, time, urllib.request

from . import config
from . import solana as _S

OPTS_F = config.path("token_check_options.json")
LAST_F = config.path("token_check_last.json")
LOG_F = config.path("token_check.log")
PUBLIC_RPC = _S.PUBLIC_RPC
TOKEN_PROGRAMS = _S.TOKEN_PROGRAMS
CA_RE = re.compile(r"(?<![1-9A-HJ-NP-Za-km-z])[1-9A-HJ-NP-Za-km-z]{32,44}(?![1-9A-HJ-NP-Za-km-z])")
PICK_RE = re.compile(r"^\s*(\d{1,2})(\s*[,+&]?\s*(and\s+)?\d{1,2})*\s*$", re.I)
UA = _S.UA

DEFAULT_OPTIONS = [
    {"key": "volume", "name": "Volume, liquidity & price (DexScreener)", "status": "ready"},
    {"key": "holders", "name": "Top holders & spread (how much the top 10 own)", "status": "ready"},
    {"key": "dev_hold", "name": "Dev holding - how much of the supply the dev wallet still has", "status": "ready"},
    {"key": "rug_holders", "name": "Holders who are blocklisted devs (past rugs)", "status": "ready"},
    {"key": "dev_history", "name": "Dev history - how many coins this dev made and how many bonded", "status": "planned"},
    {"key": "bubble", "name": "Bubble map - holder wallets funded from the same source (clusters)", "status": "planned"},
    {"key": "narrative", "name": "Narrative & socials - what the coin is about, are the links real", "status": "planned"},
    {"key": "website", "name": "Website scan - does the site work, how old is the domain", "status": "planned"},
]


def log(m):
    with open(LOG_F, "a", encoding="utf-8") as f:
        f.write("%s  %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), m))


def _http(url, body=None, timeout=20):
    data = json.dumps(body).encode() if body is not None else None
    return json.loads(urllib.request.urlopen(urllib.request.Request(url, data, UA), timeout=timeout).read().decode())


def rpc(method, params):
    return _S.rpc(method, params)


# -- options menu (grows) -----------------------------------------------------------------------------------------
def options():
    try:
        return json.load(open(OPTS_F, encoding="utf-8"))
    except Exception:
        json.dump(DEFAULT_OPTIONS, open(OPTS_F, "w", encoding="utf-8"), indent=1)
        return list(DEFAULT_OPTIONS)


def add_option(key, name, status="planned"):
    """A new research method joins the menu."""
    opts = options()
    if not any(o["key"] == key for o in opts):
        opts.append({"key": key, "name": name, "status": status, "added": time.strftime("%Y-%m-%d")})
        json.dump(opts, open(OPTS_F, "w", encoding="utf-8"), indent=1)
    return opts


# -- facts ---------------------------------------------------------------------------------------------------------
def find_ca(text):
    for m in CA_RE.findall(text or ""):
        if not m.isdigit():
            return m
    return None


def mint_info(mint):
    r = rpc("getAccountInfo", [mint, {"encoding": "jsonParsed"}])
    v = r.get("value") if r else None
    if not v or v.get("owner") not in TOKEN_PROGRAMS or (v["data"].get("parsed") or {}).get("type") != "mint":
        return None
    return v["data"]["parsed"]["info"]


B58 = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
METAPLEX = "metaqbxxUerdq28cj1RbAWkYQm3ybzjb6a8bt518x1s"
PUMP = "6EF8rrecthR5Dkzon8Nwu78hRvfCKubJ14M5uBEwF6P"
TXV = 1


def b58d(s):
    n = 0
    for ch in s:
        n = n * 58 + B58.index(ch)
    b = n.to_bytes((n.bit_length() + 7) // 8, "big")
    return b"\0" * (len(s) - len(s.lstrip("1"))) + b


def b58e(b):
    n, out = int.from_bytes(b, "big"), ""
    while n:
        n, r = divmod(n, 58)
        out = B58[r] + out
    return "1" * (len(b) - len(b.lstrip(b"\0"))) + out


def pda(seeds, program):
    """Solana find_program_address (sha256 of seeds + bump + program + marker, first result off the ed25519 curve)."""
    import hashlib
    from nacl.bindings import crypto_core_ed25519_is_valid_point
    prog = b58d(program)
    for bump in range(255, -1, -1):
        h = hashlib.sha256(b"".join(seeds) + bytes([bump]) + prog + b"ProgramDerivedAddress").digest()
        if not crypto_core_ed25519_is_valid_point(h):
            return b58e(h)
    raise RuntimeError("no PDA")


def _first_signer(addr, pages):
    before, oldest = None, None
    for _ in range(pages):
        p = {"limit": 1000}
        if before:
            p["before"] = before
        sigs = rpc("getSignaturesForAddress", [addr, p])
        if not sigs:
            break
        oldest = sigs[-1]["signature"]
        if len(sigs) < 1000:
            break
        before = oldest
    else:
        return None
    if not oldest:
        return None
    tx = rpc("getTransaction", [oldest, {"encoding": "jsonParsed", "maxSupportedTransactionVersion": TXV}])
    keys = tx["transaction"]["message"]["accountKeys"]
    return keys[0]["pubkey"] if isinstance(keys[0], dict) else keys[0]


def creator(mint):
    """The dev = fee payer of the coin's creation. Busy coins have 25,000+ transactions on the mint, so first
    the token's metadata account (written once, at creation - a handful of transactions) gives the creation fast;
    the mint's own history is the fallback. Pump.fun coins first: their bonding-curve account stores the creator
    (after 8-byte tag, 5 u64 reserves and the 'complete' flag) - one call, any age, Token-2022 too."""
    try:
        import base64
        v = rpc("getAccountInfo", [pda([b"bonding-curve", b58d(mint)], PUMP), {"encoding": "base64"}])["value"]
        if v and v.get("owner") == PUMP:
            d = base64.b64decode(v["data"][0])
            if len(d) >= 81 and any(d[49:81]):
                return b58e(d[49:81]), "pump.fun creator (bonding curve)"
    except Exception as e:
        log("pump route failed %s: %s" % (mint, str(e)[:120]))
    try:
        import base64, json as _j, urllib.request as _u
        ps = _j.loads(_u.urlopen(_u.Request("https://api.dexscreener.com/latest/dex/tokens/" + mint,
                                            headers={"User-Agent": "Mozilla/5.0"}), timeout=15).read()).get("pairs") or []
        for x in ps:
            if x.get("dexId") == "pumpswap":
                v = rpc("getAccountInfo", [x["pairAddress"], {"encoding": "base64"}])["value"]
                d = base64.b64decode(v["data"][0]) if v else b""
                if len(d) >= 243 and b58e(d[43:75]) == mint and any(d[211:243]):
                    return b58e(d[211:243]), "pump.fun creator (PumpSwap pool)"
    except Exception as e:
        log("pumpswap route failed %s: %s" % (mint, str(e)[:120]))
    try:
        meta = pda([b"metadata", b58d(METAPLEX), b58d(mint)], METAPLEX)
        dev = _first_signer(meta, 3)
        if dev:
            return dev, "signed the coin's creation (metadata account)"
    except Exception as e:
        log("metadata route failed %s: %s" % (mint, str(e)[:120]))
    before, oldest = None, None
    for _ in range(25):
        p = {"limit": 1000}
        if before:
            p["before"] = before
        sigs = rpc("getSignaturesForAddress", [mint, p])
        if not sigs:
            break
        oldest = sigs[-1]["signature"]
        if len(sigs) < 1000:
            break
        before = oldest
    else:
        return None, "history too long to reach the creation (checked 25,000 transactions)"
    if not oldest:
        return None, "no transactions found"
    tx = rpc("getTransaction", [oldest, {"encoding": "jsonParsed", "maxSupportedTransactionVersion": TXV}])
    keys = tx["transaction"]["message"]["accountKeys"]
    k0 = keys[0]["pubkey"] if isinstance(keys[0], dict) else keys[0]
    return k0, "signed the coin's first transaction"


def blocklist():
    """-> ({dev: {"reason", "sample_mint"}}, source). The base list is empty - rules.apply() puts YOUR blocklist (the
    rug devs you add or import) in here."""
    return {}, "your blocklist"


def short(a):
    return "%s…%s" % (a[:4], a[-4:]) if a and len(a) > 10 else (a or "?")


def check(mint):
    info = mint_info(mint)
    if not info:
        return None
    dev, how = creator(mint)
    rows, src = blocklist()
    hit = rows.get(dev) if dev else None
    name = ""
    try:
        p = (_http("https://api.dexscreener.com/latest/dex/tokens/" + mint).get("pairs") or [])
        if p:
            name = "%s (%s)" % (p[0]["baseToken"].get("name", ""), p[0]["baseToken"].get("symbol", ""))
    except Exception:
        pass
    return {"mint": mint, "name": name, "dev": dev, "dev_how": how, "blocked": bool(hit),
            "reason": (hit or {}).get("reason", ""), "src": src, "count": len(rows), "decimals": info.get("decimals", 0),
            "supply": float(info.get("supply", 0)) / 10 ** info.get("decimals", 0)}


def reply(c):
    head = "🔎 Token %s%s" % (short(c["mint"]), (" - " + c["name"]) if c["name"] else "")
    if c["dev"] is None:
        bl = "Blocklist: UNKNOWN - I couldn't find the dev wallet (%s)." % c["dev_how"]
    elif c["blocked"]:
        bl = "Blocklist: ⛔ YES - dev %s is on your blocklist (%s)." % (short(c["dev"]), c["reason"])
    else:
        bl = "Blocklist: ✅ NO - dev %s is not on your blocklist." % short(c["dev"])
    lines = [head, bl, "(%s, %d blocked devs)" % (c["src"], c["count"]), "", "More checks - reply with numbers:"]
    for i, o in enumerate(options(), 1):
        lines.append("%d. %s%s" % (i, o["name"], "" if o["status"] == "ready" else " (coming)"))
    return "\n".join(lines)


# -- option runners ------------------------------------------------------------------------------------------------
def _holders(c, n=20):
    top = rpc("getTokenLargestAccounts", [c["mint"]])["value"][:n]
    accts = rpc("getMultipleAccounts", [[t["address"] for t in top], {"encoding": "jsonParsed"}])["value"]
    out = []
    for t, a in zip(top, accts):
        owner = ((a or {}).get("data", {}).get("parsed", {}).get("info", {}) or {}).get("owner", "")
        out.append({"owner": owner, "amount": float(t.get("uiAmount") or 0)})
    return out


def run_volume(c):
    p = _http("https://api.dexscreener.com/latest/dex/tokens/" + c["mint"]).get("pairs") or []
    if not p:
        return "Volume: no DEX pair yet (still on the pump.fun curve, or no trades)."
    p = max(p, key=lambda x: (x.get("liquidity") or {}).get("usd") or 0)
    v, tx = p.get("volume") or {}, (p.get("txns") or {}).get("h24") or {}
    return ("Volume (%s): price $%s · mcap $%s · liquidity $%s · 24h volume $%s (1h $%s) · 24h buys %s / sells %s"
            % (p.get("dexId"), p.get("priceUsd"), "{:,.0f}".format(p.get("marketCap") or p.get("fdv") or 0),
               "{:,.0f}".format((p.get("liquidity") or {}).get("usd") or 0), "{:,.0f}".format(v.get("h24") or 0),
               "{:,.0f}".format(v.get("h1") or 0), tx.get("buys", "?"), tx.get("sells", "?")))


def run_holders(c):
    h, sup = _holders(c), c["supply"] or 1
    top10 = sum(x["amount"] for x in h[:10]) / sup * 100
    lines = ["Top holders: the top 10 accounts hold %.1f%% of the supply%s." % (
        top10, " - very concentrated ⚠" if top10 > 50 else " - concentrated" if top10 > 30 else " - spread out")]
    for i, x in enumerate(h[:10], 1):
        lines.append("  %d. %s  %.2f%%" % (i, short(x["owner"]), x["amount"] / sup * 100))
    lines.append("(The #1 holder is often the liquidity pool or bonding curve, not a person.)")
    return "\n".join(lines)


def run_dev_hold(c):
    if not c["dev"]:
        return "Dev holding: dev wallet unknown."
    r = rpc("getTokenAccountsByOwner", [c["dev"], {"mint": c["mint"]}, {"encoding": "jsonParsed"}])["value"]
    amt = sum(float(a["account"]["data"]["parsed"]["info"]["tokenAmount"]["uiAmount"] or 0) for a in r)
    pct = amt / (c["supply"] or 1) * 100
    return "Dev holding: %s holds %.2f%% of the supply%s." % (
        short(c["dev"]), pct, " - dev sold out or never bought" if pct == 0 else " ⚠ high" if pct > 5 else "")


def run_rug_holders(c):
    rows, _src = blocklist()
    allbad = [x for x in _holders(c) if x["owner"] in rows]
    bad = [x for x in allbad if holder_pct(x, c) >= MIN_DUMP_PCT]
    tiny = [x for x in allbad if x not in bad]
    note = ("\n  sus but not counted (under %.1f%% each, can't dump the chart): %s" % (MIN_DUMP_PCT, ", ".join(
        "%s %.3f%%" % (short(x["owner"]), holder_pct(x, c)) for x in tiny[:6]))) if tiny else ""
    if not bad:
        return "Past rugs: none of the top 20 holders is a blocklisted dev holding %.1f%%+.%s" % (MIN_DUMP_PCT, note)
    return "Past rugs: ⚠ %d of the top 20 holders are blocklisted devs: %s%s" % (
        len(bad), ", ".join("%s (%s)" % (short(x["owner"]), rows[x["owner"]]["reason"]) for x in bad), note)


def filter_wallet(owner, balance):
    """Pools, burns and exchanges are not holders."""
    if balance <= 0:
        return "zero"
    if owner in _S.BURN_ADDRESSES:
        return "burn"
    if owner in _S.LP_PROGRAMS:
        return "lp"
    if owner in _S.CEX_WALLETS:
        return "cex"
    return None


def _real_holders(c, n=20):
    """Top holders minus LP / burn / CEX and the pump.fun bonding curve."""
    curve = pda([b"bonding-curve", b58d(c["mint"])], PUMP)
    hs = [h for h in _holders(c, n) if h["owner"] != curve and not filter_wallet(h["owner"], h["amount"])]
    try:
        acc = rpc("getMultipleAccounts", [[h["owner"] for h in hs], {"encoding": "base64"}])["value"]
        keep = []
        for h, a in zip(hs, acc):
            prog = (a or {}).get("owner")
            if prog in TOKEN_PROGRAMS:
                h["self_owned"] = True
            elif a and prog != "11111111111111111111111111111111":
                continue                                                     # a pool / program vault
            keep.append(h)
        hs = keep
    except Exception:
        pass
    return hs


def _wallet_mints(owner):
    out = set()
    for prog in TOKEN_PROGRAMS:
        try:
            for a in rpc("getTokenAccountsByOwner", [owner, {"programId": prog}, {"encoding": "jsonParsed"}])["value"]:
                out.add(a["account"]["data"]["parsed"]["info"]["mint"])
        except Exception:
            pass
    return out


def _wallet_bags(owner):
    """{mint: token amount} for every token account the wallet owns."""
    out = {}
    for prog in TOKEN_PROGRAMS:
        try:
            for a in rpc("getTokenAccountsByOwner", [owner, {"programId": prog}, {"encoding": "jsonParsed"}])["value"]:
                i = a["account"]["data"]["parsed"]["info"]
                out[i["mint"]] = out.get(i["mint"], 0) + float(i["tokenAmount"].get("uiAmount") or 0)
        except Exception:
            pass
    return out


def _usd_prices(mints):
    """DexScreener USD price per mint (30 per call); a dead / unlisted coin = 0."""
    px, ms = {}, list(mints)
    for i in range(0, len(ms), 30):
        try:
            for p in _http("https://api.dexscreener.com/latest/dex/tokens/" + ",".join(ms[i:i + 30])).get("pairs") or []:
                a = (p.get("baseToken") or {}).get("address")
                v = float(p.get("priceUsd") or 0)
                if a and v > px.get(a, 0):
                    px[a] = v
        except Exception:
            pass
    return px


SMALL_BAG_USD, BIG_BAG_USD = 18.0, 10000.0
RUG_COIN_MAX_USD = 5000.0
TRUSTED_COIN_MC = 100000.0
MIN_DUMP_PCT = 0.6


PNL_MAX_COINS = 8                                    # rug coins looked at per wallet (stops at the first profit)


def rug_coin_pnl(owner, mint):
    """SOL profit (+) or loss (-) of owner on mint, from every transaction on its token account for that coin
    (Helius parsed transactions, the owner's own SOL change in each). None = couldn't read it."""
    key = _S.helius_key()
    if not key:
        return None
    try:
        accts = [a["pubkey"] for a in (rpc("getTokenAccountsByOwner", [owner, {"mint": mint}, {"encoding": "jsonParsed"}])
                                       or {}).get("value") or []]
        sigs = []
        for a in accts:
            sigs += [x["signature"] for x in rpc("getSignaturesForAddress", [a, {"limit": 100}]) or [] if not x.get("err")]
        if not sigs:
            return None
        txs = _http("https://api.helius.xyz/v0/transactions?api-key=%s" % key, {"transactions": sigs[:100]}, timeout=40) or []
        pnl = 0.0
        for tx in txs:
            for ad in tx.get("accountData") or []:
                if ad.get("account") == owner:
                    pnl += (ad.get("nativeBalanceChange") or 0) / 1e9
        return pnl
    except Exception:
        return None


def pnl_filter(holds):
    """-> (holds still counted, victims). A wallet is a victim when EVERY rug coin looked at lost it SOL."""
    keep, victims, res = [], [], {}

    def one(h, b):
        pn = {}
        for m in list(b)[:PNL_MAX_COINS]:
            p = rug_coin_pnl(h["owner"], m)
            pn[m] = p
            if p is None or p >= 0:
                break                                # a profit (or unknown) = this wallet counts
        res[h["owner"]] = pn
    th = [threading.Thread(target=one, args=(h, b), daemon=True) for h, b in holds]
    for t in th:
        t.start()
        time.sleep(0.2)
    for t in th:
        t.join(90)
    for h, b in holds:
        pn = res.get(h["owner"]) or {}
        h["_pnl"] = pn
        if pn and all(p is not None and p < 0 for p in pn.values()):
            victims.append(h)
        else:
            keep.append((h, b))
    return keep, victims


def holder_pct(h, c):
    sup = c.get("supply") or 0
    return (h.get("amount") or 0) / sup * 100 if sup else 100.0     # unknown supply -> counts (safe side)
NOT_COINS = {"So11111111111111111111111111111111111111112",     # wrapped SOL
             "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v",     # USDC
             "Es9vMFrzaCERmJfrF4H2FYD4KCoNkY11McCe8BenwNYB",     # USDT
             "Es9vMFrzaCERmJfrF4H2FYD4KCoNkY3D4CZjhP2e1Nyb",
             "2b1kV6DkPAnxd5ixfnxCpjxmKwqjjaYmCZfHsFu24GXo",     # PYUSD
             "USD1ttGY1N17NEEHLmELoaybftRBUSErhqYiQzvEmuB",      # USD1
             "USDSwr9ApdHk5bvJKMjzff41FfuX8bSxdKcR81vTwcA"}      # USDS
TRUSTED_MIN_USD = 100.0      # a good coin only earns trust when the wallet holds at least this many $ of it


def trusted_coin(bags, mc=None):
    """-> (mint, market cap, $ held) of a TRUSTED_COIN_MC+ coin the wallet holds at least TRUSTED_MIN_USD of, or None.
    Stablecoins and SOL never count; an empty or tiny bag (say $8 of a big coin) is no skin in the game."""
    ms = {m for m, a in bags.items() if a and m not in NOT_COINS}
    mc = mc if mc is not None else _mcaps(ms)
    big = [m for m in ms if mc.get(m, 0) >= TRUSTED_COIN_MC]
    if not big:
        return None
    px = _usd_prices(big)
    ok = [(m, mc[m], bags[m] * px.get(m, 0)) for m in big if bags[m] * px.get(m, 0) >= TRUSTED_MIN_USD]
    return max(ok, key=lambda x: x[1]) if ok else None


def _mcaps(mints):
    """DexScreener market cap per mint (30 per call); no pair = 0 (dead / never listed)."""
    mc, ms = {}, list(mints)
    for i in range(0, len(ms), 30):
        try:
            for p in _http("https://api.dexscreener.com/latest/dex/tokens/" + ",".join(ms[i:i + 30])).get("pairs") or []:
                a = (p.get("baseToken") or {}).get("address")
                v = float(p.get("marketCap") or p.get("fdv") or 0)
                if a and v > mc.get(a, 0):
                    mc[a] = v
        except Exception:
            pass
    return mc


def run_scam_links(c):
    rows, _src = blocklist()
    rug_mints = {r.get("sample_mint"): k for k, r in rows.items() if r.get("sample_mint")}
    hs_all = _real_holders(c)
    hs = [h for h in hs_all if holder_pct(h, c) >= MIN_DUMP_PCT]
    tiny_sus = [h for h in hs_all if h not in hs and (h["owner"] in rows or any(
        m in rug_mints and m != c["mint"] for m in _wallet_bags(h["owner"])))]
    devs = [h for h in hs if h["owner"] in rows]
    holds, allbags = [], {}
    for h in hs:
        bags = _wallet_bags(h["owner"])
        allbags[h["owner"]] = bags
        bad = {m: amt for m, amt in bags.items() if m in rug_mints and m != c["mint"]}
        if bad:
            holds.append((h, bad))
    px = _usd_prices({m for _h, b in holds for m in b})
    mc = _mcaps({m for _h, b in holds for m in b})
    holds = [(h, {m: a for m, a in b.items() if mc.get(m, 0) < RUG_COIN_MAX_USD}) for h, b in holds]
    holds = [(h, b) for h, b in holds if b]
    mc_all = _mcaps({m for h, _b in holds for m, a in allbags[h["owner"]].items() if a and m not in NOT_COINS})
    trusted = [h for h, _b in holds if trusted_coin(allbags[h["owner"]], mc_all)]
    holds = [(h, b) for h, b in holds if h not in trusted]
    holds, victims = pnl_filter(holds)
    small, big, mid = [], [], []
    for h, b in holds:
        usd = sum(amt * px.get(m, 0) for m, amt in b.items())
        (big if usd >= BIG_BAG_USD else small if usd < SMALL_BAG_USD else mid).append((h, b, usd))
    fmt = lambda xs: ", ".join("%s (%d coin%s, $%s)" % (short(h["owner"]), len(b), "" if len(b) == 1 else "s",
                                                         "{:,.0f}".format(u)) for h, b, u in xs[:6])
    lines = ["Scam links (top %d real holders vs %d devs on your blocklist):" % (len(hs), len(rows))]
    lines.append("  • %d are blocklisted devs themselves%s" % (len(devs), (": " + ", ".join(short(h["owner"]) for h in devs)) if devs else ""))
    if trusted:
        lines.append("  • %d not counted - they also hold a coin at $100k+ market cap: %s" % (
            len(trusted), ", ".join(short(h["owner"]) for h in trusted[:6])))
    if tiny_sus:
        lines.append("  • %d sus but not counted - they hold under %.1f%% each, can't dump the chart: %s" % (
            len(tiny_sus), MIN_DUMP_PCT, ", ".join("%s %.3f%%" % (short(h["owner"]), holder_pct(h, c)) for h in tiny_sus[:6])))
    if victims:
        lines.append("  • %d not counted - they LOST SOL on the rug coin (got rugged, not the rugger): %s" % (
            len(victims), ", ".join(short(h["owner"]) for h in victims[:6])))
    lines.append("  • %d hold coins made by blocklisted devs (coins still at $5k+ market cap don't count): %d small bags under $%d%s, %d medium, %d big $%s+%s" % (
        len(holds), len(small), SMALL_BAG_USD, (" (" + fmt(small) + ")") if small else "", len(mid), len(big),
        "{:,.0f}".format(BIG_BAG_USD), (" (" + fmt(big) + ")") if big else ""))
    if big:
        lines.append("  ✅ %d top holder%s hold $10k+ of older coins - built up over time, a good sign." % (
            len(big), "" if len(big) == 1 else "s"))
    lines.append("  ⚠ Scam-linked wallets near the top - tiny bags of rug-dev coins, be careful." if devs or len(small) >= 3
                 else "  No strong scam links among the top holders.")
    return "\n".join(lines)


def run_hold_time(c):
    top = rpc("getTokenLargestAccounts", [c["mint"]])["value"][:12]
    accts = rpc("getMultipleAccounts", [[t["address"] for t in top], {"encoding": "jsonParsed"}])["value"]
    curve = pda([b"bonding-curve", b58d(c["mint"])], PUMP)
    ages, now = [], time.time()
    for t, a in zip(top, accts):
        owner = ((a or {}).get("data", {}).get("parsed", {}).get("info", {}) or {}).get("owner", "")
        if owner == curve or filter_wallet(owner, float(t.get("uiAmount") or 0)):
            continue
        sigs = rpc("getSignaturesForAddress", [t["address"], {"limit": 1000}])
        if sigs and sigs[-1].get("blockTime"):
            ages.append((owner, now - sigs[-1]["blockTime"], len(sigs) >= 1000))
        if len(ages) >= 10:
            break
    if not ages:
        return "Hold time: couldn't read the top holders' history."
    fmt = lambda s: "%.1f days" % (s / 86400) if s >= 86400 else "%.1f h" % (s / 3600) if s >= 3600 else "%d min" % (s / 60)
    avg = sum(a for _o, a, _m in ages) / len(ages)
    young = sum(1 for _o, a, _m in ages if a < 3600)
    return ("Hold time (top %d real holders): average %s since they first got it%s.\n  %s\n  %s" % (
        len(ages), fmt(avg), " (at least - very active wallets)" if any(m for *_x, m in ages) else "",
        " · ".join("%s %s" % (short(o), fmt(a)) for o, a, _m in ages),
        "⚠ %d of them bought in the last hour - fresh, could dump fast." % young if young >= 4 else
        "Most top holders have held a while." if young == 0 else "%d bought in the last hour." % young))


def _wallet_hold_one(owner, key, skip_mint):
    """One wallet's habit: from its last ~100 parsed transactions (Helius), for every OTHER coin it bought then sold,
    how long it held. -> (avg seconds or None, round trips, coins still held)."""
    url = "https://api.helius.xyz/v0/addresses/%s/transactions?api-key=%s&limit=100" % (owner, key)
    txs = _http(url, timeout=30) or []
    first_in, last_out = {}, {}
    for tx in txs:
        ts = tx.get("timestamp") or 0
        for t in tx.get("tokenTransfers") or []:
            m = t.get("mint")
            if not m or m == skip_mint or m in ("So11111111111111111111111111111111111111112",):
                continue
            if t.get("toUserAccount") == owner:
                first_in[m] = min(first_in.get(m, ts), ts)
            elif t.get("fromUserAccount") == owner:
                last_out[m] = max(last_out.get(m, 0), ts)
    trips = [last_out[m] - first_in[m] for m in first_in if m in last_out and last_out[m] > first_in[m]]
    held = sum(1 for m in first_in if m not in last_out)
    return (sum(trips) / len(trips) if trips else None), len(trips), held


def run_wallet_hold(c):
    """Each top-10 real holder's OWN trading habit across its other coins (not how long since it got this one). Slow on purpose."""
    key = _S.helius_key() or None
    if not key:
        return "Wallet hold habit: add a free Helius API key in data/config.json to turn this on."
    hs = [h for h in _real_holders(c, 20) if not h.get("self_owned")][:10]
    res = {}

    def one(h):
        try:
            res[h["owner"]] = _wallet_hold_one(h["owner"], key, c["mint"])
        except Exception as e:
            res[h["owner"]] = (None, 0, 0)
    th = [threading.Thread(target=one, args=(h,), daemon=True) for h in hs]
    for t in th:
        t.start()
        time.sleep(0.25)                                           # gentle on the API
    for t in th:
        t.join(60)
    fmt = lambda s: "%.1f days" % (s / 86400) if s >= 86400 else "%.1f h" % (s / 3600) if s >= 3600 else "%.0f min" % (s / 60)
    rows = [(o,) + res[o] for o in res if res[o][0] is not None]
    c["_hold"] = [{"wallet": o, "avg_hold_s": a, "trades": n} for o, a, n, _h in rows]
    if not rows:
        return "Wallet hold habit (top %d holders): no finished trades in their recent history to measure." % len(hs)
    avgs = sorted(r[1] for r in rows)
    med = avgs[len(avgs) // 2]
    flippers = sum(1 for a in avgs if a < 600)
    return ("Wallet hold habit (top %d real holders, %d with trade history): typical wallet holds its coins %s "
            "(median of each wallet's average).\n  %s\n  %s" % (
                len(hs), len(rows), fmt(med),
                " · ".join("%s %s (%d trades)" % (short(o), fmt(a), n) for o, a, n, _h in rows),
                ("⚠ %d of %d are fast flippers (under 10 min) - expect dumps." % (flippers, len(rows))) if flippers * 2 > len(rows)
                else "Mostly patient holders." if flippers == 0 else "%d fast flipper(s)." % flippers))


def _fmt_hold(s):
    return "%.1f days" % (s / 86400) if s >= 86400 else "%.1f h" % (s / 3600) if s >= 3600 else "%.0f min" % (s / 60)


def run_big_holders(c):
    hs, sup = _real_holders(c), c["supply"] or 1
    big = [h for h in hs if h["amount"] / sup * 100 > 4]
    if not big:
        c["_big"] = []
        return "Big holders: nobody (outside LP / bonding curve / exchanges) holds over 4%. ✅"
    key = _S.helius_key() or None
    habit = {}

    def one(h):
        try:
            habit[h["owner"]] = _wallet_hold_one(h["owner"], key, c["mint"])
        except Exception:
            habit[h["owner"]] = (None, 0, 0)
    if key:
        th = [threading.Thread(target=one, args=(h,), daemon=True) for h in big[:6]]
        for t in th:
            t.start(); time.sleep(0.25)
        for t in th:
            t.join(45)
    rows = []                                        # published to c only when complete (the council reads it)
    for h in big:                                    # amounts are already in whole tokens (same unit as supply)
        avg, trips, _held = habit.get(h["owner"], (None, 0, 0))
        rows.append({"wallet": h["owner"], "tokens": round(h["amount"], 2), "pct": round(h["amount"] / sup * 100, 2),
                     "avg_hold_s": avg, "trades": trips, "dev": h["owner"] == c["dev"], "self_owned": bool(h.get("self_owned"))})
    c["_big"] = rows
    out = "Big holders over 4%: ⚠ " + ", ".join("%s %.1f%% (%s tokens, %s)%s%s" % (
        short(b["wallet"]), b["pct"], "{:,.0f}".format(b["tokens"]),
        ("holds its coins %s over %d trades" % (_fmt_hold(b["avg_hold_s"]), b["trades"])) if b["avg_hold_s"] is not None
        else "hold habit unknown", " (the dev!)" if b["dev"] else "", " (self-owned account)" if b["self_owned"] else "")
        for b in rows)
    if any(h.get("self_owned") for h in big):
        out += ("\n  ⛔ Self-owned accounts are an unusual setup that hides who really holds the supply - whoever has "
                "those keys can sell. Treat as high risk.")
    return out


def _funder(addr):
    """The first wallet that sent SOL to addr (oldest transactions first, up to 5,000 back)."""
    before, sigs = None, []
    for _ in range(5):
        p = {"limit": 1000}
        if before:
            p["before"] = before
        page = rpc("getSignaturesForAddress", [addr, p])
        sigs += page
        if len(page) < 1000:
            break
        before = page[-1]["signature"]
    for s in reversed(sigs[-80:]):                               # the oldest 80
        tx = rpc("getTransaction", [s["signature"], {"encoding": "jsonParsed", "maxSupportedTransactionVersion": TXV}])
        if not tx:
            continue
        for ins in tx["transaction"]["message"]["instructions"] + [
                i for g in (tx.get("meta") or {}).get("innerInstructions") or [] for i in g["instructions"]]:
            p = ins.get("parsed") or {}
            if isinstance(p, dict) and p.get("type") in ("transfer", "transferWithSeed") and \
                    (p.get("info") or {}).get("destination") == addr and ins.get("program") == "system" and \
                    p["info"].get("lamports", 0) >= 10_000_000:                  # 0.01 SOL+ (dust is spam, not funding)
                return p["info"]["source"], p["info"]["lamports"] / 1e9, s.get("blockTime")
    return None, 0, None


def run_dev_funding(c):
    if not c["dev"]:
        return "Dev funding: dev wallet unknown."
    rows, _src = blocklist()
    src, sol, when = _funder(c["dev"])
    if not src:
        return "Dev funding: couldn't find the first SOL into %s (too much history)." % short(c["dev"])
    what = ("an exchange (%s)" % short(src)) if src in _S.CEX_WALLETS else \
           ("⛔ a BLOCKLISTED dev (%s)" % short(src)) if src in rows else "a private wallet %s" % short(src)
    hop = ""
    if src not in _S.CEX_WALLETS:
        s2, sol2, _w = _funder(src)
        if s2:
            hop = "\n  …which was funded by %s (%.2f SOL)%s" % (
                short(s2), sol2, " - an exchange" if s2 in _S.CEX_WALLETS else
                " - ⛔ a blocklisted dev" if s2 in rows else "")
    return ("Dev funding: %s got its first %.2f SOL%s from %s.%s\n  (Real region can't be read from a wallet - "
            "the exchange it came from is the best clue.)" % (
                short(c["dev"]), sol, time.strftime(" on %b %d %Y", time.gmtime(when)) if when else "", what, hop))


def _dex_pairs(q):
    return [p for p in (_http("https://api.dexscreener.com/latest/dex/search?q=" + urllib.request.quote(q)).get("pairs")
                        or []) if p.get("chainId") == "solana"]


def run_og_check(c):
    p = (_http("https://api.dexscreener.com/latest/dex/tokens/" + c["mint"]).get("pairs") or [])
    if not p:
        return "OG check: no DEX listing yet, nothing to compare."
    sym, name = p[0]["baseToken"].get("symbol", ""), p[0]["baseToken"].get("name", "")
    first = {}
    for pr in _dex_pairs(sym) + (_dex_pairs(name) if name and name.lower() != sym.lower() else []):
        bt = pr.get("baseToken") or {}
        if (bt.get("symbol") or "").lower() != sym.lower() or not pr.get("pairCreatedAt"):
            continue
        a = bt["address"]
        if a not in first or pr["pairCreatedAt"] < first[a]["t"]:
            first[a] = {"t": pr["pairCreatedAt"], "mcap": pr.get("marketCap") or pr.get("fdv") or 0}
    if c["mint"] not in first or len(first) == 1:
        return "OG check: ✅ no other $%s coins found on Solana - this looks like the only one." % sym
    order = sorted(first.items(), key=lambda kv: kv[1]["t"])
    pos = [a for a, _v in order].index(c["mint"]) + 1
    if pos == 1:
        return "OG check: ✅ this is the OLDEST of %d $%s coins - looks like the OG." % (len(order), sym)
    og = order[0]
    return ("OG check: ⚠ NOT the OG - %d $%s coins exist and this is #%d by age. The oldest is %s (%s, mcap $%s)." % (
        len(order), sym, pos, og[0], time.strftime("%b %d %Y", time.gmtime(og[1]["t"] / 1000)),
        "{:,.0f}".format(og[1]["mcap"])))


def run_narrative(c):
    """Facts from the coin's own metadata + DexScreener."""
    facts = []
    try:
        info = mint_info(c["mint"]) or {}
        uri = next((e["state"].get("uri") for e in info.get("extensions") or [] if e.get("extension") == "tokenMetadata"), None)
        if not uri and _S.helius_key():
            uri = (rpc("getAsset", {"id": c["mint"]}).get("content") or {}).get("json_uri")
        if uri:
            j = _http(uri, timeout=10)
            facts += ["Name: %s ($%s)" % (j.get("name"), j.get("symbol")), "Description: %s" % (j.get("description") or "none")]
            facts += ["%s: %s" % (k, j[k]) for k in ("website", "twitter", "telegram") if j.get(k)]
    except Exception as e:
        facts.append("(metadata unreadable: %s)" % str(e)[:60])
    try:
        p = (_http("https://api.dexscreener.com/latest/dex/tokens/" + c["mint"]).get("pairs") or [])
        if p:
            inf = p[0].get("info") or {}
            facts += ["Links: " + ", ".join(w.get("url", "") for w in (inf.get("websites") or []) + (inf.get("socials") or []))]
    except Exception:
        pass
    text = "\n  ".join(facts)
    return "Narrative - what the coin says about itself:\n  %s" % text


RUNNERS = {"wallet_hold": run_wallet_hold, "volume": run_volume, "holders": run_holders, "dev_hold": run_dev_hold, "rug_holders": run_rug_holders,
           "scam_links": run_scam_links, "hold_time": run_hold_time, "big_holders": run_big_holders,
           "dev_funding": run_dev_funding, "og_check": run_og_check, "narrative": run_narrative}
NEW_OPTIONS = [("scam_links", "Scam links - are the top holders blocklisted devs or holding their coins?"),
               ("hold_time", "Hold time - how long the top holders have held (fresh buyers = dump risk)"),
               ("big_holders", "Big holders - anyone over 4% (LP, curve and exchanges left out)"),
               ("dev_funding", "Track the dev wallet - who funded it (exchange / private wallet / blocklisted dev), 2 hops"),
               ("og_check", "OG check - is this the original, or a copy of an older coin with the same ticker?")]


def _upgrade_options():
    """New runners join the saved menu (the menu file outlives the code), and 'coming' ones that now run turn ready."""
    opts = options()
    changed = False
    for o in opts:
        if o["key"] in RUNNERS and o["status"] != "ready":
            o["status"] = "ready"; changed = True
        if o["key"] == "narrative" and "summary" not in o["name"]:
            o["name"] = "Narrative summary - what the coin claims, and its links"; changed = True
    for k, n in NEW_OPTIONS:
        if not any(o["key"] == k for o in opts):
            opts.append({"key": k, "name": n, "status": "ready", "added": time.strftime("%Y-%m-%d")}); changed = True
    first = ["scam_links", "big_holders", "hold_time", "dev_funding", "og_check", "narrative"]
    want = sorted(opts, key=lambda o: (o["status"] != "ready", first.index(o["key"]) if o["key"] in first else 99))
    if changed or want != opts:
        json.dump(want, open(OPTS_F, "w", encoding="utf-8"), indent=1)


try:
    _upgrade_options()
except Exception:
    pass


def run(c, picks):
    opts, out = options(), []
    for n in picks:
        if not 1 <= n <= len(opts):
            out.append("%d - there's no option %d." % (n, n)); continue
        o = opts[n - 1]
        fn = RUNNERS.get(o["key"])
        if not fn:
            out.append("%d. %s - not built yet (it's on the list)." % (n, o["name"])); continue
        try:
            out.append("%d. %s" % (n, fn(c)))
        except Exception as e:
            out.append("%d. %s - lookup failed: %s" % (n, o["name"], str(e)[:120]))
    return "\n\n".join(out)


# -- pasted address -> reply ------------------------------------------------------------------------------------------
def answer(text):
    """Reply text for a pasted token address, or for numbers answering the last check (30 min); else None."""
    text = (text or "").strip()
    if PICK_RE.match(text):
        try:
            last = json.load(open(LAST_F, encoding="utf-8"))
        except Exception:
            last = None
        if last and time.time() - last["t"] < 1800:
            picks = [int(x) for x in re.findall(r"\d+", text)]
            return "🔎 %s\n\n%s" % (short(last["c"]["mint"]), run(last["c"], picks))
        return None
    ca = find_ca(text)
    if not ca:
        return None
    try:
        c = check(ca)
    except Exception as e:
        return "🔎 I couldn't check %s right now (%s). Try again in a minute." % (short(ca), str(e)[:100])
    if not c:
        return None
    json.dump({"t": time.time(), "c": c}, open(LAST_F, "w", encoding="utf-8"))
    log("check %s dev=%s blocked=%s" % (ca, c["dev"], c["blocked"]))
    return reply(c)


# -- launch bundles ---------------------------------------------------------------------------------------------------
_LAUNCH_BUYERS = {}


def bundles(mint):
    """% of supply bought in the coin's launch block (all buyers of the creation slot, dev included). None = unknown."""
    info = mint_info(mint) or {}
    dec = info.get("decimals", 6)
    supply = float(info.get("supply", 0)) / 10 ** dec
    if not supply:
        return None
    sigs, before, reached = [], None, False
    for _ in range(20):                             # busy coins: up to 20k transactions back to the launch block
        p = {"limit": 1000}
        if before:
            p["before"] = before
        page = rpc("getSignaturesForAddress", [mint, p])
        if not page:
            reached = True
            break
        sigs += page
        if len(page) < 1000:
            reached = True
            break
        before = page[-1]["signature"]
    if not sigs or not reached:                     # too much history to reach the launch block - can't measure
        return None
    first = min(x["slot"] for x in sigs)
    launch = [x["signature"] for x in sigs if x["slot"] == first and not x.get("err")][:30]
    curve = pda([b"bonding-curve", b58d(mint)], PUMP)
    net, pools = {}, {curve}
    for sg in launch:
        tx = rpc("getTransaction", [sg, {"encoding": "jsonParsed", "maxSupportedTransactionVersion": TXV}])
        if not tx or (tx.get("meta") or {}).get("err"):
            continue
        bal = {}
        for b in tx["meta"].get("preTokenBalances", []):
            if b["mint"] == mint:
                bal[b["accountIndex"]] = [b.get("owner"), -float(b["uiTokenAmount"]["uiAmount"] or 0)]
        for b in tx["meta"].get("postTokenBalances", []):
            if b["mint"] == mint:
                e = bal.setdefault(b["accountIndex"], [b.get("owner"), 0.0])
                e[0] = b.get("owner") or e[0]
                e[1] += float(b["uiTokenAmount"]["uiAmount"] or 0)
                if float(b["uiTokenAmount"]["uiAmount"] or 0) > supply * 0.5:
                    pools.add(b.get("owner"))       # the curve / pool (any launchpad) holds most of the supply
        for owner, d in bal.values():
            if owner:
                net[owner] = net.get(owner, 0.0) + d
    for o in pools:
        net.pop(o, None)
    bought = sum(v for v in net.values() if v > 0)
    log("bundles %s: %d launch txs, %d wallets, %.0f tokens" % (mint, len(launch), len([v for v in net.values() if v > 0]), bought))
    _LAUNCH_BUYERS[mint] = [o for o, v in net.items() if v > 0]
    return round(min(100.0, 100.0 * bought / supply), 2)


if __name__ == "__main__":
    a = sys.argv[1:]
    if len(a) > 1:
        c = check(a[0]); print(reply(c)); print(); print(run(c, [int(x) for x in a[1:]]))
    elif a:
        print(answer(a[0]))
