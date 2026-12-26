"""Ship pictures from the Star Citizen wiki, turned into deck backdrops.

The wiki API (wiki.py) looks vehicles up by the same class name telemetry
reports (e.g. RSI_Constellation_Mk5_Centaurus) and lists the images on the
ship's starcitizen.tools page, main image first. That image is downloaded once,
kept in ships/originals/, and converted to ships/<CLASS>.png (blueprint style
by default), in the state folder. Pictures you put there yourself always win:
nothing is downloaded for a class that already has one.

Only the ship's class name is sent; nothing else about you or the game.
"""
import io
import json
import logging
import queue
import threading
import urllib.parse

from PIL import Image

from ..wiki import API, WikiError, _get
from . import backdrop, blueprint

log = logging.getLogger(__name__)

MEDIA_HOSTS = {"media.starcitizen.tools", "starcitizen.tools"}
ORIGINALS = backdrop.SHIPS_DIR / "originals"
WIDTH = 2048            # wiki thumbnail width to fetch (originals can be 3000+ px)


def lookup(ship_class):
    """(wiki name, [image dicts]) for a class, trying shorter prefixes
    (RSI_Constellation_Mk5_Centaurus_Wikelo -> ..._Centaurus) if needed."""
    name = ship_class
    while True:
        try:
            d = json.loads(_get(API + urllib.parse.quote(name), 5_000_000))["data"]
            imgs = [i for i in d.get("images") or [] if i.get("original_url")]
            return d.get("name") or name, imgs
        except WikiError as e:
            if "404" not in str(e) or name.count("_") < 2:
                raise
        name = name.rsplit("_", 1)[0]


def _image_urls(img):
    """Sized thumbnail first (smaller download), then the original."""
    urls = []
    thumb = img.get("thumbnail_url") or ""
    if "px-" in thumb:
        head, tail = thumb.rsplit("/", 1)
        urls.append(f"{head}/{WIDTH}px-{tail.split('px-', 1)[1]}")
    urls.append(img["original_url"])
    return [u for u in urls if urllib.parse.urlsplit(u).scheme == "https"
            and urllib.parse.urlsplit(u).hostname in MEDIA_HOSTS]


def download(img):
    """(PIL image, url) for one wiki image dict."""
    last = None
    for url in _image_urls(img):
        try:
            data = _get(url)
            pic = Image.open(io.BytesIO(data))
            pic.load()
            return pic, url
        except WikiError as e:      # e.g. no thumbnail that wide: use the original
            last = e
        except (OSError, Image.DecompressionBombError) as e:
            last = WikiError(f"not a usable image: {url} ({e})")
    raise last or WikiError("no downloadable image")


def fetch(ship_class, index=0, style="blueprint"):
    """Download a ship's wiki picture and write ships/<class>.png. Returns the path."""
    wiki_name, imgs = lookup(ship_class)
    if not imgs:
        raise WikiError(f"the wiki has no pictures of {wiki_name}")
    if not 0 <= index < len(imgs):
        raise WikiError(f"{wiki_name} has {len(imgs)} pictures (0-{len(imgs) - 1})")
    pic, url = download(imgs[index])
    ORIGINALS.mkdir(parents=True, exist_ok=True)
    pic.convert("RGB").save(ORIGINALS / f"{ship_class}.jpg", quality=92)
    return render(ship_class, style, source=url)


def render(ship_class, style="blueprint", source=""):
    """(Re)make ships/<class>.png from the kept original."""
    pic = Image.open(ORIGINALS / f"{ship_class}.jpg")
    out = blueprint.blueprint(pic) if style == "blueprint" else blueprint.photo(pic)
    return blueprint.save_picture(out, backdrop.SHIPS_DIR / f"{ship_class}.png", source)


class AutoFetcher(threading.Thread):
    """Fetches pictures in the background for ships that have none; each
    class is tried once per run."""

    def __init__(self, style="blueprint"):
        super().__init__(name="wiki", daemon=True)
        self.style = style
        self.q = queue.Queue()
        self.tried = set()

    def want(self, ship_class):
        if ship_class and ship_class not in self.tried:
            self.tried.add(ship_class)
            if backdrop.find_image(ship_class) is None:
                self.q.put(ship_class)

    def run(self):
        while True:
            cls = self.q.get()
            try:
                path = fetch(cls, style=self.style)
                log.info("backdrop for %s downloaded from the wiki: %s", cls, path.name)
            except WikiError as e:
                log.warning("no wiki backdrop for %s: %s", cls, e)
            except Exception:
                log.exception("wiki backdrop for %s failed", cls)
