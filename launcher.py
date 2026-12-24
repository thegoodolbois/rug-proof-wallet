"""Entry point for the standalone .exe build (build_windows_exe.bat). Same as: python -m rugproof"""
import os, sys

if getattr(sys, "frozen", False):                    # the .exe keeps its data next to itself
    os.environ.setdefault("RUGPROOF_DATA", os.path.join(os.path.dirname(sys.executable), "data"))

if sys.argv[1:2] == ["-m"] and sys.argv[2:3] == ["rugproof.report"]:   # report windows the app opens
    sys.argv = [sys.argv[0]] + sys.argv[3:]
    from rugproof import report
    if sys.argv[1:] == ["--rules"]:
        report.rules_window()
    else:
        report.show(sys.argv[1])
elif "--self-check" in sys.argv:                    # "Check a coin" window, no wallet needed
    from rugproof import rules, self_check
    rules.apply()
    self_check.window()
else:
    from rugproof import wallet
    wallet.window()
