#!/usr/bin/env python3
"""Contracts from Game.log, and the route the deck and overlay show.

    .venv/bin/python tools/missions.py                 # contracts, values and the route
    .venv/bin/python tools/missions.py --at "Lorville" # plan from somewhere else
    .venv/bin/python tools/missions.py remove 2        # drop contract 2 (abandoned, etc.)
    .venv/bin/python tools/missions.py restore         # bring back every removed contract
    .venv/bin/python tools/missions.py capacity 64     # plan for a 64 SCU hold
    .venv/bin/python tools/missions.py capacity auto   # back to the wiki's number

Removed contracts are kept in ~/.config/sc-deck/missions.json; the deck and
the overlay pick the change up within a second.
"""
import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from staredge.gamelog import LogExtras          # noqa: E402
from staredge.paths import AutoChannel, game_log  # noqa: E402
from staredge.plan import money, short  # noqa: E402


def load(channel, path=None):
    ex = LogExtras(lookup_cargo=True)
    path = path or game_log(AutoChannel(channel)())
    with open(path, errors="replace") as f:
        for line in f:
            ex.feed(line)
    return ex, path


def show(ex, path, here=None):
    print(f"from {path}")
    cs = ex.contract_list()
    if not cs:
        print("no active contracts")
    for i, (mid, title, objs) in enumerate(cs, 1):
        print(f"{i}. {title or 'contract'}  [{mid[:8]}]")
        for o in objs:
            print(f"     {o.text}")
    hidden = ex.prefs.hidden
    if hidden:
        print(f"removed by hand: {', '.join(t or m[:8] for m, t in hidden.items())}")
    cap = ex.capacity()
    ship = ex.prefs.ship
    src = "set by hand" if ex.prefs.capacity_override else f"{ship or 'ship unknown'}, wiki"
    print(f"cargo hold: {cap if cap else 'unknown (no limit)'}{' SCU' if cap else ''} ({src})")
    r = ex.route([here] if here else None)
    if r.values:
        print("value:")
        for v in r.values.values():
            bits = [money(v.reward) + " aUEC" if v.reward else "payout unknown"]
            if v.on_the_way:
                bits.append("on the way")
            elif v.added_min:
                bits.append(f"adds {v.added_min:.0f} min")
            if v.per_hour():
                bits.append(f"{money(v.per_hour())}/h")
            if v.limit_left is not None:
                bits.append(f"{v.limit_left:.0f} min left" + (" (LATE on this route)" if v.late else ""))
            print(f"  {short(v.title)}: {', '.join(bits)}")
    if r.stops:
        rate = r.per_hour()
        print(f"route: {len(r.stops)} stops, ~{r.minutes:.0f} min, {r.gm:.0f} Gm"
              + (f", {money(r.reward)} aUEC ({money(rate)}/h)" if r.reward else "")
              + ("" if r.complete else ", INCOMPLETE"))
        for n, st in enumerate(r.stops, 1):
            where = "HERE " if st.here else ""
            leg = "" if st.here else (f"{st.leg_gm:.0f} Gm, " if st.leg_gm else "") + f"{st.leg_min:.0f} min"
            aboard = f"   → {st.load_after} SCU aboard" if st.load_after is not None and cap else ""
            print(f"  {n}. {where}{st.place}{f' ({st.body})' if st.body else ''}"
                  f"{f'  [{leg}, at {st.eta_min:.0f}m]' if leg else ''}")
            print(f"       {'; '.join(st.lines())}{aboard}")
    for level, text in r.warnings:
        print(f"  {'!' if level == 'caution' else '-'} {text}")


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--channel", default="auto")
    ap.add_argument("--log", metavar="FILE", help="read this Game.log (e.g. a saved copy)")
    ap.add_argument("--at", metavar="PLACE", help="plan from here (default: last place in Game.log)")
    sub = ap.add_subparsers(dest="cmd")
    rm = sub.add_parser("remove", help="drop a contract from the plan")
    rm.add_argument("number", type=int, help="its number in the list")
    sub.add_parser("restore", help="bring back every removed contract")
    cp = sub.add_parser("capacity", help="cargo hold size in SCU, or 'auto'")
    cp.add_argument("scu")
    args = ap.parse_args()

    ex, path = load(args.channel, args.log)
    if args.cmd == "remove":
        cs = ex.contract_list()
        if not 1 <= args.number <= len(cs):
            sys.exit(f"no contract {args.number} (there are {len(cs)})")
        mid, title, _ = cs[args.number - 1]
        ex.hide(mid)
        print(f"removed: {title or mid}")
    elif args.cmd == "restore":
        print(f"restored {ex.restore()} contract(s)")
    elif args.cmd == "capacity":
        p = ex.prefs
        p.refresh()
        if args.scu == "auto":
            p.capacity_override = None
        else:
            try:
                p.capacity_override = max(1, int(args.scu))
            except ValueError:
                sys.exit("capacity: a number of SCU, or 'auto'")
        p.save()
    if ex.info.enabled:
        ex.route([args.at] if args.at else None)   # starts payout lookups
        time.sleep(1.5)
        ex._route_key = None
    show(ex, path, args.at)


if __name__ == "__main__":
    main()
