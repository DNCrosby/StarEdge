"""Synthetic telemetry for trying the decks without the game.

Builds real TelemetryStreamResponse messages from the extracted schema, so
the same parsing and state code runs as with the game. One loop is ~90 s:
on foot (empty hand, then a mining multitool) -> boarding, landed -> takeoff -> flight ->
scan mode -> approach -> landed. DemoScreen makes up what OCR would read then, and
route_model() the contracts, so the overlay's panels show too.

With a 5.0 schema (staredge --demo --channel PTU) it also sends the 5.0
fields: master mode, a quantum jump (24-35 s), shields and hull, operator
mode, location, a tracked contract, game state and debug stats.
"""
import math
import threading
import time


LOOP_S = 92              # one round (DemoFeed.at)
SCAN = (47, 57)          # frame times in scan mode


ROCK = dict(mining_laser=0.62, rock_resistance=0.34, rock_instability=38.0, rock_quality=812,
            rock_mass=14_820, mining_hold=(19.4, 32), rock_resistance_mod=-0.25,
            rock_instability_mod=-0.1, rock_quality_of="38% GOLD", mining_head="Arbor MH1 Mining Laser",
            mining_modules=0.15, mining_items=[("GOLD (ORE)", 9.6), ("BEXALITE (RAW)", 6.3),
                                               ("INERT MATERIAL", 3.5)])

WRECK = dict(salvage_depot=(9.4, 12.0), salvage_yield=6.2, salvage_volume=1640.0, salvage_left=0.63,
             salvage_distance=38.0, salvage_rate=0.0135, salvage_efficiency=0.72,
             salvage_state="TARGET VALID", salvage_printer="PRINTING")

class DemoScreen:
    """What OCR would read off the screen: scan signatures, a rock, the player
    counts. In place of ocr.ScreenExtras."""
    status = "demo"

    def values(self):
        n = int(time.monotonic() / 5)
        return {"signature": (17925, 21500, 11475, 12000)[n % 4],
                "players": {"shard": 412 + n % 7, "server": 58 + n % 3},
                **ROCK, **WRECK}


DEMO_FLEET = {"DRAK_Cutlass_Black": 46, "MISC_Freelancer_MAX": 120, "ARGO_RAFT": 192,
              "RSI_Zeus_CL": 128, "MISC_Hull_A": 64, "MISC_Hull_B": 512, "RSI_Hermes": 288,
              "DRAK_Caterpillar": 576, "CRUS_Starlifter_C2": 696}
DEMO_PAY = {"a": 68_000, "b": 41_500, "c": 152_000}


def demo_extras(fresh=False):
    """Game.log's side made up: three hauling contracts and a cargo fleet. The
    app and the overlay share what you do with them through a file of the
    demo's own (`fresh`: start it over)."""
    from .contractinfo import Terms
    from .gamelog import LogExtras
    from .missions import Mission, Objective
    from .paths import STATE_DIR
    from .plan import MissionPrefs
    path = STATE_DIR / "demo_missions.json"
    if fresh:
        path.unlink(missing_ok=True)
    prefs = MissionPrefs(path)
    if fresh:
        real = MissionPrefs()              # your own fleet, if you've picked one
        prefs.cargo = dict(DEMO_FLEET, **{k: v for k, v in real.cargo.items() if v})
        prefs.fleet = list(real.fleet or DEMO_FLEET)
        prefs.ship = "DRAK_Cutlass_Black"
        prefs.save()
    ex = LogExtras(prefs)

    class Info:
        @staticmethod
        def terms(template):
            t = Terms()
            t.reward, t.minutes = DEMO_PAY.get(template), {"a": 48, "b": 95}.get(template)
            return t
    ex.info = Info()

    def mission(mid, title, *texts):
        return Mission(mid, title, {f"{mid}{i}": Objective(f"{mid}{i}", t)
                                    for i, t in enumerate(texts)}, template=mid)
    for m in (mission("a", "Small Cargo Haul: Quartz", "Collect Quartz from Everus Harbor",
                      "Deliver 0/39 SCU of Quartz to HUR-L1 Green Glade Station"),
              mission("b", "Local Delivery: Medical Supplies",
                      "Collect Medical Supplies from Everus Harbor",
                      "Deliver 0/6 SCU of Medical Supplies to Baijini Point"),
              mission("c", "Large Cargo Haul: Titanium", "Collect Titanium from Baijini Point",
                      "Deliver 0/88 SCU of Titanium to Port Tressler")):
        ex.missions.missions[m.id] = m
    ex.location, ex.armistice, ex.ok = "Everus Harbor", True, True
    return ex


def route_model():
    """What overlay.build() makes of the first two contracts, for pictures."""
    import tempfile
    from pathlib import Path

    from .overlay import build
    from .plan import MissionPrefs
    ex = demo_extras()
    ex.prefs = MissionPrefs(Path(tempfile.mkdtemp()) / "m.json")
    ex.prefs.ship, ex.prefs.cargo = "DRAK_Cutlass_Black", {"DRAK_Cutlass_Black": 46}
    del ex.missions.missions["c"]
    return build(ex, True)


class DemoFeed(threading.Thread):
    def __init__(self, schema, on_frame, on_status, hz=20, ship="DRAK_Cutlass_Black"):
        super().__init__(daemon=True, name="demo")
        self.ship = ship
        self.schema, self.on_frame, self.on_status, self.hz = schema, on_frame, on_status, hz
        self._stop = threading.Event()

    def stop(self):
        self._stop.set()

    def run(self):
        self.on_status("demo")
        t0 = time.monotonic()
        while not self._stop.is_set():
            self.on_frame(self.frame(self.at((time.monotonic() - t0) % LOOP_S)))
            self._stop.wait(1 / self.hz)

    @staticmethod
    def at(x):
        """x seconds into the loop -> the time of its frame: longer on foot,
        and slower through scan mode, to look round."""
        if x < 20:
            return x * 0.4
        x -= 12
        if x < SCAN[0]:
            return x
        n = SCAN[1] - SCAN[0]
        return SCAN[0] + (x - SCAN[0]) / 2 if x < SCAN[0] + 2 * n else x - n

    def frame(self, t):
        f = self.schema.Response()
        a = f.actor
        a.vitals.health.current, a.vitals.health.max = 100 - max(0, t - 60) * 4, 100
        a.vitals.oxygen.current, a.vitals.oxygen.max = 1.0, 1.0
        a.vitals.hunger.current, a.vitals.hunger.max = 72, 100
        a.vitals.thirst.current, a.vitals.thirst.max = 64, 100
        a.vitals.heart_rate = 70 + 30 * (8 < t < 60)
        a.environment.external_temperature = 21
        a.environment.breathable_atmosphere = True
        a.state.uec_balance = 1_234_567
        v5 = "operator_mode" in a.state.DESCRIPTOR.fields_by_name
        if v5:
            self.v5_common(f, t)
        if t < 8:
            a.state.locomotion = 1  # ON_FOOT
            if t >= 4:              # mining multitool in hand
                f.weapons.weapons.add().name = "grin_multitool_01_default_mining_000000000042"
            return f
        a.state.locomotion = 3      # SEATED
        a.state.crew_role = 1       # PILOT
        a.state.seat_name = "Pilot_Seat"

        v = f.vehicle.state
        v.name, v.class_name, v.type = self.ship + "_000123456789", self.ship, 1
        powered = t > 12
        v.power.powerplants = powered
        v.power.engines = powered
        v.power.shield_generators = powered and not (42 < t < 47)   # shields knocked out
        v.power.weapons = t > 25
        v.power.coolers = powered
        v.lights_enabled = 10 < t < 30 or t > 50
        fl = v.flight
        flying = 18 < t < 58
        gear_up = 22 < t < 48
        fl.state.is_landed = not flying
        fl.state.gear = (1 if gear_up else 3) if not (20 < t < 22 or 48 < t < 50) else (4 if t < 30 else 2)
        fl.state.vtol = 1
        fl.settings.ifcs_coupled.enabled = True
        fl.settings.ifcs_coupled.active = not (35 < t < 40)
        fl.settings.ifcs_g_safe.enabled = True
        fl.settings.ifcs_g_safe.active = True
        fl.settings.ifcs_cruise_mode.enabled = True
        fl.settings.ifcs_cruise_mode.active = 28 < t < 34
        ins = fl.instruments
        cruise = max(0.0, min(1.0, (t - 18) / 10)) * max(0.0, min(1.0, (58 - t) / 10))
        ins.speed = 220 * cruise
        ins.altitude = 900 + 4000 * cruise
        ins.radar_altitude = 3 + 4500 * cruise if flying else 2
        ins.vertical_speed_indicator = 40 * math.cos((t - 18) / 40 * math.pi) if flying else 0
        if hasattr(ins, "atmospheric_density"):     # in air the whole loop (kg/m3)
            ins.atmospheric_density = 1.2 * math.exp(-ins.altitude / 8000)
        # parked facing 247 deg, a slow turn through north in flight
        ins.heading = (247 + (150 * (1 - math.cos(min(1.0, max(0.0, (t - 18) / 40)) * math.pi)))
                       ) % 360 + 0.01
        ins.hydrogen_fuel = 1.0 - max(0, t - 12) / 70
        ins.quantum_fuel = 0.82
        ins.boost.reserves = 0.5 + 0.5 * math.sin(t / 3)
        ins.g_meter.current, ins.g_meter.max = 1.0 + 2.5 * (35 < t < 40), 9
        ann = v.annunciators
        for name in ("pwr", "wpn", "thr", "shld", "cool", "qdrv", "radr", "prox", "hit", "misl"):
            setattr(ann, name, 1 if powered else 2)
        if 36 < t < 41:
            ann.hit = 5      # MAJOR_FLASHING
            ann.shld = 4     # MINOR_ON
        if 42 < t < 47:
            ann.shld = 2     # OFF while powered -> offline
            ann.cool = 4     # MINOR_ON: overheating
        if t > 49:
            ann.prox = 3     # MINOR_FLASHING on approach
        w = f.weapons
        w.preset_index, w.preset_name = 0, "GUNS"
        w.settings.gimbals_locked = 30 < t < 45
        for i in range(4):
            wp = w.weapons.add()
            wp.name, wp.contained_in_preset = f"KLWE_LaserRepeater_S3_{i}_000000000{i}", True
            wp.is_powered = v.power.weapons
            wp.ready_to_fire = v.power.weapons and not (i == 3 and 36 < t < 44)
        for kind, n in ((1, max(0, 12 - int(36 < t) * 4 - int(44 < t) * 6)), (2, 3 if t > 40 else 6)):
            cm = w.countermeasures.add()
            cm.type, cm.amount = kind, n
        if 8 <= t < 8.2:
            f.events.events.add().type = 3  # ENTER_SEAT
        if v5:
            self.v5_vehicle(f, t, powered, flying)
        return f

    # ---- 5.0 fields ---------------------------------------------------------
    def v5_common(self, f, t):
        g = f.game
        g.state = 3                                  # IN_GAME
        g.debug.fps, g.debug.frame_time_ms = 58 + 4 * math.sin(t), 17
        d = g.debug
        d.network.ping_ms = 42 + 10 * math.sin(t / 5)
        d.main_thread_ms, d.render_thread_ms, d.gpu_ms = 11, 8, 14
        if "server" in d.DESCRIPTOR.fields_by_name:
            fps = 24 + 5 * math.sin(t / 9)
            d.server.fps, d.server.min_frame_time_ms, d.server.max_frame_time_ms = fps, 31, 58
            d.server.hitch_count = 12 + int(t > 40)
            d.vram.used_mb, d.vram.budget_mb = 9100, 15200
            d.shard_id = "pub_euw1b_00000000_010"
        st = f.actor.state
        st.operator_mode = 1 if t < 8 else (
            5 if 38 < t < 44 else 6 if SCAN[0] <= t < SCAN[1] else 2)   # INACTIVE / MISSILE / SCANNING / FLIGHT
        st.player_name = "Demo"
        loc = st.location
        on_ground = t < 18 or t > 58
        for i, name in enumerate(["Stanton", "Hurston"] + (["Lorville"] if on_ground else [])):
            n = loc.hierarchy.add()
            n.id, n.display_name = name.lower(), name
        loc.jurisdiction.display_name = "Hurston Dynamics"
        loc.armistice_zone = on_ground
        c = st.tracked_contract
        c.revision = 1
        d = c.details
        d.title, d.giver_name = "Deliver cargo to Port Olisar", "Covalex"
        d.current_objective.text = "Pick up 4 boxes"
        d.objectives_completed, d.objectives_total = 1, 3

    def v5_vehicle(self, f, t, powered, flying):
        v = f.vehicle.state
        nav = 23 < t < 35
        v.master_mode.mode = 1 if nav else 2         # NAVIGATION / SCM
        v.master_mode.spooled = nav and t > 24
        q = v.quantum_travel
        if not nav:
            q.state = 1                              # OFF
        elif t < 24:
            q.state = 2                              # IDLE
        elif t < 27:
            q.state = 3                              # ALIGNING
        elif t < 33:
            q.state = 4                              # TRAVELING
        else:
            q.state = 5                              # COOLDOWN
        q.spool_ratio = max(0.0, min(1.0, (t - 23) / 3)) if nav else 0.0
        q.calibration_ratio = max(0.0, min(1.0, (t - 24) / 2.5)) if nav else 0.0
        if 24 <= t < 33:
            q.destination.display_name = "ARC-L1 Wide Forest Station"
            left = max(0.0, 33 - t)
            q.eta_seconds = left if t >= 27 else 6.0
            q.remaining_distance_m = 41.7e9 * (left / 6 if t >= 27 else 1)
        sh = v.shields
        sh.level = 0.0 if not powered or 42 < t < 47 or nav else (0.45 if 36 < t < 42 else 1.0)
        sh.faces.extend([sh.level, min(1.0, sh.level + 0.1), max(0.0, sh.level - 0.2), sh.level])
        v.health = 1.0 if t < 37 else 0.82
