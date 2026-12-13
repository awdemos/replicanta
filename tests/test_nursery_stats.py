"""Nursery measurement layer: per-cycle metrics history (artifacts/
metrics.jsonl) written on every wake, and the /compare ranking built from
those files. Covers the two-cycle parseability requirement, reload survival,
ranking order with three organisms, and graceful single/empty degradation."""

import json

from replicanta import nursery, nursery_stats
from replicanta.organism import Organism

SEED_SCL = "type bel(x: String, a: String, v: String)\n"


def _seeded_organism(dir_path):
    scl = dir_path / "organism.scl"
    scl.write_text(
        'rel 0.9::bel("apple", "color", "red")\n'
        'rel 0.8::bel("apple", "shape", "round")\n'
        'rel 0.7::bel("ball", "color", "red")\n'
        'rel 0.9::bel("ball", "shape", "round")\n'
    )
    return Organism(dir_path, wake_seconds=0, sleep_seconds=0)


def _fake_history(organism_dir, scores, goals_done=0, namespaces=1):
    """Append one crafted record per score so ranking tests stay exact."""
    for i, score in enumerate(scores):
        nursery_stats.append_metrics(
            organism_dir,
            {
                "name": organism_dir.name,
                "cycle": i + 1,
                "ts": 1000.0 + i,
                "score": score,
                "goals_done": goals_done,
                "namespaces": namespaces,
                "skills": 0,
                "skill_uses": 0,
            },
        )


# -- metrics history ----------------------------------------------------------


def test_two_cycles_produce_two_parseable_lines(tmp_path):
    org = _seeded_organism(tmp_path)
    org.load()
    org.advance_cycle()
    org.advance_cycle()
    path = nursery_stats.metrics_path(tmp_path)
    lines = path.read_text().splitlines()
    assert len(lines) == 2, lines
    records = [json.loads(line) for line in lines]  # both parse
    assert [r["cycle"] for r in records] == [1, 2]
    for record in records:
        assert record["name"] == tmp_path.name
        assert record["score"] > 0
        assert record["beliefs"] >= 4
        assert record["namespaces"] >= 2
        assert record["goals_done"] == 0
        assert record["skills"] == 0
        assert record["born_ts"] == records[0]["ts"]  # birth wall time on every line
    # every raw line stays compact
    assert all(len(line.encode("utf-8")) < nursery_stats.MAX_LINE_BYTES for line in lines)


def test_metrics_history_survives_organism_reload(tmp_path):
    org = _seeded_organism(tmp_path)
    org.load()
    org.advance_cycle()
    org.close()
    reloaded = _seeded_organism(tmp_path)
    reloaded.load()
    assert len(nursery_stats.load_history(tmp_path)) == 1  # history is on disk, not in memory
    reloaded.advance_cycle()
    history = nursery_stats.load_history(tmp_path)
    assert [r["cycle"] for r in history] == [1, 2]  # append order preserved across the reload
    reloaded.close()


def test_load_history_skips_corrupt_lines(tmp_path):
    org = _seeded_organism(tmp_path)
    org.load()
    org.advance_cycle()
    path = nursery_stats.metrics_path(tmp_path)
    path.write_text(path.read_text() + "not json at all\n\n")
    assert len(nursery_stats.load_history(tmp_path)) == 1


def test_oversized_record_is_refused(tmp_path):
    record = {"name": "x", "cycle": 1, "ts": 1.0, "score": 1.0, "blob": "y" * 2000}
    nursery_stats.append_metrics(tmp_path, record)
    assert nursery_stats.load_history(tmp_path) == []


# -- ranking ------------------------------------------------------------------


def _nursery_root(tmp_path):
    (tmp_path / "organism.scl").write_text(SEED_SCL)
    for name in ("alpha", "beta", "gamma"):
        nursery.create(tmp_path, name, tmp_path / "organism.scl")
    return tmp_path


def test_rank_orders_by_score_trend_goals_and_diversity(tmp_path):
    root = _nursery_root(tmp_path)
    # alpha: flat and poor; beta: growing, one goal, diverse; gamma: middling
    _fake_history(nursery.organism_dir(root, "alpha"), [1.0, 1.0], goals_done=0, namespaces=1)
    _fake_history(nursery.organism_dir(root, "beta"), [1.0, 3.0], goals_done=1, namespaces=5)
    _fake_history(nursery.organism_dir(root, "gamma"), [2.0, 2.0], goals_done=0, namespaces=2)
    rows = nursery_stats.rank_organisms(root)
    assert [r["name"] for r in rows] == ["beta", "gamma", "alpha"]
    beta = rows[0]
    assert beta["score"] == 3.0
    assert beta["trend"] == 2.0
    assert beta["goals_done"] == 1
    assert beta["diversity"] == 5
    assert beta["cycles"] == 2
    # fitness is the documented weighted sum
    expected = (
        nursery_stats.FITNESS_WEIGHTS["score"] * 3.0
        + nursery_stats.FITNESS_WEIGHTS["trend"] * 2.0
        + nursery_stats.FITNESS_WEIGHTS["goals_done"] * 1
        + nursery_stats.FITNESS_WEIGHTS["diversity"] * 5
    )
    assert abs(beta["fitness"] - expected) < 1e-9


def test_rank_without_metrics_ranks_last_with_zero_cycles(tmp_path):
    root = _nursery_root(tmp_path)
    _fake_history(nursery.organism_dir(root, "beta"), [2.0], namespaces=2)
    rows = nursery_stats.rank_organisms(root)
    assert [r["name"] for r in rows] == ["beta", "alpha", "gamma"]
    assert rows[1]["cycles"] == 0 and rows[1]["fitness"] == 0.0


def test_summarize_empty_history_is_all_zeros():
    summary = nursery_stats.summarize([])
    assert summary == {
        "score": 0.0,
        "trend": 0.0,
        "goals_done": 0,
        "diversity": 0,
        "cycles": 0,
        "skills": 0,
        "skill_uses": 0,
    }


def test_format_table_degrades_gracefully():
    assert nursery_stats.format_table([]) == ["no organisms yet — /new to birth one"]
    one = [
        {
            "name": "solo",
            "fitness": 1.5,
            "score": 2.0,
            "trend": 0.5,
            "goals_done": 0,
            "diversity": 1,
            "cycles": 1,
            "skills": 0,
            "skill_uses": 0,
        }
    ]
    lines = nursery_stats.format_table(one, current="solo")
    assert any("solo" in line and "*" in line for line in lines)
    assert any("no metrics history" in line for line in nursery_stats.format_table([{**one[0], "cycles": 0}]))
