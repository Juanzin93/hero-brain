# Hero Brain: an LLM-driven player that reviews and improves its own play

An autonomous character ("the hero") in an online game I run (an Open Tibia server). This service is its brain. It chooses where to hunt, which monster to fight and what to work towards, and it chats with real players in character. A self-review loop studies its own mistakes and proposes changes to its habits. It keeps a change only after testing it on throwaway copies of the game server.

It runs as a systemd service next to the game server. The C++ game server calls it over HTTP through its own hooks; that side is in a private repository.

## How it works

```text
game server (C++)                      hero_brain.py (aiohttp, 127.0.0.1)
  where to hunt next?   ── POST /task/choose ─▶ scored by numbers (hunt_choice.py)
  which monster now?    ── POST /decide ──────▶ answered at once from standing orders
  how did the fight go? ── POST /outcome ─────▶ remembered for the next decisions
  a player said...      ── POST /chat ────────▶ the LLM replies in character (chat_brain.py)
                           GET  /state          what the hero thinks right now
```

**Time-boxed AI.** The game waits only 0.8 s for a combat decision, so fights are answered at once from standing orders that the LLM writes ahead of time. Slower questions (chat: 30 s) go to the model. Model answers are requested as JSON with a schema and checked before use. If the model is slow, offline or wrong, the hook gets an empty answer and the game's own logic decides, so the hero never freezes.

**Numbers where numbers are better.** Choosing a hunting ground started as an LLM decision and moved to plain math (`hunt_choice.py`):
- experience per minute over whole trips, counting the walk there, failed trips and what dying cost
- gold per minute, weighted by what the hero is saving for
- for places never visited, an estimate from the hero's skills

The LLM picks the hero's current goal from options the game's numbers define (`goals.py`). Without a model, a plain rule picks.

**Chat that sounds like a person.** A small local model loses the thread in a long list of rules. So `chat_brain.py` gives it a short character sheet, only the facts relevant to what was said (shop prices and towns from the game's own data, `shops.py`) and the conversation so far. It writes several candidate lines, and a second pass picks the one a person would have typed, or none.

## Self-review: changing itself only by evidence

`self_review/` runs on its own schedule:

1. **Notice** (`evidence.py`): reads the hero's log for deaths, close calls, wasted time and wasted gold, each with its cost, worst first.
2. **Propose:** the model picks a change for one problem, but only from `menu.py`, a fixed list of habits and rules with allowed ranges. The game server checks the same list again when it loads the file.
3. **Test** (`lab.py`): starts two throwaway copies of the game server from the same moment, with their own databases and ports, one with the change and one without, and runs them side by side until the difference is clear. The live server is only read from.
4. **Live trial:** a day on the real server. The change is undone automatically if the hero earns much less or dies more.
5. **Journal:** every step is written to a journal shown on the website's staff page, where staff can veto a change or pause the loop.

## Running

```bash
pip install -r requirements.txt
cp env.example .env        # choose ollama (free, local) or anthropic (Claude API)
python hero_brain.py       # listens on 127.0.0.1:8010
python self_review/review.py
```

`hero-brain.service` is the systemd unit used in production. The service needs the game server's hooks to be useful; without the game it only answers HTTP requests.

## Tech

Python, asyncio, aiohttp, Ollama (local models such as hermes3:8b) or the Claude API with structured JSON output, MySQL (lab copies via mysqldump), systemd.

## Notes

Built in October–December 2026 with Claude Code as an AI pair programmer, working under my direction. The decision logs, the hero's memory and the lab state are runtime data and aren't included.
