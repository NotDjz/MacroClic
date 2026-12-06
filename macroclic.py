"""MacroClic: repeat or hold a key / mouse button, toggled by another one.

The trigger works from anywhere, in game too, and the game never sees it.
"""

import atexit
import json
import math
import os
import random
import sys
import threading
import time
import tkinter as tk
import winreg
from pathlib import Path
from tkinter import font, ttk

import sv_ttk

import winput

APP = "MacroClic"
PRESS_TIME = 0.04          # how long a repeated press stays down (seconds)
MIN_INTERVAL, MAX_INTERVAL = 0.05, 3600
MAX_JITTER = 90            # percent; at 100 a wait could shrink to nothing
MAX_STEPS = 6              # scenario steps: fits a 1080p screen at 150 %
CONFIG = Path(os.environ.get("APPDATA", ".")) / APP / "config.json"

MOUSE_NAMES = {"left": "Left click", "right": "Right click",
               "middle": "Middle click", "x1": "Mouse button 4",
               "x2": "Mouse button 5"}


# ─── Inputs ───────────────────────────────────────────────────────────────────
# An input is a dict: {"id": "mouse:x1", "name": ...} or
# {"id": "key:65:0", "name": "A", "scan": 30, "ext": False}. The key id
# includes ext: Enter and numpad Enter share a VK code.

def key_id(vk, ext):
    return f"key:{vk}:{int(ext)}"


ESCAPE = key_id(0x1B, False)  # cancels a capture


def mouse_input(button):
    return {"id": "mouse:" + button, "name": MOUSE_NAMES[button]}


def key_input(vk, scan, ext):
    return {"id": key_id(vk, ext),
            "name": winput.key_name(vk, ext),
            "scan": scan, "ext": ext}


def renamed(inp):
    """Copy with the display name rebuilt: names on disk may be stale (older
    version, other keyboard layout) and aren't trusted."""
    kind, _, value = inp["id"].partition(":")
    if kind == "mouse":
        return mouse_input(value)
    return key_input(int(value.partition(":")[0]), inp["scan"], inp["ext"])


def vk_of(inp):
    kind, _, value = inp["id"].partition(":")
    return winput.MOUSE_VK[value] if kind == "mouse" else int(value.partition(":")[0])


def release_if_down(inp):
    """UP only if Windows sees it down: a stray right or side-button UP opens
    a context menu or navigates back in the window in front."""
    if winput.is_down(vk_of(inp)):
        send(inp, True)


def release_all():
    """What the open tab's macro sends: the tab that ran, since the tabs lock
    while running and the config is saved on every change."""
    inputs = ([step["input"] for step in cfg["steps"]] if cfg["advanced"]
              else [cfg["action"]])
    for inp in inputs:
        release_if_down(inp)


def send(inp, up):
    kind, _, value = inp["id"].partition(":")
    if kind == "mouse":
        winput.send_mouse(value, up)
    else:
        winput.send_key(inp["scan"], up, inp["ext"])


def valid(inp, role):
    """role = "trigger" | "action". Left click can't be the trigger: it would
    be swallowed system-wide, including clicks on this window."""
    if not (isinstance(inp, dict) and isinstance(inp.get("id"), str)):
        return False
    kind, _, value = inp["id"].partition(":")
    if kind == "mouse":
        return value in MOUSE_NAMES and not (role == "trigger" and value == "left")
    vk, ext = value.partition(":")[0], inp.get("ext")
    return (kind == "key" and vk.isdigit() and isinstance(ext, bool)
            and inp["id"] == key_id(vk, ext) and isinstance(inp.get("scan"), int))


def parse_number(value, low, high):
    """value clamped to low..high, or None if not a finite number. Typed
    text may use a decimal comma; True / False aren't numbers here."""
    if isinstance(value, bool):
        return None
    try:
        value = float(str(value).replace(",", "."))
    except ValueError:
        return None
    return min(high, max(low, value)) if math.isfinite(value) else None


def parse_interval(value):
    """Seconds between presses."""
    return parse_number(value, MIN_INTERVAL, MAX_INTERVAL)


def parse_jitter(value):
    """Whole percent for Anti-detection."""
    value = parse_number(value, 1, MAX_JITTER)
    return None if value is None else round(value)


def parse_steps(value):
    """Scenario steps from disk, names rebuilt, or None if anything is off."""
    if not (isinstance(value, list) and 1 <= len(value) <= MAX_STEPS):
        return None
    steps = []
    for step in value:
        if not (isinstance(step, dict) and valid(step.get("input"), "action")):
            return None
        wait = parse_interval(step.get("wait"))
        if wait is None:
            return None
        steps.append({"input": renamed(step["input"]), "wait": wait})
    return steps


# ─── Settings ─────────────────────────────────────────────────────────────────
cfg = {"trigger": mouse_input("x1"), "action": mouse_input("left"),
       "interval": 0.2, "hold": False, "random": False, "jitter": 50,
       # Advanced tab: one scenario, each step a brief press then a wait.
       "advanced": False,
       "steps": [{"input": key_input(0x20, 0x39, False), "wait": 0.5},
                 {"input": mouse_input("left"), "wait": 1.0}],
       "steps_random": False, "steps_jitter": 50}
steps_lock = threading.Lock()  # steps are replaced by the hook and Tk threads


def load_config():
    try:
        saved = json.loads(CONFIG.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    if not isinstance(saved, dict):
        return
    for k in ("trigger", "action"):
        if valid(saved.get(k), k):
            cfg[k] = renamed(saved[k])
    for k, parse in (("interval", parse_interval), ("jitter", parse_jitter),
                     ("steps_jitter", parse_jitter), ("steps", parse_steps)):
        if (value := parse(saved.get(k))) is not None:
            cfg[k] = value
    for k in ("hold", "random", "advanced", "steps_random"):
        if isinstance(saved.get(k), bool):
            cfg[k] = saved[k]


def edit_steps(change):
    """Replace cfg["steps"] with change(steps), never mutate it: the refresh
    diff relies on that, and the hook and Tk threads both edit it."""
    with steps_lock:
        cfg["steps"] = change(cfg["steps"])


def set_step(i, key, value):
    edit_steps(lambda s: s[:i] + [{**s[i], key: value}] + s[i + 1:])


def save_config():
    try:
        CONFIG.parent.mkdir(parents=True, exist_ok=True)
        CONFIG.write_text(json.dumps(cfg, indent=2), encoding="utf-8")
    except OSError:
        pass


# ─── Hooks ────────────────────────────────────────────────────────────────────
active = False
stopping = False
capture = None     # "trigger" | "action" | step index, waiting for a press
held = set()       # physical inputs currently down: tells auto-repeats apart
swallowed = set()  # ids whose DOWN we swallowed: swallow repeats and the UP
hook_error = None


def handle(inp_id, down, make):
    """Called for every physical key / button event. True = swallow it."""
    global active
    repeat = down and inp_id in held
    (held.add if down else held.discard)(inp_id)
    if inp_id in swallowed:
        if not down:
            swallowed.discard(inp_id)
        return True
    # Repeats of a key already down before capture / toggle must not count:
    # its DOWN reached the system, so its UP must too.
    if not down or repeat:
        return False
    if capture is not None:  # step 0 is a capture too
        if not take_capture(inp_id, make):
            return False
    elif inp_id == cfg["trigger"]["id"]:
        active = not active
    else:
        return False
    swallowed.add(inp_id)
    return True


def take_capture(inp_id, make):
    """A fresh press during capture: Escape cancels, a valid input is bound.
    False = not taken, let it through."""
    global capture
    if inp_id != ESCAPE:
        inp = make()
        if not valid(inp, "trigger" if capture == "trigger" else "action"):
            return False
        if isinstance(capture, int):
            if is_trigger(inp):
                return True  # swallowed, not bound: keep waiting
            set_step(capture, "input", inp)
        else:
            cfg[capture] = inp
    capture = None
    return True


def is_trigger(inp):
    """A step equal to the trigger is never sent: the game would get the
    trigger key. The trigger may still take a step's key later."""
    return inp["id"] == cfg["trigger"]["id"]


def on_mouse(button, down):
    inp = mouse_input(button)
    return handle(inp["id"], down, lambda: inp)


def on_key(vk, scan, ext, down):
    return handle(key_id(vk, ext), down,
                  lambda: key_input(vk, scan, ext))


def hook_thread():  # runs in _hooks
    global hook_error
    try:
        winput.run_hooks(on_mouse, on_key)
    except OSError as e:
        hook_error = str(e)


# ─── Press loop ───────────────────────────────────────────────────────────────
def wait_while_active(seconds):
    end = time.monotonic() + seconds
    while active and not stopping and time.monotonic() < end:
        time.sleep(0.01)


def next_gap(wait, rand, jitter):
    """The wait after a release, drawn within ±jitter % when Anti-detection
    (rand) is on: a perfectly regular rhythm is easy for anti-cheat to spot.
    jitter < 100, so it never goes below zero."""
    spread = jitter / 100 if rand else 0
    return wait * random.uniform(1 - spread, 1 + spread)


def press(inp, seconds):
    try:
        send(inp, False)
        wait_while_active(seconds)
    finally:
        send(inp, True)  # never leave it stuck down


def worker():
    while not stopping:
        if not active:
            time.sleep(0.02)
        elif cfg["advanced"]:
            for step in cfg["steps"]:  # snapshot: edits apply from the next round
                if not active or stopping:
                    break
                if not is_trigger(step["input"]):  # skipped, wait kept
                    press(step["input"], PRESS_TIME)
                wait_while_active(next_gap(step["wait"], cfg["steps_random"],
                                           cfg["steps_jitter"]))  # after the release
        else:
            # Snapshot: changing the action mid-run must still release the old one.
            press(cfg["action"], float("inf") if cfg["hold"] else PRESS_TIME)
            # interval is press to press
            wait_while_active(next_gap(cfg["interval"] - PRESS_TIME, cfg["random"],
                                       cfg["jitter"]))


_worker = threading.Thread(target=worker, daemon=True)
_hooks = threading.Thread(target=hook_thread, daemon=True)


def shutdown():
    global active, stopping
    active, stopping = False, True
    _worker.join(timeout=1.0)
    release_all()
    winput.stop_hooks()
    if _hooks.is_alive():
        _hooks.join(timeout=1.0)


# ─── Windows integration ──────────────────────────────────────────────────────
def system_theme():
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft"
                            r"\Windows\CurrentVersion\Themes\Personalize") as k:
            light = winreg.QueryValueEx(k, "AppsUseLightTheme")[0]
    except OSError:
        return "light"
    return "light" if light else "dark"


def resource(name):
    """Bundled file: next to the script, or in PyInstaller's temp dir."""
    return Path(getattr(sys, "_MEIPASS", Path(__file__).parent)) / name


# ─── Window ───────────────────────────────────────────────────────────────────
# sv-ttk's own background / text / accent, plus keycap shades.
PALETTE = {
    "dark":  {"bg": "#1c1c1c", "fg": "#fafafa", "dim": "#9d9d9d",
              "face": "#2d2d2d", "edge": "#454545", "lip": "#0f0f0f",
              "accent": "#57c8ff", "on_accent": "#1c1c1c", "error": "#ff99a4"},
    "light": {"bg": "#fafafa", "fg": "#1c1c1c", "dim": "#616161",
              "face": "#ffffff", "edge": "#c9c9c9", "lip": "#b4b4b4",
              "accent": "#005fb8", "on_accent": "#ffffff", "error": "#c42b1c"},
}


class Keycap(tk.Canvas):
    """An input drawn as a key. Click it, or focus it and press Space or
    Enter, to rebind it."""

    def __init__(self, parent, pal, scale, key_font, command, size=(250, 52)):
        self.pal, self.scale, self.font = pal, scale, key_font
        self.width, self.height = (round(n * scale) for n in size)
        super().__init__(parent, width=self.width, height=self.height,
                         bg=pal["bg"], highlightthickness=0, takefocus=1)
        self.command = command
        self.focused = False
        self.view = self.drawn = None
        for seq in ("<Button-1>", "<space>", "<Return>"):
            self.bind(seq, self._invoke)
        self.bind("<FocusIn>", lambda _: self._focus(True))
        self.bind("<FocusOut>", lambda _: self._focus(False))

    def _invoke(self, _):
        if self.view and self.view[2]:
            self.command()

    def _focus(self, focused):
        self.focused = focused
        self._draw()

    def stretch(self, width):
        self.width, self.drawn = width, None
        self.configure(width=width)
        self._draw()

    def show(self, text, capturing, enabled):
        self.view = (text, capturing, enabled)
        self._draw()

    def _round_rect(self, x1, y1, x2, y2, r, **kw):
        pts = (x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r, x2, y2 - r, x2, y2,
               x2 - r, y2, x1 + r, y2, x1, y2, x1, y2 - r, x1, y1 + r, x1, y1)
        self.create_polygon(pts, smooth=True, **kw)

    def _draw(self):
        if self.view is None or (self.view, self.focused) == self.drawn:
            return
        self.drawn = (self.view, self.focused)
        text, capturing, enabled = self.view
        self.configure(cursor="hand2" if enabled else "")
        p, s = self.pal, self.scale
        w, h = self.width - 1, self.height - 1
        lip, r = round(5 * s), round(9 * s)
        ring = capturing or self.focused
        self.delete("all")
        self._round_rect(0, lip, w, h, r, fill=p["lip"], outline=p["lip"])
        self._round_rect(0, 0, w, h - lip, r,
                         fill=p["accent"] if capturing else p["face"],
                         outline=p["accent"] if ring else p["edge"],
                         width=max(1, round(s * (2 if ring else 1))))
        color = (p["on_accent"] if capturing
                 else p["fg"] if enabled else p["dim"])
        self.create_text(w / 2, (h - lip) / 2, text=text, fill=color,
                         font=self._fit(text, w - 2 * round(8 * s)))

    def _fit(self, text, width):
        """The key font, smaller if the text would overflow the keycap."""
        family, size = self.font
        while size > 8 and font.Font(family=family, size=size).measure(text) > width:
            size -= 1
        return family, size


def start_capture(role):
    global capture
    if not active:  # the keycap's enabled look can lag by one refresh
        capture = role


def editable():
    """Steps can be added or removed: not mid-run, not while a capture holds
    a step index (buttons can lag by one refresh)."""
    return not active and capture is None


def add_step():
    if editable():
        edit_steps(lambda s: s + [s[-1]] if len(s) < MAX_STEPS else s)


def remove_step(i):
    if editable():
        edit_steps(lambda s: s[:i] + s[i + 1:] if len(s) > 1 else s)


def status():
    """(kind, text) for the band under the window."""
    trig = cfg["trigger"]["name"]
    if hook_error:
        return "error", f"Trigger unavailable: {hook_error}"
    if capture == "trigger":
        return "prompt", ("Press the key or mouse button that will start the "
                          "macro (not left click). Esc to cancel.")
    if capture == "action":
        return "prompt", ("Press the key or mouse button the macro should "
                          "send. Esc to cancel.")
    if capture is not None:
        return "prompt", (f"Press the key or mouse button for step "
                          f"{capture + 1} (not the trigger). Esc to cancel.")
    what = "Scenario" if cfg["advanced"] else "Macro"
    if active:
        return "running", f"{what} running. {trig} to stop."
    return "idle", f"{what} stopped. {trig} to start."


def pick_family(available, *families):
    return next((f for f in families if f in available), "Segoe UI")


def bind_number(var, parse, apply):
    def on_write(*_):
        value = parse(var.get())
        if value is not None:  # half-typed value: keep the previous one
            apply(value)
    var.trace_add("write", on_write)


def set_enabled(pal, enabled, widgets=(), labels=()):
    for widget in widgets:
        widget.state(["!disabled" if enabled else "disabled"])
    for label in labels:  # sv-ttk doesn't grey disabled labels
        label.configure(foreground=pal["fg"] if enabled else pal["dim"])


class Ui:
    """The window. refresh() polls the shared globals every 100 ms: Tk isn't
    thread-safe, so the hook thread never touches widgets."""

    def __init__(self, root):
        self.root = root
        theme = system_theme()
        sv_ttk.set_theme(theme)
        self.pal = PALETTE[theme]
        self.scale = root.winfo_fpixels("1i") / 96
        families = set(font.families())
        text_family = pick_family(families, "Segoe UI Variable Text")
        self.key_font = (pick_family(families, "Segoe UI Variable Display Semib",
                                     "Segoe UI Semibold"), 12)
        self.small = (text_family, 10)
        self.shown = {}  # last state pushed to each widget group

        body = ttk.Frame(root, padding=(22, 18, 22, 16))
        body.pack(fill="both")
        self.caption(body, "When I press", 0)
        self.trigger = self.keycap(body, lambda: start_capture("trigger"))
        self.trigger.pack(anchor="w")

        self.tabs = ttk.Notebook(body)
        self.tabs.pack(fill="x", pady=(18, 0))
        simple = ttk.Frame(self.tabs, padding=(14, 12))
        advanced = ttk.Frame(self.tabs, padding=(14, 12))
        self.tabs.add(simple, text="Simple")
        self.tabs.add(advanced, text="Advanced")
        self.tabs.select(int(cfg["advanced"]))
        self.tabs.bind("<<NotebookTabChanged>>", self.on_tab)
        self.build_simple(simple)
        self.build_advanced(advanced)

        root.update_idletasks()  # keycaps as wide as what's under them
        self.action.stretch(self.mode_row.winfo_reqwidth())
        width = self.tabs.winfo_reqwidth()
        self.trigger.stretch(width)
        self.band = tk.Label(root, anchor="w", justify="left", height=2,
                             padx=round(22 * self.scale), pady=round(6 * self.scale),
                             wraplength=width, font=(text_family, 10, "bold"))
        self.band.pack(fill="x")
        self.saved = dict(cfg)
        self.refresh()
        if theme == "dark":
            root.update_idletasks()
            winput.dark_title_bar(int(root.wm_frame(), 16))

    # ── building ──
    def caption(self, parent, text, top):
        ttk.Label(parent, text=text, font=self.small,
                  foreground=self.pal["dim"]).pack(anchor="w", pady=(top, 6))

    def keycap(self, parent, command, size=(250, 52)):
        return Keycap(parent, self.pal, self.scale, self.key_font, command, size)

    def label(self, parent, text, width=None, **pack):
        widget = ttk.Label(parent, text=text, font=self.small, width=width)
        widget.pack(side="left", **pack)
        return widget

    def seconds(self, parent, value, apply):
        """"<value> s" spinbox, applied as soon as it parses."""
        var = tk.StringVar(value=f"{value:.2f}")
        # sv-ttk sets this font on <<ThemeChanged>> only: step rows come later.
        spin = ttk.Spinbox(parent, from_=MIN_INTERVAL, to=MAX_INTERVAL,
                           increment=0.05, width=6, textvariable=var, format="%.2f",
                           font="SunValleyBodyFont")
        spin.pack(side="left", padx=6)
        bind_number(var, parse_interval, apply)
        return spin, self.label(parent, "s")

    def jitter_row(self, parent, rand_key, jitter_key):
        """Anti-detection checkbox and ±% spinbox, bound to the given cfg keys."""
        row = ttk.Frame(parent)
        row.pack(anchor="w", pady=(12, 0))
        rand = tk.BooleanVar(value=cfg[rand_key])
        check = ttk.Checkbutton(row, text="Anti-detection", variable=rand,
                                command=lambda: cfg.update({rand_key: rand.get()}))
        check.pack(side="left")
        plus = self.label(row, "±", padx=(14, 0))
        var = tk.StringVar(value=str(cfg[jitter_key]))
        spin = ttk.Spinbox(row, from_=5, to=MAX_JITTER, increment=5, width=4,
                           textvariable=var)
        spin.pack(side="left", padx=6)
        bind_number(var, parse_jitter, lambda v: cfg.update({jitter_key: v}))
        return check, spin, (plus, self.label(row, "%"))

    def build_simple(self, tab):
        self.caption(tab, "the macro sends", 0)
        self.action = self.keycap(tab, lambda: start_capture("action"))
        self.action.pack(anchor="w")
        self.mode_row = row = ttk.Frame(tab)
        row.pack(anchor="w", pady=(18, 0))
        hold = tk.BooleanVar(value=cfg["hold"])
        self.modes = []
        for text, value, gap in (("Repeat", False, 4), ("Hold", True, 14)):
            mode = ttk.Radiobutton(row, text=text, value=value, variable=hold,
                                   style="Toggle.TButton", width=9,
                                   command=lambda: cfg.update(hold=hold.get()))
            mode.pack(side="left", padx=(0, gap))
            self.modes.append(mode)
        every = self.label(row, "every")
        spin, unit = self.seconds(row, cfg["interval"],
                                  lambda v: cfg.update(interval=v))
        self.interval = (spin, every, unit)
        self.jitter = self.jitter_row(tab, "random", "jitter")

    def build_advanced(self, tab):
        self.caption(tab, "the macro sends, in order, then starts over", 0)
        self.rows = ttk.Frame(tab)
        self.rows.pack(anchor="w")
        self.build_steps()  # now, so the window is measured with them
        self.add = ttk.Button(tab, text="+ Add step",
                              command=lambda: self.edit(add_step))
        self.add.pack(anchor="w", pady=(4, 0))
        self.steps_jitter = self.jitter_row(tab, "steps_random", "steps_jitter")

    def build_steps(self):
        """Rows rebuilt when the step count changes: indexes shift."""
        for child in self.rows.winfo_children():
            child.destroy()
        self.steps = [self.step_row(i, step) for i, step in enumerate(cfg["steps"])]

    def step_row(self, i, step):
        row = ttk.Frame(self.rows)
        row.pack(anchor="w", pady=(0, 8))
        self.label(row, f"{i + 1}.", width=2, padx=(0, 4))
        cap = self.keycap(row, lambda: start_capture(i), (160, 40))
        cap.pack(side="left")
        self.label(row, "then wait", padx=(12, 0))
        spin, _ = self.seconds(row, step["wait"], lambda v: set_step(i, "wait", v))
        remove = ttk.Button(row, text="✕", width=2,
                            command=lambda: self.edit(remove_step, i))
        remove.pack(side="left", padx=(10, 0))
        return cap, spin, remove

    def edit(self, change, *args):
        """Add or remove, then rebuild right away: a row left until the next
        refresh would point at the wrong step, or past the end."""
        change(*args)
        if len(cfg["steps"]) != len(self.steps):
            self.build_steps()
            self.refresh_advanced()

    def on_tab(self, _):
        # The tab lock shows up to one refresh late: refuse the switch here.
        if active:
            self.tabs.select(int(cfg["advanced"]))
        else:
            cfg["advanced"] = self.tabs.index("current") == 1

    # ── refreshing ──
    def changed(self, group, state):
        """True once per new state: Tk repaints on every configure, even
        with the same values."""
        if self.shown.get(group) == state:
            return False
        self.shown[group] = state
        return True

    def refresh(self):
        if cfg != self.saved:  # save right away: survives logoff or a kill
            self.saved = dict(cfg)
            save_config()
        self.root.after(100, self.refresh)
        self.trigger.show(*self.cap_view("trigger", cfg["trigger"]["name"]))
        kind, text = status()
        if self.changed("band", (kind, text)):
            p = self.pal
            bg, fg = {"error": (p["face"], p["error"]), "prompt": (p["face"], p["fg"]),
                      "running": (p["accent"], p["on_accent"]),
                      "idle": (p["face"], p["dim"])}[kind]
            self.band.configure(text=text, bg=bg, fg=fg)
        if self.changed("tabs", active):
            # Switching mode mid-run would never release a held input.
            current = self.tabs.index("current")
            for i in range(2):
                self.tabs.tab(i, state="disabled" if active and i != current else "normal")
        self.refresh_simple()
        self.refresh_advanced()

    def cap_view(self, role, name, prompt="Press a key or button…"):
        if capture == role:
            return prompt, True, not active
        return name, False, not active

    def refresh_simple(self):
        self.action.show(*self.cap_view("action", cfg["action"]["name"]))
        off = active or cfg["hold"]
        if self.changed("simple", (active, off, cfg["random"])):
            spin, every, unit = self.interval
            check, jitter, labels = self.jitter
            set_enabled(self.pal, not active, self.modes)
            set_enabled(self.pal, not off, (spin, check), (every, unit))
            set_enabled(self.pal, not (off or not cfg["random"]), (jitter,), labels)

    def refresh_advanced(self):
        steps = cfg["steps"]
        if len(steps) != len(self.steps):  # loaded or changed elsewhere
            self.build_steps()
        for i, (cap, _, _) in enumerate(self.steps):
            inp = steps[i]["input"]
            name = inp["name"] + (" (skipped)" if is_trigger(inp) else "")
            cap.show(*self.cap_view(i, name, "Key or button…"))
        free = editable()
        if self.changed("advanced", (active, free, len(steps), cfg["steps_random"])):
            for _, spin, remove in self.steps:
                set_enabled(self.pal, not active, (spin,))
                set_enabled(self.pal, free and len(steps) > 1, (remove,))
            set_enabled(self.pal, free and len(steps) < MAX_STEPS, (self.add,))
            check, jitter, labels = self.steps_jitter
            set_enabled(self.pal, not active, (check,))
            set_enabled(self.pal, not active and cfg["steps_random"], (jitter,), labels)


def main():
    # Two instances would toggle on the same trigger and cancel each other.
    if not winput.single_instance("MacroClic.SingleInstance", "TkTopLevel", APP):
        return
    load_config()
    # Clean up after a previous run killed mid-press (Task Manager, crash).
    winput.release_stuck_mouse()
    release_all()
    winput.enable_dpi_awareness()

    _hooks.start()
    _worker.start()
    atexit.register(shutdown)

    root = tk.Tk()
    root.withdraw()  # show once styled: no flash of the default look
    root.title(APP)
    root.resizable(False, False)
    root.iconbitmap(default=resource("macroclic.ico"))
    Ui(root)

    def close():
        shutdown()
        save_config()
        root.destroy()

    root.protocol("WM_DELETE_WINDOW", close)
    root.deiconify()
    root.mainloop()


if __name__ == "__main__":
    main()
