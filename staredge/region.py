"""Where the server you're on is: US, EU, ASIA, AUS.

The shard's name has its data centre in it ("pub_use1b_13459838_220",
"pub-euw1b-sc-alpha-500-..."): Amazon's short codes, use1 = us-east-1. The game
doesn't say it any other way. It's where the server is, not who plays there.
The name comes with telemetry, so this needs no OCR and no console.

The same file is in StarEdge and SC_StreamDeckTelemetry: change both.
"""
import re

PLACES = {              # code: (label, side, place)
    "use1": ("US", "East", "Virginia"), "use2": ("US", "East", "Ohio"),
    "usw1": ("US", "West", "California"), "usw2": ("US", "West", "Oregon"),
    "euw1": ("EU", "West", "Ireland"), "euw2": ("EU", "West", "London"),
    "euw3": ("EU", "West", "Paris"), "euc1": ("EU", "Central", "Frankfurt"),
    "ape1": ("ASIA", "East", "Hong Kong"), "apse1": ("ASIA", "Southeast", "Singapore"),
    "apne1": ("ASIA", "Northeast", "Tokyo"), "apne2": ("ASIA", "Northeast", "Seoul"),
    "aps1": ("ASIA", "South", "Mumbai"),
    "apse2": ("AUS", "Southeast", "Sydney"),
}
RELEASES = {"pub": "Live Release", "ptu": "PTU"}
_CODE = re.compile(r"^[a-z]+[-_]([a-z]{3,5}\d)[a-z]?[-_]", re.I)
_WHOLE = re.compile(r"^([a-z]+)_([a-z]{3,5}\d[a-z]?)_(\d+)_(\d+)$", re.I)


def code(shard):
    """The data centre in a shard's name ("use1"), or None."""
    m = _CODE.match(shard or "")
    return m[1].lower() if m else None


def label(shard):
    """"US", "EU", "ASIA", "AUS"; a code that isn't known as it is ("SAE1"),
    not guessed; None without one."""
    c = code(shard)
    return PLACES[c][0] if c in PLACES else c and c.upper()


def place(shard):
    """The data centre's place ("Virginia"), or None."""
    return PLACES.get(code(shard), (None, None, None))[2]


def details(shard):
    """What the shard's name says, in words, to list: [(what, text)], what:
    region, release, build, shard. A name of another shape: only what's sure."""
    c, m = code(shard), _WHOLE.match(shard or "")
    out = []
    if c:
        out.append(("region", " - ".join(PLACES[c]) if c in PLACES else c.upper()))
    if m:
        out += [("release", RELEASES.get(m[1].lower(), m[1].upper())), ("build", m[3]), ("shard", m[4])]
    elif shard:
        out.append(("shard", shard))
    return out
