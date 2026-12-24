"""python -m rugproof                  the window (the watcher runs while it's open)
   python -m rugproof --check <mint>   run the tool check on one coin and print it (no wallet needed, nothing is sold)
   python -m rugproof --self-check     the "Check a coin" window: check any coin BEFORE you buy (no wallet needed)"""
import sys

if "--self-check" in sys.argv:
    from . import rules, self_check
    rules.apply()
    self_check.window()
elif "--check" in sys.argv:
    from . import council, rules, token_check
    rules.apply()
    mint = sys.argv[sys.argv.index("--check") + 1]
    c = rules.fix_check(token_check.check(mint) or {})
    if not c:
        sys.exit("not a token mint: %s" % mint)
    ok, txt = council.decide(mint, c, use_models=False, header="Tool check of %s %s:")
    print(txt)
else:
    from . import wallet
    wallet.window()
