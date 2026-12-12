"""What went wrong lately, by the hero's own log: problems with what each cost, worst first."""
import json
import time
from collections import Counter, defaultdict


def load(path, since):
    out = []
    try:
        with open(path, "rb") as f:
            f.seek(0, 2)
            f.seek(max(0, f.tell() - 12_000_000))
            for line in f.read().decode("utf-8", "ignore").replace("\0", "").splitlines():
                try:
                    e = json.loads(line)
                except ValueError:
                    continue
                if e.get("wall_time", 0) >= since:
                    out.append(e)
    except OSError:
        pass
    return out


def clock(t):
    return time.strftime("%H:%M:%S", time.localtime(t))


SHOW = ("from", "killed_by", "health_percent", "monsters_coming", "at", "charges", "spell", "area", "npc", "value", "for", "attackers", "attacker",
        "monster", "source", "rule", "seconds_left", "what", "phase", "event")


def line(e, t0):
    return f"{int(e['wall_time'] - t0):+}s {e['e']} " + json.dumps({k: e[k] for k in SHOW if k in e}, ensure_ascii=False)[:160]


def place(events, before, after):
    """Where he was, last known between two moments."""
    for e in reversed(events):
        if after <= e["wall_time"] <= before and all(k in e for k in ("x", "y", "z")) and e["e"] in ("situation", "travel", "task_start", "task_arrived"):
            return {"x": e["x"], "y": e["y"], "z": e["z"]}
    return None


def minutes(events, now):
    """Where the time went: hunting, walking to hunts, shopping by shop, the rest."""
    spent = defaultdict(float)
    state, since = "other", None
    for e in events:
        k, t = e["e"], e["wall_time"]
        new = {"task_start": "walking", "task_arrived": "hunting", "task_end": "other", "task_dropped_hurt": "other", "errand_start": "shop " + str(e.get("npc")),
               "errand_done": "other", "errand_failed": "other", "died": "other", "quest_start": "quest", "quest_done": "other", "quest_failed": "other",
               "magic_training": "making runes", "online": "other", "trip_stopped": "other"}.get(k)
        if new is None:
            continue
        if since is not None:
            spent[state] += min(30.0, (t - since) / 60)
        state, since = new, t
    return spent


def problems(events, rate, now, experience):
    """-> [{"kind", "title", "cost" (experience), "lines", "hooks", "habits", "incident", "names"}]"""
    out = []
    death_cost = max(500.0, 0.07 * experience)
    deaths = [i for i, e in enumerate(events) if e["e"] == "died" and not e.get("killer_is_player")]
    for i in deaths:
        e = events[i]
        t = e["wall_time"]
        before = [x for x in events[max(0, i - 120):i + 1] if t - 75 <= x["wall_time"] <= t and x["e"] not in ("travel", "eat", "loot", "use_link")]
        where = place(events[:i + 1], t - 25, t - 120)
        killer = str(e.get("killed_by") or "").lower()
        out.append({"kind": "death", "title": f"died to {e.get('killed_by')} at {clock(t)}", "cost": death_cost,
                    "lines": [line(x, t) for x in before[-28:]], "hooks": ["fight", "target", "area"],
                    "habits": ["safe_health", "resume_above", "heal_below", "rune_reserve", "rune_more_in_sight", "rune_tough_health", "death_weight"],
                    "incident": where and {**where, "t": t}, "names": sorted({killer} | {n for x in before for n in x.get("attacker") or []} - {""}), "t": t})
    # close calls that didn't end so
    last = 0
    for i, e in enumerate(events):
        if e["e"] == "situation" and e.get("health_percent", 100) < 25 and e["wall_time"] - last > 600 and not any(
                0 <= events[d]["wall_time"] - e["wall_time"] < 180 for d in deaths):
            last = t = e["wall_time"]
            before = [x for x in events[max(0, i - 120):i + 8] if t - 75 <= x["wall_time"] <= t + 20 and x["e"] not in ("travel", "eat", "loot", "use_link")]
            out.append({"kind": "close call", "title": f"down to {int(e['health_percent'])}% health at {clock(t)}", "cost": 0.3 * death_cost,
                        "lines": [line(x, t) for x in before[-24:]], "hooks": ["fight", "target", "area"],
                        "habits": ["safe_health", "resume_above", "heal_below", "rune_reserve", "rune_more_in_sight"],
                        "incident": (w := place(events[:i + 1], t - 20, t - 120)) and {**w, "t": t}, "names": sorted(e.get("attacker") or []), "t": t})
    # shops he can't get to
    started, fails, lost = {}, Counter(), defaultdict(float)
    for e in events:
        if e["e"] == "errand_start":
            started[e.get("npc")] = e["wall_time"]
        elif e["e"] == "errand_failed":
            n = e.get("npc")
            fails[n] += 1
            lost[n] += min(20.0, (e["wall_time"] - started.get(n, e["wall_time"])) / 60)
    for n, c in fails.items():
        if c >= 2:
            out.append({"kind": "shop out of reach", "title": f"didn't get to {n}'s shop, {c} times", "cost": lost[n] * rate,
                        "lines": [f"{c} tries failed, {lost[n]:.0f} minutes lost"], "hooks": ["shop"], "habits": [], "incident": None, "names": [str(n).lower()]})
    # time
    spent = minutes(events, now)
    total = sum(spent.values())
    if total >= 120:
        hunting = spent.get("hunting", 0.0)
        shops = sorted(((m, s) for s, m in spent.items() if s.startswith("shop ")), reverse=True)
        if hunting / total < 0.5:
            out.append({"kind": "little hunting", "title": f"hunted only {100 * hunting / total:.0f}% of the time", "cost": (0.5 * total - hunting) * rate * 0.5,
                        "lines": [f"{s}: {m:.0f} of {total:.0f} minutes" for s, m in sorted(spent.items(), key=lambda kv: -kv[1])[:8]],
                        "hooks": ["shop", "buy", "area"], "habits": ["hunt_minutes", "food_to_buy", "food_trip_minutes", "resume_above", "explore", "repeat_penalty"],
                        "incident": None, "names": [s[5:].lower() for _, s in shops[:3]]})
        walking = spent.get("walking", 0.0)
        if walking / total > 0.3:
            out.append({"kind": "much walking", "title": f"walked {100 * walking / total:.0f}% of the time", "cost": (walking - 0.2 * total) * rate * 0.5,
                        "lines": [f"walking {walking:.0f}, hunting {hunting:.0f} of {total:.0f} minutes"], "hooks": ["area"],
                        "habits": ["hunt_minutes", "explore", "repeat_penalty"], "incident": None, "names": []})
    # small purchases, again and again
    small = defaultdict(list)
    began = {}
    for e in events:
        if e["e"] == "errand_start":
            began[e.get("npc")] = e
        elif e["e"] == "errand_done" and e.get("npc") in began:
            b = began.pop(e["npc"])
            if b.get("buying") and (b.get("value") or 0) < 60:
                small[str(e["npc"])].append((e["wall_time"] - b["wall_time"]) / 60)
    count = sum(len(v) for v in small.values())
    mins = sum(sum(v) for v in small.values())
    if count >= 4 and total and mins / total > 0.1:
        out.append({"kind": "small errands", "title": f"{count} shopping trips under 60 gold, {mins:.0f} minutes", "cost": mins * rate * 0.6,
                    "lines": [f"{n}: {len(v)} trips, {sum(v):.0f} minutes" for n, v in small.items()], "hooks": ["shop", "buy"],
                    "habits": ["food_to_buy", "food_trip_minutes", "loot_room_oz", "blank_runes"], "incident": None, "names": [n.lower() for n in small]})
    # bought and thrown away
    bought = Counter()
    for e in events:
        if e["e"] == "errand_start" and e.get("buying"):
            for w in str(e.get("for") or "").lower().split(", "):
                bought[w.split(" ", 1)[1] if w[:1].isdigit() and " " in w else w] += 1
    for w, c in bought.items():
        if c >= 4 and w and w not in ("ham", "meat", "cheese", "bread", "fish", "brown mushroom"):
            out.append({"kind": "keeps buying", "title": f"bought {w} {c} times", "cost": c * 60.0, "lines": [f"{w}: {c} times"], "hooks": ["buy", "shop"],
                        "habits": ["potion_gold", "blank_runes", "charges_full"], "incident": None, "names": [w]})
    # hunts that came to nothing
    trips, cur = defaultdict(list), None
    monsters = {}
    for e in events:
        if e["e"] == "task_start":
            cur = {"area": e.get("area"), "t": e["wall_time"], "arrived": False}
        elif e["e"] == "task_arrived" and cur:
            cur["arrived"] = True
        elif e["e"] in ("task_dropped_hurt", "nothing_here") and cur:
            trips[cur["area"]].append((e["e"], (e["wall_time"] - cur["t"]) / 60))
            cur = None
        elif e["e"] == "engage" and cur and cur["arrived"] and e.get("monster"):
            monsters.setdefault(cur["area"], Counter())[str(e["monster"]).lower()] += 1
    for a, v in trips.items():
        if len(v) >= 3:
            out.append({"kind": "bad place", "title": f"turned back from place {a} {len(v)} times", "cost": sum(m for _, m in v) * rate + 0.05 * death_cost * len(v),
                        "lines": [f"{k} after {m:.0f} minutes" for k, m in v[-8:]], "hooks": ["area", "fight", "target"],
                        "habits": ["explore", "death_weight", "safe_health"], "incident": None, "names": [n for n, _ in monsters.get(a, Counter()).most_common(3)]})
    # players who spoil or help
    by = defaultdict(float)
    for e in events:
        if e["e"] == "affected":
            by[e.get("by")] += e.get("points") or 0
    out.sort(key=lambda p: -p["cost"])
    return out, {"minutes": {k: round(v) for k, v in spent.items()}, "deaths": len(deaths), "players": {k: round(v, 1) for k, v in by.items()}}


def situations(events):
    return [e for e in events if e["e"] == "situation"]
