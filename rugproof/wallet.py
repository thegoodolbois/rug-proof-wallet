"""Rug Proof Wallet: watches your Solana wallet. When you buy a coin it runs the checks, and if they say ditch it
sells right away, wherever the price is (red included). It never buys.

  token_check.check        the fast tool check (blocklisted dev, big wallets, dev bag, rug holders, scam links, bundles)
  council.decide           the review: tools first, then 3 reviewer seats on local models (Ollama)
  trade.sell               the Jupiter swap, signed on this machine

Your wallet key is encrypted in data/wallet.key (your passphrase unlocks it at start). Every ~10 s the app reads the
wallet's tokens; a NEW token (or more of one) = a buy -> checks. A hard no from the tools sells the set % right away;
after the model review it sells only when the review says SKIP and the checks found a real warning.
Data: data/ (state.json, decisions.jsonl, sells.jsonl, rugproof.log, reports/).

    python -m rugproof            window (the watcher runs while it's open)
"""
import json, os, sys, threading, time

from . import config, keystore, trade
from . import solana as _S

DIR = config.DATA
STATE_F = config.path("state.json")
DEC_F = config.path("decisions.jsonl")
SELL_F = config.path("sells.jsonl")
LOG_F = config.path("rugproof.log")
POLL_S = float(config.get("poll_seconds") or 10)
SOL = _S.SOL
TOKEN_PROGRAMS = _S.TOKEN_PROGRAMS
_lock = threading.RLock()
_busy = set()                                         # mints being checked right now
_chk = {}                                             # mint -> its token_check result (for the ditch report)
_review_lock = threading.Lock()                       # guards _review_wait
_review_wait = []                                     # mints in the model review right now
_KEY = {"k": None}                                    # the unlocked signing key (memory only)


def log(m):
    with open(LOG_F, "a", encoding="utf-8") as f:
        f.write("%s  %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), m))


def _append(path, row):
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")


def load():
    try:
        s = json.load(open(STATE_F, encoding="utf-8"))
    except Exception:
        s = {}
    s.setdefault("on", True)
    s.setdefault("sell_pct", 99)
    s.setdefault("tokens", {})                        # mint -> {name, raw, dec, status, reason, ts, ...}
    s.setdefault("baseline_done", False)
    return s


def save(s):
    """Windows refuses the swap ("Access is denied") while another program is reading the file for a moment -
    retry for up to ~10 s instead of failing the check."""
    with _lock:
        with open(STATE_F + ".tmp", "w", encoding="utf-8") as f:
            json.dump(s, f, ensure_ascii=False, indent=1)
        for i in range(50):
            try:
                os.replace(STATE_F + ".tmp", STATE_F)
                return
            except PermissionError:
                time.sleep(0.2)
        os.replace(STATE_F + ".tmp", STATE_F)


def update_token(mint, **kw):
    with _lock:
        s = load()
        t = s["tokens"].setdefault(mint, {})
        t.update(kw)
        save(s)
        return t


def tell(text):
    """Every verdict and sell goes to the log."""
    log("NOTE " + text.replace("\n", " | "))


# ── the wallet ──────────────────────────────────────────────────────────────────────────────────────────────────────
def signer():
    """The wallet's key, unlocked with your passphrase when the app started - never written, printed or logged."""
    if not _KEY["k"]:
        raise RuntimeError("wallet locked - start the app and enter your passphrase")
    return _KEY["k"]


def unlock(passphrase):
    _KEY["k"] = keystore.unlock(passphrase)
    return _KEY["k"]


def address():
    return _S.b58encode(signer().verify_key.encode())


def rpc(method, params):
    return _S.rpc(method, params)


def holdings(addr):
    """-> {mint: (raw_amount, decimals)} for every token with a balance."""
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


def ticker(mint):
    """The coin's ticker ("" if it has none)."""
    try:
        return _S.coin_label(mint)[0]
    except Exception:
        return ""


def fill_tickers(limit=5):
    """Looks up the ticker of any coin on the list that doesn't have one yet (a few per pass)."""
    missing = [m for m, t in load()["tokens"].items() if "ticker" not in t][:limit]
    for m in missing:
        update_token(m, ticker=ticker(m))


def sol_balance(addr):
    return ((rpc("getBalance", [addr]) or {}).get("value") or 0) / 1e9


# ── the model asks ─────────────────────────────────────────────────────────────────────────────────────────────────
def _ask_line_now(model, prompt, pat, purpose=None, stop=None, extra_opts=None, clerk_job=False):
    """One answer from the local model that matches pat. A misfit goes to the Vote Clerk; still no fit -> asked again.
    stop() is checked before every ask (Skip all / watcher paused)."""
    import re, urllib.request
    opts = dict({"num_predict": 70, "temperature": 0.2}, **(extra_opts or {}))
    tries = 0
    while True:
        if stop and stop():
            return None
        tries += 1
        t_ask = time.time()
        text = None
        try:
            body = json.dumps({"model": model, "prompt": prompt, "stream": False, "keep_alive": "10m",
                               "options": opts}).encode()
            req = urllib.request.Request(config.get("ollama_url").rstrip("/") + "/api/generate", body,
                                         {"Content-Type": "application/json"})
            text = json.loads(urllib.request.urlopen(req, timeout=900).read().decode()).get("response") or ""
        except Exception as e:
            log("model ask failed (%s): %s - is Ollama running?" % (model, str(e)[:120]))
            time.sleep(10)
            continue
        fits = bool(text) and bool(re.search(pat, text, re.I))
        log("model answer: %s in %d s (try %d)%s" % (model, time.time() - t_ask, tries,
                                                     "" if fits else " - didn't fit, Vote Clerk rewrites it"))
        if fits:
            return re.search(pat, text, re.I)
        if text and not clerk_job:
            fixed = vote_clerk(text, pat, stop=stop)
            if fixed is not None:
                m = re.search(pat, fixed, re.I)
                if m:
                    log("Vote Clerk: %s" % fixed[:120])
                    return m
        if clerk_job:
            return None
        time.sleep(3)


# ── the Vote Clerk ──────────────────────────────────────────────────────────────────────────────────────────────────
# A seat that answers in its own words ("SKIP - no liquidity", "Skip", "SKIP: ...") is copied into the record line by the
# Vote Clerk - the SEAT's vote and reason, unchanged. The clerk works AFTER the seat, never before (a persona in front
# of the seat made it copy example reasons).
CLERK_MODEL = config.get("clerk_model")
CLERK_PROMPT = ("You are the Vote Clerk. A desk member just answered about a coin. Copy their answer into the desk's record "
                "line.\nKeep THEIR answer and THEIR reason - change nothing about what they decided.\nWrite exactly one "
                "line: %s: %s - <their reason>  or  %s: %s - <their reason>\nIf they gave no reason, write: no reason "
                "given\n\nTheir answer:\n%s\n\nRecord line:\n")


def vote_clerk(text, pat, stop=None):
    """The seat's own answer, rewritten into the line pat wants. None when pat isn't a LABEL: (A|B) line."""
    import re
    m = re.match(r"(\w+):\\s\*\((\w+)\|(\w+)\)", pat)      # VOTE:\s*(BUY|SKIP)  /  ANSWER:\s*(YES|NO)
    if not m:
        return None
    label, a, b = m.groups()
    got = _ask_line_now(CLERK_MODEL, CLERK_PROMPT % (label, a, label, b, text.strip()[:600]), pat, stop=stop,
                        extra_opts={"num_predict": 60}, clerk_job=True)
    return got.group(0) if got else None


def _council():
    """The review council, with its model asks going through _ask_line_now (stop + Vote Clerk)."""
    from . import council as wc
    wc.LOG_F = os.path.join(DIR, "council.jsonl")
    wc._queue_note = lambda ca, name: None
    wc._ask_line = _ask_line_now
    wc._ask_vote = _ask_vote_now
    return wc


def _ask_vote_now(seat, lens, facts_txt, stop=None, model="gemma3:1b"):
    """council._ask_vote's prompt and answer rule, asked through _ask_line_now."""
    prompt = ("You are the %s on a small meme-coin review desk. %s\nA Solana coin was just bought. "
              "Decide from these on-chain facts only.\n\n%s\n\nAnswer on ONE line exactly like:\nVOTE: BUY - <short reason>\n"
              "or\nVOTE: SKIP - <short reason>" % (seat, lens, facts_txt))
    m = _ask_line_now(model, prompt, r"VOTE:\s*(BUY|SKIP)\s*[-:]?\s*(.*)", stop=stop, extra_opts={"repeat_penalty": 1.15})
    if m is None:
        return None, "stopped"
    return m.group(1).upper(), m.group(2).strip()[:140]


def check_token(mint, why_now):
    """Runs the checks on one coin and ditches it when they say so."""
    if mint in _busy:
        return
    _busy.add(mint)
    try:
        from . import token_check, rules as RU
        RU.apply()                                    # your Rug Proof changes (scam coins, rug devs, wallets, numbers)
        # Swap routers leave crumbs of the coins they route through. A coin worth under ~$1 is dust - never checked,
        # reviewed or sold.
        raw_now = int((load()["tokens"].get(mint) or {}).get("raw") or 0)
        if mint == USDC:                              # USDC is never reviewed or ditched - it's swapped to SOL
            return usdc_to_sol(mint, raw_now) if raw_now else None
        v = sol_value(mint, raw_now) if raw_now else 0.0
        if v is not None and v < DUST_SOL:
            update_token(mint, status="dust - ignored", reason="worth about %.6f SOL (under ~$1) - swap leftover or "
                         "airdrop, never checked or sold" % v)
            return
        if own_coin(mint):
            update_token(mint, status="kept", reason="your own coin (made from this wallet) - never checked or ditched")
            return
        wc = _council()
        if _cleared(mint):                            # a new buy of a coin whose old review was cleared: check again
            update_token(mint, review_cleared=False)
        past_tools = why_now.startswith("resumed") and bool((load()["tokens"].get(mint) or {}).get("tools_passed"))
        update_token(mint, status="checking", reason="tools passed - back in the model review line" if past_tools else
                     "tool check running")
        chk = RU.fix_check(token_check.check(mint) or {})
        _chk[mint] = chk
        name = chk.get("name") or ""
        update_token(mint, name=name)
        if RU.has("never_ditch", mint):
            update_token(mint, status="kept", reason="you set this coin to never ditch")
            return
        if chk.get("blocked"):
            return ditch(mint, name, "The dev is on the blocklist%s." % ((" - " + chk["reason"]) if chk.get("reason")
                                                                         else ""), "tool check")
        extra = RU.extra_hard(chk)
        if extra:
            return ditch(mint, name, "; ".join(extra), "your flagged wallets")
        if not past_tools:
            ok, txt = wc.decide(mint, chk, "", "", use_models=False, header="🔎 Rug Proof check on %s %s (tools):")
            rec = _last_council(mint)
            if rec.get("hard"):
                return ditch(mint, name, _why(mint, txt), "tool check")
            rg = RU.likely_ruggers(mint)
            if rg:
                return ditch(mint, name, rg, "tool check")
            update_token(mint, tools_passed=True)
        if _whitelisted_dev(mint, chk):              # a whitelisted dev's coin skips the model review
            update_token(mint, status="kept", reason="whitelisted dev - tools passed, model review skipped")
            return
        if not config.get("use_models"):                 # data/config.json "use_models": false = tool check only
            update_token(mint, status="kept", reason="no red flags in the tool check (model review is off)")
            return
        if not load().get("on"):
            update_token(mint, status="paused", reason="watcher was switched off before the model review")
            return
        if _cleared(mint):
            update_token(mint, status="review skipped", reason="you skipped the review - nothing will be ditched")
            return
        with _review_lock:
            _review_wait.append(mint)
        try:
            try:
                update_token(mint, status="checking", reason="tools passed - model review running (top priority, jumps the line)")
                t_rev = time.time()
                log("model review START %s (%s)" % (name or mint, mint))
                ok2, txt2 = wc.decide(mint, chk, "", "", stop=lambda: not load().get("on") or _cleared(mint), use_models=True,
                                      header="🧠 Rug Proof model review on %s %s:")
                log("model review DONE %s in %d s -> %s" % (name or mint, time.time() - t_rev, "KEEP" if ok2 else "DITCH"))
            finally:
                pass
        finally:
            with _review_lock:
                _review_wait.remove(mint)
        if _cleared(mint):
            update_token(mint, status="review skipped", reason="you skipped the review - nothing will be ditched")
            return
        if "stopped" in txt2 and not load().get("on"):
            update_token(mint, status="paused", reason="watcher was switched off during the model review")
            return
        _append(DEC_F, {"ts": time.time(), "mint": mint, "name": name, "keep": ok2, "why_now": why_now,
                        "summary": txt2[:1500]})
        flags = [] if ok2 else red_flags(mint)
        if ok2 or not flags:
            why_keep = (txt2.split("\n")[1][:200] if "\n" in txt2 else "review passed") if ok2 else \
                "the model review said SKIP, but the checks found no red flag - kept"
            update_token(mint, status="kept", reason=why_keep)
            tell("%s passed the checks - keeping it.\n%s" % (name or mint, why_keep))
            report(mint, name, "model review", why_keep, {"kept": True})   # every finished review gets a report
        else:
            ditch(mint, name, "%s (red flag: %s)" % (_why(mint, txt2), "; ".join(flags)[:200]), "model review")
    except Exception as e:
        update_token(mint, status="error", reason="check failed: %s" % str(e)[:150])
        log("check %s failed: %s" % (mint, e))
    finally:
        _busy.discard(mint)


def _cleared(mint):
    return bool((load()["tokens"].get(mint) or {}).get("review_cleared"))


def clear_sold_reviews():
    """The Skip all reviews button: every coin in a check or a model review right now gets it skipped - the review stops at its next step,
    takes its asks out of the line, and never ditches. A later new buy of that coin is checked fresh."""
    n = 0
    with _lock:
        s = load()
        for m, t in s["tokens"].items():
            if t.get("status") in ("checking", "new buy"):
                t.update(status="review skipped", reason="you skipped the review - nothing will be ditched",
                         review_cleared=True)
                n += 1
        save(s)
    log("skipped %d review%s (Skip all reviews button)" % (n, "" if n == 1 else "s"))
    return n


def red_flags(mint):
    """The real warnings (⚠) the checks found in this coin's last review facts, in plain words."""
    out = []
    for k, v in (_last_council(mint).get("facts") or {}).items():
        if "⚠" in str(v):
            out.append("%s: %s" % (k.replace("_", " "), str(v).split("⚠", 1)[1].strip().replace("\n", " ")[:120]))
    return out


def _last_council(mint):
    rec = {}
    try:
        for l in open(os.path.join(DIR, "council.jsonl"), encoding="utf-8"):
            if mint in l:
                r = json.loads(l)
                if r.get("ca") == mint:
                    rec = r
    except Exception:
        pass
    return rec


def _why(mint, txt):
    """The plain-words reason: the hard no's, or the decision line."""
    rec = _last_council(mint)
    if rec.get("hard"):
        return "; ".join(rec["hard"])
    return txt.split("\n")[1] if "\n" in txt else txt[:300]


# ── the ditch: sell right away, wherever the price is ───────────────────────────────────────────────────────────────
def swap_to_sol(mint, raw):
    """The Jupiter swap, signed by this wallet. -> (signature, SOL received)."""
    return trade.sell(signer(), mint, raw, log=log)


USDC = "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v"
DUST_SOL = 0.005                                      # under ~$1: swap-route leftovers, airdrop spam - ignored


def sol_value(mint, raw):
    """What `raw` of this coin would sell for, in SOL (Jupiter quote). None = no route / can't tell."""
    try:
        q = trade.quote(mint, SOL, raw, 300)
        return int(q.get("outAmount") or 0) / 1e9
    except Exception:
        return None


def usdc_to_sol(mint, raw):
    """USDC is never reviewed or ditched: any USDC that lands in the wallet is swapped to SOL right away (all of it)."""
    update_token(mint, status="USDC -> SOL", reason="USDC received - swapping all of it to SOL")
    try:
        sig, got = swap_to_sol(mint, raw)
        _append(SELL_F, {"ts": time.time(), "mint": mint, "name": "USDC", "pct": 100, "raw": raw, "sol": got,
                         "sig": sig, "stage": "USDC to SOL", "reason": "USDC is always swapped to SOL"})
        update_token(mint, status="USDC -> SOL", reason="swapped %.2f USDC to %.4f SOL" % (raw / 1e6, got), sig=sig,
                     sold_ts=time.time())
        tell("Swapped %.2f USDC to %.4f SOL." % (raw / 1e6, got))
    except Exception as e:
        update_token(mint, status="USDC -> SOL failed", reason="swap failed: %s (tries again on the next USDC)" % str(e)[:120])
        log("USDC swap failed: %s" % e)


def _whitelisted_dev(mint, chk):
    """True when the coin's dev is on the whitelisted-dev list."""
    from . import token_check, rules as RU
    dev = (chk or {}).get("dev") or ""
    if not dev:
        try:
            dev = (token_check.creator(mint) or (None,))[0] or ""
        except Exception:
            dev = ""
    return bool(dev) and RU.has("not_rug_devs", dev)


def own_coin(mint):
    """A coin whose creator is this wallet - your own coin is never checked or sold."""
    try:
        from . import token_check
        return (token_check.creator(mint) or (None,))[0] == address()
    except Exception:
        return False


def ditch(mint, name, reason, stage):
    if own_coin(mint):
        update_token(mint, status="kept", reason="your own coin (made from this wallet) - never ditched")
        return
    try:
        from . import rules as RU
        reason = RU.wording(reason)
        if RU.has("never_ditch", mint):
            update_token(mint, status="kept", reason="you set this coin to never ditch (would have: %s)" % reason)
            return
    except Exception:
        pass
    s = load()
    pct = max(1, min(100, int(s.get("sell_pct") or 99)))
    if not s.get("on"):
        update_token(mint, status="would ditch", reason="%s (watcher off - not sold)" % reason)
        return
    addr = address()
    raw, dec = holdings(addr).get(mint, (0, 0))
    amount = raw if pct >= 100 else int(raw * pct / 100)
    if amount <= 0:
        update_token(mint, status="ditch - nothing to sell", reason=reason, sold_ts=time.time())
        report(mint, name, stage, reason, {"pct": 0, "sol": 0, "sig": "", "error": "nothing to sell - the coin was "
                                           "already out of your wallet when the review finished"})
        return
    update_token(mint, status="selling", reason=reason)
    try:
        sig, got = swap_to_sol(mint, amount)
        _append(SELL_F, {"ts": time.time(), "mint": mint, "name": name, "pct": pct, "raw": amount, "sol": got,
                         "sig": sig, "stage": stage, "reason": reason})
        update_token(mint, status="ditched", reason=reason, sold_pct=pct, sol=got, sig=sig, sold_ts=time.time())
        tell("DITCHED %s - sold %d%% for about %.4f SOL (%s).\nWhy: %s" % (name or mint, pct, got, stage, reason))
        report(mint, name, stage, reason, {"pct": pct, "sol": got, "sig": sig})
    except Exception as e:
        update_token(mint, status="ditch failed", reason="%s | sell failed: %s" % (reason, str(e)[:150]))
        tell("Tried to ditch %s but the sell failed (%s). Why it should go: %s" % (name or mint, str(e)[:100], reason))
        log("sell %s failed: %s" % (mint, e))
        report(mint, name, stage, reason, {"error": str(e)[:300]})


def report(mint, name, stage, reason, sell):
    """A full report pops out after every ditch (which wallet held which scam coin, which dev rugged,
    what did or didn't happen). Built after the sell, so it never slows the ditch down."""
    def run():
        try:
            from . import report as RR
            t = (load()["tokens"].get(mint) or {}).get("ticker") or ticker(mint)
            chk = _chk.get(mint)
            if not chk:                               # after a restart: look the coin up again
                from . import token_check, rules as RU
                RU.apply()
                chk = RU.fix_check(token_check.check(mint) or {})
            path = RR.build(mint, t, name, chk, stage, reason, os.path.join(DIR, "council.jsonl"), sell)
            update_token(mint, report=path)
            RR.popup(path)
        except Exception as e:
            log("report %s failed: %s" % (mint, e))
    threading.Thread(target=run, daemon=True).start()


# ── the watcher ─────────────────────────────────────────────────────────────────────────────────────────────────────
def watch_once(addr):
    held = holdings(addr)
    with _lock:                                        # no check/ticker update can land between this load and save
        new = _merge(held)
    if new is None:
        return
    threading.Thread(target=fill_tickers, daemon=True).start()
    if load().get("on"):
        for m, why in new:
            if m == USDC:                                  # USDC is never sold as a ditch - it's swapped to SOL
                log("USDC received: %s raw - swapping to SOL" % held[m][0])
                threading.Thread(target=usdc_to_sol, args=(m, held[m][0]), daemon=True).start()
                continue
            log("buy seen: %s (%s)" % (m, why))
            threading.Thread(target=check_token, args=(m, why), daemon=True).start()


def _merge(held):
    s = load()
    toks = s["tokens"]
    if not s.get("baseline_done"):                     # coins already in the wallet are only noted (button checks them)
        for m, (raw, dec) in held.items():
            toks.setdefault(m, {"raw": raw, "dec": dec, "status": "already held", "reason": "was in the wallet when "
                                "the watcher started - use 'Check coins already held'", "ts": time.time()})
        s["baseline_done"] = True
        save(s)
        return None
    new = []
    for m, (raw, dec) in held.items():
        t = toks.get(m)
        if t is None:
            toks[m] = {"raw": raw, "dec": dec, "status": "new buy", "reason": "", "ts": time.time(),
                       "bought_ts": time.time()}
            new.append((m, "new coin in the wallet"))
        elif raw > int(t.get("raw") or 0) and t.get("status") not in ("selling",):
            t["raw"] = raw
            if t.get("status") in ("ditched", "ditch failed", "ditch - nothing to sell", "bought back"):
                if t.get("status") != "bought back":
                    t["status"], t["reason"] = "bought back", "you bought it back after the ditch - left alone"
            elif t.get("status") not in ("checking", "kept", "USDC -> SOL") or m == USDC:
                new.append((m, "bought more"))
        else:
            t["raw"] = raw
    for m, t in toks.items():
        if m not in held and t.get("status") not in ("ditched",):
            t["raw"] = 0
    save(s)
    return new


def check_existing():
    s = load()
    for m, t in s["tokens"].items():
        if t.get("status") == "already held" and int(t.get("raw") or 0) > 0:
            threading.Thread(target=check_token, args=(m, "checked on request"), daemon=True).start()




def run_forever(stop=None):
    addr = address()
    log("watching %s...%s" % (addr[:4], addr[-4:]))
    with _lock:                                        # coins that passed tools before this was tracked
        s0 = load()
        for t in s0["tokens"].values():
            if "tools passed" in (t.get("reason") or "") and t.get("status") == "checking":
                t["tools_passed"] = True
        save(s0)
    first = sys.argv[sys.argv.index("--first") + 1] if "--first" in sys.argv else ""   # this coin's review goes first
    toks = sorted(load()["tokens"].items(), key=lambda kv: kv[0] != first)
    for m, t in toks:                                  # a check cut off by a close/restart picks up again
        if t.get("status") in ("checking", "new buy", "error"):   # a check that crashed is tried again too (never a sell)
            log("resuming the check on %s" % m)
            threading.Thread(target=check_token, args=(m, "resumed after a restart"), daemon=True).start()
            if m == first:
                time.sleep(5)                          # it reaches the review line first
        elif t.get("sold_ts") and not t.get("report") and m != USDC:   # USDC is a swap, not a ditch   # a report cut off by a restart
            log("building the missing report for %s" % m)
            report(m, t.get("name") or "", "tool check", t.get("reason") or "",
                   {"pct": t.get("sold_pct"), "sol": t.get("sol"), "sig": t.get("sig")})
    while not (stop and stop.is_set()):
        try:
            watch_once(addr)
        except Exception as e:
            log("watch failed: %s" % str(e)[:200])
        time.sleep(POLL_S)


# ── the window (Tk: light, no browser engine) ───────────────────────────────────────────────────────────────────────
def _pyw():
    exe = sys.executable
    w = exe.replace("python.exe", "pythonw.exe")
    return w if os.path.exists(w) else exe


def _unlock_dialog(root):
    """First run: paste the wallet's private key + choose a passphrase (encrypted into data/wallet.key).
    Later runs: the passphrase unlocks it. -> True when the key is unlocked."""
    import tkinter as tk
    from tkinter import messagebox, simpledialog
    if keystore.exists():
        for _ in range(5):
            p = simpledialog.askstring("Rug Proof Wallet", "Passphrase to unlock your wallet:", show="•", parent=root)
            if p is None:
                return False
            try:
                unlock(p)
                return True
            except Exception:
                messagebox.showerror("Rug Proof Wallet", "Wrong passphrase.", parent=root)
        return False
    w = tk.Toplevel(root, bg="#15171c")
    w.title("Rug Proof Wallet - add your wallet")
    done = {"ok": False}
    lab = lambda t, **k: tk.Label(w, text=t, fg="#e9eaee", bg="#15171c", justify="left", **k).pack(padx=16, anchor="w")
    lab("Paste the PRIVATE KEY of the wallet to protect", font=("Segoe UI", 12, "bold"))
    lab("(base58 text or a [..] number array, as your wallet app exports it). It is encrypted with your passphrase\n"
        "and saved only in data/wallet.key on this computer. It never leaves this machine.")
    k = tk.Entry(w, show="•", width=70)
    k.pack(padx=16, pady=6)
    lab("Choose a passphrase (you'll type it each time the app starts)")
    p1 = tk.Entry(w, show="•", width=40)
    p1.pack(padx=16, pady=2, anchor="w")
    lab("Type it again")
    p2 = tk.Entry(w, show="•", width=40)
    p2.pack(padx=16, pady=2, anchor="w")

    def ok():
        if not p1.get() or p1.get() != p2.get():
            return messagebox.showerror("Rug Proof Wallet", "The passphrases don't match.", parent=w)
        try:
            keystore.save(k.get(), p1.get())
            unlock(p1.get())
        except Exception as e:
            return messagebox.showerror("Rug Proof Wallet", "That key didn't work: %s" % e, parent=w)
        k.delete(0, "end")
        done["ok"] = True
        w.destroy()
    tk.Button(w, text="Save and start", command=ok, bg="#3ecf8e", fg="#111", relief="flat", padx=14).pack(pady=12)
    w.protocol("WM_DELETE_WINDOW", w.destroy)
    root.wait_window(w)
    return done["ok"]


def window():
    import tkinter as tk
    from tkinter import ttk
    root = tk.Tk()
    root.withdraw()
    if not _unlock_dialog(root):
        root.destroy()
        return
    root.deiconify()
    stop = threading.Event()
    threading.Thread(target=run_forever, args=(stop,), daemon=True).start()
    BG, CARD, FG, DIM, GREEN, RED, AMBER = "#15171c", "#1f2229", "#e9eaee", "#9aa0ab", "#3ecf8e", "#ff5c5c", "#f5b942"
    root.title("Rug Proof Wallet")
    from . import winsize
    winsize.remember(root, "main", "980x600")
    root.configure(bg=BG)
    try:
        addr = address()
    except Exception as e:
        addr = "(no key: %s)" % e
    top = tk.Frame(root, bg=BG)
    top.pack(fill="x", padx=16, pady=(14, 6))
    tk.Label(top, text="🛡 Rug Proof Wallet", fg=FG, bg=BG, font=("Segoe UI", 16, "bold")).pack(side="left")
    sol_l = tk.Label(top, text="", fg=DIM, bg=BG, font=("Segoe UI", 11))
    sol_l.pack(side="left", padx=16)
    on_b = tk.Button(top, relief="flat", font=("Segoe UI", 10, "bold"), cursor="hand2", padx=12)
    on_b.pack(side="right")
    bar = tk.Frame(root, bg=BG)
    bar.pack(fill="x", padx=16, pady=(0, 8))
    tk.Label(bar, text="When the checks say ditch, sell", fg=DIM, bg=BG).pack(side="left")
    pct_v = tk.StringVar(value=str(load().get("sell_pct", 99)))

    def set_pct(*_):
        with _lock:
            s = load()
            s["sell_pct"] = int(pct_v.get())
            save(s)
    ttk.Combobox(bar, textvariable=pct_v, values=["99", "100"], width=5, state="readonly").pack(side="left", padx=6)
    pct_v.trace_add("write", set_pct)
    tk.Label(bar, text="% right away, wherever the price is (red included)", fg=DIM, bg=BG).pack(side="left")
    tk.Button(bar, text="🔎 Check a coin", relief="flat", bg=CARD, fg=FG, cursor="hand2", padx=10,
              command=lambda: __import__("rugproof.self_check", fromlist=["window"]).window(root)).pack(side="right", padx=(6, 0))
    tk.Button(bar, text="Check coins already held", command=check_existing, relief="flat", bg=CARD, fg=FG,
              cursor="hand2", padx=10).pack(side="right")
    tk.Button(bar, text="⏭ Skip all reviews", relief="flat", bg=CARD, fg=FG, cursor="hand2", padx=10,
              command=lambda: threading.Thread(target=clear_sold_reviews, daemon=True).start()).pack(side="right", padx=6)
    tk.Button(bar, text="⚙ My rules", relief="flat", bg=CARD, fg=FG, cursor="hand2", padx=10,
              command=lambda: __import__("subprocess").Popen([_pyw(), "-m", "rugproof.report", "--rules"],
                                                             cwd=config.ROOT)).pack(side="right", padx=6)
    style = ttk.Style()
    style.theme_use("clam")
    style.configure("R.Treeview", background=CARD, fieldbackground=CARD, foreground=FG, rowheight=26, borderwidth=0)
    style.configure("R.Treeview.Heading", background=BG, foreground=DIM, relief="flat")
    cols = ("ticker", "coin", "status", "why", "when")
    tv = ttk.Treeview(root, columns=cols, show="headings", style="R.Treeview")
    for c, w in zip(cols, (110, 190, 120, 480, 90)):
        tv.heading(c, text="Bought" if c == "when" else c.title())
        tv.column(c, width=w, anchor="w")
    tv.tag_configure("ditched", foreground=RED)
    tv.tag_configure("kept", foreground=GREEN)
    tv.tag_configure("busy", foreground=AMBER)
    tv.pack(fill="both", expand=True, padx=16, pady=(0, 6))
    foot = tk.Label(root, text="", fg=DIM, bg=BG, anchor="w", font=("Segoe UI", 9))
    foot.pack(fill="x", padx=16, pady=(0, 10))

    def toggle():
        with _lock:
            s = load()
            s["on"] = not s.get("on")
            save(s)
        refresh(force=True)
    on_b.configure(command=toggle)
    sol_cache = {"t": 0, "v": None}

    def refresh(force=False):
        s = load()
        on = s.get("on")
        on_b.configure(text="● WATCHING - click to pause" if on else "○ PAUSED - click to watch",
                       bg=GREEN if on else "#444", fg="#0b0b0b" if on else FG)
        if time.time() - sol_cache["t"] > 30 and not addr.startswith("("):
            sol_cache["t"] = time.time()
            threading.Thread(target=lambda: sol_cache.__setitem__("v", sol_balance(addr)), daemon=True).start()
        sol_l.configure(text="%s...%s   %s" % (addr[:4], addr[-4:], ("%.4f SOL" % sol_cache["v"]) if sol_cache["v"]
                                                                  is not None else ""))
        sel = tv.focus()
        tv.delete(*tv.get_children())
        rows = sorted(s["tokens"].items(), key=lambda kv: -(kv[1].get("bought_ts") or kv[1].get("ts") or 0))
        for m, t in rows:
            st = t.get("status", "")
            tag = "ditched" if "ditch" in st else "kept" if st in ("kept", "bought back") else "busy" if st in (
                "checking", "selling", "new buy") else ""
            coin = "%s  %s...%s" % ((t.get("name") or "")[:14], m[:4], m[-4:])
            why = t.get("reason", "")
            if st == "ditched" and t.get("sol") is not None:
                why = "sold %s%% for %.4f SOL - %s" % (t.get("sold_pct"), t["sol"], why)
            tick = ("$" + t["ticker"]) if t.get("ticker") else ("..." if "ticker" not in t else "-")
            tv.insert("", "end", iid=m, values=(tick, coin, st, why, time.strftime("%m-%d %H:%M", time.localtime(t.get("bought_ts") or t.get("ts") or 0))),
                      tags=(tag,))
        if sel and tv.exists(sel):
            tv.focus(sel)
            tv.selection_set(sel)
        foot.configure(text="Double-click a ditched coin to see its report. Checks every %d s. This app never buys. Data: %s" % (POLL_S, DIR))
        if not force:
            root.after(2000, refresh)
    def open_report(_ev=None):
        t = load()["tokens"].get(tv.focus(), {})
        if t.get("report") and os.path.exists(t["report"]):
            from . import report as RR
            RR.popup(t["report"])
    tv.bind("<Double-1>", open_report)
    refresh()
    root.protocol("WM_DELETE_WINDOW", lambda: (stop.set(), root.destroy()))
    root.mainloop()


if __name__ == "__main__":
    window()
