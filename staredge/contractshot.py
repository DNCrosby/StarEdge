"""A contract's payout and time limit read off the screen when you accept it.

The wiki (contractinfo.py) only knows a template's minimum reward, and many
templates have none at all. When Game.log says a contract was accepted:

  <SHUDEvent_OnNotification> Added notification "Contract Accepted:  <title>: " ...
      MissionId: [<id>]

the mobiGlas is usually still open on that contract, so this grabs the game
window right away and a few times more (GRABS_S), reads the grabs with OCR
in the background and looks for the reward ("REWARD ... 45,000") and a time
limit ("... 1h 30m" / "29:59" next to a TIME / AVAILABILITY / EXPIRES label, or
on the contract's card in the list), and for the pickups ("Collect ... from ...").

A read only counts when the grab also shows the contract's title, so a
contract accepted with the mobiGlas closed (a shared one, accepted with [)
reads nothing rather than some other number on the screen.

Results go to STATE_DIR/contract_screen.json, {mission id: {"reward",
"minutes", "title", "at"}}, which the overlay's route plan prefers over the
wiki's numbers (gamelog.LogExtras.route). The grabs are kept in
STATE_DIR/contract_shots/ (the newest KEEP) with the text read, to check
and tune the reading.
"""
import difflib
import json
import logging
import os
import re
import threading
import time

from .gamelog import line_time
from .paths import STATE_DIR

log = logging.getLogger(__name__)

FILE = STATE_DIR / "contract_screen.json"
SHOTS = STATE_DIR / "contract_shots"
KEEP = 30                 # grabs kept
FRESH_S = 15.0            # older lines are the log being read from the start
GRABS_S = (0.0, 0.8, 2.0, 3.5)   # after accepting: the page types its objectives out slowly
MIN_REWARD = 100

_ACCEPTED = re.compile(r'Added notification "Contract Accepted:\s*(.*?):?\s*"\s*\[\d+\].*'
                       r'MissionId: \[([0-9a-f-]+)\]')
_NUM = re.compile(r"(?<![\d.])(\d{1,3}(?:[,.\s]\d{3})+|\d{3,7})(?![\d])")
_HM = re.compile(r"(?:(\d+)\s*d\s*)?(?:(\d+)\s*h\s*)?(\d+)\s*m(?:in)?\b", re.I)
_CLOCK = re.compile(r"\b(?:(\d+):)?(\d{1,2}):(\d{2})\b")
_CARD_TIME = re.compile(r"^(?:\d+\s*d\s*)?(?:\d+\s*h\s*)?\d+\s*m(?:\s*\d+\s*s)?$|^\d+\s*h$", re.I)
_REWARD_LABEL = re.compile(r"reward|payout|pays?\b", re.I)
_TIME_LABEL = re.compile(r"time|availab|expire|remaining|limit", re.I)

# objective lines on the contract page: "Collect Quartz from Shubin Mining
# Facility SCD-1", "Pick up 39 SCU of Quartz at ..." (missions._PICKUP)
_PICK_START = re.compile(r"^\W*(?:pick ?up|collect|retrieve|load)\b", re.I)
_VERB_START = re.compile(r"^\W*(?:pick ?up|collect|retrieve|load|deliver|drop|go to|travel)\b", re.I)

# the diamond before an objective, read as a letter ("D", "I", "O")
_BULLET = re.compile(r"^\W*[A-Za-z]?\W*$")

_lock = threading.Lock()


def _norm(s):
    return re.sub(r"[^a-z0-9 ]+", " ", (s or "").lower()).split()


def title_seen(title, texts):
    """The contract title (or most of it) is among the OCR'd lines."""
    want = _norm(title)
    if not want:
        return False
    want_s = " ".join(want)
    for t in texts:
        got = " ".join(_norm(t))
        if not got:
            continue
        if want_s in got:
            return True
        if difflib.SequenceMatcher(None, want_s, got).ratio() >= 0.75:
            return True
    return False


def _number(text):
    m = _NUM.search(text)
    if not m:
        return None
    v = int(re.sub(r"\D", "", m[1]))
    return v if v >= MIN_REWARD else None


def _minutes(text):
    m = _HM.search(text)
    if m and any(m.groups()):
        d, h, mi = (int(g) if g else 0 for g in m.groups())
        return d * 1440 + h * 60 + mi
    m = _CLOCK.search(text)
    if m:
        h, mi, s = (int(g) if g else 0 for g in m.groups())
        return h * 60 + mi + (1 if s >= 30 else 0)
    return None


def _near(boxes, i, pick):
    """`pick` of the label box itself, else of the nearest box to its right
    on the same line, else of the nearest below it."""
    t, b = boxes[i]
    v = pick(_after_label(t))
    if v is not None:
        return v
    x0, y0, x1, y1 = b
    h = max(1e-3, y1 - y0)
    right, below = [], []
    for j, (tt, bb) in enumerate(boxes):
        if j == i:
            continue
        cy, ly = (bb[1] + bb[3]) / 2, (y0 + y1) / 2
        if abs(cy - ly) < h * 0.8 and bb[0] >= x1 - h:
            right.append((bb[0] - x1, tt))
        elif 0 <= bb[1] - y1 < h * 3 and bb[0] < x1 + h * 4 and bb[2] > x0 - h * 4:
            below.append((bb[1] - y1 + abs(bb[0] - x0) * 0.2, tt))
    for _, tt in sorted(right) + sorted(below):
        v = pick(tt)
        if v is not None:
            return v
    return None


def _after_label(t):
    for rx in (_REWARD_LABEL, _TIME_LABEL):
        m = rx.search(t)
        if m:
            return t[m.end():]
    return t


def parse(boxes):
    """{"reward", "minutes"} (each None when not found) from [(text, box)]."""
    reward = minutes = None
    for i, (t, _) in enumerate(boxes):
        if reward is None and _REWARD_LABEL.search(t):
            reward = _near(boxes, i, _number)
        if minutes is None and _TIME_LABEL.search(t):
            minutes = _near(boxes, i, _minutes)
    if reward is None:                    # "¤ 45,000" without a label read
        for t, _ in boxes:
            if "¤" in t:
                reward = _number(t.split("¤", 1)[1])
                if reward:
                    break
    return {"reward": reward, "minutes": minutes}


def card_minutes(title, boxes):
    """The time left on the contract's card in the list at the left ("2h 0m",
    "31m 32s"), beside or just under its title: the page itself says only
    "Contract Deadline N/A" for these."""
    want = " ".join(_norm(title))
    for t, b in boxes:
        got = " ".join(_norm(t))
        if t != t.upper() or len(got) < 8 or (
                got not in want and difflib.SequenceMatcher(None, want, got).ratio() < 0.7):
            continue
        h = b[3] - b[1]
        for tt, bb in boxes:
            if _CARD_TIME.match(tt.strip()) and bb[0] > b[0] and 0 < bb[0] - b[2] < 0.12 and (
                    -h < bb[1] - b[1] < 3 * h):
                return _minutes(tt)
    return None


def pickups(boxes):
    """Pickup objective lines ("Collect X from Y") from [(text, box)], as
    missions.Objective texts. A wrapped line goes on with the one right under
    it in the same column. Duplicates dropped."""
    from .missions import _PICKUP
    out = []
    for t, b in boxes:
        if not _PICK_START.match(t):
            continue
        line, last = re.sub(r"^\W+", "", t).strip(), b
        for _ in range(2):
            h = last[3] - last[1]
            under = [(bb[1], tt, bb) for tt, bb in boxes
                     if 0.3 * h < bb[1] - last[1] < 1.6 * h and abs(bb[0] - b[0]) < 0.02
                     and not _VERB_START.match(tt) and not _BULLET.match(tt)]
            if not under:
                break
            _, more, last = min(under, key=lambda u: u[0])
            line += " " + more.strip()
        line = re.sub(r"(\d)\s*SCU\b", r"\1 SCU", line.rstrip(" .:"))
        if _PICKUP.match(line):
            _add(out, line)
    return out


def no_deadline(boxes):
    """The page says "Contract Deadline N/A"."""
    for i, (t, _) in enumerate(boxes):
        if re.search(r"deadline", t, re.I):
            return bool(_near(boxes, i, lambda s: re.search(r"\bN\s*/\s*A\b", s, re.I)))
    return False


_DROP = re.compile(r"^\W*Deliver (.+?) to (.+?)\s*:?\s*[O0-9]+\s*/\s*(\d+)\s*SCU", re.I)


def drops(boxes):
    """[[cargo, place, SCU]] from the page's "Deliver Scrap to Ruin Station
    above Pyro VI: 0/96 SCU": Game.log may say only "to Pyro System"."""
    from . import starmap
    out = []
    for t, b in boxes:
        if not re.match(r"^\W*Deliver\b", t, re.I):
            continue
        line, last = t, b
        for _ in range(2):                   # wrapped: on with the line under it
            if _DROP.match(line):
                break
            h = last[3] - last[1]
            under = [(bb[1], tt, bb) for tt, bb in boxes
                     if 0.3 * h < bb[1] - last[1] < 1.8 * h and abs(bb[0] - b[0]) < 0.02
                     and not _VERB_START.match(tt) and not _BULLET.match(tt)]
            if not under:
                break
            _, more, last = min(under, key=lambda u: u[0])
            line += " " + more.strip()
        m = _DROP.match(line)
        if not m:
            continue
        place = m[2].strip(" .:")
        bare = re.split(r"\s+(?:above|on|near|at)\s+", place)[0]
        if starmap.locate(bare).body:        # known without "above Pyro VI"
            place = bare
        out.append([m[1].strip(), place, int(m[3])])
    return out


def _add(lines, new):
    """Add a pickup line, unless it's there already. One cut short (the page
    types its lines out) gives way to the whole of it."""
    for i, old in enumerate(lines):
        if old.startswith(new):
            return
        if new.startswith(old):
            lines[i] = new
            return
    lines.append(new)


def middle(img):
    """The mobiGlas is in the middle: without the sides of an ultrawide screen
    its small print stays readable once the picture is scaled for OCR."""
    w, h = img.size
    keep = round(h * 16 / 9)
    if w <= keep * 1.1:
        return img
    x = (w - keep) // 2
    return img.crop((x, 0, x + keep, h))


def load(path=FILE):
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        return {}
    for d in data.values():                  # 0.3.0's first readings kept a bullet: "... Point. D"
        lines = []
        for t in d.get("pickups") or ():
            _add(lines, re.sub(r"[\s.]+[A-Z]$", "", t))
        d["pickups"] = lines
    return data


class ContractShot:
    def __init__(self, window=None, engine=None):
        """`window`: screen.GameWindow; `engine`: ocr.Engine (both made on
        first use when None)."""
        self.window, self.engine = window, engine
        self.done = set()

    def feed(self, line):
        """A Game.log line (gamelog.LogExtras hook)."""
        if "Contract Accepted" not in line or "Added notification" not in line:
            return
        m = _ACCEPTED.search(line)
        if not m:
            return
        t = line_time(line)
        if t is not None and time.time() - t > FRESH_S:
            return                        # replaying an old part of the log
        title, mid = m[1].strip(), m[2]
        if mid in self.done:
            return
        self.done.add(mid)
        threading.Thread(target=self._run, args=(mid, title), daemon=True,
                         name="contractshot").start()

    def _grab(self):
        if self.window is None:
            from .screen import GameWindow
            self.window = GameWindow()
        if self.window.focused() is False:
            return None
        return self.window.grab()

    def _run(self, mid, title):
        try:
            shots = []
            t0 = time.monotonic()
            for at in GRABS_S:
                time.sleep(max(0.0, at - (time.monotonic() - t0)))
                img = self._grab()
                if img is not None:
                    shots.append(middle(img))
            if not shots:
                log.info("contract %s: no grab (game not focused or not found)", mid)
                return
            if self.engine is None:
                from .ocr import shared
                self.engine = shared()
            best, seen, lines = {"reward": None, "minutes": None, "pickups": [], "drops": []}, False, []
            kept = shots[0]
            with _lock:
                for img in shots:
                    boxes = [(t, b) for t, sc, b in self.engine.read(img) if sc >= 0.5]
                    texts = [t for t, _ in boxes]
                    lines = lines or texts
                    if not title_seen(title, texts):
                        continue
                    seen, lines, kept = True, texts, img      # the last one: the most on it
                    got = parse(boxes)
                    if got["minutes"] is None:
                        got["minutes"] = card_minutes(title, boxes)
                    best["no_limit"] = no_deadline(boxes)
                    for k, v in got.items():
                        if best[k] is None:
                            best[k] = v
                    dr = drops(boxes)
                    if len(dr) >= len(best["drops"]):
                        best["drops"] = dr
                    for pk in pickups(boxes):
                        _add(best["pickups"], pk)
            best["no_limit"] = best.get("no_limit", False) and best["minutes"] is None
            self._keep(mid, kept, title, lines)
            if not seen:
                log.info("contract %s (%s): title not on screen, nothing read", mid, title)
                return
            log.info("contract %s (%s): screen says reward %s, time %s min, pickups %s, drops %s",
                     mid, title, best["reward"], best["minutes"], best["pickups"] or "none",
                     best["drops"] or "none")
            if best["reward"] is None and best["minutes"] is None and not (best["pickups"] or best["drops"]):
                return
            with _lock:
                data = load()
                data[mid] = dict(best, title=title, at=time.time())
                STATE_DIR.mkdir(parents=True, exist_ok=True)
                tmp = FILE.with_suffix(".tmp")
                tmp.write_text(json.dumps(data))
                os.replace(tmp, FILE)
        except Exception:
            log.exception("contract %s: reading the screen failed", mid)

    def _keep(self, mid, img, title, lines):
        try:
            SHOTS.mkdir(parents=True, exist_ok=True)
            img.save(SHOTS / f"{mid}.png")
            (SHOTS / f"{mid}.txt").write_text(title + "\n\n" + "\n".join(lines) + "\n")
            pngs = sorted(SHOTS.glob("*.png"), key=lambda p: p.stat().st_mtime)
            for p in pngs[:-KEEP]:
                p.unlink(missing_ok=True)
                p.with_suffix(".txt").unlink(missing_ok=True)
        except Exception as e:
            log.debug("contract %s: can't keep the grab: %s", mid, e)
