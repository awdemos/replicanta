"""Nursery measurement: the per-cycle metrics history and the cross-organism
ranking behind /compare. Every wake cycle appends one compact JSON record to
the organism's own `artifacts/metrics.jsonl` (it survives reloads and
renames — the directory moves with the organism), and the ranking reads those
files back to compare score trend, goal completion and belief diversity.
Pure filesystem + plain-data logic — no organism or textual imports — so it
is unit-testable without a terminal."""

import json
import logging
from pathlib import Path

logger = logging.getLogger(__name__)

METRICS_FILE = "metrics.jsonl"
MAX_LINE_BYTES = 1024  # keep records small; a fatter one is skipped, not split

# Fitness weights for /compare (documented so the ranking is auditable):
# latest score dominates, improvement trend next, then goal completion and
# belief diversity as smaller tie-break-ish signals.
FITNESS_WEIGHTS = {"score": 0.45, "trend": 0.25, "goals_done": 0.20, "diversity": 0.10}


def metrics_path(organism_dir):
    """The metrics history file for one organism (created lazily)."""
    return Path(organism_dir) / "artifacts" / METRICS_FILE


def append_metrics(organism_dir, record):
    """Append one cycle record as a JSON line. Stamps `born_ts` (the first
    record's timestamp) onto every record so a line alone carries the
    organism's birth wall time. Over-long records are refused — the history
    stays compact by construction. Returns the stored record."""
    path = metrics_path(organism_dir)
    record = dict(record)
    if record.get("born_ts") is None:
        born = _first_timestamp(path)
        record["born_ts"] = born if born is not None else record.get("ts")
    line = json.dumps(record, separators=(",", ":"), sort_keys=True, default=str)
    if len(line.encode("utf-8")) > MAX_LINE_BYTES:
        logger.warning("metrics record for %s exceeded %d bytes — skipped", organism_dir, MAX_LINE_BYTES)
        return record
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(line + "\n")
    return record


def _first_timestamp(path):
    """Timestamp of the first record in the file, or None when unreadable."""
    try:
        with path.open("r", encoding="utf-8") as fh:
            first = fh.readline()
        return json.loads(first).get("ts") if first.strip() else None
    except (OSError, ValueError):
        return None


def load_history(organism_dir):
    """Every parseable metrics record for one organism, in append order.
    Corrupt lines are skipped, never fatal — history is best-effort data."""
    path = metrics_path(organism_dir)
    out = []
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return out
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            record = json.loads(line)
        except ValueError:
            continue
        if isinstance(record, dict):
            out.append(record)
    return out


def summarize(history):
    """Condense one organism's history into the /compare row fields.

    score      — latest recorded consciousness score (0 when never measured)
    trend      — latest score minus the first (growth across the history)
    goals_done — cumulative completed-goal count from the latest record
    diversity  — distinct belief objects (namespaces) in the latest record
    cycles     — number of recorded cycles
    """
    if not history:
        return {
            "score": 0.0,
            "trend": 0.0,
            "goals_done": 0,
            "diversity": 0,
            "cycles": 0,
            "skills": 0,
            "skill_uses": 0,
        }
    first, last = history[0], history[-1]

    def num(record, key):
        value = record.get(key)
        return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else 0.0

    return {
        "score": num(last, "score"),
        "trend": num(last, "score") - num(first, "score"),
        "goals_done": int(num(last, "goals_done")),
        "diversity": int(num(last, "namespaces")),
        "cycles": len(history),
        "skills": int(num(last, "skills")),
        "skill_uses": int(num(last, "skill_uses")),
    }


def fitness(summary):
    """Weighted scalar the ranking sorts by (see FITNESS_WEIGHTS)."""
    w = FITNESS_WEIGHTS
    return (
        w["score"] * summary["score"]
        + w["trend"] * max(0.0, summary["trend"])
        + w["goals_done"] * summary["goals_done"]
        + w["diversity"] * summary["diversity"]
    )


def rank_organisms(root, names=None):
    """Rank nursery organisms by persisted fitness, best first. Each row is
    {"name", "fitness", ...summary fields}; organisms without any metrics
    record rank last (zeroed) with `cycles == 0`. Deterministic tie-break:
    name ascending."""
    from replicanta import nursery  # local import: nursery_stats stays import-light

    if names is None:
        names = nursery.list_organisms(root)
    rows = []
    for name in names:
        summary = summarize(load_history(nursery.organism_dir(root, name)))
        rows.append({"name": name, "fitness": fitness(summary), **summary})
    rows.sort(key=lambda r: (-float(r["fitness"]), r["name"]))
    return rows


def format_table(rows, current=None, limit=12):
    """Render ranking rows as small plain-text table lines (TUI log style).
    Degrades gracefully: no rows -> one explanatory line; one row -> still a
    table (nothing to compare against, but the numbers still read)."""
    if not rows:
        return ["no organisms yet — /new to birth one"]
    lines = [
        "nursery ranking (fitness = score+trend+goals+diversity):",
        f"  {'#':>2}  {'name':<16} {'score':>7} {'trend':>7} {'goals':>5} {'div':>4} {'fit':>8}",
    ]
    for i, row in enumerate(rows[:limit], start=1):
        mark = "*" if current and row["name"] == current else " "
        lines.append(
            f"  {i:>2}{mark} {row['name']:<16} {row['score']:>7.1f} {row['trend']:>+7.1f} "
            f"{row['goals_done']:>5} {row['diversity']:>4} {row['fitness']:>8.2f}"
        )
    if len(rows) > limit:
        lines.append(f"  … {len(rows) - limit} more (unranked below the cut)")
    measured = sum(1 for r in rows if r["cycles"])
    if measured < len(rows):
        lines.append(f"  ({len(rows) - measured} organism(s) have no metrics history yet)")
    return lines
