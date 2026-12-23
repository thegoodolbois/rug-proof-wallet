"""Windows reopen at the size and place they were last left. Saved per window name in data/windows.json."""
import json, os

from . import config

F = config.path("windows.json")


def _load():
    try:
        return json.load(open(F, encoding="utf-8"))
    except Exception:
        return {}


def remember(win, name, default):
    """Opens `win` at its saved size/place (else `default`, e.g. "980x600") and saves it whenever it changes."""
    try:
        win.geometry(_load().get(name) or default)
    except Exception:
        win.geometry(default)
    state = {"last": None}

    def show():                                   # always open on screen and in front, never minimized
        try:
            win.deiconify()
            win.state("normal")
            win.lift()
            win.attributes("-topmost", True)
            win.after(500, lambda: win.attributes("-topmost", False))
            win.focus_force()
        except Exception:
            pass
    win.after(300, show)

    def save(_e=None):
        try:
            if win.state() != "normal":
                return
            g = win.geometry()
            if g != state["last"] and not g.startswith("1x1"):
                state["last"] = g
                d = _load()
                d[name] = g
                tmp = F + ".tmp"
                json.dump(d, open(tmp, "w", encoding="utf-8"))
                os.replace(tmp, F)
        except Exception:
            pass
    win.bind("<Configure>", lambda e: win.after(400, save) if e.widget is win else None)
