"""The hero looks over his own play and changes himself -- within menu.py, and only by what proves better.

  notice    evidence.py: deaths, close calls, time and gold wasted, each with its cost
  propose   the PC's model picks changes from the menu for one problem (a plain nudge without the model)
  test      lab.py: copies of him with and without it, side by side, until it is clearly better or not
  live      a day's trial; undone by itself if he earns much less or dies more
  journal   /srv/hero_journal/journal.json, shown on the website's staff page, which can veto and pause
"""
import asyncio
import json
import logging
import math
import os
import random
import re
import sys
import time
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import menu  # noqa: E402
from self_review import evidence, lab  # noqa: E402

STATE = Path(__file__).resolve().parent / "state.json"
JOURNAL = Path("/srv/hero_journal")
LOG = Path("/root/bestserverretro/recordings/bot/Cedric.jsonl")
OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://127.0.0.1:11434")
MODEL = os.environ.get("REVIEW_MODEL", "qwen3:8b")
HERO = 999000102
REVIEW_EVERY = 3 * 3600
LOOK_BACK = 36 * 3600
PAIRS_MIN, PAIRS_MAX = 4, 10
INCIDENT_S, GENERAL_S = 240, 1500
TRIAL_HOURS = 24
log = logging.getLogger("review")

try:
    S = json.loads(STATE.read_text())
except (OSError, ValueError):
    S = {}
for k, v in {"tried": {}, "vetoed": [], "queue": [], "trial": None, "experiment": None, "kept": [], "samples": [], "journal": [], "paused": False,
             "reviewed": 0, "bugs": []}.items():
    S.setdefault(k, v)


def save():
    tmp = STATE.with_suffix(".tmp")
    tmp.write_text(json.dumps(S, indent=1))
    tmp.replace(STATE)
    JOURNAL.mkdir(exist_ok=True)
    live = menu.learned()
    out = {"updated": int(time.time()), "paused": S["paused"], "journal": S["journal"][-300:], "trial": S["trial"], "experiment": S["experiment"],
           "queue": S["queue"], "kept": S["kept"], "bugs": S["bugs"][-40:],
           "habits": [{"name": n, "value": v, "usual": menu.HABITS[n][0], "about": menu.HABITS[n][4]} for n, v in live["habits"].items()],
           "rules": [{"id": r.get("id"), "words": menu.words({"kind": "rule", "rule": r})} for r in live["rules"]]}
    tmp = JOURNAL / "journal.tmp"
    tmp.write_text(json.dumps(out, indent=1))
    tmp.chmod(0o644)
    tmp.replace(JOURNAL / "journal.json")


def write(kind, text, **more):
    log.info("%s: %s", kind, text)
    S["journal"] = (S["journal"] + [{"t": int(time.time()), "kind": kind, "text": text, **more}])[-600:]
    save()


# ---- how he is doing -------------------------------------------------------------------------
def sample():
    r = lab.sh(f"mysql -N -e \"SELECT experience FROM bestserverretro.players WHERE id={HERO}; SELECT COUNT(*) FROM bestserverretro.players_online "
               f"WHERE player_id={HERO}\"").stdout.split()
    if len(r) == 2:
        S["samples"] = (S["samples"] + [[int(time.time()), int(r[0]), int(r[1])]])[-3000:]


def rate(since, until):
    """Net experience an hour while online, and how many hours that covers."""
    hours = gained = 0.0
    for (t0, e0, o0), (t1, e1, o1) in zip(S["samples"], S["samples"][1:]):
        if t0 >= since and t1 <= until and o0 and o1 and t1 - t0 < 1800:
            hours += (t1 - t0) / 3600
            gained += e1 - e0
    return (gained / hours if hours else 0.0), hours


def deaths(since, until):
    return sum(1 for e in evidence.load(LOG, since) if e["e"] == "died" and not e.get("killer_is_player") and e["wall_time"] <= until)


# ---- proposing ---------------------------------------------------------------------------------
def schema(p, kind, hook=None):
    """The form the model fills in: a habit, or a rule for one hook (so only that hook's facts and actions)."""
    text = {"why": {"type": "string"}, "expect": {"type": "string"}}
    if kind == "habit":
        props = {**text, "habit": {"type": "string", "enum": p["habits"]}, "habit_value": {"type": "integer"}}
    else:
        k = menu.HOOKS[hook]
        number = {"type": "object", "additionalProperties": False, "required": ["fact", "op", "number"], "properties": {
            "fact": {"type": "string", "enum": list(k["numbers"])}, "op": {"type": "string", "enum": ["<", ">"]}, "number": {"type": "number"}}}
        name = {"type": "object", "additionalProperties": False, "required": ["fact", "op", "name"], "properties": {
            "fact": {"type": "string", "enum": list(k["names"])}, "op": {"type": "string", "enum": ["is", "not"]},
            "name": {"type": "string", "enum": fitting(p, hook) or ["nobody"]}}}
        props = {**text, "action": {"type": "string", "enum": list(k["actions"])}, "conditions": {
            "type": "array", "minItems": 1, "maxItems": 3, "items": {"anyOf": [number, name] if fitting(p, hook) else [number]}}}
        if "limit" in k["actions"]:
            props["limit"] = {"type": "integer"}
    return {"type": "object", "required": list(props), "additionalProperties": False, "properties": props}


def prompt(p, me, kind, hook=None):
    lines = ["You are the part of a Tibia 7.4 character that learns from mistakes. You change how he plays, from a fixed menu. Change ONE thing that would have",
             "avoided the problem and does little harm otherwise: narrow conditions, few of them.", "", f"He is {me}. Without any rule he already backs off and rests below {menu.habit('safe_health')} hit points and heals below {menu.habit('heal_below')}% health.", ""]
    if hook:
        lines.append("Write a RULE: when all its conditions hold, he does the action.")
    for h in [hook] if hook else []:
        k = menu.HOOKS[h]
        lines.append(f"- hook {h}, asked {k['asked']}")
        lines.append("  number facts (op < or >, with \"number\"): " + ", ".join(f"{f} {a}-{b}" for f, (a, b) in k["numbers"].items()))
        lines.append("  name facts (op is or not, with \"name\"): " + ", ".join(f"{f} = {w}" for f, w in k["names"].items()))
        lines.append("  actions: " + ", ".join(f"{a} = {w}" for a, w in k["actions"].items()))
    if kind == "habit":
        lines.append("Change one HABIT:")
        for h in p["habits"]:
            u, lo, hi, _, about = menu.HABITS[h]
            lines.append(f"- {h}: {about}; now {menu.habit(h)}, allowed {lo}-{hi}")
    user = [f"PROBLEM: {p['title']}. It cost about {p['cost']:.0f} experience."]
    if p["names"]:
        monsters, _ = names()
        user.append("Names involved: " + ", ".join(n + (f" (worth {monsters[n][0]} experience, {monsters[n][1]} hit points)" if n in monsters else "") for n in p["names"]))
    user += ["What the log says (seconds before):"] + p["lines"]
    tried = [f"{t['words']}: {t['result']}" for t in S["tried"].values() if t.get("problem") == p["kind"]][-8:]
    if tried:
        user += ["", "Already tried, do something else:"] + tried
    user += ["", "Answer in JSON: why it happened (one sentence), the change, and what you expect from it (one sentence)."]
    return [{"role": "system", "content": "\n".join(lines)}, {"role": "user", "content": "\n".join(user)}]


async def ask(p, me, temperature, kind, hook=None):
    from aiohttp import ClientSession, ClientTimeout
    body = {"model": MODEL, "stream": False, "think": False, "format": schema(p, kind, hook), "messages": prompt(p, me, kind, hook),
            "options": {"temperature": temperature, "num_ctx": 8192, "num_predict": 400}, "keep_alive": "10m"}
    async with ClientSession(timeout=ClientTimeout(total=120, sock_connect=4)) as s:
        async with s.post(f"{OLLAMA_URL}/api/chat", json=body) as r:
            return {**json.loads((await r.json())["message"]["content"]), "kind": kind, "hook": hook}


def to_change(d, p):
    why = re.sub(r"\s+", " ", str(d.get("why", "")))[:240]
    expect = re.sub(r"\s+", " ", str(d.get("expect", "")))[:200]
    if d.get("kind") == "habit" and d.get("habit") in p["habits"] and isinstance(d.get("habit_value"), int):
        v = menu.clamp(d["habit"], d["habit_value"])
        if v == menu.habit(d["habit"]):
            return None
        return {"kind": "habit", "name": d["habit"], "value": v, "before": menu.learned()["habits"].get(d["habit"]), "why": why, "expect": expect}
    when = []
    for c in d.get("conditions") or []:
        hook = menu.HOOKS.get(d.get("hook"), {})
        if c.get("fact") in hook.get("numbers", {}):
            when.append({"fact": c["fact"], "op": c.get("op"), "value": c.get("number")})
        elif c.get("fact") in hook.get("names", {}):
            when.append({"fact": c["fact"], "op": c.get("op"), "value": str(c.get("name") or "").lower().strip()})
        else:
            return None
    rule = {"id": "r" + uuid.uuid4().hex[:8], "hook": d.get("hook"), "action": d.get("action"), "when": when}
    if rule["action"] == "limit":
        rule["value"] = d.get("limit")
    return {"kind": "rule", "rule": rule, "why": why, "expect": expect}


_names = None


def names():
    """Every monster ({name: (experience, health)}) and every shop keeper there is."""
    global _names
    if _names is None:
        monsters, npcs = {}, set()
        for f in Path("/root/bestserverretro/data/monster").rglob("*.xml"):
            t = f.read_text(encoding="latin-1")
            m = re.search(r'<monster\b[^>]*?\bname="([^"]+)"', t, re.S)
            if m:
                exp, hp = re.search(r'\bexperience="(\d+)"', t), re.search(r'<health[^>]*\bmax="(\d+)"', t)
                monsters[m.group(1).lower()] = (int(exp.group(1)) if exp else 0, int(hp.group(1)) if hp else 0)
        try:
            npcs = {n["name"].lower() for n in json.loads(Path("/root/bestserverretro/data/bot_shops.json").read_text())["npcs"]}
        except (OSError, ValueError, KeyError):
            pass
        _names = (monsters, npcs)
    return _names


def fitting(p, hook):
    """The names a rule on this hook may use for this problem."""
    monsters, npcs = names()
    if hook == "buy":
        return sorted(menu.ITEMS - {"a blank rune", "a rope", "a shovel"})
    return [n for n in p["names"] if n in (npcs if hook == "shop" else monsters)]


def sensible(change, p, sits):
    """"" or why it isn't worth testing: out of the menu, tried, or never or nearly always true."""
    sig = menu.signature(change)
    if sig in S["tried"] or sig in S["vetoed"]:
        return "tried already"
    if any(menu.signature(q["change"]) == sig for q in S["queue"]):
        return "waiting already"
    if change["kind"] == "habit":
        return ""
    r = change["rule"]
    monsters, npcs = names()
    bad = menu.check_rule(r, monsters or None, npcs or None)
    if bad:
        return bad
    if len(menu.learned()["rules"]) >= 30:
        return "enough rules"
    if r["hook"] == "fight" and sits:
        hits = [e for e in sits if menu.holds(r, e, {"attacker": {str(n).lower() for n in e.get("attacker") or []}})]
        share = len(hits) / len(sits)
        if share > (0.35 if r["action"] in ("retreat", "stop_trip") else 0.8):
            return f"would hold {100 * share:.0f}% of the time in fights"
        if p.get("t") and not any(-120 <= e["wall_time"] - p["t"] <= 5 for e in hits):
            return "would not have held when it happened"
        if not hits:
            return "never held in the last day and a half"
    return ""


NUDGE = {"death": [("safe_health", 20), ("heal_below", 10), ("rune_reserve", 10), ("death_weight", 50)], "close call": [("safe_health", 10), ("heal_below", 5)],
         "little hunting": [("hunt_minutes", 4), ("food_trip_minutes", 10), ("resume_above", -10)], "much walking": [("hunt_minutes", 4), ("repeat_penalty", -1)],
         "small errands": [("food_trip_minutes", 10), ("food_to_buy", 2)], "keeps buying": [("potion_gold", 100), ("charges_full", -20)],
         "bad place": [("death_weight", 50), ("explore", -5)]}


async def propose(p, me, sits):
    """Up to two changes worth testing for a problem."""
    out, refused, model = [], [], True
    forms = [("rule", h) for h in p["hooks"]] + ([("habit", None)] if p["habits"] else [])
    for i, temperature in enumerate((0.4, 0.5, 0.7, 0.8, 0.9, 1.0)):
        if len(out) >= 2:
            break
        kind, hook = forms[i % len(forms)]
        try:
            change = to_change(await ask(p, me, temperature, kind, hook), p)
        except Exception as e:  # noqa: BLE001 -- the PC is off, or it answered nonsense
            log.warning("propose: %s", str(e)[:120])
            model = False
            break
        why = sensible(change, p, sits) if change else "not on the menu"
        if why:
            refused.append((menu.words(change) if change and not why.startswith(("no ", "one to")) else "a change") + f": {why}")
        elif all(menu.signature(change) != menu.signature(c) for c in out):
            out.append(change)
    if not out:
        for name, step in NUDGE.get(p["kind"], []):
            v = menu.clamp(name, menu.habit(name) + step)
            change = {"kind": "habit", "name": name, "value": v, "before": menu.learned()["habits"].get(name), "why": "a nudge, without the model" if not model else
                      "a nudge: the model had nothing usable", "expect": ""}
            if v != menu.habit(name) and not sensible(change, p, sits):
                out.append(change)
                break
    return out, refused


def review():
    now = time.time()
    events = evidence.load(LOG, max(now - LOOK_BACK, S.get("began") or 0))
    S["reviewed"] = now
    if not events:
        return
    r, hours = rate(now - LOOK_BACK, now)
    row = lab.sh(f"mysql -N -e \"SELECT level, experience, maglevel FROM bestserverretro.players WHERE id={HERO}\"").stdout.split()
    level, exp, ml = (int(x) for x in row) if len(row) == 3 else (1, 0, 0)
    found, sums = evidence.problems(events, max(10.0, r / 60 if hours > 2 else 40.0), now, exp)
    me = f"a level {level} sorcerer, magic level {ml}, who fights with a mace and heavy magic missile runes"
    sits = evidence.situations(events)
    if not found:
        write("review", "Looked back over a day and a half: nothing stood out.", sums=sums)
        return
    write("review", f"Looked back over a day and a half: {sums['deaths']} deaths, {len(found)} problems. Worst: {found[0]['title']}.", sums=sums,
          problems=[{"title": p["title"], "cost": round(p["cost"])} for p in found[:8]])
    for p in found[:6]:
        key = p["kind"] + ":" + p["title"]
        if len(S["queue"]) >= 3:
            break
        if sum(1 for t in S["tried"].values() if t.get("key") == key) >= 4:
            if key not in [b["key"] for b in S["bugs"]]:
                S["bugs"].append({"key": key, "t": int(now), "title": p["title"], "lines": p["lines"][-12:]})
                write("bug", f"Nothing on the menu helped with: {p['title']}. It may need the program itself changed.", lines=p["lines"][-12:])
            continue
        changes, refused = asyncio.run(propose(p, me, sits))
        for c in changes[: 3 - len(S["queue"])]:
            S["queue"].append({"id": uuid.uuid4().hex[:8], "change": c, "words": menu.words(c), "problem": p["kind"], "key": key, "title": p["title"],
                               "incident": p.get("incident"), "asked": int(now)})
            write("idea", f"{p['title']}: {c['why']} To try: {menu.words(c)}", expect=c.get("expect"))
        if refused and not changes:
            write("idea", f"{p['title']}: no usable idea ({'; '.join(refused[:2])}).")


# ---- testing -------------------------------------------------------------------------------------
def better(diffs):
    """The chance that the change is better at all, by its paired differences."""
    n = len(diffs)
    mean = sum(diffs) / n
    sd = math.sqrt(sum((d - mean) ** 2 for d in diffs) / (n - 1)) if n > 1 else 0.0
    sd = max(sd, 100.0)
    t = mean / (sd / math.sqrt(n))
    df = max(1, n - 1)  # Student's t, one-sided, by Hill's approximation to the normal
    a = df - 0.5
    z = math.copysign(math.sqrt(a * math.log(1 + t * t / df)) if t else 0.0, t)
    return 0.5 * (1 + math.erf(z / math.sqrt(2))), mean


def stop():
    commands()
    return S["paused"]


def experiment():
    """One pair more for the experiment under way (or the next in the queue)."""
    x = S["experiment"]
    if not x:
        if not S["queue"]:
            return
        x = S["experiment"] = {**S["queue"].pop(0), "pairs": [], "general": [], "voids": 0, "since": int(time.time())}
        write("test", f"Testing on copies: {x['words']}")
    base = menu.learned()
    cand = menu.apply(base, x["change"])
    incident = x.get("incident")
    stage = "general" if not incident or x.get("passed_incident") else "incident"
    try:
        goal = json.loads((Path(__file__).resolve().parent.parent / "memory.json").read_text()).get("goal")
    except (OSError, ValueError):
        goal = None
    try:
        out = lab.pair(base, cand, INCIDENT_S if stage == "incident" else GENERAL_S, incident if stage == "incident" else None, goal, stop)
    except lab.LabError as e:
        x["voids"] += 1
        log.warning("pair: %s", e)
        if x["voids"] >= 5:
            finish(x, "couldn't be tested", str(e))
        save()
        return
    except Exception as e:  # noqa: BLE001
        log.exception("pair")
        x["voids"] += 1
        if x["voids"] >= 5:
            finish(x, "couldn't be tested", str(e)[:120])
        save()
        return
    rid = x["change"].get("rule", {}).get("id")
    diff = out["b"]["score"] - out["a"]["score"]
    x["pairs" if stage == "incident" or not incident else "general"].append(
        {"diff": diff, "a": {k: out["a"][k] for k in ("exp", "gold", "charges", "deaths")}, "b": {k: out["b"][k] for k in ("exp", "gold", "charges", "deaths")},
         "fired": out["b"]["fired"].get(rid, 0) if rid else None})
    save()
    judge(x, stage)


def judge(x, stage):
    if stage == "general" and x.get("passed_incident"):
        g = [p["diff"] for p in x["general"]]
        if len(g) >= 2:
            lost = sum(g) / len(g)
            made = sum(p["a"]["exp"] + p["a"]["gold"] for p in x["general"]) / len(g)
            if lost < -0.25 * max(300.0, abs(made)):
                finish(x, "rejected", f"helped there, but cost {-lost:.0f} a copy in ordinary play")
            else:
                accept(x)
        return
    ps = x["pairs"]
    n = len(ps)
    if n >= 3 and ps[0]["fired"] is not None and not any(p["fired"] for p in ps):
        finish(x, "rejected", "it never came into play")
        return
    if n < 3:
        return
    chance, mean = better([p["diff"] for p in ps])
    x["chance"] = round(chance, 2)
    if chance < 0.35 or (n >= PAIRS_MAX and chance < 0.9):
        finish(x, "rejected", f"{n} pairs of copies: {mean:+.0f} with it, {100 * chance:.0f}% likely better")
    elif n >= PAIRS_MIN and chance >= 0.9:
        if stage == "incident":
            x["passed_incident"] = True
            write("test", f"It helped where it happened ({mean:+.0f} over {n} pairs). Two ordinary hunts to see it does no harm: {x['words']}")
        else:
            accept(x)
    save()


def finish(x, result, why):
    S["tried"][menu.signature(x["change"])] = {"words": x["words"], "result": f"{result} ({why})", "problem": x["problem"], "key": x["key"], "t": int(time.time())}
    if S["experiment"] and S["experiment"]["id"] == x["id"]:
        S["experiment"] = None
    write("result", f"{result.capitalize()}: {x['words']}. {why}.", pairs=x["pairs"], general=x.get("general"))


def accept(x):
    n = len(x["pairs"])
    chance, mean = better([p["diff"] for p in x["pairs"]])
    finish(x, "passed", f"{n} pairs of copies: {mean:+.0f} with it, {100 * chance:.0f}% likely better")
    S.setdefault("accepted", []).append({k: x[k] for k in ("id", "change", "words", "problem", "key", "title")})
    save()


# ---- live ------------------------------------------------------------------------------------------
def go_live():
    if S["trial"] or not S.get("accepted"):
        return
    x = S["accepted"].pop(0)
    now = time.time()
    if x["change"]["kind"] == "habit":
        x["change"]["before"] = menu.learned()["habits"].get(x["change"]["name"])
    before, hours = rate(now - 48 * 3600, now)
    menu.write(menu.apply(menu.learned(), x["change"]))
    S["trial"] = {**x, "since": int(now), "rate_before": round(before), "hours_before": round(hours, 1), "deaths_before": deaths(now - 48 * 3600, now)}
    write("live", f"In use from now on, on trial for {TRIAL_HOURS} hours: {x['words']}")


def watch():
    t = S["trial"]
    if not t:
        return
    now = time.time()
    r, hours = rate(t["since"], now)
    died = deaths(t["since"], now)
    allowed = 1 + 2 * t["deaths_before"] * (max(hours, 1.0) / max(t["hours_before"], 24.0))
    if died >= 2 and died > allowed:
        undo(t, f"{died} deaths in {hours:.0f} hours, {t['deaths_before']} in the {t['hours_before']:.0f} before")
    elif hours >= 6 and t["hours_before"] >= 6 and r < 0.6 * t["rate_before"]:
        undo(t, f"{r:.0f} experience an hour, {t['rate_before']} before")
    elif hours >= TRIAL_HOURS or (now - t["since"] > 72 * 3600 and hours >= 6):
        S["kept"].append({"id": t["id"], "change": t["change"], "words": t["words"], "t": int(now)})
        S["trial"] = None
        write("kept", f"Kept after its trial: {t['words']}. {r:.0f} experience an hour ({t['rate_before']} before), {died} deaths.")


def undo(t, why, kind="undone"):
    menu.write(menu.remove(menu.learned(), t["change"]))
    S["tried"][menu.signature(t["change"])] = {"words": t["words"], "result": f"{kind} ({why})", "problem": t.get("problem"), "key": t.get("key"), "t": int(time.time())}
    if S["trial"] and S["trial"]["id"] == t["id"]:
        S["trial"] = None
    S["kept"] = [k for k in S["kept"] if k["id"] != t["id"]]
    write(kind, f"{kind.capitalize()}: {t['words']}. {why}.")


_seen = (None, False)


def live_ready():
    """Is the program the live server runs one that reads the rules?"""
    global _seen
    pid = lab.sh("systemctl show -p MainPID --value bestserverretro-game").stdout.strip()
    if pid != _seen[0] and pid.isdigit() and pid != "0":
        _seen = (pid, "_learned.json" in lab.sh(f"strings /proc/{pid}/exe | grep -m1 _learned.json").stdout)
        if _seen[1] and not S.get("began"):
            S["began"] = int(time.time())  # what he did before that, the old program did
    return _seen[1]


def commands():
    """From the staff page: veto <id>, pause, resume. Files named by the page, only these words in them."""
    for f in sorted((JOURNAL / "commands").glob("*.json")):
        try:
            c = json.loads(f.read_text()[:500])
            f.unlink()
        except (OSError, ValueError):
            f.unlink(missing_ok=True)
            continue
        what, which = c.get("do"), str(c.get("id") or "")
        if what == "pause":
            S["paused"] = True
            write("staff", "Paused: no tests and nothing new goes live. What is in use stays.")
        elif what == "resume":
            S["paused"] = False
            write("staff", "Resumed.")
        elif what == "veto":
            for lst in ("queue", "accepted"):
                for x in [x for x in S.get(lst, []) if x["id"] == which]:
                    S[lst].remove(x)
                    S["vetoed"].append(menu.signature(x["change"]))
                    write("staff", f"Vetoed: {x['words']}")
            if S["experiment"] and S["experiment"]["id"] == which:
                x = S["experiment"]
                S["experiment"] = None
                S["vetoed"].append(menu.signature(x["change"]))
                write("staff", f"Vetoed: {x['words']}")
            for x in ([S["trial"]] if S["trial"] else []) + S["kept"]:
                if x and x["id"] == which:
                    S["vetoed"].append(menu.signature(x["change"]))
                    undo(x, "by staff", "vetoed")


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    (JOURNAL / "commands").mkdir(parents=True, exist_ok=True)
    lab.drop()
    last_sample = 0.0
    if not S["journal"]:
        write("start", "Began reviewing his own play.")
    save()
    while True:
        try:
            commands()
            now = time.time()
            if now - last_sample >= 300:
                last_sample = now
                sample()
                save()
            watch()
            if not live_ready():
                if S.get("waiting") != "live":
                    S["waiting"] = "live"
                    write("wait", "Waits for the live server to run the program with the rules (its next start).")
            elif not S["paused"] and now - S["began"] < 3 * 3600:
                pass  # some hours of play to look back on first
            elif not S["paused"]:
                go_live()
                died = any(e["e"] == "died" for e in evidence.load(LOG, max(S["reviewed"], now - 1800)))
                if now - S["reviewed"] > (1800 if died else REVIEW_EVERY) and len(S["queue"]) < 3:
                    review()
                if S["experiment"] or S["queue"]:
                    why = lab.ready()
                    if why:
                        if S.get("waiting") != why:
                            S["waiting"] = why
                            write("wait", f"Tests wait: {why}.")
                    else:
                        S["waiting"] = ""
                        experiment()
        except Exception:  # noqa: BLE001 -- never stop watching a live trial
            log.exception("loop")
        time.sleep(20)


if __name__ == "__main__":
    random.seed()
    main()
