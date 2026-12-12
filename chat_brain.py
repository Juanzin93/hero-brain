"""How the hero talks. Rewritten 2026-12-01: a small model loses the thread in a long list of rules, so it gets
a short character, the few facts that matter to what was said, and the chat as it went; it writes several
lines, and a second look picks the one a person would have typed -- or nothing.

Kept apart from hero_brain.py so it can be tried without the game (see test_chat.py).
"""
import random
import re
import time
from difflib import SequenceMatcher

LINES_SHOWN = 14           # of the chat with this player
CHAT_AGE_S = 45 * 60       # older lines are only "you talked before"
MAX_CHARS = 110

CHARACTER = """{name} is an ordinary player on an old-school Tibia 7.4 server, a {what}. He has played for years. He is easygoing, \
a bit dry, and decent to people. He types like people do in game chat: short, lowercase, casual, a typo is fine, no emojis. \
He answers what was actually said. When he doesn't get something he says so. When he said something odd himself, he owns it and \
drops it. He doesn't act, narrate, recite facts nobody asked for, or keep asking questions. When someone threatens or attacks him \
he reacts like a person would. He knows only what is listed under WHAT IS TRUE; about anything else he says he doesn't know. \
He gives nothing away for free. He never says he is a bot or that he is human."""

# how people on such servers talk; another player's chats, only for the tone
SAMPLES = """EXAMPLES of the tone (other people, other facts):

[Bram, level 43 knight, is hunting]
Kai: hey
Bram: hey
Kai: what u doing
Bram: hunting, kinda slow today
Kai: are you running?
Bram: huh? no why
Kai: nvm
[says nothing]

[Bram is walking to town]
Kai: lol
Bram: what
Kai: you walk weird
Bram: haha yeah im half asleep
Kai: ill kill you
Bram: lol why, what did i do
Kai: just kidding
Bram: phew ok

[Bram is in town]
Kai: what do you mean?
Bram: nothing, forget it
Kai: bye
Bram: cya

[Bram is in town, Kai just attacked him]
Bram: dude wtf
Kai: go away
Bram: ok ok, going

[Bram is hunting]
Kai: what armor u got
Bram: plate armor
Kai: where can i buy arrows
Bram: no idea tbh
Kai: wanna hunt together?
Bram: sure, invite me
Kai: can i have 100 gp
Bram: nah i need it sry
Kai: u suck
Bram: lol ok
Kai: asdf
Bram: ?
Kai: what level are you
Bram: 43
Kai: thanks
Bram: np"""

ABOUT = {  # what of the facts a message calls for
    "gear": re.compile(r"\b(weapon|armou?r|gear|shield|helmet|legs|boots|equip\w*|wear\w*|eq|set|sword|mace|axe|club|staff|arma|escudo)\b", re.I),
    "self": re.compile(r"\b(lvl|level|lv|voc\w*|mage|sorc\w*|druid|knight|paladin|ml|magic|skills?|hp|health|mana|strong|nivel|vida)\b", re.I),
    "gold": re.compile(r"\b(gold|gp|gps|money|cash|rich|poor|coins?|k|dinheiro|grana)\b", re.I),
    "past": re.compile(r"\b(die|died|death|dead|kill\w*|happen\w*|lately|today|yesterday|been|earlier|before|morreu|morte)\b", re.I),
    "goal": re.compile(r"\b(goal|plans?|trying|want|working|aim|next|up to|for what|objetivo)\b", re.I),
    "here": re.compile(r"\b(here|where|around|spot|place|cave|monsters?|creatures?|onde|aqui)\b", re.I),
}


def true_things(d, message):
    """What he knows that bears on this, as plain lines."""
    voc = str(d.get("vocation") or "None").lower()
    out = [f"He is level {d.get('level')}" + ("" if voc == "none" else f", a {voc}") + "."]
    if d.get("doing"):
        out.append(f"Right now he is {d['doing']}.")
    if d.get("underground") or d.get("near_town"):
        out.append(f"He is {'underground ' if d.get('underground') else ''}near {d.get('near_town') or d.get('town')}.")
    if d.get("attacked_by"):
        out.append("Monsters on him: " + ", ".join(d["attacked_by"]) + ".")
    if d.get("hurt_by"):
        out.append(f"{d['hurt_by']} attacked him {d.get('hurt_ago', 'just now')}; he is down to {d.get('health')} of {d.get('max_health')} health.")
    hit = {k for k, r in ABOUT.items() if r.search(message or "")}
    if "gear" in hit and (d.get("weapon") or d.get("gear")):
        worn = [str(v) for v in (d.get("gear") or {}).values() if v and v != d.get("weapon")]
        out.append(f"His weapon: {d.get('weapon') or 'none'}. Wears: {', '.join(worn) or 'little'}.")
    if "self" in hit and d.get("max_health"):
        out.append(f"Health {d.get('health')} of {d['max_health']}, mana {d.get('mana', 0)}, magic level {d.get('magic_level', 0)}.")
    if "gold" in hit:
        out.append(f"He has {d.get('gold', 0)} gold on him.")
    if "here" in hit:
        out.append("Monsters in sight: " + (", ".join(d["monsters_in_sight"]) if d.get("monsters_in_sight") else "none") + ".")
    if "goal" in hit and d.get("goal"):
        out.append(f"He is working towards: {d['goal']}.")
    if d.get("recent") and ("past" in hit or d.get("event")):
        latest = {}
        for r in d["recent"]:
            kind = str(r).rsplit(" (", 1)[0]
            latest.pop(kind, None)
            latest[kind] = str(r)
        out.append("Lately he: " + "; ".join(list(latest.values())[-4:]) + ".")
        if not any("killed by" in k for k in latest):
            out.append("He doesn't remember how he last died.")
    out += [f"He knows: {s}." for s in d.get("shops") or []]
    if d.get("party"):
        out.append("In a party with: " + ", ".join(d["party"]) + ".")
    if re.search(r"\b(hunt|party|team|together|join|invite|ca[cç]ar)\b", message or "", re.I) or d.get("event") in ("hunt", "share"):
        out.append("He can hunt with someone if they invite him to a party.")
    return out


def about_them(d, speaker, history, now):
    out = []
    if d.get("lately_bad"):
        out.append(f"{speaker} has been spoiling his hunt: {d['lately_bad'].replace('you were', 'he was').replace('your', 'his')}. He is annoyed about it.")
    if d.get("lately_good"):
        out.append(f"{speaker} was good to him: {d['lately_good'].replace('you', 'him')}. He is grateful.")
    if (d.get("standing") or 0) >= 2:
        out.append(f"He likes {speaker}.")
    elif (d.get("standing") or 0) <= -3:
        out.append(f"He doesn't trust {speaker}.")
    old = [h for h in history if h.get("from") == speaker]
    out.append(f"They have talked before." if old else f"He hasn't talked to {speaker} before.")
    if d.get("told"):
        out.append(f"{speaker} once told him: " + "; ".join(d["told"][:3]) + ".")
    return out


def opening(d, speaker):
    """What the hero is about to start on, for the lines it says first (BotTasks' takeInitiative)."""
    event, topic = d.get("event"), str(d.get("topic") or "")
    topic_he = topic.replace("you were", "he was").replace("your", "his").replace(" you", " him")
    return {
        "meet": f"{speaker}, whom he knows, just came by. He says a short hello.",
        "new": f"{speaker}, a player he hasn't talked to, is hanging around next to him. He says hi, maybe with a small remark about where they are.",
        "help": f"{speaker} is badly hurt and a {topic} is on them. He jumps in to help and says so in two to five words.",
        "grats": f"{speaker} just reached level {topic} next to him. He says grats.",
        "hunt": f"{speaker} is standing around and is about his level. He is the one asking: does {speaker} want to hunt together?",
        "chatty": f"{speaker}, whom he knows, is standing around next to him. He makes a short remark to start a chat: {d.get('remark') or 'something small'}.",
        "thanks": f"{speaker} just did him a good turn: {topic_he}. He thanks them.",
        "complain": f"{speaker} is spoiling his hunt: {topic_he}. He tells them, plainly but civil, to leave his monsters. He has nothing to be sorry for.",
        "share": f"{speaker} keeps at it: {topic_he}. He offers to hunt together instead: they should invite him.",
        "leave": f"{speaker} won't stop: {topic_he}. He says the place is theirs, he is off.",
        "attacked": f"{speaker} just attacked him out of nowhere. He reacts.",
    }.get(event, "")


# said first: where the moment says what to say, a person's words for it are these (the model muddles who says what)
OPENERS = {"meet": ["hey", "yo", "hey {them}", "o hey", "sup", "hey again"], "new": ["hey", "hi", "hey, hunting here too?", "yo"],
           "help": ["hold on", "got it", "ill help", "wait i got u", "omw"], "grats": ["grats!", "nice, grats", "gz", "grats on {topic}", "gz man"],
           "hunt": ["wanna hunt together?", "wanna team up?", "up for a hunt? invite me if so", "hunt together? invite me"],
           "chatty": ["hows it going", "quiet today", "hows the hunting"], "thanks": ["thanks!", "ty, needed that", "ty man", "thx, that was close", "tyvm"],
           "complain": ["hey, that one was mine", "im hunting here, leave mine pls", "dude thats mine", "can you leave my mobs pls", "i was on that one.."],
           "complain_crowd": ["kinda crowded here", "not much left for two here", "im hunting here too you know"],
           "share": ["lets just hunt together then, invite me", "or we team up? invite me", "invite me and we share it"],
           "leave": ["ok all yours, im off", "ill go elsewhere then", "fine, keep it", "im out, have fun"],
           "attacked": ["dude wtf", "wtf", "hey stop", "why you attacking me", "what did i do", "seriously?", "stop it"]}
FIXED = {"meet", "help", "grats", "hunt", "complain", "share", "leave", "attacked", "thanks"}


def said_first(d, speaker, history):
    event, topic = str(d["event"]), str(d.get("topic") or "")
    pool = OPENERS.get("complain_crowd" if event == "complain" and "little left" in topic else event, ["hey"])
    used = [h["reply"] for h in history if h.get("reply")][-10:]
    fresh = [o for o in pool if o.format(them=speaker.lower(), topic=topic) not in used] or pool
    return random.choice(fresh).format(them=speaker.lower(), topic=topic)


def chat_lines(name, speaker, history, now):
    out = []
    for h in [h for h in history if h.get("from") == speaker and now - h.get("t", 0) < CHAT_AGE_S]:
        if h.get("said"):
            out += [f"{speaker}: {s}" for s in str(h["said"]).split(" / ")]
        if h.get("reply"):
            out.append(f"{name}: {h['reply']}")
    return out[-LINES_SHOWN:]


def build(d, speaker, message, history, now=None):
    """-> chat messages for the model."""
    now = now or time.time()
    name = d.get("bot_name") or "Cedric"
    voc = str(d.get("vocation") or "None").lower()
    system = CHARACTER.format(name=name, what=f"level {d.get('level')} " + ("rookie" if voc == "none" else voc)) + "\n\n" + SAMPLES
    lines = ["WHAT IS TRUE:"] + ["- " + t for t in true_things(d, message) + about_them(d, speaker, history, now)]
    so_far = chat_lines(name, speaker, history, now)
    lines += ["", "THE CHAT:"] + (so_far or ["(nothing yet)"])
    if d.get("event"):
        lines += ["", opening(d, speaker), f"Write the one line {name} says to {speaker}, a few words."]
    else:
        lines += [f"{speaker}: {m}" for m in message.split(" / ")]
        lines += ["", f"Write {name}'s next line, 1 to 10 words, in the language {speaker} uses." +
                  (" If a person would not answer that, write [nothing]." if may_be_silent(message, history, speaker) else ""),
                  f"Only the line itself, without \"{name}:\"."]
    return [{"role": "system", "content": system}, {"role": "user", "content": "\n".join(lines)}]


def clean(text, name, speaker):
    """One chat line out of whatever the model wrote; "" if nothing usable; "[nothing]" to stay silent."""
    text = re.sub(r"<think>.*?</think>", "", text or "", flags=re.S)
    text = next((ln.strip() for ln in text.splitlines() if ln.strip()), "")
    if re.match(r"^\W*(says )?nothing\W*$", text, re.I):
        return "[nothing]"
    text = re.sub(rf"^\s*(me|bram|{re.escape(name)})\s*:\s*", "", text, flags=re.I)
    text = re.sub(r"\*[^*]{1,60}\*|\[[^\]]{1,60}\]", "", text)
    text = text.strip().strip("\"'`").strip()
    text = re.sub(r"[\U0001F300-\U0001FAFF☀-➿]", "", text)
    text = text.replace("—", ", ").replace("’", "'")
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) > MAX_CHARS:
        cut = text[:MAX_CHARS]
        end = max(cut.rfind(". "), cut.rfind("! "), cut.rfind("? "))
        text = cut[:end] if end > 12 else cut[:cut.rfind(" ")]
    text = text.rstrip(" ,;.")
    # people on these servers don't start with capitals
    return text[:1].lower() + text[1:] if text[:2] not in ("I ", "I'") else "i" + text[1:]


BOT_QUESTION = re.compile(
    r"\b(are|r) (you|u) (really |actually )?(an? )?(bot|ai|npc|robot|real|human|program|chatbot)\b"
    r"|\b(voc[eê]|vc|tu) ([eé]|és) (um |uma )?(bot|ai|ia|rob[oô]|npc)\b", re.I)
BOT_DODGES = ["what do you think lol", "guess :P", "haha why", "lol next question"]
WHERE = re.compile(r"\b(where|onde|donde)\b.*\b(buy|sell|shop|get|find|comprar|vender)\b|\bhow much (is|are|does|do|for)\b|\bwho (buys|sells|would buy)\b", re.I)
DUNNO = ["no idea tbh", "dunno, sry", "no clue", "not sure, havent looked"]
FORBIDDEN = re.compile(
    r"\b(the user|as an ai|language model|my rules|programmed|chat ?bot|what is true|bram|kai|stage direction"
    r"|i'?(m| am) (a )?(real|human|person|bot|not a bot))\b|\((just now|\d+ (minutes|hours) ago)\)", re.I)


def ready_reply(message):
    """Lines that don't need (or shouldn't be left to) the model."""
    if BOT_QUESTION.search(message):
        return BOT_DODGES[int(time.time()) % len(BOT_DODGES)]  # never claims to be a person
    if message.split(" / ")[-1].lower().strip(" ?!.") in BYES - {"later"}:
        return random.choice(["cya", "bye", "later", "cya around"]) if not re.search(r"flw|falou|tchau", message, re.I) else random.choice(["flw", "falou", "tchau"])
    return DUNNO[int(time.time()) % len(DUNNO)] if WHERE.search(message) else ""


LET_IT_BE = {"lol", "haha", "hahaha", "xd", "ok", "k", "kk", "okay", "nvm", "makes sense", "i see", "nice", "cool", "true", "yeah", "yep", "ah ok", "jk", "be", "rip"}
BYES = {"bye", "cya", "gtg", "ok gtg", "see ya", "later", "flw", "falou", "tchau", "gn"}


def may_be_silent(message, history, speaker):
    """Would a person leave that unanswered? Small closing words, now and then; a goodbye once it has been said."""
    low = message.split(" / ")[-1].lower().strip(" ?!.")
    mine = [h["reply"].lower() for h in history if h.get("from") == speaker and h.get("reply")][-2:]
    if low in BYES:
        return any(re.match(r"(bye|cya|later|see (you|ya)|flw|tchau)", r) for r in mine)
    return low in LET_IT_BE and bool(mine) and "?" not in mine[-1] and "?" not in message


def alike(a, b):
    a, b = a.lower().strip(" ?!."), b.lower().strip(" ?!.")
    return a == b or (min(len(a), len(b)) > 9 and SequenceMatcher(None, a, b).ratio() > 0.75)


SHORT_OK = {"lol", "haha", "yeah", "yep", "no", "nah", "ok", "k", "hey", "hi", "yo", "thanks", "ty", "np", "cya", "bye", "grats", "sure", "true"}


def problem(line, d, speaker, message, history):
    """Why this line shouldn't be said; "" when it's fine."""
    if not line or FORBIDDEN.search(line) or len(line) > 95:
        return "unusable"
    low = line.lower().strip(" ?!.")
    if d.get("event"):
        if re.search(r"\(|\bevent\b|talked to him\b|\bcedric\b", line, re.I):
            return "the stage direction"
        if d["event"] in ("complain", "share", "leave") and (re.match(r"(sorry|sry|sure)\b", low) or f"the {speaker.lower()}" in low or "theirs" in low):
            return "wrong tone"
    elif low not in SHORT_OK and any(alike(line, m) or (len(low) > 10 and low in m.lower()) for m in message.split(" / ")):
        return "parrots them"
    mine = [h["reply"] for h in history if h.get("from") == speaker and h.get("reply")][-6:]
    if low not in SHORT_OK and any(alike(line, m) for m in mine):
        return "said already"
    if line.rstrip().endswith("?") and len(mine) >= 1 and mine[-1].rstrip().endswith("?") and len(line) > 6 and not d.get("event"):
        return "asks again"
    return ""


def judge_prompt(d, speaker, message, history, options, now):
    name = d.get("bot_name") or "Cedric"
    chat = chat_lines(name, speaker, history, now)[-8:] + ([] if d.get("event") else [f"{speaker}: {m}" for m in message.split(" / ")])
    return [{"role": "system", "content": "You read a chat between two players of an online game and pick the reply that fits best. A good reply follows from the "
             "last line, makes sense on its own, sounds like a relaxed human player, and adds nothing invented. Odd, off-topic, cocky or scripted replies are bad."},
            {"role": "user", "content": "\n".join(["TRUE ABOUT " + name.upper() + ":"] + true_things(d, message) + (["", opening(d, speaker)] if d.get("event") else []) +
                                                  ["", "CHAT:"] + (chat or ["(nothing yet)"]) + ["", f"POSSIBLE REPLIES BY {name}:"] +
                                                  [f"{i + 1}. {o}" for i, o in enumerate(options)] + ["", "Answer with the number of the best one, or 0 if all are bad. Only the number."])}]


async def talk(ask, d, speaker, message, history):
    """`ask(messages, temperature, kind)` -> the model's text. The line to say, or "" to say nothing."""
    if not d.get("event") and not d.get("shops"):
        if may_be_silent(message, history, speaker) and message.split(" / ")[-1].lower().strip(" ?!.") in BYES:
            return ""  # goodbyes have been said
        reply = ready_reply(message)
        if reply:
            return reply
    now = time.time()
    if d.get("event") in FIXED:
        return said_first(d, speaker, history)
    if d.get("event") == "chatty":
        ideas = ["asks how the hunting is going", "says it is quiet today", "says what he is up to"]
        if d.get("told"):
            ideas.append(f"asks about something they told him: {random.choice(d['told'])}")
        if d.get("recent"):
            ideas.append(f"mentions what happened to him: {random.choice(list(d['recent'])[-3:])}")
        d = {**d, "remark": random.choice(ideas)}
    name = str(d.get("bot_name") or "Cedric")
    msgs, options, silent = build(d, speaker, message, history, now), [], 0
    for temperature in (0.5, 0.7, 0.9, 1.0):
        line = clean(await ask(msgs, temperature, "line"), name, speaker)
        if line == "[nothing]" and not d.get("event"):
            silent += may_be_silent(message, history, speaker)
        elif not problem(line, d, speaker, message, history) and all(not alike(line, o) for o in options):
            options.append(line)
        if len(options) >= 3 or silent >= 2:
            break
    if silent >= 2:
        return ""
    if len(options) > 1:
        picked = re.search(r"\d+", await ask(judge_prompt(d, speaker, message, history, options, now), 0.0, "judge") or "")
        n = int(picked.group()) if picked else 1
        if 1 <= n <= len(options):
            return options[n - 1]
    if options:
        return options[0]
    if d.get("event"):
        return said_first(d, speaker, history)
    if may_be_silent(message, history, speaker):
        return ""
    return random.choice(["dunno", "hm not sure", "no idea"] if "?" in message else ["haha", "ok", "fair"])
