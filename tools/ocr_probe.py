#!/usr/bin/env python3
"""Find what OCR can read on the game screen, to set up ocr_regions.json.

    .venv/bin/python tools/ocr_probe.py                  # grab the game window once, read it all
    .venv/bin/python tools/ocr_probe.py --delay 5        # wait 5 s first (time to start spooling)
    .venv/bin/python tools/ocr_probe.py --image shot.png # read a screenshot instead
    .venv/bin/python tools/ocr_probe.py --watch 2        # every 2 s: read the configured regions

Each run saves the screenshot and each region's crop to --out, and prints
every text found with its box as window fractions (x0 y0 x1 y1): copy
those into a region's "box", and the words into its "match".
"""
import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from staredge.ocr import Engine, load_regions, match, percents, prepare, window_box  # noqa: E402
from staredge.screen import GameWindow, is_blank  # noqa: E402


def crop(img, box):
    W, H = img.size
    return img.crop((int(box[0] * W), int(box[1] * H), int(box[2] * W), int(box[3] * H)))


def regions_report(engine, img, regions, out=None, stamp=""):
    for name, cfg in regions.items():
        part = prepare(crop(img, window_box(cfg, img.size)), cfg.get("max_width", 1280))
        if out:
            part.save(out / f"{stamp}region_{name}.png")
        t0 = time.perf_counter()
        found = engine.read(part, detect=cfg.get("detect", True))
        ms = (time.perf_counter() - t0) * 1000
        texts = [t for t, sc, _ in found if sc >= cfg.get("min_score", 0.5)]
        extra = percents(texts, cfg.get("percent", {}), cfg.get("match"))
        print(f"  region {name} (when={cfg.get('when')}): "
              f"{match(texts, cfg.get('match', {}), cfg.get('ignore', ()))} {extra or ''}"
              f"   [{ms:.0f} ms]  read: {' | '.join(texts) or '-'}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--image", help="read this screenshot instead of the game window")
    ap.add_argument("--delay", type=float, default=0, help="seconds to wait before grabbing")
    ap.add_argument("--watch", type=float, metavar="SECONDS",
                    help="keep reading the configured regions every SECONDS")
    ap.add_argument("--out", default="ocr-probe", help="folder for screenshots and crops")
    ap.add_argument("--min-score", type=float, default=0.5)
    args = ap.parse_args()

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    engine, regions, win = Engine(threads=4), load_regions(), GameWindow()
    if not engine.available():
        sys.exit("rapidocr isn't installed here: run this with .venv/bin/python (after .venv/bin/pip install -r requirements-ocr.txt)")

    def grab():
        if args.image:
            from PIL import Image
            return Image.open(args.image).convert("RGB")
        img = win.grab()
        if img is None:
            sys.exit("no Star Citizen window found (is the game running, under X11/XWayland?)")
        if is_blank(img):
            print("warning: the capture is black; this window can't be read this way")
        return img

    if args.delay:
        print(f"grabbing in {args.delay:g} s ...")
        time.sleep(args.delay)

    if args.watch:
        print("watching the configured regions; Ctrl+C to stop")
        n = 0
        try:
            while True:
                img = grab()
                print(time.strftime("%H:%M:%S"))
                regions_report(engine, img, regions, out, stamp=f"{n:04d}_")
                n += 1
                time.sleep(args.watch)
        except KeyboardInterrupt:
            return

    img = grab()
    img.save(out / "screen.png")
    print(f"{img.size[0]}x{img.size[1]}, saved {out / 'screen.png'}")
    t0 = time.perf_counter()
    found = engine.read(prepare(img, 1920))
    print(f"whole window: {len(found)} texts in {(time.perf_counter() - t0) * 1000:.0f} ms")
    print("   score  x0    y0    x1    y1    text")
    for text, score, (x0, y0, x1, y1) in sorted(found, key=lambda f: (round(f[2][1], 2), f[2][0])):
        if score >= args.min_score:
            print(f"   {score:.2f}  {x0:.3f} {y0:.3f} {x1:.3f} {y1:.3f}  {text}")
    print("configured regions:")
    regions_report(engine, img, regions, out)


if __name__ == "__main__":
    main()
