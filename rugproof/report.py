"""Rug Proof Wallet - the ditch report: a full report pops out after every ditch (which wallet held which scam coin,
which dev rugged in the past, what did or didn't happen).

build(...) gathers the full detail behind a ditch and saves it to data/reports/<time>_<ticker>.json;
popup(path) opens it in its own window (a separate process, so it pops up even with the main window closed).

    python -m rugproof.report <report.json>     open one report
    python -m rugproof.report --rules           the rules window
"""
import json, os, subprocess, sys, threading, time, webbrowser

from . import config

DIR = config.path("reports")
os.makedirs(DIR, exist_ok=True)
_exe = sys.executable
PYW = _exe.replace("python.exe", "pythonw.exe") if os.path.exists(_exe.replace("python.exe", "pythonw.exe")) else _exe
FACT_ORDER = [("scam_links", "Scam links (top holders vs blocklisted devs)"), ("rug_holders", "Past rugs among holders"),
              ("dev_hold", "Dev holding"), ("big_holders", "Big holders"), ("bundles", "Launch bundles"),
              ("wallet_hold", "Holders' hold habit"), ("volume", "Volume")]


def _coin_info(mints):
    """DexScreener ticker, name and USD price for each mint (a dead / unlisted coin = no price)."""
    from . import token_check as T
    out, ms = {}, list(mints)
    for i in range(0, len(ms), 30):
        try:
            for p in T._http("https://api.dexscreener.com/latest/dex/tokens/" + ",".join(ms[i:i + 30])).get("pairs") or []:
                b = p.get("baseToken") or {}
                a = b.get("address")
                if not a:
                    continue
                v = float(p.get("priceUsd") or 0)
                o = out.setdefault(a, {"ticker": b.get("symbol") or "", "name": b.get("name") or "", "usd": 0.0,
                                       "mc": 0.0})
                o["usd"] = max(o["usd"], v)
                o["mc"] = max(o["mc"], float(p.get("marketCap") or p.get("fdv") or 0))
        except Exception:
            pass
    return out


def holder_detail(chk):
    """Every top real holder with its share, and - for any holding coins made by blocklisted devs - each of those
    coins, its value, the dev that made it and what that dev did."""
    from . import token_check as T
    rows, _src = T.blocklist()
    rug_mints = {r.get("sample_mint"): k for k, r in rows.items() if r.get("sample_mint")}
    sup = chk.get("supply") or 0
    holders, all_bad = [], set()
    hs = T._real_holders(chk)
    got = {}

    def look(h):
        bags = T._wallet_bags(h["owner"])
        bad = {m: amt for m, amt in bags.items() if m in rug_mints and m != chk.get("mint")}
        tc = None
        if bad:
            try:
                tc = T.trusted_coin(bags)
            except Exception:
                tc = None
        got[h["owner"]] = (bad, tc)
    _parallel(look, hs)
    for h in hs:
        bad, tc = got.get(h["owner"], ({}, None))
        all_bad |= set(bad)
        holders.append({"wallet": h["owner"], "amount": h["amount"], "pct": (h["amount"] / sup * 100) if sup else None,
                        "trusted_coin": {"mint": tc[0], "mc": tc[1], "usd": tc[2] if len(tc) > 2 else None,
                                         "min_usd": float(getattr(T, "TRUSTED_MIN_USD", 100))} if tc else None,
                        "is_blocked_dev": h["owner"] in rows,
                        "blocked_dev_reason": (rows.get(h["owner"]) or {}).get("reason", ""),
                        "blocked_dev_coin": (rows.get(h["owner"]) or {}).get("sample_mint") or "",
                        "rug_coins": bad})
    info = _coin_info(all_bad | {h["trusted_coin"]["mint"] for h in holders if h.get("trusted_coin")})
    for h in holders:
        if h.get("trusted_coin"):
            h["trusted_coin"]["ticker"] = (info.get(h["trusted_coin"]["mint"]) or {}).get("ticker", "")
    def pnl(h):                                      # PnL per holder, all at the same time
        if hasattr(T, "rug_coin_pnl"):               # PnL shown for EVERY rug coin a holder has
            looked = []
            for c in h["rug_coins"][:int(getattr(T, "PNL_MAX_COINS", 8))]:
                c["pnl"] = T.rug_coin_pnl(h["wallet"], c["mint"])
                if c["counts"]:
                    looked.append(c["pnl"])
            h["victim"] = bool(looked) and all(x is not None and x < 0 for x in looked)
    for h in holders:
        coins, usd = [], 0.0
        for m, amt in h["rug_coins"].items():
            ci = info.get(m) or {}
            v = amt * (ci.get("usd") or 0)
            counts = (ci.get("mc") or 0) < float(getattr(T, "RUG_COIN_MAX_USD", 5000.0))
            usd += v if counts else 0
            dev = rug_mints[m]
            coins.append({"mint": m, "ticker": ci.get("ticker", ""), "name": ci.get("name", ""), "amount": amt,
                          "usd": v, "dev": dev, "dev_did": (rows.get(dev) or {}).get("reason", ""), "counts": counts, "mc": ci.get("mc") or 0})
        h["rug_coins"] = sorted(coins, key=lambda c: -c["usd"])
        if coins and not any(c["counts"] for c in coins):
            h["all_over_cap"] = True
        h["rug_usd"] = usd
        h["bag"] = ("" if not coins else "big $%s+" % "{:,.0f}".format(T.BIG_BAG_USD) if usd >= T.BIG_BAG_USD else
                    "small under $%d" % T.SMALL_BAG_USD if usd < T.SMALL_BAG_USD else "medium")
    _parallel(pnl, [h for h in holders if h["rug_coins"]])
    return holders


def _parallel(fn, items, width=8):
    """Runs fn(item) for every item, up to width at a time; a failure in one doesn't stop the others."""
    import threading
    sem = threading.Semaphore(width)

    def run(x):
        with sem:
            try:
                fn(x)
            except Exception:
                pass
    th = [threading.Thread(target=run, args=(x,), daemon=True) for x in items]
    for t in th:
        t.start()
    for t in th:
        t.join(240)


def _council_rec(council_f, mint):
    rec = {}
    try:
        for l in open(council_f, encoding="utf-8"):
            if mint in l:
                r = json.loads(l)
                if r.get("ca") == mint:
                    rec = r
    except Exception:
        pass
    return rec


def build(mint, ticker, name, chk, stage, reason, council_f, sell):
    """-> the saved report's path. sell = {pct, sol, sig} on success, or {error} when the sell failed."""
    rec = _council_rec(council_f, mint)
    try:
        holders = holder_detail(dict(chk or {}, mint=mint))
        herr = ""
    except Exception as e:
        holders, herr = [], str(e)[:200]
    c = chk or {}
    dev_coin, dev_coin_ticker = "", ""
    if c.get("dev"):
        try:
            from . import token_check as T
            row = T.blocklist()[0].get(c["dev"]) or {}
            dev_coin = row.get("sample_mint") or ""
            if dev_coin:
                dev_coin_ticker = (_coin_info([dev_coin]).get(dev_coin) or {}).get("ticker", "")
        except Exception:
            pass
    r = {"dev_coin": dev_coin, "dev_coin_ticker": dev_coin_ticker, "dev": c.get("dev"), "dev_blocked": bool(c.get("blocked")), "dev_reason": c.get("reason", ""),
         "ts": time.time(), "mint": mint, "ticker": ticker, "name": name, "stage": stage, "reason": reason,
         "sell": sell, "decision": rec.get("how", ""), "hard": rec.get("hard") or [], "score": rec.get("score"),
         "votes": rec.get("votes") or [], "facts": rec.get("facts") or {}, "holders": holders, "holders_error": herr}
    safe = "".join(ch for ch in (ticker or mint[:6]) if ch.isalnum())[:20] or mint[:6]
    path = os.path.join(DIR, "%s_%s.json" % (time.strftime("%Y%m%d_%H%M%S"), safe))
    with open(path, "w", encoding="utf-8") as f:
        json.dump(r, f, ensure_ascii=False, indent=1)
    return path


def popup(path):
    subprocess.Popen([PYW, "-m", "rugproof.report", path], cwd=config.ROOT)


def _short(a):
    return "%s…%s" % (a[:4], a[-4:]) if a and len(a) > 10 else (a or "")


BG, CARD, FG, DIM, GREEN, RED, AMBER, BTN = "#15171c", "#1f2229", "#e9eaee", "#9aa0ab", "#3ecf8e", "#ff5c5c", "#f5b942", "#2c313b"


def _toggle(parent, kind, key, on_text, off_text, note="", mint="", updaters=None):
    """A button that adds / removes one Rug Proof change; its text shows the current state."""
    import tkinter as tk
    from . import rules as RU
    b = tk.Button(parent, relief="flat", cursor="hand2", font=("Segoe UI", 8, "bold"), padx=6, pady=0)

    def paint():
        on = RU.has(kind, key)
        b.configure(text=("✔ " + on_text + " (undo)") if on else off_text, bg=AMBER if on else BTN,
                    fg="#111" if on else FG)

    def click():
        RU.set_item(kind, key, on=not RU.has(kind, key), note=note, mint=mint)
        for u in (updaters if updaters is not None else [paint]):
            u()
    b.configure(command=click)
    paint()
    if updaters is not None:
        updaters.append(paint)
    return b


GMGN = "https://gmgn.ai/sol/token/%s"


def open_gmgn(ca):
    """Opens the coin on GMGN in your web browser."""
    webbrowser.open(GMGN % ca)


def rules_window(master=None):
    """Every Rug Proof change in one place: the numbers, and each list with Undo."""
    import tkinter as tk
    from . import rules as RU
    win = tk.Tk() if master is None else tk.Toplevel(master)
    win.title("Rug Proof - my rules")
    from . import winsize
    winsize.remember(win, "rules", "860x640")
    win.configure(bg=BG)
    tk.Label(win, text="Your rules", fg=FG, bg=BG, font=("Segoe UI", 15, "bold")).pack(anchor="w", padx=16,
                                                                                                    pady=(12, 0))
    tk.Label(win, text="Your blocklist of rug devs and every switch from the ditch reports. Add a rug dev or import a "
                       "blocklist below.", fg=DIM, bg=BG).pack(anchor="w", padx=16)
    tools = tk.Frame(win, bg=BG)
    tools.pack(fill="x", padx=16, pady=(6, 0))

    def add_dev():
        from tkinter import simpledialog
        d = simpledialog.askstring("Rug Proof", "Dev wallet address to add to your blocklist:", parent=win)
        if d and 32 <= len(d.strip()) <= 44:
            note = simpledialog.askstring("Rug Proof", "Why (optional):", parent=win) or "added by hand"
            RU.set_item("rug_devs", d.strip(), True, note=note)
            fill()

    def import_list():
        from tkinter import filedialog, messagebox
        p = filedialog.askopenfilename(parent=win, filetypes=[("JSON", "*.json")])
        if p:
            try:
                n = RU.import_blocklist(p)
                messagebox.showinfo("Rug Proof", "Added %d rug devs." % n, parent=win)
            except Exception as e:
                messagebox.showerror("Rug Proof", "Couldn't read that file: %s" % e, parent=win)
            fill()
    tk.Button(tools, text="+ Add a rug dev", command=add_dev, relief="flat", bg=BTN, fg=FG, cursor="hand2").pack(side="left")
    tk.Button(tools, text="Import blocklist (JSON)", command=import_list, relief="flat", bg=BTN, fg=FG,
              cursor="hand2").pack(side="left", padx=6)
    nums = tk.Frame(win, bg=BG)
    nums.pack(fill="x", padx=16, pady=10)
    r = RU.load()
    ents = {}
    for i, (k, (label, _d)) in enumerate(RU.NUMBERS.items()):
        tk.Label(nums, text=label, fg=FG, bg=BG, anchor="w").grid(row=i, column=0, sticky="w", pady=2)
        e = tk.Entry(nums, width=10, bg=CARD, fg=FG, insertbackground=FG, relief="flat")
        e.insert(0, ("%g" % r[k]))
        e.grid(row=i, column=1, padx=8)
        ents[k] = e
    msg = tk.Label(nums, text="", fg=GREEN, bg=BG)
    msg.grid(row=len(ents), column=1, sticky="w")

    def save_nums():
        try:
            for k, e in ents.items():
                RU.set_number(k, float(e.get()))
            msg.configure(text="saved ✔", fg=GREEN)
        except ValueError:
            msg.configure(text="numbers only", fg=RED)
    tk.Button(nums, text="Save numbers", command=save_nums, relief="flat", bg=BTN, fg=FG, cursor="hand2").grid(
        row=len(ents), column=0, sticky="w", pady=6)
    box = tk.Frame(win, bg=BG)
    box.pack(fill="both", expand=True, padx=16, pady=(0, 12))
    cv = tk.Canvas(box, bg=CARD, highlightthickness=0)
    sb = tk.Scrollbar(box, command=cv.yview)
    inner = tk.Frame(cv, bg=CARD)
    inner.bind("<Configure>", lambda e: cv.configure(scrollregion=cv.bbox("all")))
    cv.create_window((0, 0), window=inner, anchor="nw")
    cv.configure(yscrollcommand=sb.set)
    sb.pack(side="right", fill="y")
    cv.pack(side="left", fill="both", expand=True)

    def fill():
        for w in inner.winfo_children():
            w.destroy()
        rr = RU.load()
        any_ = False
        for kind, label in RU.LISTS.items():
            items = rr[kind]
            if not items:
                continue
            any_ = True
            tk.Label(inner, text="%s (%d)" % (label, len(items)), fg=AMBER, bg=CARD, font=("Segoe UI", 10, "bold")).pack(
                anchor="w", padx=10, pady=(10, 2))
            for key, v in items.items():
                row = tk.Frame(inner, bg=CARD)
                row.pack(fill="x", padx=14)
                tk.Label(row, text=key, fg=FG, bg=CARD, font=("Consolas", 9)).pack(side="left")
                note = (v or {}).get("note") if isinstance(v, dict) else ""
                if note:
                    tk.Label(row, text="  " + note[:60], fg=DIM, bg=CARD).pack(side="left")
                tk.Button(row, text="Undo", relief="flat", bg=BTN, fg=FG, cursor="hand2", font=("Segoe UI", 8),
                          command=lambda k=kind, x=key: (RU.set_item(k, x, on=False), fill())).pack(side="right")
        if not any_:
            tk.Label(inner, text="Nothing yet. Add a rug dev, import a blocklist, or use the buttons in a ditch report.", fg=DIM,
                     bg=CARD).pack(anchor="w", padx=10, pady=10)
    fill()
    tk.Button(win, text="Refresh", command=fill, relief="flat", bg=BTN, fg=FG, cursor="hand2").pack(anchor="e", padx=16,
                                                                                                   pady=(0, 10))
    if master is None:
        win.mainloop()


def recheck(mint):
    """The tool check again, with your current changes -> (would_ditch, text). The model review isn't re-run."""
    from . import token_check as T, rules as RU, wallet as RW
    RU.apply()
    wc = RW._council()
    chk = RU.fix_check(T.check(mint) or {})
    if RU.has("never_ditch", mint):
        return False, "Kept - you set this coin to never ditch."
    if chk.get("blocked"):
        return True, "Would DITCH - the dev is on the blocklist%s." % ((" (" + chk["reason"] + ")") if chk.get("reason") else "")
    extra = RU.extra_hard(chk)
    if extra:
        return True, "Would DITCH - " + "; ".join(extra)
    ok, txt = wc.decide(mint, chk, "you", "", use_models=False, header="Re-check of %s %s:")
    rec = RW._last_council(mint)
    if rec.get("hard"):
        return True, RU.wording("Would DITCH - " + "; ".join(rec["hard"]))
    return False, ("Would KEEP after the tool check (fact score %+d). The model review would still run on a real buy."
                   % (rec.get("score") or 0))


def show(path):
    import tkinter as tk
    from tkinter import ttk
    r = json.load(open(path, encoding="utf-8"))
    root = tk.Tk()
    tick = ("$" + r["ticker"]) if r.get("ticker") else (r.get("name") or _short(r["mint"]))
    root.title(("Review report - %s" if (r.get("sell") or {}).get("kept") else "Ditch report - %s") % tick)
    from . import winsize
    winsize.remember(root, "report", "1060x800")
    root.configure(bg=BG)
    root.attributes("-topmost", True)
    root.after(1500, lambda: root.attributes("-topmost", False))
    bar = tk.Frame(root, bg=BG)
    bar.pack(fill="x", padx=12, pady=(10, 0))
    res = tk.Label(bar, text="", fg=FG, bg=BG, anchor="w", justify="left", wraplength=640)
    out = {}

    def do_recheck():
        res.configure(text="Re-checking with your changes... (about 30 s)", fg=AMBER)

        def run():
            try:
                out["r"] = recheck(r["mint"])
            except Exception as e:
                out["r"] = (None, "Re-check failed: %s" % str(e)[:150])
        threading.Thread(target=run, daemon=True).start()

        def poll():
            if "r" in out:
                d, t = out.pop("r")
                res.configure(text=t, fg=RED if d else GREEN if d is False else AMBER)
            else:
                root.after(500, poll)
        poll()
    tk.Button(bar, text="↻ Re-check with my changes", command=do_recheck, relief="flat", bg=BTN, fg=FG,
              cursor="hand2").pack(side="left")
    tk.Button(bar, text="⚙ All my changes + numbers", command=lambda: rules_window(root), relief="flat", bg=BTN, fg=FG,
              cursor="hand2").pack(side="left", padx=6)
    res.pack(side="left", padx=10)
    txt = tk.Text(root, bg=CARD, fg=FG, insertbackground=FG, relief="flat", wrap="word", font=("Segoe UI", 10),
                  padx=16, pady=12, cursor="arrow")
    sb = ttk.Scrollbar(root, command=txt.yview)
    txt.configure(yscrollcommand=sb.set)
    sb.pack(side="right", fill="y")
    txt.pack(fill="both", expand=True, padx=(12, 0), pady=10)
    txt.bind("<Key>", lambda e: None if (e.state & 4 and e.keysym.lower() in ("c", "a")) else "break")  # read-only, copy ok
    for tag, kw in {"h1": dict(font=("Segoe UI", 16, "bold")), "h2": dict(font=("Segoe UI", 12, "bold"), spacing1=12,
                    spacing3=4), "dim": dict(foreground=DIM), "red": dict(foreground=RED), "green": dict(
                    foreground=GREEN), "amber": dict(foreground=AMBER), "mono": dict(font=("Consolas", 9))}.items():
        txt.tag_configure(tag, **kw)
    w = lambda s, *t: txt.insert("end", s, t)
    ups = []

    def btn(*a, **k):
        txt.insert("end", " ")
        txt.window_create("end", window=_toggle(txt, *a, updaters=ups, **k), padx=2)

    def copy_btn(value, label):
        """A button that copies value (a CA or a wallet) to the clipboard."""
        import tkinter as tk
        cb = tk.Button(txt, text=label, relief="flat", bg=BTN, fg=FG, cursor="hand2", font=("Segoe UI", 8, "bold"),
                       padx=6, pady=0)

        def copy():
            root.clipboard_clear()
            root.clipboard_append(value)
            cb.configure(text="Copied ✔", bg=GREEN, fg="#111")
            root.after(1500, lambda: cb.configure(text=label, bg=BTN, fg=FG))
        cb.configure(command=copy)
        txt.insert("end", " ")
        txt.window_create("end", window=cb, padx=2)

    def ca_btns(ca):
        """Copy CA + open on GMGN."""
        import tkinter as tk
        copy_btn(ca, "Copy CA")
        txt.window_create("end", window=tk.Button(txt, text="GMGN ↗", relief="flat", bg=BTN, fg=FG, cursor="hand2",
                                                  font=("Segoe UI", 8, "bold"), padx=6, pady=0,
                                                  command=lambda: open_gmgn(ca)), padx=2)

    kept = bool((r.get("sell") or {}).get("kept"))
    w(("🛡 Kept %s\n" if kept else "🛡 Ditched %s\n") % tick, "h1")
    w("%s  ·  %s\n" % (r.get("name") or "", time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(r["ts"]))), "dim")
    w(r["mint"], "mono", "dim")
    ca_btns(r["mint"])
    btn("never_ditch", r["mint"], "Never ditch this coin", "Never ditch this coin", note=tick)
    w("\n")
    s = r.get("sell") or {}
    w("\nWhat happened\n", "h2")
    if s.get("kept"):
        w("The model review finished and the coin was KEPT. Nothing was sold.\n", "green")
    elif s.get("error") and s.get("pct") == 0:
        w("The review said DITCH, but %s. Nothing was sold.\n" % s["error"].replace("nothing to sell - ", ""), "dim")
    elif s.get("error"):
        w("The sell FAILED: %s\n" % s["error"], "red")
    else:
        w("Sold %s%% for %.4f SOL.\n" % (s.get("pct"), s.get("sol") or 0), "green")
        if s.get("sig"):
            w("Transaction: https://solscan.io/tx/%s\n" % s["sig"], "mono", "dim")
    w("Decided by the %s.  %s\n" % (r.get("stage"), r.get("decision") or ""))
    w("\nWhy\n", "h2")
    w(r.get("reason") or "", "amber")
    w("\n")
    if r.get("hard"):
        w("Hard no's: " + "; ".join(r["hard"]) + "\n", "red")

    if r.get("dev"):
        w("\nThis coin's dev\n", "h2")
        w(r["dev"], "mono")
        copy_btn(r["dev"], "Copy wallet")
        btn("rug_devs", r["dev"], "Rug dev", "Mark as rug dev", note="dev of " + tick, mint=r["mint"])
        btn("not_rug_devs", r["dev"], "Whitelisted dev", "Whitelist dev", note="dev of " + tick)
        w("\n")
        w(("On the blocklist - %s\n" % r.get("dev_reason")) if r.get("dev_blocked") else "Not on the blocklist.\n",
          "red" if r.get("dev_blocked") else "dim")
        if r.get("dev_coin"):
            w("The coin that got this dev blocklisted: %s  %s" % (("$" + r["dev_coin_ticker"]) if r.get("dev_coin_ticker")
                                                                   else "", r["dev_coin"]), "mono")
            ca_btns(r["dev_coin"])
            btn("not_rug_devs", r["dev"], "Whitelisted dev", "Whitelist dev", note="dev of " + tick)
            btn("not_scam_coins", r["dev_coin"], "Not a scam coin", "Not a scam coin",
                note=("$" + r["dev_coin_ticker"]) if r.get("dev_coin_ticker") else "dev coin")
            w("\n")

    w("\nWho holds it - and which scam coins they carry\n", "h2")
    if r.get("holders_error"):
        w("Couldn't read the holders: %s\n" % r["holders_error"], "red")
    hs = r.get("holders") or []
    linked = [h for h in hs if h.get("rug_coins") or h.get("is_blocked_dev")]
    from . import token_check as T
    min_pct = float(getattr(T, "MIN_DUMP_PCT", 0.6))
    tiny = lambda h: h.get("pct") is not None and h["pct"] < min_pct
    counted = [h for h in linked if not tiny(h) and not h.get("victim") and (h.get("is_blocked_dev") or (not h.get("trusted_coin") and
                                                                   any(c.get("counts", True) for c in h.get("rug_coins") or [])))]
    w("%d top real holders checked (LP, burn, exchanges and the bonding curve left out). %d linked to blocklisted devs "
      "count toward a ditch (rug-dev coins still at $5k+ market cap don't count; wallets holding a $100k+ coin aren't "
      "flagged; holders under %.1f%% can't dump the chart - sus only; wallets that LOST SOL on the rug coin were rugged too - not counted).\n" % (len(hs), len(counted), min_pct), "dim")
    for h in linked:
        pct = ("%.2f%% of supply" % h["pct"]) if h.get("pct") is not None else "{:,.0f} tokens".format(h["amount"])
        w("\n%s  (%s)" % (h["wallet"], pct), "mono")
        copy_btn(h["wallet"], "Copy wallet")
        if tiny(h):
            w("  sus - holds under %.1f%%, can't dump the chart (not counted)" % min_pct, "green")
        elif h.get("victim"):
            w("  got rugged on its rug coins (lost SOL) - a victim, not counted", "green")
        btn("trusted_wallets", h["wallet"], "Trusted", "Trust this wallet", note="holder of " + tick)
        btn("flagged_wallets", h["wallet"], "Flagged", "Flag this wallet", note="holder of " + tick)
        w("\n")
        if h.get("is_blocked_dev"):
            w("   ⛔ This wallet IS a blocklisted dev - %s" % (h.get("blocked_dev_reason") or "on the blocklist"), "red")
            btn("not_rug_devs", h["wallet"], "Whitelisted dev", "Whitelist dev", note="holder of " + tick)
            w("\n")
            if h.get("blocked_dev_coin"):
                w("      the coin that got it blocklisted: %s" % h["blocked_dev_coin"], "mono", "dim")
                ca_btns(h["blocked_dev_coin"])
                btn("not_rug_devs", h["wallet"], "Whitelisted dev", "Whitelist dev", note="holder of " + tick)
                btn("not_scam_coins", h["blocked_dev_coin"], "Not a scam coin", "Not a scam coin", note="dev coin")
                w("\n")
        if h.get("trusted_coin"):
            tcn = h["trusted_coin"]
            w("   ✅ Not flagged - holds %s%s of %s at $%s market cap (good-coin rule: $100k+ coin, $%d+ held)" % (
                "$" if tcn.get("usd") is not None else "", "{:,.0f}".format(tcn["usd"]) if tcn.get("usd") is not None else "some",
                ("$" + tcn["ticker"]) if tcn.get("ticker") else _short(tcn["mint"]), "{:,.0f}".format(tcn["mc"]),
                int(tcn.get("min_usd") or 100)), "green")
            ca_btns(tcn["mint"])
            w("\n")
        if h.get("rug_coins"):
            w("   Holds %d coin%s made by blocklisted devs, worth $%s in all (%s bag):\n" % (
                len(h["rug_coins"]), "" if len(h["rug_coins"]) == 1 else "s", "{:,.2f}".format(h.get("rug_usd") or 0),
                h.get("bag") or "?"), "amber" if "small" in (h.get("bag") or "") else "")
            for c in h["rug_coins"][:12]:
                ct = ("$" + c["ticker"]) if c.get("ticker") else _short(c["mint"])
                w("     • %s %s  $%s" % (ct, ("(%s)" % c["name"]) if c.get("name") else "", "{:,.2f}".format(c["usd"])))
                if c.get("counts") is False:
                    w("  - still at $%s market cap, doesn't count" % "{:,.0f}".format(c.get("mc") or 0), "green")
                if "pnl" in c:
                    if c["pnl"] is None:
                        w("  PnL: couldn't read", "dim")
                    else:
                        w("  PnL: %+.4f SOL - %s" % (c["pnl"], "likely the rugger" if c["pnl"] > 0 else
                                                      "got rugged" if c["pnl"] < 0 else "even"),
                          "red" if c["pnl"] > 0 else "green")
                ca_btns(c["mint"])
                btn("not_scam_coins", c["mint"], "Not a scam coin", "Not a scam coin", note=ct)
                w("\n        made by dev %s" % c["dev"], "dim")
                copy_btn(c["dev"], "Copy wallet")
                w(" - %s" % (c.get("dev_did") or "blocklisted"), "dim")
                btn("not_rug_devs", c["dev"], "Whitelisted dev", "Whitelist dev", note="made " + ct)
                w("\n")
            if len(h["rug_coins"]) > 12:
                w("     … and %d more\n" % (len(h["rug_coins"]) - 12), "dim")
    clean = [h for h in hs if not (h.get("rug_coins") or h.get("is_blocked_dev"))]
    if clean:
        w("\nClean holders (no rug-dev coins)\n", "h2")
        for h in clean:
            w("%s  %s" % (h["wallet"], ("(%.2f%%)" % h["pct"]) if h.get("pct") is not None else ""), "mono", "dim")
            copy_btn(h["wallet"], "Copy wallet")
            btn("trusted_wallets", h["wallet"], "Trusted", "Trust", note="holder of " + tick)
            btn("flagged_wallets", h["wallet"], "Flagged", "Flag", note="holder of " + tick)
            w("\n")

    w("\nEvery check - what did and didn't happen\n", "h2")
    f = r.get("facts") or {}
    for k, label in FACT_ORDER:
        if k in f:
            v = f[k]
            w("%s\n" % label, "amber" if "⚠" in v else "green" if "✅" in v else "")
            w(v.strip() + "\n\n", "dim")
    for k, v in f.items():
        if k not in dict(FACT_ORDER):
            w("%s\n%s\n\n" % (k, v.strip()), "dim")
    if r.get("votes"):
        w("Model review votes\n", "h2")
        for v in r["votes"]:
            w("• %s: %s - %s\n" % (v[0], v[1] or "no answer", v[2] if len(v) > 2 else ""))
    w("Saved: %s\n" % path, "dim")
    root.mainloop()


if __name__ == "__main__":
    _pl = config.path("popup.log")                   # the window has no console: every start and any crash lands here
    with open(_pl, "a", encoding="utf-8") as _f:
        _f.write("%s  opening %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), " ".join(sys.argv[1:])))
    try:
        if sys.argv[1:] == ["--rules"]:
            rules_window()
        else:
            show(sys.argv[1])
    except Exception:
        import traceback
        with open(_pl, "a", encoding="utf-8") as _f:
            _f.write("%s  CRASHED:\n%s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), traceback.format_exc()))
