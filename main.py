"""Conductor: beat patterns with a moving point (live plugin, standard library only)."""
import array
import json
import math
import os
import sys
import threading
import time
import wave

try:
    import winsound
except ImportError:  # not on Windows: runs silently, for testing
    winsound = None

RATE = 44100
BPM_MIN, BPM_MAX = 30, 220
# Conductor's view, right hand, x and y from 0 to 1, traced from the usual textbook diagrams.
# One entry per beat: where it lands, then the Bezier pieces (control, control, end) leading to
# the next beat. The last piece of every figure is the straight downstroke from the top into 1.
PATTERNS = {
    2: [((.57, .91), [((.70, .93), (.82, .80), (.87, .70)), ((.83, .76), (.76, .79), (.68, .80))]),
        ((.68, .80), [((.54, .72), (.32, .40), (.27, .02)), ((.27, .50), (.30, .91), (.57, .91))])],
    3: [((.21, .91), [((.14, .93), (.04, .89), (.07, .82)), ((.12, .72), (.30, .72), (.45, .82)),
                      ((.57, .90), (.66, .93), (.75, .91))]),
        ((.75, .91), [((.86, .90), (.96, .74), (.92, .66)), ((.88, .73), (.82, .76), (.75, .76))]),
        ((.75, .76), [((.58, .68), (.30, .36), (.24, .02)), ((.22, .30), (.21, .60), (.21, .91))])],
    4: [((.45, .91), [((.42, .77), (.18, .77), (.11, .93))]),
        ((.11, .93), [((.02, .99), (-.03, .84), (.11, .83)), ((.36, .79), (.62, 1.03), (.84, .91))]),
        ((.84, .91), [((.92, .89), (.99, .82), (.96, .76)), ((.93, .80), (.90, .82), (.85, .82))]),
        ((.85, .82), [((.70, .74), (.50, .42), (.45, .02)), ((.45, .30), (.45, .60), (.45, .91))])],
    6: [((.44, .91), [((.40, .80), (.30, .80), (.26, .91))]),
        ((.26, .91), [((.22, .80), (.10, .80), (.07, .91))]),
        ((.07, .91), [((.00, .97), (-.03, .80), (.13, .78)), ((.28, .74), (.52, .79), (.61, .91))]),
        ((.61, .91), [((.65, .80), (.80, .80), (.85, .91))]),
        ((.85, .91), [((.92, .92), (.99, .86), (.97, .80)), ((.94, .83), (.91, .85), (.88, .84))]),
        ((.88, .84), [((.74, .76), (.48, .42), (.43, .02)), ((.43, .30), (.44, .60), (.44, .91))])],
}
BEATS = list(PATTERNS)
FRAME = 1 / 30

DATA = os.environ.get("FENN_DATA_DIR") or os.path.join(os.path.dirname(os.path.abspath(__file__)), ".data")
os.makedirs(DATA, exist_ok=True)
SETTINGS = os.path.join(DATA, "settings.json")
WAV = os.path.join(DATA, "click.wav")

cfg = {"bpm": 80, "beats": 4, "click": True, "volume": 0.6, "front": False}
lock = threading.RLock()
wake = threading.Event()
running = False
started = 0.0
tile_size = "large"
page_open = False
prep_timer = None
accent = os.environ.get("FENN_ACCENT", "#8EC5E8")
dark = os.environ.get("FENN_THEME", "dark") == "dark"


def clamp(v, lo, hi):
    return max(lo, min(hi, v))


def load():
    try:
        with open(SETTINGS, encoding="utf-8") as f:
            saved = json.load(f)
        cfg["bpm"] = int(clamp(int(saved["bpm"]), BPM_MIN, BPM_MAX))
        cfg["beats"] = saved["beats"] if saved["beats"] in PATTERNS else 4
        cfg["click"] = bool(saved["click"])
        cfg["volume"] = clamp(float(saved["volume"]), 0.0, 1.0)
        cfg["front"] = bool(saved["front"])
    except (OSError, ValueError, KeyError, TypeError):
        pass


def save():
    with open(SETTINGS + ".tmp", "w", encoding="utf-8") as f:
        json.dump(cfg, f)
    os.replace(SETTINGS + ".tmp", SETTINGS)


def send(msg):
    with lock:
        sys.stdout.write(json.dumps(msg) + "\n")
        sys.stdout.flush()


def click(freq, gain):
    return array.array("h", (
        int(32767 * gain * math.sin(2 * math.pi * freq * i / RATE)
            * math.exp(-i / (RATE * 0.006)) * min(1.0, i / 40))
        for i in range(int(RATE * 0.03))))


def render():
    """About a minute of whole bars, looped by Windows so the spacing stays exact."""
    beats, spb = cfg["beats"], RATE * 60 / cfg["bpm"]
    total = max(1, round(cfg["bpm"] / beats)) * beats
    out = array.array("h", bytes(2 * round(total * spb)))
    high, mid = click(1760, cfg["volume"]), click(1175, cfg["volume"] * 0.7)
    for i in range(total):
        sound = mid if i % beats else high
        start = round(i * spb)
        out[start:start + len(sound)] = sound
    return out


def stop_audio():
    if winsound:
        winsound.PlaySound(None, 0)


def start_audio():
    stop_audio()
    if not cfg["click"]:
        return
    samples = render()
    if sys.byteorder == "big":
        samples.byteswap()
    with wave.open(WAV, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(samples.tobytes())
    if winsound:
        winsound.PlaySound(WAV, winsound.SND_FILENAME | winsound.SND_ASYNC
                           | winsound.SND_LOOP | winsound.SND_NODEFAULT)


# ---- drawing --------------------------------------------------------------

def curves(x, y, w, h):
    """The figure in canvas coordinates: for each beat a list of Bezier curves to the next one."""
    def place(p):
        return (x + (1 - p[0] if cfg["front"] else p[0]) * w, y + p[1] * h)

    figure = []
    for start, pieces in PATTERNS[cfg["beats"]]:
        at, chain = place(start), []
        for c1, c2, end in pieces:
            chain.append((at, place(c1), place(c2), place(end)))
            at = chain[-1][3]
        figure.append(chain)
    return figure


def points(x, y, w, h):
    return [chain[0][0] for chain in curves(x, y, w, h)]


def bezier(curve, s):
    a, b, c, d = curve
    t = 1 - s
    return tuple(t * t * t * a[k] + 3 * t * t * s * b[k] + 3 * t * s * s * c[k] + s * s * s * d[k]
                 for k in (0, 1))


def path(chain, steps=12):
    """Points along a chain of curves."""
    return [chain[0][0]] + [bezier(c, k / steps) for c in chain for k in range(1, steps + 1)]


def part_of(pts, fraction):
    """The stretch of a line up to this fraction of its length."""
    lengths = [math.dist(p, q) for p, q in zip(pts, pts[1:])]
    left, out = sum(lengths) * fraction, [pts[0]]
    for (p, q), length in zip(zip(pts, pts[1:]), lengths):
        if length >= left:
            t = left / length if length else 0.0
            return out + [(p[0] + (q[0] - p[0]) * t, p[1] + (q[1] - p[1]) * t)]
        out.append(q)
        left -= length
    return out


def state(elapsed):
    """(beat we are leaving, how far to the next one 0..1). Before the first beat
    elapsed is negative: the hand is on its way down from the top."""
    count, u = divmod(elapsed * cfg["bpm"] / 60, 1)
    return int(count) % cfg["beats"], u


def ease(i, u):
    if i == cfg["beats"] - 1:  # lifts, then falls into beat 1
        return u ** 1.4
    return u + 0.5 * math.sin(2 * math.pi * u) / (2 * math.pi)  # quick off, float, quick in


def way(figure, elapsed):
    """The line the hand has travelled since the last beat; its end is where it is now."""
    i, u = state(elapsed)
    if elapsed < 0:  # the upbeat: only the downstroke
        return part_of(path(figure[-1][-1:]), u ** 1.8)
    return part_of(path(figure[i]), ease(i, u))


def hand(figure, elapsed):
    return way(figure, elapsed)[-1]


def line(pts, color, width, closed=False):
    shape = {"type": "line", "color": color, "width": width,
             "points": [[round(x, 1), round(y, 1)] for x, y in pts]}
    if closed:
        shape["closed"] = True
    return shape


def circle(x, y, r, color):
    return {"type": "circle", "x": round(x, 1), "y": round(y, 1), "r": r, "fill": color}


def text(x, y, value, size, color="text", bold=False):
    return {"type": "text", "x": round(x, 1), "y": round(y, 1), "text": value,
            "size": size, "color": color, "anchor": "center", "bold": bold}


def pattern(box, numbers, dot):
    """The figure of one bar; numbers is the text size, 0 for none."""
    figure = curves(*box)
    elapsed = time.monotonic() - started if running else None
    landed = state(elapsed)[0] if running and elapsed >= 0 else None
    steps = 12 if numbers else 6
    shapes = [line(path(chain, steps), "faint", 1.5) for chain in figure]
    if running:
        travelled = way(figure, elapsed)
        shapes.append(line(travelled, accent, 2.5 if numbers else 1.8))
    for i, chain in enumerate(figure):
        x, y = chain[0][0]
        shapes.append(circle(x, y, dot if i == landed else dot * 0.55,
                             accent if i == landed else "dim"))
        if numbers:  # under the point like in the books; the last beat above it
            above = i == len(figure) - 1
            shapes.append(text(x, y + (-1 if above else 1) * (dot + numbers * 0.75), str(i + 1),
                               numbers, "text" if i == landed else "dim", i == landed))
    px, py = travelled[-1] if running else figure[-1][-1][0]  # at rest: up, ready
    shapes.append(circle(px, py, dot + 1, accent if running else "text"))
    return shapes


def play_sign(cx, cy):
    if running:
        pts = [(cx - 5, cy - 5), (cx + 5, cy - 5), (cx + 5, cy + 5), (cx - 5, cy + 5)]
    else:
        pts = [(cx - 4, cy - 7), (cx + 8, cy), (cx - 4, cy + 7)]
    return line(pts, "text", 1.8, closed=True)


def canvas(width, height, shapes, **kw):
    return dict(type="canvas", width=width, height=height, shapes=shapes, **kw)


def tile():
    if tile_size == "small":
        view = canvas(44, 44, pattern((6, 6, 32, 32), 0, 3), id="mini")
    elif tile_size == "large":
        view = canvas(104, 104, pattern((14, 6, 76, 72), 8, 4) + [
            play_sign(16, 92), text(84, 93, str(cfg["bpm"]), 10, "dim")], id="big")
    else:
        view = canvas(104, 36, [play_sign(16, 18), text(48, 18, str(cfg["bpm"]), 14, bold=True)]
                      + pattern((68, 3, 32, 30), 0, 3), id="wide")
    return {"type": "column", "align": "center", "justify": "center", "children": [view]}


def setting(title, control, id=None):
    name = canvas(58, 26, [{"type": "text", "x": 0, "y": 13, "text": title, "size": 12,
                            "color": "dim", "anchor": "start"}], **({"id": id} if id else {}))
    return {"type": "row", "gap": 8, "children": [name, control]}


def page():
    figure = canvas(230, 220, pattern((28, 8, 172, 188), 13, 6), id="dial", keys=True)
    controls = {"type": "column", "gap": 8, "children": [
        setting("Beats", {"type": "chips", "id": "beats", "options": [str(b) for b in BEATS],
                          "selected": BEATS.index(cfg["beats"])}),
        setting("%d BPM" % cfg["bpm"], {"type": "slider", "id": "bpm", "value": cfg["bpm"],
                                        "min": BPM_MIN, "max": BPM_MAX, "step": 1, "width": 200}, "reset:bpm"),
        setting("Click", {"type": "toggle", "id": "click", "value": cfg["click"],
                          "label": "Play on every beat"}),
        setting("Volume", {"type": "slider", "id": "volume", "value": cfg["volume"],
                           "min": 0, "max": 1, "step": 0.05, "width": 200}, "reset:volume"),
        setting("View", {"type": "toggle", "id": "front", "value": cfg["front"],
                         "label": "Seen from the front"}),
        {"type": "button", "id": "toggle", "label": "Stop" if running else "Start",
         "icon": "stop" if running else "play", "primary": True, "width": 140}]}
    return {"type": "column", "scroll": True,
            "children": [{"type": "row", "gap": 16, "children": [figure, controls]}]}


def draw():
    with lock:
        send({"type": "tile", "view": tile()})
        send({"type": "page", "view": page()})
        send({"type": "active", "active": running})


# ---- control --------------------------------------------------------------

def cancel_prep():
    global prep_timer
    if prep_timer:
        prep_timer.cancel()
        prep_timer = None


def restart():
    global started
    cancel_prep()
    if running:
        start_audio()
        started = time.monotonic()
    wake.set()


def first_beat(mine):
    global prep_timer
    with lock:
        if prep_timer is mine and running:
            prep_timer = None
            restart()


def set_running(value):
    """Starting works like a real upbeat: one beat of downstroke, then "one"."""
    global running, started, prep_timer
    running = value
    cancel_prep()
    if running:
        beat = 60 / cfg["bpm"]
        stop_audio()
        started = time.monotonic() + beat
        mine = threading.Timer(beat, lambda: first_beat(mine))
        mine.daemon = True
        prep_timer = mine
        mine.start()
    else:
        stop_audio()
    wake.set()


def animate():
    while True:
        with lock:
            if running:
                send({"type": "tile", "view": tile()})
                if page_open:
                    send({"type": "page", "view": page()})
        wake.wait(FRAME if running else None)
        wake.clear()


last_click = {}


def double_click(id):
    """True on the second click on the same thing within half a second."""
    now = time.monotonic()
    again = now - last_click.get(id, -10.0) <= 0.5
    last_click[id] = -10.0 if again else now
    return again


def on_event(msg):
    id, kind, value = msg.get("id", ""), msg.get("kind"), msg.get("value")
    changed = True  # does the click need rebuilding?
    if id.startswith("reset:"):  # double-click the label
        if not double_click(id):
            return
        cfg.update({"bpm": 80} if id == "reset:bpm" else {"volume": 0.6})
    elif id == "dial":
        if kind != "key":
            return
        key = value.get("key")
        if key == "Space" and not value.get("repeat"):
            set_running(not running)
            draw()
            return
        if key not in ("Up", "Down"):
            return
        cfg["bpm"] = clamp(cfg["bpm"] + (1 if key == "Up" else -1), BPM_MIN, BPM_MAX)
    elif id in ("mini", "wide", "big"):
        x, y = value["x"], value["y"]
        hit = {"mini": True, "wide": x <= 34, "big": x <= 34 and y >= 80}[id]
        if hit:
            set_running(not running)
            draw()
        else:
            send({"type": "open_page"})
        return
    elif id == "toggle":
        set_running(not running)
        changed = False
    elif id == "beats":
        cfg["beats"] = BEATS[value["index"]]
    elif id in ("bpm", "volume"):
        if id == "bpm":
            cfg["bpm"] = int(clamp(round(float(value)), BPM_MIN, BPM_MAX))
        else:
            cfg["volume"] = clamp(float(value), 0.0, 1.0)
        changed = kind == "commit"
    elif id == "click":
        cfg["click"] = bool(value)
    elif id == "front":
        cfg["front"] = bool(value)
        changed = False
    else:
        return
    if changed:
        restart()
    save()
    draw()


def size_of(msg):
    width, height = msg.get("width"), msg.get("height")
    if isinstance(width, (int, float)) and isinstance(height, (int, float)):
        if height >= 80:
            return "large"
        return "small" if width < 80 else "wide"
    return {"small": "small", "wide": "wide"}.get(msg.get("size"), "large")


def main():
    global tile_size, page_open, accent, dark
    load()
    threading.Thread(target=animate, daemon=True).start()
    draw()
    for raw in sys.stdin:
        try:
            msg = json.loads(raw)
            kind = msg.get("type")
            with lock:
                if kind == "event":
                    on_event(msg)
                elif kind == "layout" and msg.get("target") == "tile":
                    tile_size = size_of(msg)
                    draw()
                elif kind in ("hello", "theme"):
                    theme = msg.get("theme", {}) if kind == "hello" else msg
                    accent, dark = theme.get("accent", accent), theme.get("dark", dark)
                    draw()
                elif kind in ("page_open", "page_close"):
                    page_open = kind == "page_open"
                    wake.set()
                    draw()
                elif kind == "shutdown":
                    break
        except Exception as error:  # keep running; stderr goes to fenn.log
            print("conductor: %r" % error, file=sys.stderr, flush=True)
    cancel_prep()
    stop_audio()
    save()


if __name__ == "__main__":
    main()
