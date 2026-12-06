"""Checks the hook decision logic without touching real input: python test_macroclic.py"""

import macroclic as m

m.cfg["trigger"] = m.key_input(0x75, 0x40, False)  # F6
never = lambda: None

# Trigger toggles on DOWN only, auto-repeat DOWNs don't flicker, both swallowed.
assert m.handle("key:117:0", True, never) and m.active
assert m.handle("key:117:0", True, never) and m.active
assert m.handle("key:117:0", False, never) and m.active
assert m.handle("key:117:0", True, never) and not m.active
m.handle("key:117:0", False, never)

# Other inputs pass through.
assert not m.handle("key:65:0", True, never)
assert not m.handle("mouse:left", True, never)

# Capture takes the next DOWN and swallows its UP; left click can't be a trigger.
m.cfg["steps"] = [{"input": m.key_input(0x20, 0x39, False), "wait": 0.5}]  # no left click
m.handle("mouse:left", False, never)
m.capture = "trigger"
assert not m.handle("mouse:left", True, lambda: m.mouse_input("left"))
assert m.capture == "trigger"
m.handle("mouse:left", False, never)
assert m.handle("mouse:x2", True, lambda: m.mouse_input("x2"))
assert m.capture is None and m.cfg["trigger"]["id"] == "mouse:x2"
assert m.handle("mouse:x2", False, never) and not m.active
assert not m.handle("mouse:left", False, never)  # its DOWN wasn't swallowed
assert m.handle("mouse:x2", True, never) and m.active

# Escape cancels a capture and is swallowed.
m.capture = "action"
assert m.handle(m.ESCAPE, True, never) and m.capture is None
assert m.handle(m.ESCAPE, False, never)

# A key already held when capture starts: its repeats are not captured.
m.handle("key:32:0", True, never)
m.capture = "trigger"
assert not m.handle("key:32:0", True, never) and m.capture == "trigger"
assert not m.handle("key:32:0", False, never)
m.capture = None

# Enter and numpad Enter are different inputs.
assert m.key_input(13, 0x1C, False)["id"] != m.key_input(13, 0x1C, True)["id"]

# Config validation.
assert m.valid(m.mouse_input("left"), "action")
assert not m.valid(m.mouse_input("left"), "trigger")
assert m.valid({"id": "key:65:0", "name": "A", "scan": 30, "ext": False}, "trigger")
assert not m.valid({"id": "key:65", "name": "A", "scan": 30, "ext": False}, "trigger")
assert not m.valid({"id": "key:65:1", "name": "A", "scan": 30, "ext": False}, "trigger")
assert not m.valid({"id": "mouse:nope"}, "action")
assert not m.valid({"id": "key:65"}, "action")
assert not m.valid(None, "action") and not m.valid({"id": 3}, "action")

# Names are rebuilt in English, whatever the saved file says.
assert m.renamed({"id": "mouse:x1", "name": "Bouton souris 4"})["name"] == "Mouse button 4"
assert m.renamed({"id": "key:13:1", "scan": 0x1C, "ext": True})["name"] == "Num Enter"
assert m.key_input(0x75, 0x40, False)["name"] == "F6"
assert m.key_input(0x41, 0x10, False)["name"] == "A"

# Interval parsing.
assert m.parse_interval("0.5") == 0.5 and m.parse_interval("0") == m.MIN_INTERVAL
assert m.parse_interval("inf") is None and m.parse_interval("nan") is None
assert m.parse_interval("abc") is None and m.parse_interval(None) is None
assert m.parse_interval(True) is None and m.parse_interval("0,5") == 0.5

# Anti-detection percent.
assert m.parse_jitter("50") == 50 and m.parse_jitter("12.6") == 13
assert m.parse_jitter("0") == 1 and m.parse_jitter("500") == m.MAX_JITTER
assert m.parse_jitter("inf") is None and m.parse_jitter("abc") is None

# Anti-detection spreads each wait evenly, never below zero.
gap = 0.96
assert m.next_gap(gap, False, 50) == gap
waits = [m.next_gap(gap, True, 50) for _ in range(1000)]
assert all(gap * 0.5 <= w <= gap * 1.5 for w in waits)
assert min(waits) < gap * 0.6 and max(waits) > gap * 1.4
assert min(m.next_gap(0.01, True, m.MAX_JITTER) for _ in range(1000)) > 0

# Scenario steps from disk: 1..MAX_STEPS valid actions with a number wait.
space, left, a = m.key_input(0x20, 0x39, False), m.mouse_input("left"), m.key_input(0x41, 0x1E, False)
good = [{"input": {**space, "name": "Espace"}, "wait": "0,5"}, {"input": left, "wait": 99999}]
assert m.parse_steps(good) == [{"input": space, "wait": 0.5},
                               {"input": left, "wait": m.MAX_INTERVAL}]
assert m.parse_steps([good[0]] * m.MAX_STEPS) is not None
assert m.parse_steps([good[0]] * (m.MAX_STEPS + 1)) is None
assert m.parse_steps([]) is None and m.parse_steps(None) is None
assert m.parse_steps({"input": space, "wait": 1}) is None and m.parse_steps(["x"]) is None
assert m.parse_steps([{"input": {"id": "mouse:nope"}, "wait": 1}]) is None
assert m.parse_steps([{"input": space, "wait": "abc"}]) is None
assert m.parse_steps([{"input": space}]) is None

# load_config keeps valid scenario settings, ignores broken ones.
import json, tempfile
from pathlib import Path
saved_path, saved_cfg = m.CONFIG, dict(m.cfg)
with tempfile.TemporaryDirectory() as tmp:
    m.CONFIG = Path(tmp) / "config.json"
    m.CONFIG.write_text(json.dumps({"advanced": True, "steps": good, "steps_random": True,
                                    "steps_jitter": "30"}), encoding="utf-8")
    m.load_config()
    assert m.cfg["advanced"] and m.cfg["steps_random"] and m.cfg["steps_jitter"] == 30
    assert m.cfg["steps"][0] == {"input": space, "wait": 0.5}
    m.CONFIG.write_text(json.dumps({"advanced": 1, "steps": [], "steps_jitter": "x"}),
                        encoding="utf-8")
    m.cfg.update(saved_cfg)
    m.load_config()
    assert m.cfg == saved_cfg
    for broken in ("[1]", "{not json"):
        m.CONFIG.write_text(broken, encoding="utf-8")
        m.load_config()
        assert m.cfg == saved_cfg
    m.CONFIG.unlink()
    m.load_config()
    assert m.cfg == saved_cfg
m.CONFIG = saved_path

# Waits end early when the macro stops, else after the time asked.
import time
m.active, m.stopping = False, False
start = time.monotonic()
m.wait_while_active(5)
assert time.monotonic() - start < 0.1
m.active = True
start = time.monotonic()
m.wait_while_active(0.05)
assert 0.05 <= time.monotonic() - start < 0.5
m.active = False

# Capturing a step replaces that step's input (left click allowed), swallows
# the UP, and replaces the list instead of mutating it.
m.cfg["steps"] = before = [{"input": space, "wait": 0.5}, {"input": left, "wait": 1.0}]
m.handle("key:65:0", False, never)  # still down from "Other inputs pass through"
m.capture = 1
assert m.handle("key:65:0", True, lambda: a)
assert m.capture is None and m.cfg["steps"] == [before[0], {"input": a, "wait": 1.0}]
assert before[1]["input"] is left
assert m.handle("key:65:0", False, never)
m.capture = 0
assert m.handle("mouse:left", True, lambda: left) and m.cfg["steps"][0]["input"] is left
assert m.handle("mouse:left", False, never)

# A step can't take the trigger: the press is swallowed (a stray side button
# would navigate back) and the capture keeps waiting.
m.cfg["trigger"] = f6 = m.key_input(0x75, 0x40, False)
m.capture = 1
assert m.handle(f6["id"], True, lambda: f6) and m.capture == 1
assert m.handle(f6["id"], False, never) and m.cfg["steps"][1]["input"] is a
m.capture = "action"  # the Simple action isn't concerned
assert m.handle(f6["id"], True, lambda: f6) and m.cfg["action"] is f6
assert m.handle(f6["id"], False, never)
# The trigger may take a step's key, so Simple users keep every key: the
# worker then skips that step (below).
m.capture = "trigger"
assert m.handle("key:65:0", True, lambda: a) and m.cfg["trigger"] is a
assert m.handle("key:65:0", False, never)
m.capture, m.cfg["trigger"] = None, f6


def run_worker(stop_after):
    """Run the press loop with send and waits recorded instead of performed."""
    sent, waits = [], []

    def fake_wait(seconds):
        waits.append(seconds)
        if len(waits) == stop_after:
            m.active = False  # trigger pressed again

    def fake_sleep(_):  # idle: now shut down
        m.stopping = True

    real = m.send, m.wait_while_active, m.time.sleep
    m.send = lambda inp, up: sent.append((inp["id"], up))
    m.wait_while_active, m.time.sleep = fake_wait, fake_sleep
    m.active, m.stopping = True, False
    try:
        m.worker()
    finally:
        m.send, m.wait_while_active, m.time.sleep = real
        m.stopping = False
    return sent, waits


# The scenario presses each step in order, waits its own gap, then loops.
P = m.PRESS_TIME
m.cfg.update(advanced=True, steps_random=False,
             steps=[{"input": space, "wait": 0.5}, {"input": a, "wait": 1.0}])
sent, waits = run_worker(6)
assert sent == [(space["id"], False), (space["id"], True), (a["id"], False), (a["id"], True),
                (space["id"], False), (space["id"], True)]
assert waits == [P, 0.5, P, 1.0, P, 0.5]
# Stopped mid-scenario: no further step is pressed.
assert run_worker(2)[0] == [(space["id"], False), (space["id"], True)]
# A step equal to the trigger is never sent; its wait is kept, so a scenario
# made only of skipped steps can't spin.
m.cfg["trigger"] = a
sent, waits = run_worker(5)
assert sent == [(space["id"], False), (space["id"], True)] * 2
assert waits == [P, 0.5, 1.0, P, 0.5]
m.cfg["trigger"] = f6
# Its own anti-detection, independent of the Simple tab's.
m.cfg.update(random=False, steps_random=True, steps_jitter=50)
assert len(set(run_worker(40)[1][1::4])) > 1
m.cfg.update(random=True, steps_random=False)
assert set(run_worker(40)[1][1::4]) == {0.5}
# Simple tab: the single action at its interval.
m.cfg.update(advanced=False, action=left, hold=False, interval=1.0, random=False)
sent, waits = run_worker(4)
assert sent == [(left["id"], False), (left["id"], True)] * 2 and waits == [P, 1.0 - P] * 2
m.cfg["hold"] = True
sent, waits = run_worker(1)
assert sent == [(left["id"], False), (left["id"], True)] and waits == [float("inf"), 1.0 - P]
m.cfg["hold"] = False

# Only what the open tab's macro sends is released: a stray UP of an input
# the user holds (right, side buttons) opens menus or navigates back.
released = []
real_release, m.release_if_down = m.release_if_down, lambda inp: released.append(inp["id"])
m.release_all()
m.cfg["advanced"] = True
m.release_all()
m.release_if_down = real_release
assert released == [left["id"], space["id"], a["id"]]

# Add copies the last step, up to MAX_STEPS; remove keeps at least one.
# Both are refused while running or capturing (a capture holds an index).
m.active, m.capture = False, None
m.cfg["steps"] = [{"input": space, "wait": 0.5}]
m.remove_step(0)
assert len(m.cfg["steps"]) == 1
for _ in range(m.MAX_STEPS + 2):
    m.add_step()
assert len(m.cfg["steps"]) == m.MAX_STEPS and m.cfg["steps"][-1] == {"input": space, "wait": 0.5}
m.set_step(1, "input", a)
m.remove_step(0)
m.cfg["steps"] = m.cfg["steps"][:-2] + [{"input": left, "wait": 2.0}]
m.add_step()
assert m.cfg["steps"][-1] == {"input": left, "wait": 2.0}
assert len(m.cfg["steps"]) == m.MAX_STEPS - 1 and m.cfg["steps"][0]["input"] is a
for blocked in ({"active": True}, {"capture": 0}):
    vars(m).update(blocked)
    m.add_step()
    m.remove_step(0)
    assert len(m.cfg["steps"]) == m.MAX_STEPS - 1
    m.active, m.capture = False, None

# Status band text.
m.cfg.update(trigger=m.mouse_input("x1"), advanced=False)
assert m.status() == ("idle", "Macro stopped. Mouse button 4 to start.")
m.active = True
assert m.status() == ("running", "Macro running. Mouse button 4 to stop.")
m.cfg["advanced"] = True
assert m.status() == ("running", "Scenario running. Mouse button 4 to stop.")
m.active, m.capture = False, 2
assert m.status() == ("prompt", "Press the key or mouse button for step 3 (not the "
                                "trigger). Esc to cancel.")
m.capture = "action"
assert m.status()[0] == "prompt" and "should send" in m.status()[1]
m.capture, m.hook_error = None, "access denied"
assert m.status() == ("error", "Trigger unavailable: access denied")
m.hook_error = None

# The window, hidden: refresh() reflects the shared state in the widgets.
import tkinter as tk
with tempfile.TemporaryDirectory() as tmp:
    m.CONFIG = Path(tmp) / "config.json"
    m.cfg.update(advanced=True, hold=False, random=False, steps_random=False,
                 steps=[{"input": space, "wait": 0.5}])
    root = tk.Tk()
    root.withdraw()
    ui = m.Ui(root)
    disabled = lambda w: w.instate(["disabled"])
    assert ui.tabs.index("current") == 1 and len(ui.steps) == 1
    root.update_idletasks()
    assert ui.trigger.width == ui.tabs.winfo_reqwidth()
    assert ui.steps[0][0].height == round(40 * ui.scale) < ui.trigger.height
    assert disabled(ui.steps[0][2]) and not disabled(ui.add)  # 1 step: can't remove
    assert disabled(ui.steps_jitter[1])  # Anti-detection off: no ±%
    m.cfg["trigger"] = space
    ui.refresh()
    assert ui.steps[0][0].view == ("Space (skipped)", False, True)
    # A long label shrinks to fit its keycap instead of overflowing it.
    x2 = m.mouse_input("x2")
    m.cfg.update(trigger=x2, steps=[{"input": x2, "wait": 0.5}])
    ui.refresh()
    cap = ui.steps[0][0]
    drawn = m.font.Font(font=cap.itemcget(cap.find_all()[-1], "font"))
    assert drawn.measure("Mouse button 5 (skipped)") <= cap.width - 2 * round(8 * ui.scale)
    assert 9 <= drawn.actual("size") < ui.key_font[1]  # still readable
    m.cfg.update(trigger=m.mouse_input("x1"), steps=[{"input": space, "wait": 0.5}])
    ui.refresh()
    ui.add.invoke()
    assert len(ui.steps) == 2  # before any refresh
    ui.add.invoke()
    m.cfg["steps_random"] = True
    ui.refresh()
    ui.steps[2][2].invoke()
    assert len(ui.steps) == len(m.cfg["steps"]) == 2
    assert not disabled(ui.steps[0][2])
    assert not disabled(ui.steps_jitter[1])
    m.capture = 1
    ui.refresh()
    assert ui.steps[1][0].view == ("Key or button…", True, True) and disabled(ui.add)
    assert ui.band.cget("text").startswith("Press the key or mouse button for step 2")
    m.capture, m.active = None, True
    ui.refresh()
    assert ui.tabs.tab(0, "state") == "disabled" and ui.tabs.tab(1, "state") == "normal"
    assert disabled(ui.add) and disabled(ui.steps[1][2]) and disabled(ui.steps_jitter[0])
    assert disabled(ui.steps[1][1])  # waits locked too
    assert ui.steps[0][0].view == ("Space", False, False)
    assert ui.band.cget("bg") == ui.pal["accent"]
    ui.tabs.tab(0, state="normal")  # as just after the trigger, before a refresh
    ui.tabs.select(0)
    root.update()
    assert ui.tabs.index("current") == 1 and m.cfg["advanced"] is True
    ui.shown.pop("tabs")
    for _ in range(m.MAX_STEPS):
        m.active = False
        m.add_step()
    ui.refresh()
    assert ui.tabs.tab(0, "state") == "normal" and disabled(ui.add)
    assert len(ui.steps) == m.MAX_STEPS
    # Fits a 1080p screen at 150 %: 720 logical px, minus taskbar and title bar.
    # shortcut: measured with Windows 11 fonts; CI's Windows Server image lacks
    # them, so the check only runs where they exist.
    root.update_idletasks()
    if "Segoe UI Variable Text" in m.font.families():
        assert root.winfo_reqheight() / ui.scale <= 720 - 48 - 31
    # Simple tab: Hold has no interval or jitter; mode buttons lock while running.
    ui.tabs.select(0)
    root.update()
    assert m.cfg["advanced"] is False
    m.cfg.update(hold=True, random=True)
    ui.refresh()
    spin, every, unit = ui.interval
    assert disabled(spin) and disabled(ui.jitter[1]) and not disabled(ui.modes[0])
    assert str(every.cget("foreground")) == ui.pal["dim"]
    m.cfg["hold"], m.active = False, True
    ui.refresh()
    assert disabled(ui.modes[0]) and disabled(spin)
    m.active = False
    ui.refresh()
    assert not disabled(spin) and not disabled(ui.jitter[1])
    m.cfg["random"] = False
    ui.refresh()
    assert not disabled(spin) and disabled(ui.jitter[1])
    root.destroy()
    assert m.parse_steps(json.loads(m.CONFIG.read_text(encoding="utf-8"))["steps"])
m.CONFIG = saved_path

print("ok")
