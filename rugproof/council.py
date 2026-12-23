"""The review council: reads a coin's on-chain facts and decides.

  1. FACTS - token_check's wallet checks, run in parallel: big holders, dev holding, past-rug holders, scam links
     (top holders holding blocklisted devs' coins), top-holder hold habit, volume / buys-sells, launch bundles.
  2. HARD NO - any red flag below means SKIP, whatever the votes say.
  3. VOTES - three reviewer seats read the same facts through local models and each answer BUY or SKIP:
       holders seat (concentration / big wallets) · rug seat (rug history / scam links / dev) · flow seat (volume / fresh
       holders / bundles). 2 of 3 BUY = pass. If the models can't answer, a plain score of the facts decides.
Every review is logged to data/council.jsonl.
"""
import json, os, re, sys, threading, time, urllib.request

from . import config

LOG_F = config.path("council.jsonl")

CHECKS = ("volume", "big_holders", "dev_hold", "rug_holders", "scam_links", "wallet_hold")
SEATS = [
    ("holders seat", "You watch WHO holds the coin: how concentrated the top wallets are and whether any single wallet "
                     "(or the dev) holds enough to crash it."),
    ("rug seat", "You watch RUG HISTORY: are the dev or the top holders linked to past rugs or blocklisted devs, does "
                 "the dev still hold a big bag."),
    ("flow seat", "You watch MONEY FLOW: volume, buys versus sells, launch bundling, and the top wallets' hold habit "
                  "(how long they usually keep their coins - fast flippers dump)."),
]


def _facts(ca, check):
    from . import token_check as tc
    c = dict(check or {})
    if not c.get("mint"):
        c = tc.check(ca) or {"mint": ca, "dev": None, "supply": 0}
    out = {}

    def one(k):
        try:
            out[k] = tc.RUNNERS[k](c)
        except Exception as e:
            out[k] = "%s: failed (%s)" % (k, str(e)[:60])
    th = [threading.Thread(target=one, args=(k,), daemon=True) for k in CHECKS]
    for t in th:
        t.start()
    end = time.time() + 50                         # the coin moves fast - facts get 50 s, whatever finished counts
    for t in th:
        t.join(max(0.1, end - time.time()))
    try:
        b = tc.bundles(ca)
        out["bundles"] = "Launch bundles: %.0f%% of supply bought in the launch slot." % b if b is not None else "Launch bundles: unknown."
        out["_bundles"] = b
    except Exception:
        out["bundles"], out["_bundles"] = "Launch bundles: unknown.", None
    out["_check"] = c
    return out


BIG_HOLDER_PATIENT_S = 10 * 86400


def tc_fmt(s):
    return "%.1f days" % (s / 86400) if s >= 86400 else "%.1f h" % (s / 3600) if s >= 3600 else "%.0f min" % (s / 60)


def _flags(f):
    """Hard no's (any one = SKIP) and soft points for the fallback score."""
    hard, good = [], 0
    c = f["_check"]
    if c.get("blocked"):
        hard.append("dev is blocklisted")
    big = f.get("big_holders", "")
    if "⛔" in big:
        hard.append("self-owned big holder accounts")
    bigs = c.get("_big")
    if bigs is None:                               # old text-only facts
        pcts = [float(x) for x in re.findall(r"(\d+(?:\.\d+)?)%", big)] if "⚠" in big else []
        if any(p >= 10 for p in pcts):
            hard.append("a wallet holds %.0f%%" % max(pcts))
    else:
        for b in bigs:
            if b["pct"] < 10:
                continue
            hold = b.get("avg_hold_s")
            who = "%s…%s" % (b["wallet"][:4], b["wallet"][-4:])
            if hold is not None and hold >= BIG_HOLDER_PATIENT_S:
                b["allowed"] = "holds its coins %.1f days - patient wallet, allowed" % (hold / 86400)
                continue
            hard.append("wallet %s holds %.1f%% (%s tokens) and %s" % (
                who, b["pct"], "{:,.0f}".format(b["tokens"]),
                ("holds its coins only %s on average" % tc_fmt(hold)) if hold is not None else "its hold habit is unknown"))
    if "⚠ high" in f.get("dev_hold", ""):
        hard.append("dev holds a big bag")
    if "⚠" in f.get("rug_holders", ""):
        hard.append("blocklisted devs among top holders")
    m = re.search(r"•\s*(\d+) are blocklisted devs themselves", f.get("scam_links", ""))
    if m and int(m.group(1)) > 0:
        hard.append("a blocklisted dev is among the top holders")
    elif "⚠ Scam-linked" in f.get("scam_links", ""):
        hard.append("3+ top holders carry tiny (under $18) bags of rug-dev coins")
    b = f.get("_bundles")
    if b is not None and b >= 44:
        hard.append("bundles %.0f%%" % b)
    m = re.search(r"buys (\d+) / sells (\d+)", f.get("volume", ""))
    if m:
        buys, sells = int(m.group(1)), int(m.group(2))
        good += 1 if buys > sells * 1.2 else -1 if sells > buys else 0
    good += 1 if "spread out" in f.get("big_holders", "") or "nobody" in f.get("big_holders", "") else 0
    hm = re.search(r"holds its coins (\d+(?:\.\d+)?)\s*(min|h|days?)", f.get("wallet_hold", ""))
    if hm:                                         # typical top-10 wallet's own hold habit (median)
        mins = float(hm.group(1)) * {"min": 1, "h": 60}.get(hm.group(2), 1440)
        good += 1 if mins >= 60 else -1 if mins < 10 else 0
    if "⚠" in f.get("wallet_hold", ""):
        good -= 1                                  # most of the top wallets are fast flippers
    good += 1 if "No strong scam links" in f.get("scam_links", "") else 0
    good += 1 if "✅" in f.get("scam_links", "") else 0
    good -= 1 if not c.get("dev") else 0
    good -= 1 if b is None else 0
    return hard, good


USE_MODELS = True


def _purpose():
    return "review"


CHECK_MODELS = tuple(config.get("models"))
CHECK_ROUNDS = 3


def _vote(seat, lens, facts_txt, stop=None):
    """Each seat asks BOTH models; if they disagree, each sees the other's vote and
    reason and checks again - up to CHECK_ROUNDS rounds. Agreement ends it; a split after the last round goes to the
    majority of every answer given (tie -> the first model's last answer)."""
    hist = []
    other = {}
    for rnd in range(1, CHECK_ROUNDS + 1):
        got = {}
        for m in CHECK_MODELS:
            extra = ""
            if m in other:
                ov, ow = other[m]
                extra = ("\n\nA second reviewer looked at the same facts and voted %s: \"%s\". Re-check the facts "
                         "yourself. Keep your vote if the facts support it, change it if the other reviewer is right."
                         % (ov, ow))
            v, why = _ask_vote(seat, lens, facts_txt + extra, stop, m)
            if v is None:
                return v, why
            got[m] = (v, why)
            hist.append((m, v, why))
        a, b = got[CHECK_MODELS[0]], got[CHECK_MODELS[1]]
        if a[0] == b[0]:
            return a[0], "%s (models agree, round %d)" % (a[1][:110], rnd)
        other = {CHECK_MODELS[0]: b, CHECK_MODELS[1]: a}
    buys = sum(1 for _m, v, _w in hist if v == "BUY")
    sk = len(hist) - buys
    final = "BUY" if buys > sk else "SKIP" if sk > buys else hist[-2][1]
    why = next(w for _m, v, w in reversed(hist) if v == final)
    return final, "%s (models split after %d rounds: %d BUY / %d SKIP)" % (why[:100], CHECK_ROUNDS, buys, sk)


def ollama(model, prompt, opts, timeout=900):
    """One answer from a local model (Ollama)."""
    body = json.dumps({"model": model, "prompt": prompt, "stream": False, "keep_alive": "10m", "options": opts}).encode()
    req = urllib.request.Request(config.get("ollama_url").rstrip("/") + "/api/generate", body,
                                 {"Content-Type": "application/json"})
    return json.loads(urllib.request.urlopen(req, timeout=timeout).read().decode()).get("response") or ""


def _ask_line(model, prompt, pat, purpose=None):
    """One answer matching pat (re-asked until it fits)."""
    while True:
        try:
            text = ollama(model, prompt, {"num_predict": 70, "temperature": 0.2})
        except Exception:
            time.sleep(10)
            continue
        m = re.search(pat, text, re.I)
        if m:
            return m
        time.sleep(1)


def ask_yes_no(question, label="ANSWER"):
    """Cross-check: both models answer; on a split each sees the other's reason and re-checks, up to
    CHECK_ROUNDS rounds. Returns (yes: bool, reason, agreed: bool)."""
    pat = r"%s:\s*(YES|NO)\s*[-:]?\s*(.*)" % label
    hist, other = [], {}
    for rnd in range(1, CHECK_ROUNDS + 1):
        got = {}
        for mdl in CHECK_MODELS:
            q = question
            if mdl in other:
                q += ("\n\nA second reviewer answered %s: \"%s\". Re-check. Keep your answer if you're right, change it "
                      "if they are." % other[mdl])
            m = _ask_line(mdl, q + "\n\nAnswer on ONE line exactly like:\n%s: YES - <short reason>\nor\n%s: NO - <short "
                          "reason>" % (label, label), pat)
            got[mdl] = (m.group(1).upper(), m.group(2).strip()[:140])
            hist.append(got[mdl])
        a, b = got[CHECK_MODELS[0]], got[CHECK_MODELS[1]]
        if a[0] == b[0]:
            return a[0] == "YES", "%s (models agree, round %d)" % (a[1], rnd), True
        other = {CHECK_MODELS[0]: b, CHECK_MODELS[1]: a}
    yes = sum(1 for v, _w in hist if v == "YES")
    final = "YES" if yes * 2 > len(hist) else "NO"
    return final == "YES", "models split %d YES / %d NO" % (yes, len(hist) - yes), False


def _ask_vote(seat, lens, facts_txt, stop=None, model="gemma3:1b"):
    prompt = ("You are the %s on a small meme-coin review desk. %s\nA Solana coin was just bought. "
              "Decide from these on-chain facts only.\n\n%s\n\nAnswer on ONE line exactly like:\nVOTE: BUY - <short reason>\n"
              "or\nVOTE: SKIP - <short reason>" % (seat, lens, facts_txt))
    while True:
        if stop and stop():
            return None, "stopped"
        try:
            text = ollama(model, prompt, {"num_predict": 70, "temperature": 0.2, "repeat_penalty": 1.15})
        except Exception:
            time.sleep(10)
            continue
        m = re.search(r"VOTE:\s*(BUY|SKIP)\s*[-:]?\s*(.*)", text, re.I)
        if m:
            return m.group(1).upper(), m.group(2).strip()[:140]
        time.sleep(1)                                        # answer without a VOTE line -> ask again


def _queue_note(ca, name):
    pass


def _mins(s):
    return "%d s" % s if s < 90 else "%.0f min" % (s / 60.0)


def decide(ca, check=None, caller="", said="", stop=None, use_models=None, header=None):   # caller/said: kept for the log
    """-> (buy: bool, summary text). Never trades itself. Waits for the seats as long as it takes (stop() ends it).
    use_models=False = tools + ratings only (fast); None = USE_MODELS."""
    use_models = USE_MODELS if use_models is None else use_models
    t0 = time.time()
    f = _facts(ca, check)
    hard, good = _flags(f)
    if not hard and use_models:
        _queue_note(ca, f["_check"].get("name") or "")
    facts_txt = "\n".join(f[k] for k in ("bundles",) + CHECKS if k in f)
    votes = []
    if not hard and use_models:
        res = {}
        th = [threading.Thread(target=lambda s=s, l=l: res.__setitem__(s, _vote(s, l, facts_txt, stop)), daemon=True)
              for s, l in SEATS]
        for t in th:
            t.start()
        for t in th:
            t.join()
        votes = [(s,) + tuple(res.get(s, (None, ""))) for s, _l in SEATS]
        if stop and stop():
            return False, "🧠 The review of %s stopped." % ca
    yes = sum(1 for v in votes if v[1] == "BUY")
    answered = sum(1 for v in votes if v[1])
    if hard:
        buy, how = False, "hard no: " + "; ".join(hard)
    elif answered >= 2:
        buy, how = yes >= 2, "%d of %d seats said BUY" % (yes, answered)
    elif not use_models:
        buy, how = good >= 3, "tools + ratings: fact score %+d (needs +3)" % good
    else:
        buy, how = good >= 3, "seats gave no usable vote - decided on the fact score %+d (needs +3)" % good
    name = f["_check"].get("name") or ""
    lines = [header % (name, ca) if header else "🧠 Review of %s %s:" % (name, ca)]
    lines.append("Decision: %s - %s." % ("BUY ✅" if buy else "SKIP ❌", how))
    for s, v, why in votes:
        lines.append("• %s: %s%s" % (s, v or "no answer", (" - " + why) if why else ""))
    for k in ("bundles", "big_holders", "dev_hold", "scam_links", "wallet_hold", "volume"):
        if k in f:
            lines.append("· " + f[k].split("\n")[0][:160])
    txt = "\n".join(lines)
    try:
        os.makedirs(os.path.dirname(LOG_F), exist_ok=True)
        with open(LOG_F, "a", encoding="utf-8") as fh:
            fh.write(json.dumps({"ts": time.time(), "ca": ca, "caller": caller, "said": said, "buy": buy, "how": how,
                                 "hard": hard, "score": good, "votes": votes, "secs": round(time.time() - t0),
                                 "name": (f.get("_check") or {}).get("name"),
                                 "big_holders_full": (f.get("_check") or {}).get("_big"),
                                 "top10_hold_full": (f.get("_check") or {}).get("_hold"),
                                 "facts": {k: v for k, v in f.items() if not k.startswith("_")}}, ensure_ascii=False) + "\n")
    except Exception:
        pass
    return buy, txt


if __name__ == "__main__":
    b, t = decide(sys.argv[1])
    print(t)
