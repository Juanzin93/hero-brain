"""Copies of the hero on throwaway servers: one as he is, one with the change, from the same moment.

Two server folders under LAB, their own databases (dropped after each pair), ports and brains without a
model. Nothing here touches the live server: it is only read from (mysqldump, his state files).
"""
import json
import os
import re
import secrets
import shutil
import signal
import subprocess
import time
from pathlib import Path

import menu

LAB = Path("/root/bsr_lab")
LIVE = Path("/root/bestserverretro")
BRAIN = Path(__file__).resolve().parent.parent
BASE_CONFIG = Path("/root/bsr_bottest/config.lua")  # the test server's: no webhooks, its own ip
PROGRAM = Path(os.environ.get("LAB_TFS", str(LIVE / "tfs")))
PYTHON = "/srv/discord_bot/venv/bin/python"
HERO, HERO_ID = "Cedric", 999000102
ARMS = {"a": {"db": "bsr_lab_a", "ports": (7281, 7282), "brain": 8021}, "b": {"db": "bsr_lab_b", "ports": (7291, 7292), "brain": 8022}}
NEED_MB = 5200  # free memory for both at once


SECRET = Path(__file__).resolve().parent / ".labpass"  # the lab's own login: only the two lab databases, nothing else


class LabError(Exception):
    pass


def sh(cmd, **kw):
    return subprocess.run(cmd, shell=True, capture_output=True, text=True, timeout=kw.pop("timeout", 300), **kw)


def free_mb():
    for ln in Path("/proc/meminfo").read_text().splitlines():
        if ln.startswith("MemAvailable"):
            return int(ln.split()[1]) // 1024
    return 0


def ready():
    """"" when a pair can run now, else why not."""
    if free_mb() < NEED_MB:
        return f"only {free_mb()} MB of memory free"
    now = time.gmtime()
    if now.tm_hour == 9 and now.tm_min >= 25 or now.tm_hour == 10 and now.tm_min < 10:
        return "the daily save is near"
    r = sh(f"mysql -N -e \"SELECT COUNT(*) FROM bestserverretro.players_online WHERE player_id <> {HERO_ID}\"")
    if r.returncode or int(r.stdout.strip() or 0) > 8:
        return "players are on: not now"
    if "_learned.json" not in sh(f"strings {PROGRAM} | grep -m1 _learned.json").stdout:
        return "the server program on disk has no rules yet"
    return ""


def login():
    if not SECRET.exists():
        SECRET.write_text(secrets.token_hex(16))
        SECRET.chmod(0o600)
    word = SECRET.read_text().strip()
    if not re.fullmatch(r"[0-9a-f]{32}", word):
        raise LabError("the lab's password file is wrong")
    for host in ("localhost", "127.0.0.1"):
        sql = f"CREATE USER IF NOT EXISTS 'bsrlab'@'{host}' IDENTIFIED BY '{word}'; ALTER USER 'bsrlab'@'{host}' IDENTIFIED BY '{word}';"
        sql += "".join(f"GRANT ALL ON {a['db']}.* TO 'bsrlab'@'{host}';" for a in ARMS.values())
        r = subprocess.run(["mysql"], input=sql, capture_output=True, text=True, timeout=30)
        if r.returncode:
            raise LabError("login: " + r.stderr[-150:])
    return word


def prepare(arm):
    d = LAB / arm
    conf = ARMS[arm]
    if not (d / "data" / "world" / "map.otbm").exists():
        shutil.rmtree(d, ignore_errors=True)
        (d / "recordings" / "bot").mkdir(parents=True)
        shutil.copytree(LIVE / "data", d / "data", ignore=shutil.ignore_patterns("bot_state", "logs"))
        (d / "data" / "logs").mkdir(exist_ok=True)
    (d / "data" / "bot_state").mkdir(exist_ok=True)
    (d / "recordings" / "bot").mkdir(parents=True, exist_ok=True)
    shutil.copy2(PROGRAM, d / "tfs")
    text = BASE_CONFIG.read_text()
    for key, value in {"loginProtocolPort": conf["ports"][0], "gameProtocolPort": conf["ports"][1], "statusProtocolPort": conf["ports"][0],
                       "mysqlDatabase": f'"{conf["db"]}"', "mlServiceURL": f'"http://127.0.0.1:{conf["brain"]}"', "llmServiceURL": '""',
                       "mysqlUser": '"bsrlab"', "mysqlPass": f'"{login()}"', "autoSaveMinutes": 1, "botsMax": 1}.items():
        text, n = re.subn(rf"^{key}\s*=.*$", f"{key} = {value}", text, flags=re.M)
        if n != 1:
            raise LabError(f"config: {key} found {n} times")
    (d / "config.lua").write_text(text)
    os.chmod(d / "config.lua", 0o600)
    return d


def database(arm, dump, start):
    db = ARMS[arm]["db"]
    if db not in ("bsr_lab_a", "bsr_lab_b"):
        raise LabError("not a lab database")
    r = sh(f"mysql -e 'DROP DATABASE IF EXISTS {db}; CREATE DATABASE {db}' && mysql {db} < {dump}")
    if r.returncode:
        raise LabError("database: " + r.stderr[-200:])
    sql = f"DELETE FROM players_online; UPDATE players SET health=healthmax, mana=manamax WHERE id={HERO_ID};"
    if start:
        sql += f"UPDATE players SET posx={int(start['x'])}, posy={int(start['y'])}, posz={int(start['z'])} WHERE id={HERO_ID};"
    sh(f"mysql {db} -e \"{sql}\"")


def drop():
    for arm in ARMS.values():
        sh(f"mysql -e 'DROP DATABASE IF EXISTS {arm['db']}'")


def worth(db):
    r = sh(f"mysql -N {db} -e \"SELECT experience, balance FROM players WHERE id={HERO_ID}; SELECT COALESCE(SUM(CASE itemtype WHEN 3031 THEN count "
           f"WHEN 3035 THEN count*100 WHEN 3043 THEN count*10000 ELSE 0 END),0), COALESCE(SUM(CASE itemtype WHEN 3198 THEN count ELSE 0 END),0) "
           f"FROM player_items WHERE player_id={HERO_ID}\"").stdout.split()
    exp, bank, gold, charges = (int(float(x)) for x in r[:4])
    return {"exp": exp, "gold": bank + gold, "charges": charges}


def start_arm(arm, learned, goal, start):
    d, conf = LAB / arm, ARMS[arm]
    for f in ("Cedric.json", "_areas.json", "_shared.json"):
        if (LIVE / "data" / "bot_state" / f).exists():
            shutil.copy2(LIVE / "data" / "bot_state" / f, d / "data" / "bot_state" / f)
    state = d / "data" / "bot_state" / "Cedric.json"
    s = json.loads(state.read_text())
    s["phase"], s["area"] = 0, -1
    state.write_text(json.dumps(s))
    menu.write(learned, d / "data" / "bot_state" / "_learned.json")
    log = d / "recordings" / "bot" / f"{HERO}.jsonl"
    shutil.copy2(LIVE / "recordings" / "bot" / f"{HERO}.jsonl", log)
    mark = log.stat().st_size
    b = d / "brain"
    shutil.rmtree(b, ignore_errors=True)
    b.mkdir()
    for f in BRAIN.glob("*.py"):
        shutil.copy2(f, b / f.name)
    mem = {"orders": {"prefer": [], "avoid": [], "why": ""}, "notes": [], "choices": [], "chats": [], "goals_done": []}
    if goal:
        mem["goal"] = goal
    (b / "memory.json").write_text(json.dumps(mem))
    (b / ".env").write_text(f"BRAIN_BACKEND=ollama\nOLLAMA_URL=http://127.0.0.1:9\nCHAT_FALLBACK_URL=http://127.0.0.1:9\nBRAIN_PORT={conf['brain']}\n"
                            f"BOT_LOG_DIR={d}/recordings/bot\nGAME_DATA_DIR={LIVE}/data\nLEARNED_FILE={d}/data/bot_state/_learned.json\n")
    env = {k: v for k, v in os.environ.items() if k not in ("OLLAMA_URL", "BRAIN_PORT", "BOT_LOG_DIR", "LEARNED_FILE")}
    brain = subprocess.Popen([PYTHON, "hero_brain.py"], cwd=b, env=env, stdout=open(b / "out.log", "w"), stderr=subprocess.STDOUT)
    game = subprocess.Popen(["nice", "-n", "8", "./tfs"], cwd=d, stdin=subprocess.DEVNULL, stdout=open(d / "test.log", "w"), stderr=subprocess.STDOUT)
    return {"brain": brain, "game": game, "log": log, "mark": mark, "dir": d}


def events(run):
    with open(run["log"], "rb") as f:
        f.seek(run["mark"])
        out = []
        for ln in f.read().decode("utf-8", "ignore").replace("\0", "").splitlines():
            try:
                out.append(json.loads(ln))
            except ValueError:
                pass
        return out


def pair(base, candidate, seconds, start=None, goal=None, stop=lambda: False):
    """-> {"a": result as he is, "b": with the change}; LabError when it can't be used."""
    runs, before = {}, {}
    dump = LAB / "live.sql"
    LAB.mkdir(exist_ok=True)
    os.chmod(LAB, 0o700)
    try:
        for arm in ARMS:
            prepare(arm)
        r = sh(f"mysqldump --single-transaction bestserverretro > {dump}")
        if r.returncode:
            raise LabError("dump: " + r.stderr[-200:])
        for arm in ARMS:
            database(arm, dump, start)
            before[arm] = worth(ARMS[arm]["db"])
        dump.unlink()
        for arm, learned in (("a", base), ("b", candidate)):
            runs[arm] = start_arm(arm, learned, goal, start)
        t0 = time.time()
        while time.time() - t0 < 120 and not all(any(e["e"] == "online" for e in events(r)) for r in runs.values()):
            if any(r["game"].poll() is not None for r in runs.values()):
                raise LabError("a copy's server didn't start")
            time.sleep(3)
        if not all(any(e["e"] == "online" for e in events(r)) for r in runs.values()):
            raise LabError("a copy didn't log in")
        t0 = time.time()
        while time.time() - t0 < seconds:
            if stop():
                raise LabError("stopped")
            if any(r["game"].poll() is not None for r in runs.values()):
                raise LabError("a copy's server went down")
            time.sleep(5)
        for r in runs.values():
            # ("nice" execs the server: this is the server itself)
            r["game"].send_signal(signal.SIGINT)
        out = {}
        for arm, r in runs.items():
            try:
                r["game"].wait(40)
            except subprocess.TimeoutExpired:
                raise LabError("a copy's server didn't stop")
            after, ev = worth(ARMS[arm]["db"]), events(r)
            gained = {k: after[k] - before[arm][k] for k in after}
            fired = {}
            for e in ev:
                if e["e"] == "rule_fired":
                    fired[e.get("rule")] = fired.get(e.get("rule"), 0) + 1
            try:
                for ln in open(r["dir"] / "brain" / "decisions.jsonl"):
                    d = json.loads(ln)
                    for row in d.get("top") or []:
                        for rid in row.get("rules") or []:
                            fired[rid] = fired.get(rid, 0) + 1
            except OSError:
                pass
            out[arm] = {**gained, "deaths": sum(e["e"] == "died" for e in ev), "fired": fired,
                        "score": gained["exp"] + gained["gold"] + 2 * gained["charges"]}
        return out
    finally:
        for r in runs.values():
            for p in (r["game"], r["brain"]):
                if p.poll() is None:
                    p.kill()
                    try:
                        p.wait(10)
                    except subprocess.TimeoutExpired:
                        pass
        dump.unlink(missing_ok=True)
        drop()
