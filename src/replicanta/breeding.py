"""Opt-in organism breeding: `/breed <parent-a> <parent-b> [child-name]`
crossovers two existing organisms into a new child. Belief tokens present in
both parents are inherited by blending their confidences; single-parent
tokens pass through from whichever parent holds them. Skills are copied from
both parents (first holder wins on a name collision). A small chaos mutation
then perturbs a few of the child's belief confidences, so the child is not a
clone of either parent.

Breeding is strictly command-gated — the same opt-in stance as self-mod
auto-apply: nothing in the wake/tick loop or any hook ever calls breed();
the only entry point is the explicit user command. Pure filesystem/store
logic; no textual imports."""

import logging
import random
import shutil
from pathlib import Path

from replicanta import nursery
from replicanta.fileutil import slug
from replicanta.organism import BeliefStore, Mind

logger = logging.getLogger(__name__)

MUTATION_DELTA = 0.08  # chaos step applied to a picked belief's confidence
MUTATION_MAX_PICKS = 3  # at most this many beliefs are perturbed per breeding
CONF_FLOOR = 0.05
CONF_CEIL = 1.0


def _load_parent(root, name):
    """A parent's persisted beliefs. Beliefs come from state.json when it
    exists, else from the organism's .scl genome (a first-boot organism has
    not saved yet). ValueError on unknown names."""
    if name not in nursery.list_organisms(root):
        names = ", ".join(nursery.list_organisms(root)) or "(none)"
        raise ValueError(f"no organism {name!r} — have: {names}")
    d = nursery.organism_dir(root, name)
    store = BeliefStore(d)
    store.load()
    beliefs = store.beliefs()
    if not beliefs:
        scl = d / "organism.scl"
        if scl.exists():
            beliefs = Mind(scl).beliefs()
    return store, beliefs


def crossover(beliefs_a, beliefs_b, rng=None):
    """Simple crossover over the sorted union of both belief key sets:
    keys held by both parents blend their confidences (the child genuinely
    inherits from both); keys held by one parent pass through unchanged.
    Deterministic given `rng` (only used for pick ordering stability)."""
    crossed = {}
    for key in sorted(set(beliefs_a) | set(beliefs_b)):
        in_a = key in beliefs_a
        in_b = key in beliefs_b
        if in_a and in_b:
            crossed[key] = (beliefs_a[key] + beliefs_b[key]) / 2.0
        elif in_a:
            crossed[key] = beliefs_a[key]
        else:
            crossed[key] = beliefs_b[key]
    return crossed


def chaos_mutate(beliefs, rng, picks=MUTATION_MAX_PICKS, delta=MUTATION_DELTA):
    """Perturb up to `picks` confidences by ±`delta` (clamped to the belief
    bounds). Returns the list of (key, old, new) changes actually applied;
    a clamped no-op flips direction so the mutation always lands."""
    if not beliefs:
        return []
    keys = list(beliefs)
    rng.shuffle(keys)
    changes = []
    for key in keys[:picks]:
        old = beliefs[key]
        step = delta if rng.random() < 0.5 else -delta
        new = min(CONF_CEIL, max(CONF_FLOOR, old + step))
        if new == old:
            # boundary hit: flip to the other side so chaos always lands
            new = min(CONF_CEIL, max(CONF_FLOOR, old - step))
        if new != old:
            beliefs[key] = new
            changes.append((key, old, new))
    return changes


def _copy_skills(parent_dirs, child_skill_dir):
    """Copy skill files from each parent dir (first holder wins on name
    collision). Returns the copied skill names."""
    copied = []
    seen = set()
    for parent in parent_dirs:
        src_dir = parent / "artifacts" / "skills"
        if not src_dir.is_dir():
            continue
        child_skill_dir.mkdir(parents=True, exist_ok=True)
        for src in sorted(src_dir.glob("*.md")):
            if src.name in seen:
                continue
            seen.add(src.name)
            shutil.copyfile(src, child_skill_dir / src.name)
            copied.append(slug(src.stem))
    return copied


def breed(root, parent_a, parent_b, child_name=None, rng=None):
    """Breed two organisms into a new child; returns the child's directory.
    `/breed` is the only caller — this is never invoked autonomously.
    ValueError on unknown/duplicate parents, an invalid or taken child
    name; OSError when the template genome or files are unwritable."""
    rng = rng if rng is not None else random.Random()
    if parent_a == parent_b:
        raise ValueError("breeding an organism with itself is not crossover — pick two parents")
    store_a, beliefs_a = _load_parent(root, parent_a)
    store_b, beliefs_b = _load_parent(root, parent_b)
    if child_name is None:
        child_name = nursery.next_name(root)
    template = Path(root) / "organism.scl"
    dest = nursery.create(root, child_name, template)
    crossed = crossover(beliefs_a, beliefs_b)
    mutations = chaos_mutate(crossed, rng)
    lineage = f"bred from {parent_a} x {parent_b}"
    child = BeliefStore(dest)
    for belief, conf in crossed.items():
        try:
            child.add(belief, conf)
        except ValueError:
            logger.warning("skipping non-vocabulary belief %s in child %s", belief, child_name)
    child.chaos = (store_a.chaos + store_b.chaos) / 2.0
    child.lineage = lineage
    child.remember("born", lineage)
    child.save()
    _copy_skills(
        [nursery.organism_dir(root, parent_a), nursery.organism_dir(root, parent_b)],
        dest / "artifacts" / "skills",
    )
    logger.info("%s: %s, %d beliefs, %d mutations", child_name, lineage, len(crossed), len(mutations))
    return dest
