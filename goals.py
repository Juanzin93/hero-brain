"""The hero's goal: the one thing it is working towards for a few hours.

The game's numbers decide what is on offer, what reaching it means and when it is over; the model only
picks one and says why. Without the model (PC off) a plain rule picks. A goal changes how hunting
grounds are scored (style) or has the hero make runes for a while (train).
"""
import time

import hunt_choice

HOURS = {"quest": 2, "train": 2, "careful": 6, "explore": 6, "gold": 8, "level": 8}
MIN_STAY_S = 30 * 60     # not another goal sooner than this, unless it is reached


def situation(me, log, now):
    day = [t for t in log.trips if t["end"] and now - t["end"] < 86400]
    last = [t["area"] for t in log.trips[-30:]]
    top = max(set(last), key=last.count) if last else None
    return {"deaths_today": sum(1 for t, _ in log.kills if now - t < 86400),
            "killed_by": [m for t, m in log.kills if now - t < 86400 and m][-4:],
            "trips_today": len(day),
            "same_place_share": round(last.count(top) / len(last), 2) if last else 0.0,
            "level": me.get("level"), "gold": me.get("gold") or 0, "magic_level": me.get("magic_level"),
            "attack_runes": me.get("attack_runes") or 0, "rune_charges": me.get("rune_charges", 5 * (me.get("attack_runes") or 0)) or 0, "can_train": bool(me.get("can_train"))}


def options(me, log, done, now):
    """What it could set itself to do now: [{"kind", "text", "target"}]."""
    s = situation(me, log, now)
    mage = any(v in str(me.get("vocation") or "").lower() for v in ("sorcerer", "druid"))
    recent = [d["kind"] for d in done if now - d["ended"] < 6 * 3600]
    out = [{"kind": "level", "text": f"reach level {s['level'] + 1}", "target": s["level"] + 1}]
    target = max(300, (s["gold"] // 100 + 2) * 100)
    out.append({"kind": "gold", "text": f"save up {target} gold", "target": target})
    if mage and s["can_train"] and "train" not in recent:
        out.append({"kind": "train", "text": f"make runes and train toward magic level {s['magic_level'] + 1}",
                    "target": s["magic_level"] + 1})
    if s["deaths_today"] >= 2 and "careful" not in recent:
        out.append({"kind": "careful", "text": "go 6 hours without dying", "target": 6})
    if "quest" not in recent:
        # quest chests the game says he could fetch alone, if he is a match for what lives there
        failed = {d.get("target") for d in done if d["kind"] == "quest" and d.get("result") not in ("reached",) and now - d["ended"] < 3 * 86400}
        power = hunt_choice.power(me)
        fit = [q for q in me.get("quests") or [] if q.get("number") not in failed and power >= 0.8 * (q.get("guards_exp") or 0)
               and (q.get("weight") or 0) + 5 <= (me.get("free_cap") or 0)]
        for q in sorted(fit, key=lambda q: -((q.get("upgrade") or 0) * 20 + (q.get("sells_for") or 0) - (q.get("distance") or 0) / 5))[:2]:
            use = "better than what it wears" if q.get("upgrade") else f"sells for {q.get('sells_for')} gold"
            guards = ", ".join(q.get("guards") or []) or "nothing much"
            out.append({"kind": "quest", "text": f"get the {q['name']} from a quest chest", "target": q["number"],
                        "about": f"{use}; {q.get('distance')} tiles away, guarded by {guards}"})
    if s["same_place_share"] >= 0.5 and "explore" not in recent:
        out.append({"kind": "explore", "text": "hunt in 3 places it hasn't been lately", "target": 3})
    return out


def rule(opts, me, log, now):
    """Without the model."""
    s, kinds = situation(me, log, now), {o["kind"]: o for o in opts}
    if "careful" in kinds and s["deaths_today"] >= 3:
        return kinds["careful"], "too many deaths today"
    if "train" in kinds and s["rune_charges"] < 15:
        return kinds["train"], "almost out of runes"
    if s["rune_charges"] < 15 and s["gold"] < 100:
        return kinds["gold"], "no runes and no gold to make any"
    return kinds["level"], "getting stronger"


def start(option, why, me, log, now):
    return {**option, "why": why, "since": now, "until": now + HOURS[option["kind"]] * 3600,
            "from": {"level": me.get("level"), "gold": me.get("gold") or 0, "magic_level": me.get("magic_level")},
            "known": sorted({t["area"] for t in log.trips[-30:]}) if option["kind"] == "explore" else [], "trained": 0}


def ended(goal, me, log, now):
    """"" while it goes on, else how it ended."""
    if not goal:
        return "none"
    k, t = goal["kind"], goal["target"]
    if k == "level" and (me.get("level") or 0) >= t:
        return "reached"
    if k == "gold" and (me.get("gold") or 0) >= t:
        return "reached"
    if k == "train" and ((me.get("magic_level") or 0) >= t or (goal["trained"] and not me.get("can_train"))):
        return "reached"
    if k == "explore" and len({x["area"] for x in log.trips if x["end"] and x["start"] > goal["since"] and x["xp"] > 0}
                              - set(goal["known"])) >= t:
        return "reached"
    if k == "quest":
        for w, how, _ in log.quests:
            if w > goal["since"]:
                return "reached" if how == "done" else "failed"
        if not any(q.get("number") == t for q in me.get("quests") or []):
            return "no longer possible"
    if k == "careful" and any(w > goal["since"] for w, _ in log.kills):
        return "failed"
    if now >= goal["until"]:
        return "reached" if k == "careful" else "out of time"
    return ""


def style(goal):
    """How the goal bends the choice of hunting ground (see hunt_choice.score)."""
    kind = (goal or {}).get("kind")
    if kind == "explore":
        return {"explore": 4.0, "new": set(goal.get("known") or [])}
    # (gold: times the usual worth of a coin, see hunt_choice.score)
    return {"careful": {"careful": 2.5, "explore": 0.3}, "gold": {"gold": 3.5}}.get(kind, {})


def wants_training(goal, me, now):
    """Make runes now rather than hunt? (45 minutes at a time, at most every 90.)"""
    return bool(goal and goal["kind"] == "train" and me.get("can_train") and now - (goal.get("trained") or 0) > 90 * 60)


def saving(goal):
    """Hold on to the gold? The game then buys food, a life fluid and a few blank runes, and nothing else."""
    return bool(goal and goal["kind"] == "gold")


SCHEMA = {"type": "object", "properties": {"choice": {"type": "integer"}, "why": {"type": "string"}},
          "required": ["choice", "why"], "additionalProperties": False}


def prompt(name, me, opts, log, done, now):
    s = situation(me, log, now)
    past = "; ".join(f"{d['text']} ({d['result']})" for d in done[-5:]) or "none yet"
    system = (f"You decide what {name}, a level {s['level']} {str(me.get('vocation') or 'adventurer').lower()} in old-school Tibia 7.4, "
              "works towards for the next few hours. Think like a sensible player: a mage is weak without runes; runes need gold or "
              "blank runes; dying costs hours; doing one thing forever is dull. Pick exactly one option.")
    user = "\n".join([
        f"Level {s['level']}, magic level {s['magic_level']}, {s['rune_charges']} rune throws left, {s['gold']} gold.",
        f"Today: {s['trips_today']} hunts, {s['deaths_today']} deaths" + (f" (by {', '.join(s['killed_by'])})" if s["killed_by"] else "") + ".",
        f"{round(100 * s['same_place_share'])}% of the last hunts were in one place.",
        f"Earlier goals: {past}.", "", "Options:"] + [f"{i}. {o['text']}" + (f" ({o['about']})" if o.get("about") else "") for i, o in enumerate(opts)] +
        ["", "Answer with the option's number and, in under 12 plain words, why (as the character would put it: 'i keep dying', 'need gold for runes')."])
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


def schema_for(opts):
    return {**SCHEMA, "properties": {**SCHEMA["properties"], "choice": {"type": "integer", "enum": list(range(len(opts)))}}}
