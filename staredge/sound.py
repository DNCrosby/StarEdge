"""The click you hear when a touch button or a hotkey does something: a
touchscreen has no feel to it.

StarEdge makes the default click itself (click()); the option "sound_file"
puts another file in its place (WAV, MP3, OGG or FLAC, its first MAX_S
seconds). play() only leaves a note for a thread of its own, so any thread may
call it and nothing waits for the sound card. The output is opened for the
first click and let go IDLE_S after the last one, so a changed default output
is picked up and nothing runs in between.
"""
import array
import logging
import math
import queue
import random
import threading
from pathlib import Path

log = logging.getLogger(__name__)

RATE = 44100
MAX_S = 3                # a longer file is cut here
MAX_BYTES = 80_000_000   # a bigger file isn't a click
IDLE_S = 20
BUFFER_MS = 20
TYPES = "*.wav *.mp3 *.ogg *.flac"

error = None             # why there's no sound, for the Sounds tab (None: fine)
backends = None          # miniaudio backends to try (None: the system's); the tests use another
_want = {"on": False, "touch": True, "hotkeys": True, "volume": 50, "file": ""}
_todo = queue.SimpleQueue()
_thread = None


def available():
    """miniaudio is here (it's in the downloads; from source, pip installs it)."""
    try:
        import miniaudio  # noqa: F401
    except ImportError:
        return False
    return True


def click():
    """The default sound: a key going down, and the softer sound of it coming
    back up. 16-bit stereo samples."""
    rnd = random.Random(7)
    n = int(RATE * 0.11)
    out = [0.0] * n

    def hit(at, loud, body, ring):
        low = 0.0
        for i in range(int(at * RATE), n):
            t = i / RATE - at
            low += 0.45 * (rnd.uniform(-1, 1) - low)                    # softened noise: the contact
            out[i] += loud * (0.9 * low * math.exp(-t * 900)
                              + 0.55 * math.sin(2 * math.pi * body * t) * math.exp(-t * 130)
                              + 0.22 * math.sin(2 * math.pi * ring * t) * math.exp(-t * 320))
    hit(0.0, 1.0, 210, 2300)
    hit(0.062, 0.38, 330, 3100)
    top = max(abs(v) for v in out)
    fade = RATE // 100
    pcm = array.array("h")
    for i, v in enumerate(out):
        s = int(v / top * 30000 * min(1.0, (n - i) / fade))
        pcm.extend((s, s))
    return pcm


def load(path):
    """A sound file's samples, 16-bit stereo; ValueError with a reason for the user."""
    import miniaudio
    path = Path(path)
    try:
        if path.stat().st_size > MAX_BYTES:
            raise ValueError("that file is too big for a click")
        data = path.read_bytes()
    except OSError:
        raise ValueError("can't open that file") from None
    most = RATE * MAX_S * 2
    pcm = array.array("h")
    try:
        for part in miniaudio.stream_memory(data, nchannels=2, sample_rate=RATE):
            pcm.extend(part)
            if len(pcm) >= most:
                break
    except miniaudio.MiniaudioError:
        raise ValueError("not a sound StarEdge can play (WAV, MP3, OGG or FLAC)") from None
    if not pcm:
        raise ValueError("there's no sound in that file")
    if len(pcm) > most:
        del pcm[most:]
        fade = RATE // 20                       # not cut off with a crack
        for i in range(fade):
            for c in (0, 1):
                k = most - 2 * (i + 1) + c
                pcm[k] = pcm[k] * i // fade
    return pcm


def louder(pcm, volume):
    """The samples at `volume` %: squared, so the slider's steps sound even."""
    gain = (max(0, min(100, volume)) / 100) ** 2
    return array.array("h", (int(v * gain) for v in pcm)).tobytes()


class _Voice:
    """What the sound card is fed: the click from its start at each hit(),
    silence after it."""

    def __init__(self):
        self.data, self.at = b"", 0

    def hit(self, data):
        self.data, self.at = data, 0

    def feed(self):
        n = yield b""
        while True:
            size = n * 4                        # 2 channels of 2 bytes
            data, at = self.data, self.at
            part = data[at:at + size]
            if data is self.data:               # no hit() in the meantime
                self.at = at + len(part)
            n = yield part + bytes(size - len(part))


def _open(voice):
    import miniaudio
    dev = miniaudio.PlaybackDevice(nchannels=2, sample_rate=RATE, buffersize_msec=BUFFER_MS,
                                   backends=backends, app_name="StarEdge")
    feed = voice.feed()
    next(feed)
    dev.start(feed)
    return dev


def _work():
    global error
    raw, raw_of = None, None             # the samples, and the file they're from
    data, data_of = b"", None            # at this volume
    dev, voice = None, _Voice()
    while True:
        try:
            job = _todo.get(timeout=IDLE_S if dev is not None else None)
        except queue.Empty:
            job = "rest"
        try:
            if job in ("rest", "stop"):
                if dev is not None:
                    dev.close()
                    dev = None
                if job == "stop":
                    return
                continue
            want = dict(_want)
            why = None
            if raw is None or raw_of != want["file"] or job == "load":
                raw, raw_of, data_of = None, want["file"], None
                if want["file"]:
                    try:
                        raw = load(want["file"])
                    except ValueError as e:
                        why = f"{e}: playing StarEdge's own click"
                        log.warning("sound: %s: %s", want["file"], e)
                raw = raw or click()
                error = why
            if data_of != want["volume"]:
                data, data_of = louder(raw, want["volume"]), want["volume"]
            if job == "play" and want["volume"] > 0:
                if dev is not None and not dev.running:       # the output went away
                    dev.close()
                    dev = None
                if dev is None:
                    dev = _open(voice)
                    log.info("sound: playing through %s", dev.backend)
                voice.hit(data)
        except Exception as e:
            if error is None or "output" not in error:
                log.warning("sound: %s", e)
            error = "no sound output found"
            raw = None                                       # look at it all again next time
            dev = None


def configure(values, start=True):
    """Take the sound_* settings. Works at once."""
    global _thread, error
    was = _want["file"]
    _want.update(on=True, touch=values["sound_touch"], hotkeys=values["sound_hotkeys"],
                 volume=values["sound_volume"], file=values["sound_file"])
    if not available():
        error = "needs the miniaudio package: pip install miniaudio"
        return
    if _thread is None and start:
        _thread = threading.Thread(target=_work, name="sound", daemon=True)
        _thread.start()
        _todo.put("load")
    elif was != _want["file"]:
        _todo.put("load")


def play(why="test"):
    """The click for a `why` of "touch" or "hotkeys", when that's on; "test": always."""
    if _thread is not None and _want.get(why, True):
        _todo.put("play")


def stop():
    global _thread
    t, _thread = _thread, None
    if t is not None:
        _todo.put("stop")
        t.join(1)
