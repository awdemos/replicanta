# RUNBOOK

Operating Replicanta in the wild: where state lives, how to recover it, what
the logs mean, and how to run the checks. Contributor policy lives in
`AGENTS.md`; user-facing detail lives in [USAGE.md](USAGE.md) and
[LEARNING_LOOP.md](LEARNING_LOOP.md).

## State layout

Nursery root (default `$XDG_DATA_HOME/replicanta`, else
`~/.local/share/replicanta`; override with `--dir`):

```
ROOT/
  organism.scl            # seed template (read-only in practice)
  current                 # name of the default organism
  groups.json             # sidebar group metadata
  scripts/                # Lua hook scripts (nursery-wide)
  organisms/<name>/
    organism.scl          # the evolved genome (committed rules land here)
    state.json            # runtime state: beliefs, memories, goals, cycle…
    kv/                   # per-module key-value stores (Lua modules)
    artifacts/
      metrics.jsonl       # one JSON record per wake cycle
      diary.md            # diary entry every 10 wake cycles
      skills/<name>.md    # distilled techniques (+ archive/ subdir)
      extensions.json     # staged self-modification patches
```

Back up `organisms/<name>/state.json` and `artifacts/` to preserve an
organism's mind; the genome `organism.scl` is regenerated from beliefs, so
state.json is the critical file.

## Corruption recovery

A damaged `state.json` (or genome) never bricks the organism: `load()`
quarantines the bad file as `<name>.corrupt-<timestamp>` next to the original
and boots from factory defaults / the `.scl` genome. The web UI surfaces
`store.load_error` on the next render; the TUI path logs it to the rotating
log. To recover knowledge from
a quarantined file, inspect it by hand — it is JSON, kept byte-for-byte.

`metrics.jsonl` is best-effort by design: corrupt lines are skipped on read,
and records over 1 KB are refused at write time (logged, never split).

## Logs and tokens

- TUI log: `~/.local/share/replicanta/replicanta.log` — WARNING+ only,
  rotating (5 MB × 3 backups). Background-worker failures land here.
- Web session token: `~/.replicanta/glasshouse-session`, mode 0600, created
  atomically. Removed on clean exit and via a SIGTERM handler; a `kill -9`
  can still leave it behind — delete it manually if a stale token bothers
  you (the server rewrites it on next start).
- Chat exports: `~/.replicanta/exports/`.

## Lifecycle emergencies

- **Faded (dead)**: sustained stress ≥ 0.95 across 3 consecutive transitions
  ends the organism; the state persists across restarts. `/revive` (or the
  web lifecycle button path) restores it at baseline stress.
- **Insane**: extreme stress with dominant irrationality trips `insane` mode
  (hysteresis on the way out). Dreams become coin flips and temperature
  jitter widens. `/soothe` and quiet conversation bring stress down; the
  flag clears on its own once the mental state recovers.
- **Stuck awake/asleep**: F2 toggles; `--wake`/`--sleep` (and
  `--bed-hour -1` for timer-only mode) set the schedule at launch.

## Entity actuation kill switch

`/actuation` (F8, web "Entity actuation" checkbox) gates everything the
entity does to the world from its own utterances — DOOM moves, hand
movement, fly-brain runs. User-initiated paths are never gated. If an
organism is being too handsy, flip this first; it persists in state.json.

## Self-modification safety

Auto-apply of code patches is **off by default** and should stay that way
unless a change explicitly addresses agent safety (see `AGENTS.md` rule 4).
Pending patches stage in `artifacts/extensions.json`; approve/reject/revert
via the TUI, web, or by deleting the file (the organism boots clean).

## Running the checks

```bash
.venv/bin/pytest tests -q                     # full suite (~2 min)
.venv/bin/ruff check --ignore I001,UP017 .    # lint
.venv/bin/ruff format --check .               # format
dagger call ci --source=. --progress=plain    # CI: lint + tests in-container
```

The headless nursery soak (12 cycles × 2 organisms; metrics growth, belief
consistency, time bound) is opt-in so default CI stays fast and stable:

```bash
REPLICANTA_SOAK=1 .venv/bin/pytest tests/test_soak.py -q
```

It is registered under the `soak` pytest marker (see `pyproject.toml`) and
skipped without the env var. Run it after touching `organism.py`,
`nursery_stats.py`, or the persistence paths.

## Known sharp edges

- The TUI requires a real terminal; for headless/agent use run `--web`
  (see the readme's Container Use section).
- Voice/listen/vision are optional extras; the core install stays mute and
  blind by design, not by failure.
- DOOM needs `scripts/setup_doom_ascii.sh` (clones GPL-2.0 doom-ascii into
  gitignored `.deps/`); without it the module loads but reports unplayable.
- `--allow-lan` exposes plaintext HTTP with a sniffable token — loopback
  only unless you mean it.
