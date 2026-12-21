"""Requests to the Star Citizen wiki API (api.star-citizen.wiki).

Used for cargo hold sizes (fleet.py, plan.py) and contract payouts
(contractinfo.py). Only ship class names and contract template ids are sent;
nothing else about you or the game.
"""
import urllib.error
import urllib.parse
import urllib.request

API = "https://api.star-citizen.wiki/api/v2/vehicles/"
USER_AGENT = "StarEdge/0.1 (Star Citizen telemetry on the Xeneon Edge)"
MAX_BYTES = 40_000_000
TIMEOUT = 20


class WikiError(Exception):
    pass


def _get(url, limit=MAX_BYTES):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
            data = r.read(limit + 1)
    except urllib.error.HTTPError as e:
        raise WikiError(f"{e.code} from {urllib.parse.urlsplit(url).netloc}") from None
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise WikiError(f"can't reach {urllib.parse.urlsplit(url).netloc}: "
                        f"{getattr(e, 'reason', e)}") from None
    if len(data) > limit:
        raise WikiError(f"{url} is larger than {limit} bytes")
    return data
