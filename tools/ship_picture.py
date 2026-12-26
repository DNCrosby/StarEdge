#!/usr/bin/env python3
"""Change the picture of a ship behind the Stream Decks' keys.

  tools/ship_picture.py RSI_Constellation_Mk5_Centaurus --list     # the wiki's pictures
  tools/ship_picture.py RSI_Constellation_Mk5_Centaurus --image 3  # use another one
  tools/ship_picture.py RSI_Constellation_Mk5_Centaurus --style photo
  tools/ship_picture.py RSI_Constellation_Mk5_Centaurus --from ~/Pictures/connie.png

The class name is what telemetry reports; the log says it when a picture is
fetched. The result goes to ships/ in the state folder, the source picture to
ships/originals/ there.
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from PIL import Image  # noqa: E402

from staredge.deck import pictures  # noqa: E402
from staredge.wiki import WikiError  # noqa: E402


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("ship_class")
    ap.add_argument("--list", action="store_true", help="list the wiki's pictures and exit")
    ap.add_argument("--image", type=int, default=0, help="which picture (see --list)")
    ap.add_argument("--style", choices=("blueprint", "photo"), default="blueprint")
    ap.add_argument("--from", dest="src", help="use a local picture instead of the wiki")
    a = ap.parse_args()
    try:
        if a.src:
            pictures.ORIGINALS.mkdir(parents=True, exist_ok=True)
            Image.open(Path(a.src).expanduser()).convert("RGB").save(
                pictures.ORIGINALS / f"{a.ship_class}.jpg", quality=92)
            print(pictures.render(a.ship_class, a.style, source=str(a.src)))
        elif a.list:
            name, imgs = pictures.lookup(a.ship_class)
            print(f"{name}: {len(imgs)} pictures")
            for i, img in enumerate(imgs):
                print(f"  {i}: {img['original_url']}")
        else:
            print(pictures.fetch(a.ship_class, a.image, a.style))
    except (WikiError, OSError) as e:
        sys.exit(str(e))


if __name__ == "__main__":
    main()
