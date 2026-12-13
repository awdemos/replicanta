# LEARNING LOOP

How a Replicanta organism actually learns: the wake/sleep cycle, what
strengthens or weakens each store, how the nursery measures and (optionally)
selects, and which knobs are deliberate design calls. Code references are to
`src/replicanta/` on the `deep-improve` line of branches.

## The cycle

`Organism.tick(dt)` (the TUI/web heartbeat) drives a wake/sleep clock
(`Lifecycle`). Each transition runs one full cycle:

**Wake** (`Organism._wake`)
1. `AttentionWindow.refresh(cycle)` samples the belief attribute/value pairs
   currently in view. The window narrows with cycle count (floor: 3 pairs)
   and does not re-widen on its own — a known shallow edge, see below.
2. Two (three above chaos 0.5) self-questions are posed: pick two pairs,
   build `qN(x) = bel(x, attr_a, val_a), bel(x, attr_b, val_b)`, and ask the
   Scallop reasoner what follows. Questions run on a thread pool and are
   harvested before the cycle ends.
3. Derived results become beliefs `(obj, "val_a_val_b", "true")` via
   `BeliefStore.add` — contradictions archive the loser, the stronger side
   survives (a fixed round-1 bug had both sides lost). Failed questions bump
   stress slightly.
4. Chaos-weighted generalization: with probability `chaos × 0.25`, a
   successful derivation is committed as a genome rule (`commit_rule`).
5. `bump_cycle()` advances the cycle, applies recall decay, and the state is
   flushed; one compact record is appended to `artifacts/metrics.jsonl`.

**Sleep** (`Organism._sleep`)
1. `DreamEngine.dream(3)` recombines random belief pairs into candidate
   rules. Each dream gets its own reserved rule head (`q{counter+1+i}` —
   round-3 fix; heads used to collide within a sleep).
2. `DreamEngine.promote` re-validates each candidate against the reasoner:
   supported dreams commit their rule and add derived beliefs; unsupported
   ones are discarded and bump stress. While `insane`, even supported dreams
   are a coin flip against promotion.
3. Attention resets wide; state auto-saves.

**Fade**: stress ≥ 0.95 across 3 consecutive transitions kills the organism
(persisted); `/revive` restores.

## Beliefs, memories, recall

- Beliefs are `(obj, attr, val) → confidence` with a contradiction threshold
  of 0.5: corrections replace, losers are archived, both persist in
  `state.json`.
- Memories are cycle-stamped episodes (learned, dream, goal, harsh, kind,
  …) capped at 50. Eviction is **importance-aware**: entries are stamped at
  write time (`memory.score_importance`, kind weights + text cues) and the
  weakest — score first, age as tie-break — leave first. FIFO is gone.
- **Recall reinforcement persists and decays.** When the voice recalls a
  memory (arena debate), `BeliefStore.note_recall` bumps it under the store
  lock and marks dirty, so the signal survives restarts. Every cycle,
  `bump_cycle` multiplies all recall counters by `RECALL_DECAY = 0.99` —
  reinforcement earned long ago fades unless the voice keeps using it
  (anti-entrenchment; halves after ~69 cycles).

## Goals

One active goal at a time. Learn-goals ("learn/user/know …") complete after
`GOAL_LEARN_GROWTH = 2` new user facts; generic goals complete after
`GOAL_PURSUIT_CYCLES = 30` cycles of pursuit. Progress is tracked on the
user-fact count, and a goal that has not moved in `STALLED_CYCLES = 10`
cycles emits a one-per-window `goal_stalled` event. The `GOAL_COOLDOWN = 20`
cycle spacing is stamped when a goal is formed or requested (not when one
completes). Goal completions count toward the nursery fitness below and
trigger a reflection (technique distillation).

## Skills

Reflection (every 30 wake cycles, and on goal completion) may distill a
technique into `artifacts/skills/<name>.md`. Each skill carries `uses` and an
EMA `effectiveness` (α = 0.2):

- **Scored debates** record an outcome per relevant skill (grounded /
  user-replied / new-belief signals → 0..1 score).
- **Fallback deliveries** (offline voice, content/transport failure) record
  neutral uses for every relevant skill quoted into the reply — so everyday
  narration moves the counters too, and `archive_ineffective` (uses ≥ 10,
  effectiveness < 0.2) can fire for skills debates never touch.
- Skills untouched for `SKILL_STALE_CYCLES = 100` cycles are archived.

## Metrics history and nursery fitness

Every wake appends one JSON line (< 1 KB) to
`organisms/<name>/artifacts/metrics.jsonl`: cycle, timestamp, consciousness
score and its components (beliefs/rules/depth/abstraction), namespaces,
goals done, active goal, skill counts and uses, stress/fatigue, lineage, and
`born_ts` (first record's wall time, stamped on every record). The file lives
with the organism, so renames and restarts keep the history; corrupt lines
are skipped, never fatal.

`/compare` (ctrl+g) ranks the nursery with `nursery_stats.fitness`:

```
fitness = 0.45·score + 0.25·max(trend, 0) + 0.20·goals_done + 0.10·diversity
```

(`FITNESS_WEIGHTS` in `nursery_stats.py` — latest score dominates, growth
trend next, then goal completion and belief diversity.) The weights are a
stated design call, not a tuned result: they favor *having* a mind over
*growing* one, with trend and goals as secondary signals. Unmeasured
organisms rank last, zeroed and flagged.

## Breeding — opt-in only

`/breed <a> <b> [child]` (`breeding.py`) is the **only** breeding path:
shared belief keys blend parent confidences, single-parent keys pass
through, up to three confidences take a bounded chaos mutation, the child
gets a `lineage` record, a born-episode memory, and skills copied from both
parents. Nothing in tick/wake/hooks imports breeding; no organism selects,
replaces, or multiplies on its own. This mirrors the self-modification
stance (auto-apply off by default) — see `AGENTS.md` rule 4 for the policy.

## Deliberate shallow edges (known, not yet fixed)

Recorded here so the docs do not oversell the loop; each is a design call
awaiting evidence, tracked in the improvement logs:

- **Attention floor**: the window collapses to 3 pairs and stays there
  late in an organism's life; only sleep re-widens it. A fatigue/arousal-
  driven window that recovers with rest is the proposed fix (audit L4) —
  the recovery curve is untuned, so it was not guessed in.
- **Generic goal completion is time-based**: a generic goal "completes"
  after 30 cycles regardless of outcome; only learn-goals check real
  progress. Weighting completions by outcome would change fitness
  semantics — a design decision, not a bug fix.
- **Importance is write-time frozen**: a memory's importance never drifts
  with age (the recency bonus is capped at stamp time). Eviction still
  age-tie-breaks, so this is benign today; re-scoring on read was rejected
  as it would make rankings non-deterministic across cycles.
- **No stagnation detection**: nothing yet notices an organism whose score
  has plateaued for N cycles and intervenes. The metrics history makes this
  cheap to add later; the intervention policy does not exist yet.

## Verifying the loop

- Unit level: `tests/test_organism.py` (dreams, contradictions, attention),
  `tests/test_memory*.py` (eviction, recall), `tests/test_goals.py`,
  `tests/test_skills.py`, `tests/test_nursery_stats.py` (metrics/fitness),
  `tests/test_breeding.py`.
- End-to-end: the gated soak (`REPLICANTA_SOAK=1 pytest tests/test_soak.py`)
  runs 12 cycles across two organisms and asserts metrics growth, a clean
  reload, and that a mid-soak correction survives — see RUNBOOK.md.
