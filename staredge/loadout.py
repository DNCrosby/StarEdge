"""What you carry, from Game.log's <AttachmentReceived> lines.

The game logs every item it attaches to your character, with its class, its
id and the port: at load-in the whole loadout, later each change. Ports:

    weapon_attach_hand_right      in your hand
    wep_stocked_N, wep_sidearm    on your back / hip
    utility_attach_N              multitool, tools
    magazine_attach               the magazine in a weapon (the weapon's line
                                  comes just before)
    magazine_attach_N             spare magazines on your armour
    medPen_attach_N, oxyPen_attach_N   medpens: the oxygen pen slots take
                                  them too, so the class tells what it is
    Armor_Helmet, Armor_Torso, Armor_Arms, Armor_Legs, Armor_Undersuit, backpack

A load-in or respawn logs your body first (Body_ItemPort), then everything on
it: what the body before it carried is forgotten there.

An item that moves logs again with its new port, so a spare magazine
reloaded into a gun leaves its armour slot and a medpen taken in hand leaves
its slot. Nothing is logged when a magazine is emptied, an item is used up
or dropped: an empty magazine still counts until it's replaced, and so does
the medpen in your hand until something else is. Rounds left aren't logged
at all.
"""
import re
import threading

ARMOUR_PORTS = ("Armor_Helmet", "Armor_Torso", "Armor_Arms", "Armor_Legs",
                "Armor_Undersuit", "backpack")
HAND = "weapon_attach_hand_right"
BODY = "Body_ItemPort"
_WEAPON_PORT = re.compile(r"^(wep_stocked_\d+|wep_sidearm|utility_attach_\d+)$")
_SPARE_MAG = re.compile(r"^magazine_attach_\d+$")
_PEN_PORT = re.compile(r"^(medPen|oxyPen)_attach_\d+$")
_MEDPEN = "crlf_consumable_healing"
_SLOT = re.compile(r"^(wep_|utility_attach_|magazine_attach_|medPen_attach_|oxyPen_attach_|Armor_|backpack$"
                   r"|weapon_attach_hand_right$)")


class Loadout:
    def __init__(self):
        self.lock = threading.Lock()
        self.reset()

    def reset(self):
        with self.lock:
            self._clear()

    def _clear(self):
        self.items = {}            # id -> [class, port, home port]
        self.slots = {}            # port -> id (ports that hold one item)
        self.loaded = {}           # weapon id -> magazine id
        self._last = None          # id of the last weapon / tool logged

    def attach(self, item_id, cls, port):
        with self.lock:
            if port == BODY:
                self._clear()
                return
            if port == "magazine_attach":
                self._drop(item_id)                 # left a spare slot, say
                w = self._last
                if w in self.items and cls.startswith(self.items[w][0].rsplit("_", 1)[0]):
                    self.loaded[w] = item_id
                self.items[item_id] = [cls, port, port]
                return
            if port in ("module_attach", "optics_attach") or not _SLOT.match(port):
                return
            old = self.slots.get(port)
            if old is not None and old != item_id:
                if (port == HAND and old in self.items
                        and _WEAPON_PORT.match(self.items[old][2])):
                    self.items[old][1] = self.items[old][2]      # back where it lives
                    self.slots[self.items[old][2]] = old
                else:
                    self._drop(old)                               # used up / replaced
            prev = self.items.get(item_id)
            if prev is not None and self.slots.get(prev[1]) == item_id:
                del self.slots[prev[1]]
            home = port if port != HAND else (prev[2] if prev else HAND)
            self.items[item_id] = [cls, port, home]
            self.slots[port] = item_id
            if _WEAPON_PORT.match(home) or port == HAND:
                self._last = item_id

    def remove(self, item_id):
        """Stored in a box or a locker."""
        with self.lock:
            self._drop(item_id)

    def _drop(self, item_id):
        it = self.items.pop(item_id, None)
        if it is not None and self.slots.get(it[1]) == item_id:
            del self.slots[it[1]]
        self.loaded.pop(item_id, None)
        for w, m in list(self.loaded.items()):
            if m == item_id:
                del self.loaded[w]

    def snapshot(self):
        """dict(weapons=[dict(cls, port, in_hand, mag)], spares={mag class: n},
        medpens=n, armour={port: class}, in_hand=class or None)."""
        with self.lock:
            weapons, spares, medpens, armour = [], {}, 0, {}
            for iid, (cls, port, home) in self.items.items():
                if _WEAPON_PORT.match(home) or (port == HAND and home == HAND
                                                and not cls.startswith("crlf_consumable")):
                    m = self.loaded.get(iid)
                    weapons.append({"cls": cls, "port": home, "in_hand": port == HAND,
                                    "mag": self.items[m][0] if m in self.items else None})
                elif _SPARE_MAG.match(port):
                    spares[cls] = spares.get(cls, 0) + 1
                elif _PEN_PORT.match(port) and cls.startswith(_MEDPEN):
                    medpens += 1
                elif port in ARMOUR_PORTS:
                    armour[port] = cls
            hand = self.slots.get(HAND)
            order = {"wep_stocked_2": 0, "wep_stocked_3": 1, "wep_stocked_1": 2,
                     "wep_sidearm": 3}
            weapons.sort(key=lambda w: (order.get(w["port"], 5), w["port"]))
            return {"weapons": weapons, "spares": spares, "medpens": medpens,
                    "armour": armour,
                    "in_hand": self.items[hand][0] if hand in self.items else None}
