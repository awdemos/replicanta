"""Headless nursery soak: many wake/sleep cycles across several organisms,
asserting the measurement layer keeps up and nothing regresses under
sustained running.

Gated behind the `soak` marker AND the REPLICANTA_SOAK env var, so the
default suite (and Dagger CI, which runs plain `pytest tests -q`) never
pays for it. Run locally with:

    REPLICANTA_SOAK=1 .venv/bin/pytest tests/test_soak.py -q
"""

import os
import time

import pytest

from replicanta import nursery as nursery_mod
from replicanta import nursery_stats
from replicanta.organism import Organism

pytestmark = [
    pytest.mark.soak,
    pytest.mark.skipif(
        not os.environ.get("REPLICANTA_SOAK"),
        reason="soak test — set REPLICANTA_SOAK=1 to run (kept out of default CI)",
    ),
]

CYCLES = 12  # wake+sleep transitions per organism
NAMES = ("soak-alpha", "soak-beta")
TIME_LIMIT_S = 120.0  # generous bound; a healthy run finishes in seconds

SEED_SCL = """\
rel 0.9::bel("apple", "color", "red")
rel 0.8::bel("apple", "shape", "round")
rel 0.7::bel("ball", "color", "red")
rel 0.9::bel("ball", "shape", "round")
rel 0.9::bel("self", "is_a", "organism")
"""


def _make_nursery(tmp_path):
    seed = tmp_path / "organism.scl"
    seed.write_text(SEED_SCL)
    for name in NAMES:
        nursery_mod.create(tmp_path, name, seed)
    return tmp_path


def test_soak_cycles_grow_metrics_and_keep_beliefs_consistent(tmp_path):
    root = _make_nursery(tmp_path)
    started = time.monotonic()
    orgs = []
    try:
        for name in NAMES:
            org = Organism(nursery_mod.organism_dir(root, name))
            org.load()
            orgs.append(org)

        # Mid-soak correction on the first organism: a low-confidence belief
        # then a high-confidence contradiction on an object the seed genome
        # does not already describe. The winner must survive every later
        # cycle, the save/reload round trip, and the second organism's
        # independent run (no dropped-corrections regression, audit C1).
        alpha = orgs[0]
        alpha.store.add(("mug", "color", "pink"), 0.6)
        alpha.store.add(("mug", "color", "crimson"), 0.9)

        for _ in range(CYCLES):
            for org in orgs:
                org.advance_cycle()

        elapsed = time.monotonic() - started
        assert elapsed < TIME_LIMIT_S, f"soak took {elapsed:.1f}s (limit {TIME_LIMIT_S:.0f}s)"

        # 1. metrics.jsonl grew monotonically: one record per cycle, cycle
        #    numbers strictly increasing, every line parseable and compact.
        for org in orgs:
            history = nursery_stats.load_history(org.dir_path)
            assert len(history) == CYCLES, f"{org.dir_path.name}: {len(history)} records"
            cycles = [rec["cycle"] for rec in history]
            assert cycles == sorted(set(cycles)), f"non-monotonic cycle numbers: {cycles}"
            assert cycles[-1] == CYCLES
            raw = nursery_stats.metrics_path(org.dir_path).read_text(encoding="utf-8").splitlines()
            assert len(raw) == CYCLES
            for line in raw:
                assert len(line.encode("utf-8")) <= nursery_stats.MAX_LINE_BYTES

        # 2. no crashes + persistence round trip: a fresh organism over the
        #    same directory loads clean and the history is still there.
        for org in orgs:
            reloaded = Organism(org.dir_path)
            reloaded.load()
            assert reloaded.store.load_error is None
            assert reloaded.store.cycle == CYCLES
            assert len(nursery_stats.load_history(org.dir_path)) == CYCLES

        # 3. beliefs stayed consistent: the high-confidence correction won,
        #    the loser was archived, and both survived the reload.
        reloaded_alpha = Organism(nursery_mod.organism_dir(root, NAMES[0]))
        reloaded_alpha.load()
        store = reloaded_alpha.store
        assert store.conf(("mug", "color", "crimson")) == 0.9
        assert store.conf(("mug", "color", "pink")) is None
        assert store.archived().get(("mug", "color", "pink")) == 0.6
        # the other organism ran independently and also accumulated beliefs
        assert len(orgs[1].store.beliefs()) > 0
    finally:
        for org in orgs:
            org.close()
