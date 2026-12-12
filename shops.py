"""What a player would know about shops: who sells and buys what, for how much, near which town.

From the game's own files (data/bot_shops.json, made from the .npc scripts, and the hunting areas'
coordinates for which town a shop is in). Only what a question names is looked up.
"""
import json
import re
from pathlib import Path

ASKS = re.compile(r"\b(buy|sell|sells|selling|shop|shops|price|cost|costs|worth|how much|where|onde|comprar|vender|quanto|preço|preco|comprar|vende)\b", re.I)


class Shops:
    def __init__(self, data_dir):
        self.names = set()  # every item there is: "magic sword" isn't about a "sword"
        self.items = {}  # item name -> {"sells": [(price, npc, town)], "buys": [...]}
        data = Path(data_dir)
        try:
            npcs = json.loads((data / "bot_shops.json").read_text())["npcs"]
            areas = json.loads((data / "bot_state" / "_areas.json").read_text())
        except (OSError, ValueError, KeyError):
            return
        try:
            text = (data / "items" / "items.srv").read_text(encoding="latin-1")
            self.names = {re.sub(r"^(an?|the|some) ", "", n.lower()) for n in re.findall(r'^\s*Name\s*=\s*"([^"]+)"', text, re.M)}
        except OSError:
            pass
        areas = areas if isinstance(areas, list) else areas.get("areas", areas)
        areas = [a for a in (areas if isinstance(areas, list) else areas.values()) if isinstance(a, dict) and a.get("town")]
        for npc in npcs:
            near = sorted(areas, key=lambda a: max(abs(a["x"] - npc["x"]), abs(a["y"] - npc["y"])) + 40 * abs(a["z"] - npc["z"]))[:3]
            towns = [a["town"] for a in near]
            town = max(set(towns), key=towns.count) if towns else ""
            for side in ("sells", "buys"):
                for e in npc.get(side) or []:
                    item = re.sub(r"^(sell|buy)\s+", "", str(e.get("words") or "").lower()).strip()
                    if item and e.get("price"):
                        self.items.setdefault(item, {"sells": [], "buys": []})[side].append((int(e["price"]), npc["name"], town))

    def known(self, message, here=""):
        """Lines about the item a message asks about, nearest first; [] when it isn't about one."""
        low = " " + re.sub(r"[^a-z0-9' ]", " ", message.lower()) + " "
        if not ASKS.search(message):
            return []
        names = [i for i in self.names | set(self.items) if f" {i} " in low or f" {i}s " in low]
        item = max(names, key=len) if names else ""
        if item not in self.items:
            return []
        out = []
        for side, verb in (("sells", "sells"), ("buys", "buys")):
            offers = [o for o in set(self.items[item][side]) if (o[2] == "Rookgaard") == (here == "Rookgaard")]  # an island
            offers = sorted(offers, key=lambda o: (o[2] != here, o[0] if side == "sells" else -o[0]))[:2]
            for price, npc, town in offers:
                out.append(f"{npc}{' in ' + town if town else ''} {verb} {item} for {price} gold")
        return out
