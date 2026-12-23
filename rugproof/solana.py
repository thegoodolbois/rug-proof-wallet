"""Small Solana + market-data helpers (no SDK needed): JSON-RPC, base58, PDAs, token balances, coin creator,
DexScreener prices / market caps."""
import base64, hashlib, json, time, urllib.parse, urllib.request

from . import config
from .keystore import b58decode, B58

PUBLIC_RPC = "https://api.mainnet-beta.solana.com"
SOL = "So11111111111111111111111111111111111111112"
TOKEN_PROGRAMS = ("TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA", "TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb")
SYSTEM = "11111111111111111111111111111111"
METAPLEX = "metaqbxxUerdq28cj1RbAWkYQm3ybzjb6a8bt518x1s"
PUMP = "6EF8rrecthR5Dkzon8Nwu78hRvfCKubJ14M5uBEwF6P"
TXV = 1
UA = {"User-Agent": "Mozilla/5.0 (rug-proof-wallet)", "Accept": "application/json", "Content-Type": "application/json"}

# public program / exchange / burn addresses that are never "holders" (pools, burns, exchanges)
LP_PROGRAMS = {"675kPX9MHTjS2zt1qfr1NYHuzeLXfQM9H24wFSUt1Mp8", "CAMMCzo5YL8w4VFF8KVHrK22GGUsp5VTaW7grrKgrWqK",
               "routeUGWgWzqBWFcrCfv8tritsqukccJPu3q5GPP3xS", "5quBtoiQqxF9Jv6KYKctB59NT3gtJD2Y65kdnB1Uev3h",
               "whirLbMiicVdio4qvUfM5KAg6Ct8VwpYzGff3uctyCc", "9W959DqEETiGZocYWCQPaJ6sBmUzgfxXfqGeTEdp3aQP",
               "DjVE6JNiYqPL2QXyCUUh8rNjHrbz9hXHNYt99MQ59qw1", "Eo7WjKq67rjJQDd81erLuyWJFVwm8hUEg79NXCNzxmGr",
               "LBUZKhRxPF3XUpBCjp4YzTKgLccjZhTSDM9YuVaPwxo", "M2mx93ekt1fmXSVkTrUL9xVFHkmME8HTUi5Cyc5aF7K",
               "srmqPvymJeFKQ4zGQed1GFppgkRHL9kaELCbyksJtPX", "9xQeWvG816bUx9EPjHmaT23yvVM2ZWbrrpZb9PusVFin",
               "EewxydAPCCVuNEyrVN68PuSYdQ7wKn27V9Gjeoi8dy3S", "6EF8rrecthR5Dkzon8Nwu78hRvfCKubJ14M5uBEwF6P",
               "Ce6TQqeHB9R8KzHQF3LKZVCAFdFQoGdFvxGjFVDMtaKb"}
BURN_ADDRESSES = {"1nc1nerator11111111111111111111111111111111", "burnXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXX", SOL}
CEX_WALLETS = {"AC5RDfQFmDS1deWZos921JfqscXdByf8BKHs5ACWjtW2", "2AQdpHJ2JpcEgPiATUXjQxA8QmafFegfQwSLWSprPicm",
               "CakcnaRDHka2gXyfxNHB6hl9VBjSyFzSAL1Kx8GXKhXJ", "FWznbcNXWQuHTawe9RxvQ2LdCENssh12dsznf4RiouN5",
               "H8sMJSCQxfKiFTCfDR3DUMLPwcRbM61LGFJ8N4dK3WjS", "GJRs4FwHtemZ5ZE9x3FNvJ8TMwitKTh21yxdRPqn7npE"}
NOT_COINS = {SOL, "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v", "Es9vMFrzaCERmJfrF4H2FYD4KCoNkY3D4CZjhP2e1Nyb"}


def http(url, body=None, timeout=25):
    data = json.dumps(body).encode() if body is not None else None
    return json.loads(urllib.request.urlopen(urllib.request.Request(url, data, UA), timeout=timeout).read().decode())


def helius_key():
    return (config.get("helius_api_key") or "").strip()


def rpc_url():
    k = helius_key()
    return "https://mainnet.helius-rpc.com/?api-key=" + k if k else (config.get("rpc_url") or PUBLIC_RPC)


def rpc(method, params):
    """JSON-RPC with retries on rate limits / dropped connections. sendTransaction is never retried here."""
    err = None
    waits = (0,) if method == "sendTransaction" else (0, 1.5, 4, 8, 15)
    for wait in waits:
        time.sleep(wait)
        for url in dict.fromkeys((rpc_url(), PUBLIC_RPC)):
            try:
                r = http(url, {"jsonrpc": "2.0", "id": 1, "method": method, "params": params})
                if "error" in r:
                    raise RuntimeError(r["error"].get("message"))
                return r["result"]
            except Exception as e:
                err = e
        es = str(err).lower()
        if not any(x in es for x in ("429", "timed out", "urlopen", "connection", "10060", "10054", "10065",
                                     "getaddrinfo", "remote end closed")):
            break
    raise err


def b58encode(b):
    n, out = int.from_bytes(b, "big"), ""
    while n:
        n, r = divmod(n, 58)
        out = B58[r] + out
    return "1" * (len(b) - len(b.lstrip(b"\0"))) + out


def pda(seeds, program):
    from nacl.bindings import crypto_core_ed25519_is_valid_point
    prog = b58decode(program)
    for bump in range(255, -1, -1):
        h = hashlib.sha256(b"".join(seeds) + bytes([bump]) + prog + b"ProgramDerivedAddress").digest()
        if not crypto_core_ed25519_is_valid_point(h):
            return b58encode(h)
    raise RuntimeError("no PDA")


def bonding_curve(mint):
    return pda([b"bonding-curve", b58decode(mint)], PUMP)


def short(a):
    return "%s…%s" % (a[:4], a[-4:]) if a and len(a) > 10 else (a or "?")


def mint_info(mint):
    r = rpc("getAccountInfo", [mint, {"encoding": "jsonParsed"}])
    v = r.get("value") if r else None
    if not v or v.get("owner") not in TOKEN_PROGRAMS or (v["data"].get("parsed") or {}).get("type") != "mint":
        return None
    return v["data"]["parsed"]["info"]


def holdings(addr):
    """-> {mint: (raw_amount, decimals)} for every token the wallet holds."""
    out = {}
    for prog in TOKEN_PROGRAMS:
        for a in (rpc("getTokenAccountsByOwner", [addr, {"programId": prog}, {"encoding": "jsonParsed"}]) or {}).get(
                "value") or []:
            i = a["account"]["data"]["parsed"]["info"]
            raw = int(i["tokenAmount"]["amount"])
            if raw > 0:
                r0, d = out.get(i["mint"], (0, int(i["tokenAmount"]["decimals"])))
                out[i["mint"]] = (r0 + raw, d)
    return out


def wallet_bags(owner):
    """{mint: whole tokens} for every token account the wallet owns."""
    out = {}
    for prog in TOKEN_PROGRAMS:
        try:
            for a in rpc("getTokenAccountsByOwner", [owner, {"programId": prog}, {"encoding": "jsonParsed"}])["value"]:
                i = a["account"]["data"]["parsed"]["info"]
                out[i["mint"]] = out.get(i["mint"], 0) + float(i["tokenAmount"].get("uiAmount") or 0)
        except Exception:
            pass
    return out


def sol_balance(addr):
    return ((rpc("getBalance", [addr]) or {}).get("value") or 0) / 1e9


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
    """-> (dev wallet or None, how it was found). Pump.fun coins: read from the bonding curve or PumpSwap pool;
    others: whoever signed the creation of the token's metadata account (or its first transaction)."""
    try:
        v = rpc("getAccountInfo", [bonding_curve(mint), {"encoding": "base64"}])["value"]
        if v and v.get("owner") == PUMP:
            d = base64.b64decode(v["data"][0])
            if len(d) >= 81 and any(d[49:81]):
                return b58encode(d[49:81]), "pump.fun creator (bonding curve)"
    except Exception:
        pass
    try:
        for x in dex_pairs(mint):
            if x.get("dexId") == "pumpswap":
                v = rpc("getAccountInfo", [x["pairAddress"], {"encoding": "base64"}])["value"]
                d = base64.b64decode(v["data"][0]) if v else b""
                if len(d) >= 243 and b58encode(d[43:75]) == mint and any(d[211:243]):
                    return b58encode(d[211:243]), "pump.fun creator (PumpSwap pool)"
    except Exception:
        pass
    try:
        meta = pda([b"metadata", b58decode(METAPLEX), b58decode(mint)], METAPLEX)
        dev = _first_signer(meta, 3)
        if dev:
            return dev, "signed the coin's creation (metadata account)"
    except Exception:
        pass
    try:
        dev = _first_signer(mint, 25)
        if dev:
            return dev, "signed the coin's first transaction"
    except Exception:
        pass
    return None, "couldn't find the creation"


# -- DexScreener ------------------------------------------------------------------------------------------------------
def dex_pairs(mint):
    try:
        return http("https://api.dexscreener.com/latest/dex/tokens/" + mint).get("pairs") or []
    except Exception:
        return []


def _dex_many(mints, field):
    out, ms = {}, [m for m in mints if m]
    for i in range(0, len(ms), 30):
        try:
            for p in http("https://api.dexscreener.com/latest/dex/tokens/" + ",".join(ms[i:i + 30])).get("pairs") or []:
                a = (p.get("baseToken") or {}).get("address")
                v = float(field(p) or 0)
                if a and v > out.get(a, 0):
                    out[a] = v
        except Exception:
            pass
    return out


def usd_prices(mints):
    return _dex_many(mints, lambda p: p.get("priceUsd"))


def market_caps(mints):
    return _dex_many(mints, lambda p: p.get("marketCap") or p.get("fdv"))


def coin_label(mint):
    """-> (ticker, name) from DexScreener ("" when unlisted)."""
    p = dex_pairs(mint)
    if not p:
        return "", ""
    bt = p[0].get("baseToken") or {}
    return (bt.get("symbol") or "")[:16], bt.get("name") or ""


def helius_parsed(path, body=None, timeout=40):
    """Helius enhanced API (only with a key)."""
    k = helius_key()
    if not k:
        return None
    sep = "&" if "?" in path else "?"
    return http("https://api.helius.xyz/v0/%s%sapi-key=%s" % (path, sep, urllib.parse.quote(k)), body, timeout=timeout)
