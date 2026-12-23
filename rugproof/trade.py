"""The ditch: sells a coin for SOL through Jupiter, signed on this machine. This app only ever SELLS - it has no buy code."""
import base64, time

from . import config
from . import solana as S


def _cu16(b, off=0):
    n = sh = 0
    while True:
        x = b[off]
        off += 1
        n |= (x & 0x7F) << sh
        sh += 7
        if not x & 0x80:
            return n, off


def sign(tx_b64, key):
    """Signs a Jupiter swap transaction (our key is the fee payer = first signature slot)."""
    raw = base64.b64decode(tx_b64)
    n, off = _cu16(raw)
    msg = raw[off + 64 * n:]
    sig = key.sign(msg).signature
    return base64.b64encode(raw[:off] + sig + raw[off + 64:]).decode(), sig


def quote(inp, out, amount, slip):
    q = S.http(config.get("jupiter_url") + "/quote?inputMint=%s&outputMint=%s&amount=%d&slippageBps=%d"
               % (inp, out, int(amount), slip))
    if q.get("error") or not q.get("outAmount"):
        raise RuntimeError("no route: %s" % (q.get("error") or q))
    return q


def sell(key, mint, raw_amount, log=None):
    """-> (signature, SOL received). Tries each slippage in the config; a confirmed swap returns at once."""
    me = S.b58encode(key.verify_key.encode())
    err = None
    for slip in config.get("slippage_bps"):
        try:
            q = quote(mint, S.SOL, raw_amount, slip)
            sd = S.http(config.get("jupiter_url") + "/swap", {
                "quoteResponse": q, "userPublicKey": me, "wrapAndUnwrapSol": True, "dynamicComputeUnitLimit": True,
                "prioritizationFeeLamports": config.get("priority_fee_lamports")}, timeout=30)
            if not sd.get("swapTransaction"):
                raise RuntimeError(sd.get("error") or "swap build failed")
            tx, sig = sign(sd["swapTransaction"], key)
            sig58 = S.b58encode(sig)
            t0 = time.time()
            while time.time() - t0 < 75:
                S.rpc("sendTransaction", [tx, {"encoding": "base64", "skipPreflight": True, "maxRetries": 0}])
                time.sleep(2.5)
                st = (S.rpc("getSignatureStatuses", [[sig58]]) or {}).get("value", [None])[0]
                if st and st.get("err"):
                    raise RuntimeError("failed on chain: %s" % st["err"])
                if st and st.get("confirmationStatus") in ("confirmed", "finalized"):
                    return sig58, int(q.get("outAmount") or 0) / 1e9
            err = RuntimeError("not confirmed in 75 s")
        except Exception as e:
            err = e
            if log:
                log("swap (slippage %d bps) failed: %s" % (slip, str(e)[:200]))
            # slippage errors (6001 / 1771) get the wider retry; other on-chain failures don't
            if "failed on chain" in str(e) and "6001" not in str(e) and "1771" not in str(e):
                break
    raise err
