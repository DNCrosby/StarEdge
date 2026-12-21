#!/usr/bin/env python3
"""The quantum jumps sc-deck has logged, and the estimates they give.

    .venv/bin/python tools/qtjumps.py            # per ship: jumps, fit, how good
    .venv/bin/python tools/qtjumps.py --jumps    # every jump as well

The log is ~/.local/state/sc-deck/quantum_jumps.jsonl (qtlog.py); delete a
ship's lines there to start it over (e.g. after fitting a new quantum drive).
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from staredge import qtlog  # noqa: E402


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--jumps", action="store_true", help="list every jump")
    ap.add_argument("--file", type=Path, default=qtlog.FILE)
    args = ap.parse_args()
    jumps = qtlog.load(args.file)
    if not jumps:
        print(f"No jumps logged yet in {args.file}")
        return
    model = qtlog.Model(jumps)
    for ship, js in sorted(model.by_ship.items(), key=lambda kv: -len(kv[1])):
        done = model.count(ship)
        f = model.get(ship)
        print(f"{ship}: {len(js)} jumps, {done} arrived")
        if f is None:
            ds = [j["distance_m"] for j in js if j.get("arrived") and j.get("distance_m")]
            need = max(0, qtlog.MIN_JUMPS - done)
            why = (f"needs {need} more arrived jump(s)" if need else
                   f"needs jumps of more different lengths (now {min(ds) / 1e9:.1f}"
                   f"–{max(ds) / 1e9:.1f} Gm, wants {qtlog.SPREAD:g}x apart)")
            print(f"    no estimate yet: {why}")
        else:
            game = f"{f.game_err_s:.1f} s" if f.game_err_s is not None else "none"
            print(f"    trip = {f.a:.1f} s + distance / {f.speed / 1e3:,.0f} km/s"
                  f"   miss: {f.err_s:.1f} s (game's ETA: {game})"
                  f"   in a jump: {'this estimate' if f.beats_game else 'the game ETA'}")
        if args.jumps:
            for j in js:
                d = j.get("distance_m")
                print(f"      {j['at']}  {(j.get('dest') or '?')[:28]:28} "
                      f"{d / 1e9 if d else 0:7.2f} Gm  {j.get('travel_s') or 0:6.1f} s"
                      f"  game ETA {j.get('game_eta_s') or '—'}"
                      f"{'' if j.get('arrived') else '  (cut short)'}")


if __name__ == "__main__":
    main()
