# USAGE

Day-to-day operation of Replicanta: launching, the TUI, the web UI, and the
slash commands. For how the learning machinery works, see
[LEARNING_LOOP.md](LEARNING_LOOP.md); for operating/troubleshooting, see
[RUNBOOK.md](RUNBOOK.md). Project rules for contributors live in `AGENTS.md`
at the repo root — this guide paraphrases only what you need to *use* the
app, and links there for policy.

## Launching

```bash
.venv/bin/replicanta              # TUI
.venv/bin/replicanta --web        # Glasshouse web UI (127.0.0.1:8765)
.venv/bin/replicanta --org fern   # start on a named organism
```

Useful flags:

| Flag | Default | Meaning |
|------|---------|---------|
| `--dir ROOT` | `$XDG_DATA_HOME/replicanta`, else `~/.local/share/replicanta` | nursery root |
| `--org NAME` | nursery's `current` | organism to load |
| `--wake S` / `--sleep S` | 180 / 60 | wake/sleep timer seconds |
| `--bed-hour H` / `--rise-hour H` | 23 / 7 | circadian schedule (`-1` bed-hour disables it) |
| `--chaos X` | 0.5 | live randomness 0..1 |
| `--web`, `--port P`, `--host H`, `--no-browser`, `--allow-lan` | — | Glasshouse options |

A fresh `--dir` is bootstrapped automatically: the shipped template genome is
copied to `ROOT/organism.scl` and the first organism is created on launch.
Existing nurseries are never touched. There is no `REPLICANTA_HOME` variable;
`XDG_DATA_HOME` (plus `--dir`) is the whole story.

## The TUI

Chat is the main view; type `/` for commands, Tab completes, up/down recall
your previous lines. Everything is reachable from the keyboard:

| Key | Action |
|-----|--------|
| F1 | help (full command list) |
| F2 | sleep/wake toggle |
| F3 | being overlay (mind · memory · inner · cells) |
| F4 | soothe — relieves stress |
| F5 | push-to-talk (`/listen`) |
| F6 | look through the camera (`/look`) |
| F7 | stats report |
| F8 | entity actuation on/off — persistent top-bar chip shows the state |
| F9 | module manager |
| F10 | quit (asks for confirmation) |
| ctrl+p | command palette |
| ctrl+o | organism picker — arrows + Enter swap, Escape closes |
| ctrl+g | `/compare` nursery ranking |
| ctrl+b | sidebar |
| ctrl+s / ctrl+t | save now / think now |
| ctrl+m | toggle mouse capture (off = native text selection) |
| ctrl+shift+c | copy chat log |
| ctrl+q | quit immediately; ctrl+c twice |

F2/F4/F7/F8 and ctrl+o/ctrl+g dispatch to exactly the same handlers as their
slash-command equivalents, so behavior and logs are identical.

### Nursery commands

- `/new [name]` — birth an organism from the seed template and swap to it.
- `/swap NAME` — switch the active organism.
- `/organisms` — list the nursery.
- `/compare` — rank every organism by persisted fitness from its
  `artifacts/metrics.jsonl` history (score, trend, goals done, belief
  diversity). The current organism is starred; organisms with no history rank
  last, flagged.
- `/breed <parent-a> <parent-b> [child-name]` — explicit crossover: shared
  belief keys blend their confidences, up to three are perturbed by a chaos
  mutation, and the child inherits skills from both parents plus a `lineage`
  record. **Opt-in only** — no code path breeds or selects autonomously; the
  command is the only caller. The live organism is flushed first so an awake
  parent contributes current state.
- `/group start A B …` — group chat; groups are sidebar metadata only.

## The web UI (Glasshouse)

Binds `127.0.0.1:8765` by default. The sidebar controls map to the same store
flags as the TUI: auto-apply mutations, **entity actuation**, attention,
voice, self-talk, git, and a sleep/wake button. The session token lives at
`~/.replicanta/glasshouse-session` (mode 0600) and is removed on clean exit
and on SIGTERM. `--allow-lan` is required to bind anything but loopback, and
plaintext HTTP on a LAN means the token is sniffable — keep it local.

Chat, habitat, mind/memory/inner/cells views, MUD, and ~30 slash commands are
available through `/api/command`. `/group` and `/modules` are TUI-only and say
so when invoked from the web.

## Learning in practice

- Teach facts in plain language: "my name is Sam", "i like rain". Confident
  statements become beliefs; corrections replace older beliefs and archive
  the loser.
- Harsh words raise stress; kind words lower it. `/soothe` (F4) relieves
  stress on demand.
- `/chaos 0.8` loosens derivation and dream acceptance; `/focus color` steers
  attention to one attribute.
- `/actuation` (F8) is the kill switch for entity-initiated actuation: with
  it off, the organism's own utterances cannot move DOOM, the hand, or the
  fly-brain. Your own commands are never gated.
- Self-modification: patches are staged and await `/approve` unless
  `/auto-apply on` was explicitly turned on. `/revert` rolls back.

## Exports and logs

- `/export [name]` writes the chat log under `~/.replicanta/exports/`.
- The TUI's WARNING+ log rotates at `~/.local/share/replicanta/replicanta.log`
  (5 MB × 3 backups).
- Per-organism artifacts (diary, skills, metrics) live under
  `organisms/<name>/artifacts/` in the nursery root.
