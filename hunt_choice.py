"""Where the hero hunts next, by numbers: experience per minute over whole trips (the walk there, trips
that failed, and what dying cost), from its own log; an estimate from its skills where it hasn't been.
Gold looted a minute counts too (habit gold_worth: experience points per coin; more while saving up):
wolves were his best experience and paid nothing, so he saved for runes for hours at 2 gold an hour.

choose(request, trips) -> (area, scored list). No model involved, so it works with the PC off.
"""
import json
import math
import time
from pathlib import Path

import menu

HUNT_MINUTES = 8.0        # a hunt's usual length, for places without a history
LEARN_MINUTES = 30.0      # how many minutes of hunting a kind of monster outweigh the estimate for it
RUNE_RESERVE = 10         # throws it keeps for trouble (see autonomous_players.cpp)
PRIOR_MINUTES = 25.0      # how many minutes of its own experience outweigh the estimate
AGE_HALF_LIFE_S = 4 * 86400
LEVEL_SPAN = 6.0          # trips made this many levels ago count about a third
DEATH_MINUTES = 10.0      # getting going again after a death
XP_PER_EXP_POINT = 2.2    # experience a minute per point of the toughest monster, for a hunter who is up to it
# (habits, see menu.py: explore 10, death_weight 100 %, repeat_penalty 3 off for each of the last hunts in a row)


class TripLog:
    """The hero's trips, read from its event log as it grows."""

    def __init__(self, path):
        self.path, self.pos, self.trips, self.kills, self.cur, self.last_end = Path(path), 0, [], [], None, None
        self.quests = []  # (when, "done" or "failed", its name)

    def update(self):
        try:
            size = self.path.stat().st_size
        except OSError:
            return self
        if size < self.pos:
            self.__init__(self.path)
        with self.path.open("rb") as f:
            f.seek(self.pos)
            data = f.read()
        cut = data.rfind(b"\n") + 1
        self.pos += cut
        for line in data[:cut].decode("utf-8", "ignore").replace("\0", "").splitlines():
            try:
                self.add(json.loads(line))
            except ValueError:
                continue
        return self

    def add(self, e):
        kind, t = e.get("e"), e.get("wall_time", 0)
        if kind in ("quest_done", "quest_failed"):
            self.quests = (self.quests + [(t, kind[6:], str(e.get("quest") or ""))])[-50:]
        if kind == "task_start":
            self.close(t)
            self.cur = {"area": e.get("area"), "level": e.get("level", 1), "start": t, "arrived": None, "xp": 0.0, "gold": 0.0,
                        "end": None, "died": False, "monster": "", "unreachable": False}
        elif kind == "loot" and self.cur:
            self.cur["gold"] += max(0.0, float(e.get("gold") or 0))
        elif kind == "nothing_here" and self.cur:
            self.cur["unreachable"] = True
        elif kind == "task_arrived" and self.cur:
            self.cur["arrived"] = self.cur["arrived"] or t
        elif kind == "task_dropped_hurt" and self.cur:
            self.cur["hurt"] = True
            if e.get("phase") != "hunt":  # (a hunt's end follows, with what it earned)
                self.close(t)
        elif kind == "task_end" and (self.cur or e.get("died")):
            if self.cur and not e.get("died"):
                if self.cur["arrived"]:
                    self.cur["xp"] = max(0.0, float(e.get("reward") or 0)) * max(1.0, (t - self.cur["arrived"]) / 60)
                self.cur["unreachable"] = self.cur["unreachable"] or bool(e.get("unreachable"))
            self.close(t)
        elif kind == "died":
            # the trip it was on, or had just ended or turned back from (ten minutes)
            trip = self.cur or (self.last_end if self.last_end and t - self.last_end["end"] < 600 else None)
            if trip and not e.get("killer_is_player"):
                trip["died"] = True
                trip["monster"] = str(e.get("killed_by") or "")
                trip["end"] = max(trip["end"] or t, t)
            self.kills.append((t, str(e.get("killed_by") or "").lower()))
            self.close(t)
        elif kind in ("online", "task_resume"):
            self.close(t if self.cur and t - self.cur["start"] < 3600 else None)

    def close(self, t):
        if self.cur and t is not None:
            self.cur["end"] = t
            self.trips.append(self.cur)
            self.last_end = self.cur
            del self.trips[:-1500]
        self.cur = None


def power(me):
    """What it can fight comfortably, in the experience a monster is worth: by magic, or by weapon."""
    level, voc = me.get("level") or 1, str(me.get("vocation") or "").lower()
    melee = (me.get("melee_skill") or 10) * (me.get("weapon_attack") or 8) * 0.055 + level * 0.4
    dist = (me.get("distance_skill") or 10) * 1.5 + level * 0.5 if "paladin" in voc else 0
    magic = 0
    if "sorcerer" in voc or "druid" in voc:
        # as far as its runes go: all of it with forty throws to spare, none with only the reserve
        spare = max(0.0, (me.get("rune_charges") or 0) - RUNE_RESERVE)
        full = melee + (2 * level + 3 * (me.get("magic_level") or 0)) * 0.4  # (weapon and a missile, turn by turn)
        magic = melee + (full - melee) * min(1.0, spare / 40)
    toughness = ((me.get("max_health") or 150) / 250 + (me.get("armor") or 0) / 25 + (me.get("shielding") or 10) / 40) / 3
    return max(melee, dist, magic) * min(1.4, max(0.6, toughness))


def fit(max_exp, p):
    """1 for what it handles, falling to 0.05 for twice what it handles."""
    return max(0.05, min(1.0, 1.0 - (max_exp / max(1.0, p) - 0.9) * 0.9))


def weight(me, t, now):
    return 0.5 ** ((now - t["end"]) / AGE_HALF_LIFE_S) * math.exp(-abs((me.get("level") or 1) - t["level"]) / LEVEL_SPAN)


def main_monster(area):
    """What an area is about: where most of its experience is."""
    m = area.get("monsters") or {}
    return max(m, key=lambda n: (m[n], n)) if m else ""


def estimate(me, area, p):
    """Experience a minute, the walk included, going by the monsters and its skills."""
    max_exp = float(area.get("max_exp") or 1)
    walk = float(area.get("walk", area.get("distance", 100)) or 0)
    spawns = sum((area.get("monsters") or {}).values()) or 1
    rate = XP_PER_EXP_POINT * max_exp * fit(max_exp, p) * min(1.0, 0.4 + spawns / 10) / (1 + float(area.get("crowd") or 0))
    return rate * HUNT_MINUTES / (HUNT_MINUTES + walk / 60)


def learned(me, areas, trips, now):
    """How its own trips turned out against the estimates: {main monster: factor}, and "" for all of them."""
    p = power(me)
    by_id = {a.get("id"): a for a in areas}
    got, said = {}, {}
    for t in trips:
        a = by_id.get(t["area"])
        if not a or not t["end"] or not t["arrived"] or t["unreachable"]:
            continue
        w = weight(me, t, now)
        minutes = max(0.5, min(60.0, (t["end"] - t["start"]) / 60))
        for key in ("", main_monster(a)):
            got[key] = got.get(key, 0.0) + w * t["xp"]
            said[key] = said.get(key, 0.0) + w * minutes * max(1.0, estimate(me, a, p))
    out = {}
    for key in sorted(got):  # "" first: the others lean on it while little is known of them
        base = out.get("", 1.0)
        lean = LEARN_MINUTES * 40.0  # minutes at a usual rate
        out[key] = max(0.3, min(1.5, (got[key] + base * lean) / (said[key] + lean)))
    return out


def score(me, area, trips, kills, now, style=None, factors=None):
    style = style or {}
    factors = factors or {}
    max_exp = float(area.get("max_exp") or 1)
    p = power(me)
    lv = float(me.get("level") or 1)
    loss = 0.07 * float(me.get("experience") or max(0.0, (50 * lv ** 3 - 300 * lv ** 2 + 850 * lv - 600) / 3)) * style.get("careful", 1.0) * menu.habit("death_weight") / 100  # about what a death takes
    walk = float(area.get("walk", area.get("distance", 100)) or 0)
    f = fit(max_exp, p)
    prior = estimate(me, area, p) * factors.get(main_monster(area), factors.get("", 1.0))
    killers = [m for t, m in kills if now - t < 3 * 86400]
    risk = 0.02 + 0.12 * (1 - f) + 0.06 * sum(1 for m in killers if m in (area.get("monsters") or {}))
    # coins a minute, if it kills as fast as the estimate says (counting each kill as the toughest monster)
    prior_gold = max(0.0, prior) / max(1.0, max_exp) * float(area.get("gold_per_kill") or 0)
    prior -= min(0.5, risk) * loss / (HUNT_MINUTES + walk / 60)

    xp = gold = minutes = n = deaths = 0.0
    for t in trips:
        if t["area"] != area.get("id") or not t["end"]:
            continue
        w = weight(me, t, now)
        n += w
        xp += w * t["xp"]
        gold += w * t.get("gold", 0.0)
        minutes += w * (60.0 if t["unreachable"] else 0.0)  # (no getting at what lives there)
        minutes += w * (max(0.5, min(60.0, (t["end"] - t["start"]) / 60)) + (DEATH_MINUTES if t["died"] else 0))
        if t["died"]:
            deaths += w
            xp -= w * loss
    rate = (xp + prior * PRIOR_MINUTES) / (minutes + PRIOR_MINUTES)
    gold_rate = (gold + prior_gold * PRIOR_MINUTES) / (minutes + PRIOR_MINUTES)
    # what the coins are worth to it (runes, food, fluids), in experience a minute; scaled by fit so
    # gold is never a reason to hunt what it can't handle
    worth = menu.habit("gold_worth") * style.get("gold", 1.0) * gold_rate * f
    total = sum(1 for t in trips if t["end"] and now - t["end"] < AGE_HALF_LIFE_S)
    explore = menu.habit("explore") * style.get("explore", 1.0) * math.sqrt(math.log(total + 2) / (n + 1)) * f
    if "new" in style and area.get("id") in style["new"]:
        explore -= 25.0  # been there lately: somewhere else
    row = 0
    for t in reversed(trips):
        if t["area"] != area.get("id"):
            break
        row += 1
    return {"id": area.get("id"), "score": round(rate + worth + explore - menu.habit("repeat_penalty") * min(row, 8), 1), "rate": round(rate, 1),
            "gold": round(gold_rate, 2),
            "estimate": round(prior, 1), "trips": round(n, 1), "deaths": round(deaths, 1), "fit": round(f, 2), "in_a_row": row}


def choose(me, areas, log, now=None, style=None):
    now = now or time.time()
    factors = learned(me, areas, log.trips, now)
    rows = [score(me, a, log.trips, log.kills, now, style, factors) for a in areas]
    rules = [r for r in menu.learned()["rules"] if r["hook"] == "area"]
    for row, a in zip(rows, areas) if rules else ():
        m = a.get("monsters") or {}
        numbers = {"max_exp": a.get("max_exp") or 0, "walk": a.get("walk", a.get("distance", 0)) or 0, "spawns": sum(m.values()), "crowd": a.get("crowd") or 0,
                   "charges": me.get("rune_charges") or 0, "gold": me.get("gold") or 0, "food": me.get("food") or 0, "level": me.get("level") or 1,
                   "deaths_here": sum(1 for t in log.trips if t["area"] == a.get("id") and t["died"] and t["end"] and now - t["end"] < 3 * 86400),
                   "in_a_row": row["in_a_row"]}
        for r in rules:
            if menu.holds(r, numbers, {"monster": {n.lower() for n in m}}):
                row["score"] = round(row["score"] + (25 if r["action"] == "prefer" else -1000), 1)
                row.setdefault("rules", []).append(r.get("id"))
    rows.sort(key=lambda r: -r["score"])
    return (next(a for a in areas if a["id"] == rows[0]["id"]), rows) if rows else (None, [])
