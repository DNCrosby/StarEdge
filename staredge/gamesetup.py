"""What Star Citizen needs before it sends telemetry, checked and fixed.

1. The RSI Launcher's environment (the game inherits it):

       GRPC_CLIENT_SERVER_ENABLED=true
       GRPC_CLIENT_SERVER_PORT=2942

   On Linux StarEdge's Launch button starts the LUG script with them; on
   Windows it can set them for your Windows user once, or start the
   launcher with them.

2. 5.0 and later also want, in each channel's user.cfg (the game doesn't
   take these from the environment):

       server.game.telemetry.enabled = 1
       server.game.telemetry.trigger.actions.enabled = 1
       server.game.telemetry.debug.displayinfo = 1     (the server panel's data)
"""
import logging
import re

from . import paths
from . import platform as plat

log = logging.getLogger(__name__)

TELEMETRY_ENV = {
    "GRPC_CLIENT_SERVER_ENABLED": "true",
    "GRPC_CLIENT_SERVER_PORT": "2942",
}
USER_CFG = {
    "server.game.telemetry.enabled": "1",
    "server.game.telemetry.trigger.actions.enabled": "1",
    "server.game.telemetry.debug.displayinfo": "1",
}
_LINE = re.compile(r"^\s*([\w.]+)\s*=\s*(\S+)")


def user_cfg_missing(channel):
    """The user.cfg settings a channel lacks (or has set otherwise)."""
    try:
        text = paths.user_cfg(channel).read_text(errors="replace")
    except OSError:
        text = ""
    have = {}
    for line in text.splitlines():
        m = _LINE.match(line)
        if m:
            have[m.group(1).lower()] = m.group(2)
    return [k for k, v in USER_CFG.items() if have.get(k.lower()) != v]


def add_user_cfg(channel):
    """Add (or correct) the telemetry lines in a channel's user.cfg, keeping
    everything else. Returns the settings written. The game reads the file
    when it starts."""
    path = paths.user_cfg(channel)
    missing = user_cfg_missing(channel)
    if not missing:
        return []
    try:
        lines = path.read_text(errors="replace").splitlines()
    except OSError:
        lines = []
    keys = {k.lower() for k in missing}
    lines = [ln for ln in lines if not (_LINE.match(ln) and _LINE.match(ln).group(1).lower() in keys)]
    if lines and lines[-1].strip():
        lines.append("")
    lines.append("; Star Citizen telemetry (added by StarEdge)")
    lines += [f"{k} = {USER_CFG[k]}" for k in missing]
    path.write_text("\n".join(lines) + "\n")
    log.info("user.cfg: added %s to %s", ", ".join(missing), path)
    return missing


def launcher_missing():
    """(what's running, [telemetry settings it was started without]) or
    (what's running, None) when its environment can't be read, or
    (None, []) when neither the game nor the launcher runs."""
    game = paths.running_game_channel()
    procs = plat.find_processes(paths.LAUNCHER_EXE)
    if game:
        pid, what = game[0], f"Star Citizen ({game[1] or '?'})"
    elif procs:
        pid, what = min(p for p, _ in procs), "the RSI Launcher"
    else:
        return None, []
    env = plat.process_env(pid)
    if env is None:
        return what, None
    return what, [k for k, v in TELEMETRY_ENV.items() if env.get(k, "").lower() != v.lower()]


def launch():
    """Start the game the platform's way, with the telemetry settings."""
    if paths.running_game_channel():
        raise RuntimeError("Star Citizen is already running")
    from . import settings
    return plat.launch_game(settings.load(), TELEMETRY_ENV)
