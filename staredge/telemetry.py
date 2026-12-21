"""Client for Star Citizen's local telemetry API (gRPC, plaintext, loopback).

The schema is loaded at runtime from schema/<channel>/telemetry.desc, which
ensure_schema extracts from that channel's StarCitizen.exe whenever the
installed build changes, so a game patch needs no new code.
"""
import logging
import os
import re
import threading
import time
import xml.etree.ElementTree as ET
from pathlib import Path

import grpc
from google.protobuf import descriptor_pb2, descriptor_pool, message_factory

from . import paths
from .paths import SCHEMA_DIR, build_version, channels, game_log  # noqa: F401

log = logging.getLogger(__name__)

PACKAGE = "sc.game.telemetry.v1"
SERVICE = PACKAGE + ".GameTelemetryService"
DEFAULT_ADDRESS = "127.0.0.1:2942"
DEFAULT_SCHEMA = SCHEMA_DIR / "telemetry.desc"     # pre-channel location (LIVE)


def ensure_schema(channel):
    """schema/<channel>/telemetry.desc, (re)extracted from that channel's
    StarCitizen.exe when it's missing or from an older build."""
    out = SCHEMA_DIR / channel
    desc = out / "telemetry.desc"
    try:
        have = (out / "VERSION").read_text().strip()
    except OSError:
        have = None
    want = build_version(channel)
    exe = paths.game_root() / channel / "Bin64" / "StarCitizen.exe"
    if desc.exists() and (want is None or have == want):
        return desc
    if exe.exists():
        from .protos import extract
        log.info("extracting the %s telemetry schema (build %s, had %s)", channel, want, have)
        try:
            version, _ = extract(exe, out)
            log.info("%s telemetry schema: build %s", channel, version)
            return desc
        except Exception as e:      # keep going with whatever schema there is
            log.warning("couldn't extract the %s schema from %s: %s", channel, exe, e)
    if desc.exists():
        return desc
    if channel == "LIVE" and DEFAULT_SCHEMA.exists():
        return DEFAULT_SCHEMA
    raise FileNotFoundError(f"no telemetry schema for {channel}: install the game (or set its folder) so StarEdge can read it from StarCitizen.exe")

# Lines the game writes when it starts the service (wording differs by build).
_ADDR_PATTERNS = [
    re.compile(r"Local services server is running on (\S+:\d+)"),
    re.compile(r"GameTelemetryService\]: (\S+:\d+)"),
]
_PORT_PATTERN = re.compile(r"GRPC_CLIENT_SERVER_PORT=(\d+)")      # 5.0 logs only the port


class Schema:
    def __init__(self, path=DEFAULT_SCHEMA):
        path = Path(path)
        if not path.exists():
            raise FileNotFoundError(
                f"{path} is missing: StarEdge extracts it from StarCitizen.exe")
        fds = descriptor_pb2.FileDescriptorSet.FromString(path.read_bytes())
        self.pool = descriptor_pool.DescriptorPool()
        for f in fds.file:
            self.pool.Add(f)
        self.Request = self.cls("TelemetryStreamRequest")
        self.Response = self.cls("TelemetryStreamResponse")

    def has(self, name):
        try:
            self.pool.FindMessageTypeByName(f"{PACKAGE}.{name}")
            return True
        except KeyError:
            return False

    def cls(self, name):
        return message_factory.GetMessageClass(
            self.pool.FindMessageTypeByName(f"{PACKAGE}.{name}"))


def address_from_game_log(path):
    """The address of the telemetry server from the current Game.log, if the
    game logged one. Only used to find the port; no game state is read here."""
    try:
        with open(path, "r", errors="replace") as f:
            found = None
            for line in f:
                if "GRPC_CLIENT_SERVER_PORT" in line:
                    m = _PORT_PATTERN.search(line)
                    if m:
                        found = f"127.0.0.1:{m.group(1)}"
                if "GameTelemetry" in line or "Local services" in line:
                    for p in _ADDR_PATTERNS:
                        m = p.search(line)
                        if m:
                            found = m.group(1)
            return found
    except OSError:
        return None


PASSPHRASE_ENV = "SC_TELEMETRY_PASSPHRASE"


def passphrase(game_dir):
    """The 5.0+ telemetry passphrase. The game generates one when Game
    Telemetry is on and saves it in the profile (server.game.telemetry.
    passphrase); $SC_TELEMETRY_PASSPHRASE overrides it. None if there's none
    (LIVE 4.10 doesn't use one)."""
    if os.environ.get(PASSPHRASE_ENV):
        return os.environ[PASSPHRASE_ENV]
    profile = Path(game_dir) / "user" / "client" / "0" / "Profiles" / "default"
    for f in sorted(profile.glob("*.xml")):
        try:
            text = f.read_text(errors="replace")
        except OSError:
            continue
        if "passphrase" not in text.lower():
            continue
        try:
            for el in ET.fromstring(text).iter():
                a = {k.lower(): v for k, v in el.attrib.items()}
                if "passphrase" in a.get("name", "").lower() and a.get("value"):
                    return a["value"]
                for k, v in a.items():
                    if "passphrase" in k and v:
                        return v
        except ET.ParseError:
            log.warning("can't parse %s", f)
    return None


def telemetry_switched_on(game_dir):
    """False if the channel's user.cfg doesn't switch on Game Telemetry
    (5.0 needs server.game.telemetry.enabled = 1 there)."""
    try:
        text = (Path(game_dir) / "user.cfg").read_text(errors="replace")
    except OSError:
        return False
    for line in text.splitlines():
        key, _, val = line.split(";")[0].partition("=")
        if key.strip().lower() == "server.game.telemetry.enabled":
            return val.strip().lower() in ("1", "true")
    return False


class TelemetryClient(threading.Thread):
    """Reads TelemetryStream and hands each frame to on_frame(frame).
    Reconnects forever; on_status(str) reports the connection state."""

    def __init__(self, on_frame, on_status, channel, address=None, game_log=None):
        """`channel`: a channel name, or a callable giving one (AutoChannel),
        asked again on every (re)connect so it follows LIVE/PTU switches.
        `game_log` overrides the channel's Game.log."""
        super().__init__(daemon=True, name="telemetry")
        self.on_frame = on_frame
        self.on_status = on_status
        self.channel = channel if callable(channel) else (lambda: channel)
        self.fixed_address = address
        self.fixed_log = game_log
        self._schemas = {}
        self._stop = threading.Event()
        self._channel = None
        self._meta = None
        self._schema = None
        # Game actions this game lets apps trigger (5.0): name -> holdable.
        # Empty when not connected, or on 4.10 (keystrokes are used then).
        self.actions = {}

    def schema(self, ch):
        if ch not in self._schemas:
            self._schemas[ch] = Schema(ensure_schema(ch))
        return self._schemas[ch]

    def stop(self):
        self._stop.set()
        if self._channel:
            self._channel.close()

    def address(self, game_log):
        return self.fixed_address or address_from_game_log(game_log) or DEFAULT_ADDRESS

    def run(self):
        delay = 1.0
        last_status = None
        while not self._stop.is_set():
            ch = self.channel()
            glog = self.fixed_log or game_log(ch)
            addr = self.address(glog)
            got_frames = False
            secret = None
            try:
                schema = self.schema(ch)
                self._channel = grpc.insecure_channel(addr)
                call = self._channel.unary_stream(
                    f"/{SERVICE}/TelemetryStream",
                    request_serializer=schema.Request.SerializeToString,
                    response_deserializer=schema.Response.FromString,
                )
                secret = passphrase(Path(glog).parent)
                meta = (("authorization", f"Bearer {secret}"),) if secret else None
                self._meta, self._schema = meta, schema
                for frame in call(schema.Request(), metadata=meta):
                    if not got_frames:
                        got_frames = True
                        delay = 1.0
                        last_status = f"streaming from {addr} ({ch})"
                        self.on_status(last_status)
                        if schema.has("ListTriggerableActionsRequest"):
                            threading.Thread(target=self._load_actions, args=(self._channel,),
                                             daemon=True, name="actions").start()
                    self.on_frame(frame)
                status = "stream ended"
            except FileNotFoundError as e:          # no schema for this channel
                status = str(e)
            except grpc.RpcError as e:
                code = e.code() if hasattr(e, "code") else None
                if code == grpc.StatusCode.UNAVAILABLE:
                    status = f"no telemetry at {addr} ({ch})"
                elif code in (grpc.StatusCode.UNAUTHENTICATED, grpc.StatusCode.PERMISSION_DENIED):
                    status = ("telemetry wants a passphrase: none found in the game profile"
                              if not secret else "telemetry refused the passphrase")
                else:
                    status = f"telemetry error: {code.name if code else e}"
                if not got_frames and not telemetry_switched_on(Path(glog).parent):
                    status += (f": add server.game.telemetry.enabled = 1 to {ch}/user.cfg"
                               " and restart the game")
            finally:
                self.actions = {}
                if self._channel:
                    self._channel.close()
                    self._channel = None
            if self._stop.is_set():
                break
            if status != last_status:
                self.on_status(status)
                last_status = status
            self._stop.wait(delay)
            delay = min(delay * 1.5, 5.0)

    # ---- game actions (5.0) ----------------------------------------------
    def _load_actions(self, channel):
        """Ask the game which actions apps may trigger."""
        sch = self._schema
        try:
            call = channel.unary_unary(
                f"/{SERVICE}/ListTriggerableActions",
                request_serializer=sch.cls("ListTriggerableActionsRequest").SerializeToString,
                response_deserializer=sch.cls("ListTriggerableActionsResponse").FromString)
            resp = call(sch.cls("ListTriggerableActionsRequest")(), metadata=self._meta, timeout=5)
        except grpc.RpcError as e:
            log.info("game actions unavailable (%s): using keystrokes", e.code().name)
            return
        self.actions = {a.action_name: a.holdable for a in resp.actions}
        if self.actions:
            log.info("game actions: %d available, used instead of keystrokes where listed",
                     len(self.actions))
            log.info("game actions list: %s", " ".join(sorted(self.actions)))
        else:
            log.info("game actions: none allowed (Game Telemetry Actions off?): using keystrokes")

    def trigger(self, action, hold_ms=None):
        """Trigger a game action. Returns (ok, status name, message)."""
        channel, sch = self._channel, self._schema
        if channel is None or sch is None:
            return False, "NOT_CONNECTED", ""
        req = sch.cls("TriggerGameActionRequest")(action_name=action)
        if hold_ms and self.actions.get(action):
            req.hold_ms = int(hold_ms)
        try:
            call = channel.unary_unary(
                f"/{SERVICE}/TriggerGameAction",
                request_serializer=type(req).SerializeToString,
                response_deserializer=sch.cls("TriggerGameActionResponse").FromString)
            resp = call(req, metadata=self._meta, timeout=2)
        except grpc.RpcError as e:
            return False, e.code().name, e.details() or ""
        status = resp.DESCRIPTOR.fields_by_name["status"].enum_type \
            .values_by_number[resp.status].name.replace("TRIGGER_GAME_ACTION_STATUS_", "")
        return status == "OK", status, resp.message
