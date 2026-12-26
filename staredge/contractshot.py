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
import re
import threading
import time

from . import files
from .gamelog import line_time
from .paths import STATE_DIR

log = logging.getLogger(__name__)

FILE = STATE_DIR / "contract_screen.json"
SHOTS = STATE_DIR / "contract_shots"
KEEP = 30                 # grabs kept
FRESH_S = 15.0            # older lines are the log being read from the start
GRABS_S = (0.0, 0.8, 2.0, 3.5)   # after accepting: the page types its objectives out slowly
TYPING_S = 25.0           # so it's read again until it stands still, this long at most
AGAIN_S = 1.5
MIN_REWARD = 1000         # less is a number cut short ("207" of "207,500")

_ACCEPTED = re.compile(r'Added notification "Contract Accepted:\s*(.*?):?\s*"\s*\[\d+\].*'
                       r'MissionId: \[([0-9a-f-]+)\]')
_NUM = re.compile(r"(?<![\d.,])(\d{1,3}(?:[,.\s]\d{3})+|\d{3,7})(?!\d|[,.]\d|\s*k\b)", re.I)
_CARD_K = re.compile(r"^\W*(\d{1,4}(?:\.\d)?)\s*k$", re.I)
_HM = re.compile(r"(?:(\d+)\s*d\s*)?(?:(\d+)\s*h\s*)?(\d+)\s*m(?:in)?\b", re.I)
_CLOCK = re.compile(r"\b(?:(\d+):)?(\d{1,2}):(\d{2})\b")
_CARD_TIME = re.compile(r"^(?:\d+\s*d\s*)?(?:\d+\s*h\s*)?\d+\s*m(?:\s*\d+\s*s)?$|^\d+\s*h$", re.I)
_REWARD_LABEL = re.compile(r"reward|payout|pays?\b", re.I)
_TIME_LABEL = re.compile(r"\btime\b|availab|expire|remaining|\blimit\b", re.I)
LABEL_LEN = 40           # longer text is prose, not a label

# objective lines on the contract page: "Collect Quartz from Shubin Mining
# Facility SCD-1", "Pick up 39 SCU of Quartz at ..." (missions._PICKUP)
_PICK_START = re.compile(r"^\W*(?:pick ?up|collect|retrieve|load)\b", re.I)
_VERB_START = re.compile(r"^\W*(?:pick ?up|collect|retrieve|load|deliver|drop|go to|travel)\b", re.I)

# "PICK UP LOCATIONS (ANY ORDER)", a heading in the contract's text, and the
# list under it: "- Freight elevator at Levski"
_HEADING = re.compile(r"\blocations?\b.*(?:order|:)|\bany order\b", re.I)
_ELEVATOR = re.compile(r"elevator at (.+?)(?=\s+-\s+\w|\s*[.…]*$)", re.I)

_CARD_MILLIONS = re.compile(r"^\d{1,2}M$")      # "1M" on the card is its payout, not a minute

# the diamond before an objective, read as a letter or a zero ("D", "I", "O", "0")
_BULLET = re.compile(r"^\W*[A-Za-z0]?\W*$")
_STRAY = re.compile(r"\s*\.[\s.]*[A-Za-z0]$|[\s.]+[A-Z]$")     # ...stuck to the end of the line before it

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
    m = _NUM.search(re.sub(r"\d[\d,.Oo]*", lambda m: re.sub("[Oo]", "0", m[0]), text))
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
        if len(t) > LABEL_LEN:
            continue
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


def _beside_card(title, boxes, pick):
    """`pick` of the small print beside or just under the contract's card in
    the list at the left."""
    want = " ".join(_norm(title))
    for t, b in boxes:
        got = " ".join(_norm(t))
        if t != t.upper() or len(got) < 8 or (
                got not in want and difflib.SequenceMatcher(None, want, got).ratio() < 0.7):
            continue
        h = b[3] - b[1]
        for tt, bb in boxes:
            if bb[0] > b[0] and 0 < bb[0] - b[2] < 0.12 and -h < bb[1] - b[1] < 3 * h:
                v = pick(tt.strip())
                if v is not None:
                    return v
    return None


def card_reward(title, boxes):
    """The reward on that card, in thousands ("256k"): when the page's isn't read."""
    def pick(t):
        m = _CARD_K.match(t)
        return int(float(m[1]) * 1000) if m else None
    return _beside_card(title, boxes, pick)


def card_minutes(title, boxes):
    """The time left on the contract's card in the list at the left ("2h 0m",
    "31m 32s"), beside or just under its title: the page itself says only
    "Contract Deadline N/A" for these."""
    return _beside_card(title, boxes, lambda t: _minutes(t) if _CARD_TIME.match(t)
                        and not _CARD_MILLIONS.match(t) else None)


def objectives(boxes):
    """The boxes of the objectives' column: from the "PRIMARY OBJECTIVES"
    heading to the right. All of them when that isn't read."""
    for t, b in boxes:
        if re.search(r"primary\s*objectives", t, re.I):
            return [(tt, bb) for tt, bb in boxes if bb[0] > b[0] - 0.015 and bb[1] > b[1]]
    return boxes


def places(texts):
    """The places the contract's own text lists: "- Freight elevator at Levski"."""
    out = []
    for t in texts:
        for m in _ELEVATOR.finditer(t):
            if len(m[1]) > 3 and m[1] not in out:
                out.append(m[1].strip())
    return out


def whole(lines, known=()):
    """Pickup lines without what isn't one, and with places that were read
    before the page had typed them out completed ("from Ba": "Baijini Point"),
    from the contract's other places and `known`. A stub that fits none or
    several of them is left out: no stop is better than a wrong one."""
    from . import starmap
    from .missions import _PICKUP
    known = list(known) + places(lines)
    got = [(t, m) for t in lines if (m := _PICKUP.match(t)) and not _HEADING.search(m[3])]
    known += [m[4].strip(" .") for _, m in got]
    out = []
    for t, m in got:
        place = m[4].strip(" .")
        if starmap.locate(place).system is None:
            longer = {k.lower(): k for k in known
                      if len(k) > len(place) and k.lower().startswith(place.lower())}
            top = max(longer.values(), key=len, default=None)
            if top and all(top.lower().startswith(k) for k in longer):
                t = t[:m.start(4)] + top
            elif len(place) < 5 or longer:
                continue
        _add(out, t)
    return out


def typed_out(boxes):
    """Every objective on the page is whole: a pickup ends in a full stop, a
    delivery in its SCU."""
    col = objectives(boxes)
    n = 0
    for t, b in col:
        if _PICK_START.match(t) or re.match(r"^\W*Deliver\b", t, re.I):
            n += 1
            if not re.search(r"\.\W*[A-Za-z]?\W*$|\d\s*SCU\W*$", _wrapped(t, b, col)):
                return False
    return n > 0


def _wrapped(text, b, boxes, stop=None):
    """An objective's text with the lines it goes on in: the one right under it
    in the same column, twice at most. `stop`: a pattern that's the end."""
    line, last = text, b
    for _ in range(2):
        if stop is not None and stop.match(line) or stop is None and line.rstrip().endswith("."):
            break
        h = last[3] - last[1]
        under = [(bb[1], tt, bb) for tt, bb in boxes
                 if 0.3 * h < bb[1] - last[1] < 1.8 * h and abs(bb[0] - b[0]) < 0.02
                 and not _VERB_START.match(tt) and not _BULLET.match(tt)]
        if not under:
            break
        _, more, last = min(under, key=lambda u: u[0])
        line += " " + more.strip()
    return line


def pickups(boxes):
    """Pickup objective lines ("Collect X from Y") from [(text, box)], as
    missions.Objective texts. A wrapped line goes on with the one right under
    it in the same column. Duplicates dropped."""
    from .missions import _PICKUP
    out = []
    boxes = objectives(boxes)
    for t, b in boxes:
        if not _PICK_START.match(t) or _HEADING.search(t):
            continue
        line = _wrapped(re.sub(r"^\W+", "", t).strip(), b, boxes)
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
    boxes = objectives(boxes)
    for t, b in boxes:
        if not re.match(r"^\W*Deliver\b", t, re.I):
            continue
        line = _wrapped(t, b, boxes, _DROP)
        m = _DROP.match(line)
        if not m:
            continue
        place = m[2].strip(" .:")
        bare = re.split(r"\s+(?:above|on|near|at|within)\s+", place)[0]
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
        data = json.loads(files.read(path))
    except (OSError, ValueError):
        return {}
    for d in data.values():                  # 0.3.0's first readings kept a bullet: "... Point. D"
        lines = []
        for t in d.get("pickups") or ():
            _add(lines, _STRAY.sub("", t))
        d["pickups"] = whole(lines)          # and 0.3.0 stopped while the page was still typing
        if d.get("reward") and d["reward"] < MIN_REWARD:
            d["reward"] = None
        if d.get("minutes") and d["minutes"] == (d.get("reward") or 0) // 1_000_000:
            d["minutes"], d["no_limit"] = None, True     # the card's "1M", read as a minute until 0.3.8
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
            best = {"reward": None, "minutes": None, "pickups": [], "drops": []}
            seen, lines, kept, known = False, [], shots[0], []

            def read(img):
                """Take in one grab; what its objectives say, or None when it
                doesn't show the contract."""
                nonlocal seen, lines, kept
                with _lock:
                    boxes = [(t, b) for t, sc, b in self.engine.read(img) if sc >= 0.5]
                texts = [t for t, _ in boxes]
                lines = lines or texts
                if not title_seen(title, texts):
                    return None
                seen, lines, kept = True, texts, img      # the last one: the most on it
                got = parse(boxes)
                if got["reward"] is None and best["reward"] is None:
                    got["reward"] = card_reward(title, boxes)
                if got["minutes"] is None:
                    got["minutes"] = card_minutes(title, boxes)
                best["no_limit"] = no_deadline(boxes)
                if got["reward"] is not None:             # a later one is the more complete
                    best["reward"] = got["reward"]
                if best["minutes"] is None:
                    best["minutes"] = got["minutes"]
                dr = drops(boxes)
                if len(dr) >= len(best["drops"]):
                    best["drops"] = dr
                pk = pickups(boxes)
                for t in pk:
                    _add(best["pickups"], t)
                known.extend(p for p in places(texts) if p not in known)
                return pk, dr, typed_out(boxes)

            def save():
                got = dict(best, pickups=whole(best["pickups"], known), title=title, at=time.time(),
                           no_limit=best.get("no_limit", False) and best["minutes"] is None)
                if got["reward"] is None and got["minutes"] is None and not (got["pickups"] or got["drops"]):
                    return
                with _lock:
                    data = load()
                    data[mid] = got
                    files.write(FILE, json.dumps(data))

            was = now = None
            early = False
            for img in shots:
                was, now = now, read(img)
                if now is not None and now[2] and not early:      # whole already: on the route now,
                    early = True                                  # the rest only makes sure
                    save()
            # still typing its objectives out: look again until it stands still
            while now is not None and not (now[2] and now == was) and time.monotonic() - t0 < TYPING_S:
                time.sleep(AGAIN_S)
                img = self._grab()
                if img is None:
                    break
                was, now = now, read(middle(img))
            best["pickups"] = whole(best["pickups"], known)
            best["no_limit"] = best.get("no_limit", False) and best["minutes"] is None
            self._keep(mid, kept, title, lines)
            if not seen:
                log.info("contract %s (%s): title not on screen, nothing read", mid, title)
                return
            log.info("contract %s (%s): screen says reward %s, time %s min, pickups %s, drops %s",
                     mid, title, best["reward"], best["minutes"], best["pickups"] or "none",
                     best["drops"] or "none")
            save()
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
