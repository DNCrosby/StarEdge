"""Synthetic telemetry for trying the decks without the game.

Builds real TelemetryStreamResponse messages from the extracted schema, so
the same parsing and state code runs as with the game. One loop is ~70 s:
on foot (empty hand, then a mining multitool) -> boarding, landed -> takeoff -> flight -> approach -> landed.

With a 5.0 schema (staredge --demo --channel PTU) it also sends the 5.0
fields: master mode, a quantum jump (24-35 s), shields and hull, operator
mode, location, a tracked contract, game state and debug stats.
"""
import math
import threading
import time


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
            self.on_frame(self.frame((time.monotonic() - t0) % 70))
            self._stop.wait(1 / self.hz)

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
        g.debug.network.ping_ms = 42 + 10 * math.sin(t / 5)
        st = f.actor.state
        st.operator_mode = 1 if t < 8 else (5 if 38 < t < 44 else 2)   # INACTIVE / MISSILE / FLIGHT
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
