"""What the hero may change about himself: the habits and the rule menu, with their limits.

Whoever proposes a change (the model, a nudge), only what fits here is tried. The game checks the same
list again when it reads the file (src/learned.cpp: keep HABITS and HOOKS together).
"""
import json
import os
from pathlib import Path

# name: (usual, least, most, step, what it is)
HABITS = {
    "safe_health": (120, 80, 180, 10, "backs off below this many hit points"),
    "resume_above": (80, 60, 95, 5, "after backing off, rests until this health percent"),
    "heal_below": (50, 35, 75, 5, "strong heals and life fluids below this health percent"),
    "heal_gently_below": (80, 60, 95, 5, "cheap heals between fights below this health percent"),
    "rune_reserve": (10, 0, 40, 5, "rune throws kept back for trouble"),
    "rune_worth_exp": (18, 10, 60, 4, "throws no rune at a monster worth less experience than this"),
    "rune_tough_health": (80, 30, 200, 20, "always throws at a monster with this many hit points left"),
    "rune_more_in_sight": (2, 0, 4, 1, "throws when this many more monsters are in sight"),
    "hunt_minutes": (8, 4, 20, 2, "how long one hunt lasts"),
    "food_to_buy": (8, 2, 12, 2, "pieces of food bought at once"),
    "food_trip_minutes": (25, 5, 60, 5, "least minutes between small shopping trips"),
    "loot_room_oz": (40, 15, 120, 10, "capacity kept free for loot when buying"),
    "potion_gold": (300, 100, 800, 50, "buys life and mana fluids only with this much gold"),
    "blank_runes": (20, 5, 20, 5, "blank runes bought at once"),
    "charges_full": (60, 20, 150, 20, "buys no blank runes with this many rune throws left"),
    # the brain's own (hunt_choice.py)
    "explore": (10, 0, 30, 5, "how much he likes places he knows little of"),
    "death_weight": (100, 50, 400, 50, "how much a death counts against a place, in percent"),
    "repeat_penalty": (3, 0, 10, 1, "how soon he tires of hunting the same place"),
    "gold_worth": (3, 0, 12, 1, "how many experience points a gold coin looted is worth when choosing where to hunt"),
}

# hook: numbers {fact: (least, most)}, names {fact: what}, actions {action: what it does}, when it is asked
HOOKS = {
    "fight": {"asked": "every two seconds while monsters are after him",
              "numbers": {"health_percent": (0, 100), "mana_percent": (0, 100), "attackers": (0, 8), "monsters_in_sight": (0, 12),
                          "strongest_exp": (0, 500), "charges": (0, 200), "life_fluids": (0, 5), "food": (0, 12), "can_outrun": (0, 1),
                          "hunting": (0, 1), "underground": (0, 1), "level": (1, 100)},
              "names": {"attacker": "a monster after him"},
              "actions": {"retreat": "back away and rest", "drink_life_fluid": "drink a life fluid now", "heal_strong": "cast the strongest heal now",
                          "throw_rune": "throw runes at the target", "hold_runes": "throw no runes", "stop_trip": "give up this hunt or walk and go elsewhere"}},
    "target": {"asked": "for each monster he could attack next",
               "numbers": {"health_percent": (0, 100), "exp": (0, 500), "monster_health_percent": (0, 100), "distance": (0, 8), "company": (0, 8),
                           "charges": (0, 200), "level": (1, 100)},
               "names": {"monster": "the monster"},
               "actions": {"avoid": "leave it alone", "prefer": "go for it first"}},
    "buy": {"asked": "for each thing he is about to buy",
            "numbers": {"gold": (0, 5000), "free_cap": (0, 600), "charges": (0, 200), "food": (0, 12), "saving": (0, 1), "level": (1, 100)},
            "names": {"item": "food, life fluid, mana fluid, blank rune, rope or shovel"},
            "actions": {"skip": "don't buy it now", "limit": "buy at most this many"}},
    "shop": {"asked": "before he sets off to a shop",
             "numbers": {"gold": (0, 5000), "free_cap": (0, 600), "value": (0, 2000), "distance": (0, 500), "buying": (0, 1), "level": (1, 100)},
             "names": {"npc": "the shop's keeper"},
             "actions": {"skip": "don't go there for two hours"}},
    "area": {"asked": "for each place he could hunt next",
             "numbers": {"max_exp": (0, 500), "walk": (0, 600), "spawns": (0, 60), "crowd": (0, 5), "charges": (0, 200), "gold": (0, 5000),
                         "deaths_here": (0, 10), "in_a_row": (0, 10), "food": (0, 12), "level": (1, 100)},
             "names": {"monster": "a monster living there"},
             "actions": {"avoid": "not there", "prefer": "there rather than elsewhere"}},
}
ITEMS = {"food", "life fluid", "mana fluid", "blank rune", "a blank rune", "rope", "a rope", "shovel", "a shovel"}


# above these it is always so when the question is asked
ALWAYS = {"attackers": 1, "monsters_in_sight": 1, "strongest_exp": 5, "level": 2, "exp": 1, "spawns": 1, "max_exp": 5, "monster_health_percent": 1}


def learned_file():
    return Path(os.environ.get("LEARNED_FILE", "/root/bestserverretro/data/bot_state/_learned.json"))


_cache = (None, {"habits": {}, "rules": []})


def learned():
    """The file as it is now (checked); {} when there is none."""
    global _cache
    try:
        stamp = learned_file().stat().st_mtime_ns
        if _cache[0] != stamp:
            raw = json.loads(learned_file().read_text())
            habits = {k: clamp(k, v) for k, v in (raw.get("habits") or {}).items() if k in HABITS}
            _cache = (stamp, {"habits": habits, "rules": [r for r in (raw.get("rules") or []) if not check_rule(r)]})
    except (OSError, ValueError, TypeError):
        return {"habits": {}, "rules": []} if not learned_file().exists() else _cache[1]
    return _cache[1]


def habit(name):
    return learned()["habits"].get(name, HABITS[name][0])


def clamp(name, value):
    usual, least, most, step, _ = HABITS[name]
    return int(max(least, min(most, round(float(value) / step) * step if step > 1 else round(float(value)))))


def check_rule(r, monsters=None, npcs=None):
    """"" when the rule fits the menu, else what's wrong with it."""
    hook = HOOKS.get((r or {}).get("hook"))
    if not hook:
        return "no such hook"
    if r.get("action") not in hook["actions"]:
        return "no such action here"
    when = r.get("when")
    if not isinstance(when, list) or not 1 <= len(when) <= 4:
        return "one to four conditions"
    seen, said = {}, set()
    for c in when:
        key = (c.get("fact"), c.get("op"))
        if key in said and not (c.get("fact") == "attacker" or c.get("op") == "not"):
            return f"{c.get('fact')}: said twice"  # (one monster can't be two)
        said.add(key)
        fact, op, value = c.get("fact"), c.get("op"), c.get("value")
        if fact in hook["numbers"]:
            least, most = hook["numbers"][fact]
            if op not in ("<", ">") or not isinstance(value, (int, float)) or isinstance(value, bool):
                return f"{fact}: < or > a number"
            if not least <= value <= most or (op == "<" and value <= least) or (op == ">" and value >= most):
                return f"{fact} {op} {value} is out of range"
            if op == ">" and value < ALWAYS.get(fact, -1):
                return f"{fact} > {value} always holds"
            lo, hi = seen.get(fact, (least - 1, most + 1))
            lo, hi = (max(lo, value), hi) if op == ">" else (lo, min(hi, value))
            if hi - lo <= 0 or (hi - lo <= 1 and (least, most) != (0, 1) and lo >= least and hi <= most):
                return f"{fact}: can't hold"
            seen[fact] = (lo, hi)
        elif fact in hook["names"]:
            if op not in ("is", "not") or not isinstance(value, str) or not 2 <= len(value) <= 40:
                return f"{fact}: is or not a name"
            name = value.lower()
            if fact in ("monster", "attacker") and monsters is not None and name not in monsters:
                return f"no monster called {value}"
            if fact == "npc" and npcs is not None and name not in npcs:
                return f"no shop keeper called {value}"
            if fact == "item" and name not in ITEMS:
                return f"nothing called {value} to buy"
        else:
            return f"no fact called {fact}"
    if not any(c["fact"] in hook["numbers"] or c["op"] == "is" for c in when):
        return "too broad"
    if r["hook"] == "area" and r["action"] == "avoid" and not any(c["op"] == "is" or c["fact"] in ("deaths_here", "max_exp", "walk", "crowd") for c in when):
        return "too broad"
    if r["action"] == "limit" and not 1 <= float(r.get("value") or 0) <= 100:
        return "limit needs a number"
    return ""


def holds(rule, numbers, names):
    for c in rule["when"]:
        if c["op"] in ("<", ">"):
            v = numbers.get(c["fact"])
            if v is None or not (v < c["value"] if c["op"] == "<" else v > c["value"]):
                return False
        else:
            if (c["value"].lower() in names.get(c["fact"], ())) != (c["op"] == "is"):
                return False
    return True


def words(change):
    """A change in plain English, for the journal and the model."""
    if change["kind"] == "habit":
        return f"{change['name']} = {change['value']} ({HABITS[change['name']][4]})"
    r = change["rule"]
    conds = " and ".join(f"{c['fact'].replace('_', ' ')} {c['op']} {c['value']}" for c in r["when"])
    act = HOOKS[r["hook"]]["actions"][r["action"]] + (f" ({int(r['value'])})" if r["action"] == "limit" else "")
    return f"[{r['hook']}] when {conds}: {act}"


def signature(change):
    if change["kind"] == "habit":
        return f"habit:{change['name']}:{change['value']}"
    r = change["rule"]
    return "rule:" + json.dumps([r["hook"], r["action"], sorted((c["fact"], c["op"], round(c["value"] / 5) * 5 if isinstance(c["value"], (int, float)) and
                                                                abs(c["value"]) > 10 else c["value"]) for c in r["when"])], default=str)


def apply(base, change):
    out = {"habits": dict(base.get("habits") or {}), "rules": [dict(r) for r in base.get("rules") or []]}
    if change["kind"] == "habit":
        out["habits"][change["name"]] = change["value"]
    else:
        out["rules"].append(change["rule"])
    return out


def remove(base, change):
    out = {"habits": dict(base.get("habits") or {}), "rules": [dict(r) for r in base.get("rules") or []]}
    if change["kind"] == "habit":
        if change.get("before") is None:
            out["habits"].pop(change["name"], None)
        else:
            out["habits"][change["name"]] = change["before"]
    else:
        out["rules"] = [r for r in out["rules"] if r.get("id") != change["rule"]["id"]]
    return out


def write(data, path=None):
    path = Path(path or learned_file())
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=1))
    tmp.replace(path)
