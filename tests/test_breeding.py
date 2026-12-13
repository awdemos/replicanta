"""Opt-in breeding: crossover blends shared belief confidences, unique tokens
pass through from their holder, a chaos mutation always lands, and the child
directory carries lineage + skills from both parents. Also the validation
gates — breeding is explicit-command-only, so every failure mode must raise
a catchable ValueError rather than half-create an organism."""

import random

import pytest

from replicanta import breeding, nursery
from replicanta.organism import BeliefStore, Mind
from replicanta.skills import Skill, SkillStore

SEED_SCL = "type bel(x: String, a: String, v: String)\n"

BELIEFS_A = {
    ("alpha", "color", "red"): 0.9,
    ("shared", "mood", "calm"): 0.8,
}
BELIEFS_B = {
    ("beta", "color", "blue"): 0.7,
    ("shared", "mood", "calm"): 0.6,
}


def _root(tmp_path):
    (tmp_path / "organism.scl").write_text(SEED_SCL)
    return tmp_path


def _parent(root, name, beliefs, skills=(), chaos=0.5):
    d = nursery.create(root, name, root / "organism.scl")
    store = BeliefStore(d)
    for belief, conf in beliefs.items():
        store.add(belief, conf)
    store.chaos = chaos
    store.save()
    store_dir = SkillStore(d / "artifacts" / "skills")
    for skill_name in skills:
        store_dir.save(Skill(name=skill_name, when="testing", how=f"{skill_name} guidance"))
    return d


def test_crossover_blends_shared_and_passes_unique():
    crossed = breeding.crossover(BELIEFS_A, BELIEFS_B)
    assert crossed[("shared", "mood", "calm")] == pytest.approx(0.7)  # blend of both parents
    assert crossed[("alpha", "color", "red")] == 0.9  # A-only passes through
    assert crossed[("beta", "color", "blue")] == 0.7  # B-only passes through
    assert set(crossed) == set(BELIEFS_A) | set(BELIEFS_B)


def test_crossover_is_deterministic():
    assert breeding.crossover(BELIEFS_A, BELIEFS_B, random.Random(1)) == breeding.crossover(
        BELIEFS_A, BELIEFS_B, random.Random(999)
    )


def test_chaos_mutate_always_changes_something():
    beliefs = {("a", "x", "y"): 0.5, ("b", "x", "y"): 0.5, ("c", "x", "y"): 0.5}
    changes = breeding.chaos_mutate(beliefs, random.Random(7))
    assert changes, "mutation must land"
    assert len(changes) <= breeding.MUTATION_MAX_PICKS
    for _key, old, new in changes:
        assert new != old
        assert breeding.CONF_FLOOR <= new <= breeding.CONF_CEIL
    # boundary confidences still move (direction flips instead of no-op)
    edge = {("a", "x", "y"): 1.0, ("b", "x", "y"): breeding.CONF_FLOOR}
    assert breeding.chaos_mutate(edge, random.Random(3))


def test_breed_child_inherits_from_both_and_mutates(tmp_path):
    root = _root(tmp_path)
    _parent(root, "pa", BELIEFS_A, skills=("skill-a",))
    _parent(root, "pb", BELIEFS_B, skills=("skill-b",), chaos=0.3)
    dest = breeding.breed(root, "pa", "pb", "kid", rng=random.Random(11))
    assert dest == root / "organisms" / "kid"
    # tokens from BOTH parents survive into the child
    child_beliefs = Mind(dest / "organism.scl").beliefs()
    assert ("alpha", "color", "red") in child_beliefs
    assert ("beta", "color", "blue") in child_beliefs
    # the shared token is inherited, though chaos may have nudged its blend
    shared = child_beliefs[("shared", "mood", "calm")]
    assert abs(shared - 0.7) <= breeding.MUTATION_DELTA + 1e-9
    # the mutation changed something relative to the pure crossover
    pure = breeding.crossover(BELIEFS_A, BELIEFS_B)
    child_store = BeliefStore(dest)
    child_store.load()
    assert child_store.beliefs() != {k: v for k, v in pure.items()}
    # lineage is recorded and persisted
    assert child_store.lineage == "bred from pa x pb"
    reloaded = Mind(dest / "organism.scl")
    assert reloaded.beliefs()  # genome rendered from the crossed beliefs
    # skills copied from both parents
    names = {s.name for s in SkillStore(dest / "artifacts" / "skills").list()}
    assert names == {"skill-a", "skill-b"}
    # child chaos is the parents' mean
    assert child_store.chaos == pytest.approx((0.5 + 0.3) / 2)


def test_breed_auto_names_child(tmp_path):
    root = _root(tmp_path)
    _parent(root, "pa", BELIEFS_A)
    _parent(root, "pb", BELIEFS_B)
    dest = breeding.breed(root, "pa", "pb", rng=random.Random(5))
    assert dest.name == "replicanta-2"


def test_breed_rejects_bad_inputs(tmp_path):
    root = _root(tmp_path)
    _parent(root, "pa", BELIEFS_A)
    _parent(root, "pb", BELIEFS_B)
    with pytest.raises(ValueError, match="with itself"):
        breeding.breed(root, "pa", "pa")
    with pytest.raises(ValueError, match="no organism"):
        breeding.breed(root, "pa", "ghost")
    with pytest.raises(ValueError, match="already exists"):
        breeding.breed(root, "pa", "pb", "pa")  # child name taken by a parent
    # nothing half-created by the failed calls
    assert nursery.list_organisms(root) == ["pa", "pb"]


def test_breed_handles_first_boot_parents(tmp_path):
    """A parent that never saved has no state.json — its .scl genome is the
    belief source instead."""
    root = _root(tmp_path)
    d = nursery.create(root, "fresh", root / "organism.scl")
    (d / "organism.scl").write_text('rel 0.6::bel("zebra", "stripes", "bold")\n')
    _parent(root, "pb", BELIEFS_B)
    dest = breeding.breed(root, "fresh", "pb", "kid", rng=random.Random(2))
    child_beliefs = Mind(dest / "organism.scl").beliefs()
    assert ("zebra", "stripes", "bold") in child_beliefs
    assert ("beta", "color", "blue") in child_beliefs
