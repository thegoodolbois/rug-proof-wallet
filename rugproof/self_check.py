"""🔎 Check a coin - BEFORE you buy it. Paste a coin address (or any text or link with one in it) and get the same
checks the app runs after a buy: the fast tool check, then the local model review if you turn it on.
Nothing is bought or sold, and no wallet or key is needed.

    python -m rugproof --self-check            the window on its own
    (or the "🔎 Check a coin" button in the main window)
"""
import re, threading

from . import config, council, rules, token_check

BG, CARD, FG, DIM, GREEN, RED, AMBER = "#15171c", "#1f2229", "#e9eaee", "#9aa0ab", "#3ecf8e", "#ff5c5c", "#f5b942"


B58 = set("123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz")


def run_check(text, use_models=False, say=print, stop=None):
    """-> (verdict, report text). verdict is 'ditch', 'ok' or 'error'.
    Same order and rules the app uses after a buy (wallet.check_token), minus the selling."""
    from . import wallet as W                      # only its read-only helpers; no key or wallet is used
    mint = token_check.find_ca(text) or (text or "").strip()
    if not (32 <= len(mint) <= 44 and set(mint) <= B58):
        return "error", "Paste a Solana coin address (or a link or message that has one)."
    rules.apply()
    say("Tool check running on %s ..." % mint)
    try:
        c = rules.fix_check(token_check.check(mint) or {})
    except Exception as e:
        return "error", "Couldn't read that coin: %s\nIs it a coin (token mint) address?" % e
    if not c:
        return "error", "That address isn't a Solana coin:\n%s" % mint
    name = c.get("name") or mint
    if rules.has("never_ditch", mint):
        return "ok", "%s is on your never-ditch list." % name
    if c.get("blocked"):
        return "ditch", "%s: the dev is on the blocklist%s." % (name, (" - " + c["reason"]) if c.get("reason") else "")
    extra = rules.extra_hard(c)
    if extra:
        return "ditch", "%s: %s" % (name, "; ".join(extra))
    ok, txt = council.decide(mint, c, use_models=False, header="🔎 Tool check of %s %s:")
    # the council's buy/skip line is a "good signs" score, not the sell verdict - label it so it can't confuse
    txt = re.sub(r"Decision: \S+ \S+ - ", "Good-signs score (not the sell verdict): ", txt)
    rec = W._last_council(mint)
    if rec.get("hard"):
        return "ditch", txt + "\n\nVERDICT: hard red flag - %s. The app would sell this right away." % "; ".join(rec["hard"])
    rg = rules.likely_ruggers(mint)
    if rg:
        return "ditch", txt + "\n\nVERDICT: %s. The app would sell this right away." % rg
    if not use_models:
        return "ok", txt + "\n\nVERDICT: no hard red flag in the tool check, so the app would keep it. " \
                           "(The model review is off - tick the box to run it too.)"
    say("No hard red flag. Asking the local models (this can take a few minutes) ...")
    ok2, txt2 = council.decide(mint, c, use_models=True, stop=stop, header="🧠 Model review of %s %s:")
    flags = [] if ok2 else W.red_flags(mint)
    if ok2 or not flags:
        return "ok", txt + "\n\n" + txt2 + "\n\nVERDICT: " + (
            "passed the tool check and the model review." if ok2 else
            "the models said skip, but the checks found no red flag - the app would keep it.")
    return "ditch", txt + "\n\n" + txt2 + "\n\nVERDICT: red flag - %s. The app would sell it." % "; ".join(flags)[:300]


def window(parent=None):
    import tkinter as tk
    from tkinter import scrolledtext
    w = tk.Toplevel(parent) if parent is not None else tk.Tk()
    w.title("🔎 Check a coin - Rug Proof Wallet")
    w.configure(bg=BG)
    w.geometry("760x560")
    tk.Label(w, text="🔎 Check a coin before you buy it", fg=FG, bg=BG,
             font=("Segoe UI", 14, "bold")).pack(anchor="w", padx=16, pady=(14, 2))
    tk.Label(w, text="Paste a coin address, or a link or message that has one. Nothing is bought or sold, "
                     "no wallet needed.", fg=DIM, bg=BG).pack(anchor="w", padx=16)
    row = tk.Frame(w, bg=BG)
    row.pack(fill="x", padx=16, pady=10)
    entry = tk.Entry(row, bg=CARD, fg=FG, insertbackground=FG, relief="flat", font=("Consolas", 11))
    entry.pack(side="left", fill="x", expand=True, ipady=6)
    models_v = tk.BooleanVar(value=bool(config.get("use_models")))
    btn = tk.Button(row, text="Check", bg=GREEN, fg="#111", relief="flat", padx=16, cursor="hand2")
    btn.pack(side="left", padx=(8, 0))
    tk.Checkbutton(w, text="Also ask the local models (slower, needs Ollama)", variable=models_v, bg=BG, fg=DIM,
                   selectcolor=CARD, activebackground=BG, activeforeground=FG).pack(anchor="w", padx=12)
    verdict = tk.Label(w, text="", bg=BG, fg=FG, font=("Segoe UI", 12, "bold"))
    verdict.pack(anchor="w", padx=16, pady=(8, 4))
    out = scrolledtext.ScrolledText(w, bg=CARD, fg=FG, relief="flat", wrap="word", font=("Consolas", 10))
    out.pack(fill="both", expand=True, padx=16, pady=(0, 14))
    busy = {"on": False}

    def show(text):
        out.delete("1.0", "end")
        out.insert("end", text)

    def go(_e=None):
        if busy["on"]:
            return
        busy["on"] = True
        btn.configure(state="disabled", text="Checking...")
        verdict.configure(text="Checking ...", fg=AMBER)
        show("")
        text, use_models = entry.get(), models_v.get()

        def work():
            try:
                v, rep = run_check(text, use_models, say=lambda m: w.after(0, show, m))
            except Exception as e:
                v, rep = "error", "The check failed: %s" % e
            look = {"ditch": ("❌ RUG - the app would sell this", RED), "ok": ("✅ No red flag found", GREEN),
                    "error": ("⚠ Couldn't check", AMBER)}[v]

            def done():
                verdict.configure(text=look[0], fg=look[1])
                show(rep)
                btn.configure(state="normal", text="Check")
                busy["on"] = False
            w.after(0, done)
        threading.Thread(target=work, daemon=True).start()

    btn.configure(command=go)
    entry.bind("<Return>", go)
    entry.focus_set()
    if parent is None:
        w.mainloop()
    return w


if __name__ == "__main__":
    window()
