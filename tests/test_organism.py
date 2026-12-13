import gc
import random
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from replicanta import extensions as ext_mod
from replicanta import speech
from replicanta.organism import (
    CHAT_LOG_LIMIT,
    MEMORY_LIMIT,
    AttentionWindow,
    BeliefStore,
    ChaosKnob,
    DreamEngine,
    Lifecycle,
    Metrics,
    Mind,
    Organism,
    SelfQuestioner,
)
from replicanta.probe import SystemProbe
from replicanta.tui import OrganismApp

SCL = Path(__file__).parent.parent / "organism.scl"


def _dummy_probe():
    return SystemProbe(proc=Path("/nonexistent"), sys=Path("/nonexistent"))


def _seed_organism(tmp_path):
    shutil.copy(SCL, tmp_path / "organism.scl")


def test_mind_loads_seed_and_reads_beliefs():
    mind = Mind(SCL)
    mind.rebuild()
    beliefs = mind.beliefs()
    assert ("self", "mood", "calm") in beliefs
    assert beliefs[("self", "mood", "calm")] > 0.5


def test_mind_beliefs_returns_float_confidences():
    mind = Mind(SCL)
    mind.rebuild()
    for conf in mind.beliefs().values():
        assert isinstance(conf, float)
        assert 0.0 <= conf <= 1.0


# -- Mind thread affinity -----------------------------------------------------
#
# Scallop contexts are thread-affine: they must be created and dropped on the
# same thread. The belief store holds reference cycles (its on_utterance
# callback closes over the organism), so a Mind is cleaned up by the cyclic
# GC — which may run on any thread.


def _tiny_scl(tmp_path):
    scl = tmp_path / "organism.scl"
    scl.write_text('rel 0.9::bel("apple", "color", "red")\n')
    return scl


def _collect_on_worker():
    """Run the cyclic GC on a short-lived worker thread (not the test thread)."""
    worker = threading.Thread(target=gc.collect)
    worker.start()
    worker.join()


def _captured_unraisables(fn):
    """Run ``fn`` with ``sys.unraisablehook`` captured; return what it caught."""
    caught = []
    old_hook = sys.unraisablehook
    sys.unraisablehook = caught.append
    try:
        fn()
    finally:
        sys.unraisablehook = old_hook
    return caught


def _wrong_thread_drops(caught):
    return [u for u in caught if "unsendable" in str(u.exc_value)]


@pytest.mark.filterwarnings("error::pytest.PytestUnraisableExceptionWarning")
def test_mind_collected_on_another_thread_never_drops_context(tmp_path):
    def scenario():
        mind = Mind(_tiny_scl(tmp_path))
        mind.beliefs()  # build the context on the test thread
        mind._cycle = [mind]  # reference cycle: the cyclic GC must collect it
        del mind
        _collect_on_worker()

    caught = _captured_unraisables(scenario)
    Mind(_tiny_scl(tmp_path)).close()  # owner thread releases parked contexts
    assert _wrong_thread_drops(caught) == []


@pytest.mark.filterwarnings("error::pytest.PytestUnraisableExceptionWarning")
def test_mind_close_from_another_thread_parks_context_until_owner_releases(tmp_path):
    def scenario():
        mind = Mind(_tiny_scl(tmp_path))
        mind.rebuild()
        closer = threading.Thread(target=mind.close)
        closer.start()
        closer.join()
        assert mind.ctx is None  # the cross-thread close detached it
        assert mind.beliefs()[("apple", "color", "red")] == pytest.approx(0.9)
        mind._cycle = [mind]
        del mind
        _collect_on_worker()

    caught = _captured_unraisables(scenario)
    Mind(_tiny_scl(tmp_path)).close()  # owner thread releases parked contexts
    assert _wrong_thread_drops(caught) == []


@pytest.mark.filterwarnings("error::pytest.PytestUnraisableExceptionWarning")
def test_mind_rebuild_on_another_thread_reparents_context(tmp_path):
    owner_before = threading.current_thread()

    def scenario():
        mind = Mind(_tiny_scl(tmp_path))
        mind.rebuild()  # context owned by the test thread
        worker = threading.Thread(target=mind.rebuild)
        worker.start()
        worker.join()
        assert mind._owner_thread is not owner_before
        assert mind._owner_thread is worker
        assert mind.beliefs()[("apple", "color", "red")] == pytest.approx(0.9)
        mind._cycle = [mind]
        del mind
        _collect_on_worker()

    caught = _captured_unraisables(scenario)
    Mind(_tiny_scl(tmp_path)).close()  # owner thread releases parked contexts
    assert _wrong_thread_drops(caught) == []


@pytest.mark.filterwarnings("error::pytest.PytestUnraisableExceptionWarning")
def test_mind_beliefs_off_owner_thread_returns_facts(tmp_path):
    mind = Mind(_tiny_scl(tmp_path))
    mind.rebuild()
    found = {}

    def ask():
        found.update(mind.beliefs())

    worker = threading.Thread(target=ask)
    worker.start()
    worker.join()
    assert found[("apple", "color", "red")] == pytest.approx(0.9)
    mind.close()


# -- HookEngine wiring --------------------------------------------------------
#
# The organism creates one engine up front so callers can attach to it before
# load(); load() wires that same engine to the module hooks service instead of
# replacing it.


def test_hooks_attached_before_load_survive_load(tmp_path):
    org = Organism(tmp_path, probe=_dummy_probe())
    org.hooks.preload_marker = "attached before load"

    def custom_emit(msg):
        org.store.record_chat("system", msg)

    org.hooks.emit = custom_emit
    org.load()
    assert org.hooks.preload_marker == "attached before load"
    assert org.hooks.emit is custom_emit
    assert org.hooks.hooks_service is org.lua_host.hooks
    assert org.module_loader.registry.get("hooks") is org.lua_host.events


def test_hooks_fire_reaches_module_hook_service_after_load(tmp_path):
    org = Organism(tmp_path, probe=_dummy_probe())
    org.load()
    service = org.module_loader.registry.get("hooks")
    assert service is not None
    assert service is org.lua_host.events
    assert org.hooks.hooks_service is org.lua_host.hooks
    received = []
    service.on("utterance", received.append)
    org.hooks.fire("utterance", org, text="hello there")
    assert received == ["hello there"]


def test_hooks_scripts_dir_still_fired_after_load(tmp_path):
    scripts = tmp_path / "scripts"
    scripts.mkdir()
    (scripts / "notify.lua").write_text("function on_utterance(ctx)\n  ctx.log('lua heard: ' .. ctx.text)\nend\n")
    org = Organism(tmp_path, probe=_dummy_probe())
    org.load()
    org.hooks.fire("utterance", org, text="hi")
    assert ["system", "lua heard: hi"] in org.store.chat_log


@pytest.fixture
def store(tmp_path):
    return BeliefStore(tmp_path)


def test_add_new_belief(store):
    store.add(("apple", "color", "red"), 0.8)
    assert store.conf(("apple", "color", "red")) == 0.8


def test_strengthen_keeps_max(store):
    store.add(("apple", "color", "red"), 0.6)
    store.add(("apple", "color", "red"), 0.9)
    assert store.conf(("apple", "color", "red")) == 0.9


def test_contradiction_prunes_lower_confidence(store):
    store.add(("apple", "color", "red"), 0.9)
    store.add(("apple", "color", "green"), 0.6)
    assert store.conf(("apple", "color", "red")) == 0.9
    assert ("apple", "color", "green") not in store.beliefs()
    assert ("apple", "color", "green") in store.archived()


def test_contradiction_winning_new_belief_is_inserted(store):
    # The stronger NEW belief must survive the contradiction: the old one is
    # archived, the new one inserted (regression: both sides used to be lost).
    store.add(("apple", "color", "red"), 0.6)
    store.add(("apple", "color", "green"), 0.9)
    assert store.conf(("apple", "color", "green")) == 0.9
    assert ("apple", "color", "red") not in store.beliefs()
    assert ("apple", "color", "red") in store.archived()
    assert store.archived_map[("apple", "color", "red")] == 0.6


def test_invalid_value_rejected(store):
    with pytest.raises(ValueError):
        store.add(("apple", "color", "Not Valid!"), 0.9)


def test_recall_persists_across_save_load(tmp_path):
    # note_recall must set dirty under the lock, or the reinforcement (the
    # only learning signal in memory ranking) is lost on every restart.
    store = BeliefStore(tmp_path)
    store.remember("harsh", "the user said the deep water is warm")
    mem = store.memory[-1]
    store.note_recall(mem)
    store.note_recall(mem)
    assert mem["recall"] == 2
    assert store.dirty
    store.save()
    fresh = BeliefStore(tmp_path)
    fresh.load()
    assert fresh.memory[-1]["recall"] == 2


def test_bump_cycle_decays_recall(store):
    store.remember("harsh", "an early favorite")
    mem = store.memory[-1]
    mem["recall"] = 100
    store.bump_cycle()
    assert store.cycle == 1
    assert mem["recall"] == pytest.approx(99.0)


def test_record_recall_routes_through_store(store):
    from replicanta import narration

    store.remember("kind", "a memory the voice thinks about")
    mem = store.memory[-1]
    store.dirty = False
    narration.record_recall({"ranked_memories": [mem]}, store)
    assert mem["recall"] == 1
    assert store.dirty


def test_eviction_prefers_low_importance(store):
    # Importance-aware eviction (audit L1): a high-importance episode from
    # early on must survive the pressure of MEMORY_LIMIT later memories,
    # instead of being FIFO-dropped like before.
    for i in range(MEMORY_LIMIT):
        store.remember("dream", f"dream {i}")
    store.remember("harsh", "a lesson that matters")
    assert len(store.memory) == MEMORY_LIMIT
    kinds = [m["kind"] for m in store.memory]
    assert kinds.count("harsh") == 1
    assert kinds.count("dream") == MEMORY_LIMIT - 1
    # the weakest/oldest fodder leaves, not the early lesson
    assert "dream 0" not in [m["text"] for m in store.memory]


def test_eviction_ties_break_by_age(store):
    # Equal importance: the oldest leaves first (FIFO behaviour preserved
    # for same-weight fodder like a run of dreams).
    for i in range(MEMORY_LIMIT + 1):
        store.remember("dream", f"dream {i}")
    assert len(store.memory) == MEMORY_LIMIT
    assert store.memory[0]["text"] == "dream 1"
    assert store.memory[-1]["text"] == f"dream {MEMORY_LIMIT}"


def test_render_scl_matches_import_file_format(store):
    store.add(("apple", "color", "red"), 0.9)
    scl = store.render_scl()
    assert 'rel 0.9::bel("apple", "color", "red")' in scl


def test_add_many_beliefs_scales(store):
    for i in range(500):
        letter = chr(ord("a") + (i % 26))
        suffix = "x" * (i // 26)
        store.add((f"obj_{letter}_{suffix}", "attr", "val"), 0.9)
    assert len(store.beliefs()) == 500


def test_derived_contradictions_cached(store):
    store.add(("self", "is_a", "organism"), 0.9)
    store.beliefs_map[("apple", "color", "red")] = 0.9
    store.beliefs_map[("apple", "color", "green")] = 0.9
    d1 = store.derived()
    d2 = store.derived()
    assert d1 is not None
    assert d2 is not None
    assert len(d1["contradictions"]) == 1


def test_add_reindexes_and_invaliates_derived(store):
    store.add(("self", "is_a", "organism"), 0.9)
    d1 = store.derived()
    assert d1["needs_user"] is True
    store.add(("user", "name", "sam"), 0.9)
    d2 = store.derived()
    assert d2["needs_user"] is False


def test_observe_replaces_existing_value(store):
    store.observe(("sensor", "temp", "warm"), 0.8)
    assert store.conf(("sensor", "temp", "warm")) == 0.8
    store.observe(("sensor", "temp", "hot"), 0.9)
    assert store.conf(("sensor", "temp", "hot")) == 0.9
    assert store.conf(("sensor", "temp", "warm")) is None


def test_observe_drops_stale_subthreshold_coexisting_value(store):
    # add()'s contradiction gate only archives at >= threshold, so a weak
    # conflicting value coexists with the held one; an identical fresh
    # reading must sweep that leftover away instead of bailing out early
    store.add(("sky", "color", "blue"), 0.9)
    store.add(("sky", "color", "green"), 0.3)
    assert store.conf(("sky", "color", "green")) == 0.3
    store.observe(("sky", "color", "blue"), 0.9)
    assert store.conf(("sky", "color", "blue")) == 0.9
    assert store.conf(("sky", "color", "green")) is None
    assert store.dirty  # sweeping the stale value is a change worth persisting


def test_observe_replaces_subthreshold_coexisting_value(store):
    store.add(("sky", "color", "blue"), 0.9)
    store.add(("sky", "color", "green"), 0.3)
    store.observe(("sky", "color", "gray"), 0.9)
    assert store.belief_value("sky", "color") == "gray"
    assert store.conf(("sky", "color", "blue")) is None
    assert store.conf(("sky", "color", "green")) is None


def test_add_detects_contradiction_via_index(store):
    store.add(("sky", "color", "blue"), 0.9)
    store.add(("sky", "color", "green"), 0.6)
    assert store.conf(("sky", "color", "blue")) == 0.9
    assert ("sky", "color", "green") in store.archived()


def test_belief_value_after_observe(store):
    store.observe(("self", "mood", "calm"), 0.9)
    assert store.belief_value("self", "mood") == "calm"
    store.observe(("self", "mood", "tired"), 0.8)
    assert store.belief_value("self", "mood") == "tired"


def test_save_load_roundtrip(store):
    store.add(("apple", "color", "red"), 0.9)
    store.chaos = 0.7
    store.save()
    loaded = BeliefStore(store.dir_path)
    loaded.load()
    assert loaded.conf(("apple", "color", "red")) == 0.9
    assert loaded.chaos == 0.7


def test_scl_with_committed_rules_reimports(tmp_path):
    store = BeliefStore(tmp_path)
    store.add(("apple", "color", "red"), 0.9)
    store.add(("apple", "shape", "round"), 0.8)
    store.rules.append(('q1(x) = bel(x, "color", "red"), bel(x, "shape", "round")', 1))
    store.save()
    mind = Mind(tmp_path / "organism.scl")
    mind.rebuild()
    assert mind.beliefs()[("apple", "color", "red")] == 0.9


def test_mind_derive_runs_transient_rule(tmp_path):
    # Seed the genome directly so two conflicting values survive in bel.
    (tmp_path / "organism.scl").write_text(
        'rel 0.9::bel("apple", "color", "red")\nrel 0.9::bel("apple", "color", "green")\n'
    )
    mind = Mind(tmp_path / "organism.scl")
    mind.rebuild()
    results = mind.derive(
        "contradicts",
        "contradicts(o, a) = bel(o, a, v1) and bel(o, a, v2) and v1 != v2",
    )
    assert any(tup == ("apple", "color") for _tag, tup in results)


def test_belief_store_derived_flags(tmp_path):
    store = BeliefStore(tmp_path)
    store.add(("self", "is_a", "organism"), 0.9)
    store.add(("self", "mood", "calm"), 0.9)
    store.save()
    assert store.derived()["needs_user"] is True
    assert store.derived()["contradictions"] == []
    store.add(("user", "name", "sam"), 0.9)
    assert store.derived()["needs_user"] is False


def test_belief_store_derived_contradictions(tmp_path):
    store = BeliefStore(tmp_path)
    store.add(("self", "is_a", "organism"), 0.9)
    # Seed contradictory facts at equal confidence so neither is auto-archived
    store.beliefs_map[("apple", "color", "red")] = 0.9
    store.beliefs_map[("apple", "color", "green")] = 0.9
    derived = store.derived()
    assert len(derived["contradictions"]) == 1
    assert derived["contradictions"][0]["obj"] == "apple"
    assert derived["contradictions"][0]["attr"] == "color"


def test_record_chat_strips_and_skips_empty(store):
    store.record_chat("user", "  hi there  ")
    store.record_chat("org", "   ")
    assert store.chat_log == [["user", "hi there"]]


def test_record_chat_appends_entries(store):
    store.record_chat("user", "hello")
    store.record_chat("org", "hi back")
    assert store.chat_log == [["user", "hello"], ["org", "hi back"]]


def test_record_chat_caps_log(store):
    for i in range(CHAT_LOG_LIMIT + 10):
        store.record_chat("user", f"line {i}")
    assert len(store.chat_log) == CHAT_LOG_LIMIT
    assert store.chat_log[-1] == ["user", f"line {CHAT_LOG_LIMIT + 9}"]


def test_chat_log_roundtrips_via_save_load(store):
    store.record_chat("user", "hello")
    store.record_chat("org", "hi back")
    store.save()
    loaded = BeliefStore(store.dir_path)
    loaded.load()
    assert loaded.chat_log == [["user", "hello"], ["org", "hi back"]]


def test_chaos_knob_clamps():
    knob = ChaosKnob()
    knob.set(1.5)
    assert knob.value == 1.0
    knob.set(-0.2)
    assert knob.value == 0.0
    knob.set(0.7)
    assert knob.value == 0.7


def test_attention_window_from_beliefs():
    beliefs = {("apple", "color", "red"): 0.9, ("ball", "shape", "round"): 0.8}
    win = AttentionWindow(beliefs)
    win.refresh()
    assert ("color", "red") in win.pairs
    assert ("shape", "round") in win.pairs


def test_attention_window_narrows_with_fatigue():
    beliefs = {("o1", f"attr{i}", f"val{i}"): 0.9 for i in range(20)}
    win = AttentionWindow(beliefs)
    win.refresh(cycle=1)
    wide = len(win.pairs)
    win.refresh(cycle=10)
    narrow = len(win.pairs)
    assert narrow < wide
    assert narrow >= 3


def test_focus_steering():
    beliefs = {("apple", "color", "red"): 0.9, ("ball", "shape", "round"): 0.8}
    win = AttentionWindow(beliefs)
    win.focus("color")
    assert set(win.pairs) == {("color", "red")}


def test_focus_clears():
    beliefs = {("apple", "color", "red"): 0.9}
    win = AttentionWindow(beliefs)
    win.focus("color")
    win.focus(None)
    win.refresh()
    assert ("color", "red") in win.pairs


def _make_questioner(tmp_path):
    scl = tmp_path / "organism.scl"
    scl.write_text(
        'rel 0.9::bel("apple", "color", "red")\n'
        'rel 0.8::bel("apple", "shape", "round")\n'
        'rel 0.7::bel("ball", "color", "red")\n'
    )
    store = BeliefStore(tmp_path)
    store.load()
    store.beliefs_map = {
        ("apple", "color", "red"): 0.9,
        ("apple", "shape", "round"): 0.8,
        ("ball", "color", "red"): 0.7,
    }
    mind = Mind(scl)
    mind.rebuild()
    return SelfQuestioner(store, mind, tmp_path)


def test_derives_new_belief(tmp_path):
    q = _make_questioner(tmp_path)
    # apple is red AND round -> new belief apple has "red+round" = true
    q.ask(("color", "red"), ("shape", "round"))
    assert q.store.conf(("apple", "red_round", "true")) is not None


def test_no_derivation_no_growth(tmp_path):
    q = _make_questioner(tmp_path)
    # nothing is red AND drinkable -> no new belief
    q.ask(("color", "red"), ("drinkable", "true"))
    assert len(q.store.beliefs()) == 3


def test_consolidation_strengthens(tmp_path):
    q = _make_questioner(tmp_path)
    q.ask(("color", "red"), ("shape", "round"))
    before = q.store.conf(("apple", "red_round", "true"))
    q.ask(("color", "red"), ("shape", "round"))
    after = q.store.conf(("apple", "red_round", "true"))
    assert after >= before


def test_chaos_generalization_commits_rule_with_depth(monkeypatch, tmp_path):
    q = _make_questioner(tmp_path)
    q.store.chaos = 1.0
    q.store.rules.append(('q0(x) = bel(x, "color", "red")', 1))
    monkeypatch.setattr(random, "random", lambda: 0.0)
    q.ask(("color", "red"), ("shape", "round"))
    rule, depth = q.store.rules[-1]
    assert depth == 2
    assert rule.startswith("q1(x)")


def test_wake_threaded_rule_depth_matches_inline(monkeypatch, tmp_path):
    # the threaded wake path feeds _rule_depth the rule's quoted tokens;
    # token [3] is a value, token [5] is the second attribute — the same
    # (attr_a, attr_b) pair SelfQuestioner.ask passes on the inline path
    scl = tmp_path / "organism.scl"
    scl.write_text(
        'rel 0.9::bel("apple", "color", "red")\n'
        'rel 0.9::bel("apple", "shape", "round")\n'
        'rel 0.9::bel("ball", "color", "red")\n'
        'rel 0.9::bel("ball", "shape", "round")\n'
    )
    org = Organism(tmp_path)
    org.load()
    org.store.rules.append(('q0(x) = bel(x, "shape", "round")', 1))
    monkeypatch.setattr(random.Random, "random", lambda self: 0.0)  # always generalize
    org._wake()
    committed = org.store.rules[1:]
    assert committed, "expected the threaded wake to commit at least one rule"
    for rule, depth in committed:
        tokens = rule.split('"')
        assert depth == org.questioner._rule_depth(tokens[1], tokens[5])
        # "shape" is already a committed first-body attribute, so the
        # attribute pair scores depth 2; the old value-token bug passed
        # ("color", "red") here and computed depth 1
        assert depth == 2


def _make_dreamer(tmp_path):
    scl = tmp_path / "organism.scl"
    scl.write_text(
        'rel 0.9::bel("apple", "color", "red")\n'
        'rel 0.8::bel("apple", "shape", "round")\n'
        'rel 0.7::bel("ball", "color", "red")\n'
        'rel 0.9::bel("ball", "shape", "round")\n'
    )
    store = BeliefStore(tmp_path)
    store.load()
    store.beliefs_map = {
        ("apple", "color", "red"): 0.9,
        ("apple", "shape", "round"): 0.8,
        ("ball", "color", "red"): 0.7,
        ("ball", "shape", "round"): 0.9,
    }
    mind = Mind(scl)
    mind.rebuild()
    return DreamEngine(store, mind)


def test_dream_generates_candidate_facts(tmp_path):
    engine = _make_dreamer(tmp_path)
    engine.rng = random.Random(42)
    dreams = engine.dream(count=3)
    assert len(dreams) == 3
    for d in dreams:
        assert isinstance(d, dict)
        assert "rule" in d and "combo" in d


def test_dream_validates_and_promotes(tmp_path):
    engine = _make_dreamer(tmp_path)
    engine.rng = random.Random(42)
    dreams = engine.dream(count=5)
    promoted = engine.promote(dreams)
    # at least one dream should promote (apple/ball share color+shape)
    assert len(promoted) >= 1


def test_dream_heads_are_unique_and_reserved(tmp_path):
    """Audit C7 regression: every dream of one sleep gets its own head and
    the batch reserves them, so promoting two dreams cannot commit two rules
    under one head, and the next sleep cannot reuse a committed head."""
    engine = _make_dreamer(tmp_path)
    engine.rng = random.Random(42)
    first = engine.dream(count=3)
    heads = [d["head"] for d in first]
    assert len(set(heads)) == 3, heads
    assert engine.store.rule_counter == 3
    promoted = engine.promote(first)
    assert len(promoted) >= 1
    # promotion no longer bumps the counter — dream() already reserved it
    assert engine.store.rule_counter == 3
    second = engine.dream(count=2)
    assert len({d["head"] for d in second} - set(heads)) == 2
    # committed rules carry distinct heads
    committed_heads = [r[0].split("(")[0] for r in engine.store.rules]
    assert len(set(committed_heads)) == len(committed_heads)


def test_dream_discarded_heads_stay_reserved(tmp_path):
    """Unsupported dreams are discarded but their heads are not handed back:
    the next batch starts after them, so no future rule can reuse a head an
    earlier (even discarded) dream query touched."""
    engine = _make_dreamer(tmp_path)
    engine.rng = random.Random(42)
    first = engine.dream(count=3)
    assert len(first) == 3
    engine.promote([])  # nothing promoted; heads q1..q3 were still reserved
    assert engine.store.rule_counter == 3
    second = engine.dream(count=1)
    assert second[0]["head"] == "q4"


def test_dream_discards_unsupported(tmp_path):
    engine = _make_dreamer(tmp_path)
    unsupported = [
        {
            "rule": 'q99(x) = bel(x, "color", "red"), bel(x, "drinkable", "true")',
            "combo": "red_true",
            "head": "q99",
        }
    ]
    promoted = engine.promote(unsupported)
    assert promoted == []


def test_lifecycle_advances_cycle(monkeypatch, tmp_path):
    store = BeliefStore(tmp_path)
    lc = Lifecycle(store, wake_seconds=0, sleep_seconds=0)
    lc.tick()  # forces wake -> sleep transition
    assert store.cycle == 1
    assert lc.state in ("sleep", "wake")


def _critical_store(tmp_path):
    store = BeliefStore(tmp_path)
    store.stress = 0.96  # above Lifecycle.FADE_STRESS
    return store


def test_lifecycle_fades_under_sustained_critical_stress(tmp_path):
    store = _critical_store(tmp_path)
    lc = Lifecycle(store, wake_seconds=0, sleep_seconds=0)
    for _ in range(Lifecycle.FADE_LIMIT):
        lc.tick()
    assert lc.state == "dead"
    assert store.fade_streak == Lifecycle.FADE_LIMIT


def test_lifecycle_fade_streak_resets_on_recovery(tmp_path):
    store = _critical_store(tmp_path)
    lc = Lifecycle(store, wake_seconds=0, sleep_seconds=0)
    lc.tick()  # streak 1
    lc.tick()  # streak 2
    assert store.fade_streak == 2
    store.stress = 0.1  # below FADE_STRESS: streak resets
    lc.tick()
    assert store.fade_streak == 0
    assert lc.state != "dead"


def test_lifecycle_dead_is_terminal(tmp_path):
    store = _critical_store(tmp_path)
    lc = Lifecycle(store, wake_seconds=0, sleep_seconds=0)
    for _ in range(Lifecycle.FADE_LIMIT):
        lc.tick()
    assert lc.state == "dead"
    cycle_before = store.cycle
    assert lc.tick() == "dead"  # no further transitions
    assert lc.advance() is None  # scheduler no-op
    assert not lc.due()
    assert store.cycle == cycle_before


def test_revive_restores_wake_baseline(tmp_path):
    store = _critical_store(tmp_path)
    lc = Lifecycle(store, wake_seconds=0, sleep_seconds=0)
    for _ in range(Lifecycle.FADE_LIMIT):
        lc.tick()
    assert lc.state == "dead"
    lc.revive()
    assert lc.state == "wake"
    assert store.fade_streak == 0
    assert store.stress == 0.05  # StressMeter.BASELINE


# -- circadian scheduling -----------------------------------------------------
# due() takes an explicit ``now`` (epoch seconds) so the window logic is
# testable at any wall clock; these tests never depend on the real hour.


def _at_local_hour(hour, minute=0):
    """Epoch seconds for the next occurrence of a given local wall time."""
    import datetime

    now = datetime.datetime.now(tz=datetime.timezone.utc).astimezone()
    candidate = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if candidate <= now:
        candidate += datetime.timedelta(days=1)
    return candidate.timestamp()


def _prev_local_hour(hour, minute=0):
    """Epoch seconds for the most recent occurrence of a local wall time."""
    import datetime

    now = datetime.datetime.now(tz=datetime.timezone.utc).astimezone()
    candidate = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if candidate > now:
        candidate -= datetime.timedelta(days=1)
    return candidate.timestamp()


def _circadian(tmp_path, state="wake", fatigue=0.0):
    store = BeliefStore(tmp_path)
    store.fatigue = fatigue
    lc = Lifecycle(store, wake_seconds=300, sleep_seconds=60, bed_hour=23, rise_hour=7)
    lc.state = state
    lc.state_started = time.time() - 1000  # long elapsed: timers never block
    return lc, store


def test_circadian_bedtime_falls_due(tmp_path):
    lc, _ = _circadian(tmp_path, state="wake", fatigue=0.0)  # fresh: no nap
    assert not lc.due(now=_at_local_hour(15))
    assert lc.due(now=_at_local_hour(23))
    assert lc.due(now=_at_local_hour(3))


def test_circadian_night_sleep_holds_until_rise(tmp_path):
    lc, _ = _circadian(tmp_path, state="sleep", fatigue=1.0)
    # Fell asleep last night, not a few minutes ago: after rise the wake
    # decision must come from the night window, not from how long ago the
    # test happened to run (a fresh state_started of 1000s is shorter than
    # the daytime nap cap and would leak NAP_MAX_SECONDS into the result).
    lc.state_started = _prev_local_hour(23, 30)
    assert not lc.due(now=_at_local_hour(23, 30))
    assert not lc.due(now=_at_local_hour(6, 59))
    assert lc.due(now=_at_local_hour(7))


def test_circadian_daytime_nap_needs_fatigue(tmp_path):
    # the wake timer has long elapsed; only fatigue decides the nap
    lc, store = _circadian(tmp_path, state="wake", fatigue=0.3)
    assert not lc.due(now=_at_local_hour(12))
    store.fatigue = 0.9
    assert lc.due(now=_at_local_hour(12))


def test_circadian_nap_ends_when_rested(tmp_path):
    lc, store = _circadian(tmp_path, state="sleep", fatigue=0.5)
    noon = _at_local_hour(12)
    lc.state_started = noon - 10  # short nap (in synthetic time): only fatigue decides
    assert not lc.due(now=noon)  # neither rested nor nap length
    store.fatigue = 0.05
    assert lc.due(now=noon)  # rested: wake up


def test_circadian_window_without_wraparound(tmp_path):
    store = BeliefStore(tmp_path)
    lc = Lifecycle(store, wake_seconds=0, sleep_seconds=0, bed_hour=22, rise_hour=6)
    assert lc.night_now(now=_at_local_hour(22, 30))
    assert not lc.night_now(now=_at_local_hour(21, 59))
    assert not lc.night_now(now=_at_local_hour(6, 30))


def test_timer_mode_ignores_wall_clock(tmp_path):
    """Without a window the lifecycle stays a pure timer (back-compat)."""
    store = BeliefStore(tmp_path)
    lc = Lifecycle(store, wake_seconds=300, sleep_seconds=60)
    assert not lc.night_now(now=_at_local_hour(3))
    lc.state_started = time.time() - 301
    assert lc.due(now=_at_local_hour(3))


def test_typing_nudges_nap_but_not_night_sleep(tmp_path):
    org = Organism(tmp_path, wake_seconds=60, sleep_seconds=60, bed_hour=23, rise_hour=7)
    org.lifecycle.transition("sleep")
    org.lifecycle.state_started = time.time() - 120  # past the nudge threshold
    # monkeypatch night_now to control the branch deterministically
    org.lifecycle.night_now = lambda now=None: True
    assert not org.typing_activity()  # deep night: company does not wake it
    org.lifecycle.night_now = lambda now=None: False
    assert org.typing_activity()  # daytime nap: typing wakes it
    assert org.lifecycle.state == "wake"


def test_metrics_score_components(tmp_path):
    store = BeliefStore(tmp_path)
    store.beliefs_map = {("a", "color", "red"): 0.9, ("b", "shape", "round"): 0.8}
    store.rules = [('q1(x) = bel(x, "color", "red")', 1)]
    m = Metrics(store)
    assert m.belief_count == 2
    assert m.rule_count == 1
    assert m.score() > 0


def test_abstraction_count_does_not_substring_match_heads(tmp_path):
    # head q1 must not be counted as "referenced" by a rule that merely
    # uses head q10 (the old `h in rule` test matched the substring)
    store = BeliefStore(tmp_path)
    store.rules = [
        ('q1(x) = bel(x, "color", "red")', 1),
        ('q10(x) = bel(x, "shape", "round")', 1),
    ]
    assert Metrics(store).abstraction_count == 0


def test_abstraction_count_counts_true_head_references(tmp_path):
    store = BeliefStore(tmp_path)
    store.rules = [
        ('q1(x) = bel(x, "color", "red")', 1),
        ('q10(x) = bel(x, "shape", "round"), q1(y)', 1),
    ]
    assert Metrics(store).abstraction_count == 1


def test_metrics_score_monotonic_under_prune_archive(tmp_path):
    store = BeliefStore(tmp_path)
    store.add(("apple", "color", "red"), 0.9)
    store.add(("apple", "color", "green"), 0.6)
    m1 = Metrics(store).score()
    store.add(("ball", "shape", "round"), 0.8)
    m2 = Metrics(store).score()
    assert m2 >= m1


def _seeded_organism(tmp_path):
    scl = tmp_path / "organism.scl"
    scl.write_text(
        'rel 0.9::bel("apple", "color", "red")\n'
        'rel 0.8::bel("apple", "shape", "round")\n'
        'rel 0.7::bel("ball", "color", "red")\n'
        'rel 0.9::bel("ball", "shape", "round")\n'
    )
    return Organism(tmp_path, wake_seconds=0, sleep_seconds=0)


def test_organism_bootstraps_from_genome(tmp_path):
    org = _seeded_organism(tmp_path)
    org.load()
    assert org.store.conf(("apple", "color", "red")) == 0.9
    assert org.store.conf(("ball", "shape", "round")) == 0.9
    assert org.metrics().score() > 0


def test_organism_sleeps_and_grows(tmp_path):
    org = _seeded_organism(tmp_path)
    org.load()
    score_before = org.metrics().score()
    org.advance_cycle()
    score_after = org.metrics().score()
    assert score_after >= score_before
    assert org.store.cycle >= 1


def test_organism_self_play_grows_over_cycles(tmp_path):
    org = _seeded_organism(tmp_path)
    org.load()
    scores = [org.metrics().score()]
    for _ in range(5):
        org.advance_cycle()
        scores.append(org.metrics().score())
    assert scores[-1] >= scores[0]


def test_organism_death_persists_across_reload(tmp_path):
    org = _seeded_organism(tmp_path)
    org.load()
    org.store.stress = 0.96
    for _ in range(Lifecycle.FADE_LIMIT):
        org.lifecycle.tick()
    assert org.lifecycle.state == "dead"
    org.store.save()
    org2 = _seeded_organism(tmp_path)
    org2.load()
    assert org2.lifecycle.state == "dead"


def test_tui_app_constructs(tmp_path):
    org = Organism(tmp_path)
    org.load()
    app = OrganismApp(org)
    assert app is not None


def test_tui_command_chaos(tmp_path):
    org = Organism(tmp_path)
    org.load()
    app = OrganismApp(org)
    app.dispatch_command("/chaos 0.8")
    assert org.store.chaos == 0.8


def test_tui_command_focus(tmp_path):
    org = Organism(tmp_path)
    org.load()
    app = OrganismApp(org)
    app.dispatch_command("/focus color")
    assert org.window.focus_attr == "color"


def test_tui_command_revive_brings_back_dead(monkeypatch, tmp_path):
    from replicanta.organism import Organism

    org = Organism(tmp_path)
    org.load()
    org.store.stress = 0.96
    for _ in range(Lifecycle.FADE_LIMIT):
        org.lifecycle.tick()
    assert org.lifecycle.state == "dead"
    app = OrganismApp(org)

    class FakeStatic:
        def update(self, *a, **k):
            pass

        def write(self, *a, **k):
            pass

    monkeypatch.setattr(app, "query_one", lambda *a, **k: FakeStatic())
    monkeypatch.setattr(app, "_maybe_narrate", lambda: None)
    app.dispatch_command("/revive")
    assert org.lifecycle.state == "wake"
    assert org.store.fade_streak == 0
    assert org.store.stress == 0.05


def test_tui_command_self_talk_toggles(monkeypatch, tmp_path):
    from replicanta.organism import Organism

    org = Organism(tmp_path)
    org.load()
    app = OrganismApp(org)
    app._maybe_self_talk = lambda: None  # avoid worker threads in test

    class FakeStatic:
        def update(self, *a, **k):
            pass

        def write(self, *a, **k):
            pass

    monkeypatch.setattr(app, "query_one", lambda *a, **k: FakeStatic())
    app.dispatch_command("/self-talk")
    assert app._self_talk_on is True
    app.dispatch_command("/self-talk")
    assert app._self_talk_on is False


def test_tui_narrate_routes_to_self_talk_when_on(tmp_path):
    from replicanta.organism import Organism

    org = Organism(tmp_path)
    org.load()
    app = OrganismApp(org)
    calls = []
    app._self_talk_on = True
    app._maybe_self_talk = lambda: calls.append("self_talk")
    app._narrate = lambda: calls.append("narrate")
    app._narrating = False
    app._maybe_narrate()
    assert calls == ["self_talk"]


def test_tui_narrate_stays_dream_when_sleeping(tmp_path):
    from replicanta.organism import Organism

    org = Organism(tmp_path)
    org.load()
    app = OrganismApp(org)
    calls = []
    app._self_talk_on = True
    org.lifecycle.transition("sleep")
    app.refresh_status = lambda: None
    app._maybe_self_talk = lambda: calls.append("self_talk")
    app._narrate = lambda: calls.append("narrate")
    app._narrating = False
    app._maybe_narrate()
    assert calls == ["narrate"]


def test_tui_focuses_chat_input_on_mount(monkeypatch, tmp_path):
    """Regression: the cursor must start in the chat line, not the
    scrollable log pane (Textual otherwise focuses the first focusable
    widget, which is the log)."""
    import asyncio

    from replicanta.organism import Organism

    org = Organism(tmp_path)
    org.load()
    app = OrganismApp(org)
    monkeypatch.setattr(app, "_probe_voice", lambda: None)
    monkeypatch.setattr(app, "_maybe_narrate", lambda: None)

    async def check():
        async with app.run_test():
            assert app.chat_input.has_focus

    asyncio.run(check())


# -- multi-screen UX ---------------------------------------------------------


def _headless_app(monkeypatch, tmp_path):
    from replicanta.organism import Organism

    org = Organism(tmp_path)
    org.load()
    app = OrganismApp(org)
    monkeypatch.setattr(app, "_probe_voice", lambda: None)
    monkeypatch.setattr(app, "_maybe_narrate", lambda: None)
    return app


def test_tui_has_transcript_first_main_screen(monkeypatch, tmp_path):
    import asyncio

    from textual.widgets import TabbedContent, TabPane

    app = _headless_app(monkeypatch, tmp_path)

    async def check():
        async with app.run_test():
            assert len(app.query(TabbedContent)) == 0
            assert len(app.query(TabPane)) == 0
            # the main screen is the transcript: sidebar + log + input
            for widget in ("#topbar", "#sidebar", "#dreams", "#pending", "#chat"):
                assert app.query_one(widget), f"{widget} missing from the main screen"

    asyncio.run(check())


def test_tui_pending_widget_streams_and_hides(monkeypatch, tmp_path):
    import asyncio

    app = _headless_app(monkeypatch, tmp_path)

    async def check():
        async with app.run_test():
            app._pending_show("org is thinking")
            assert app._pending_visible
            app._pending_token("hel")
            app._pending_token("lo")
            assert app._pending_text == "hello"
            app._pending_hide()
            assert not app._pending_visible

    asyncio.run(check())


def test_tui_status_line_uses_words(monkeypatch, tmp_path):
    import asyncio

    app = _headless_app(monkeypatch, tmp_path)

    async def check():
        async with app.run_test():
            app.refresh_top_bar()
            text = app._topbar_text
            assert "REPLICANTA" in text
            assert app.org.dir_path.name in text
            assert "awake" in text
            assert "a/c/i" in text
            assert "voice" in text
            app.refresh_status()  # no-op seam: must not raise

    asyncio.run(check())


def test_tui_mind_and_memory_views_refresh(monkeypatch, tmp_path):
    import asyncio

    app = _headless_app(monkeypatch, tmp_path)
    app.org.store.add(("user", "name", "sam"), 0.8)
    app.org.store.remember("learned", "your name is sam")

    async def check():
        async with app.run_test():
            app._refresh_views()
            assert "beliefs" in app._mind_text
            assert "your name is sam" in app._memory_text

    asyncio.run(check())


def test_tui_chat_renders_as_card(monkeypatch, tmp_path):
    from rich.panel import Panel

    from replicanta.organism import Organism

    org = Organism(tmp_path)
    org.load()
    app = OrganismApp(org)
    written = []

    class Rec:
        def write(self, r, *a, **k):
            written.append(r)

        def update(self, *a, **k):
            pass

    monkeypatch.setattr(app, "query_one", lambda *a, **k: Rec())
    app._log_chat("user", "hello there")
    panels = [w for w in written if isinstance(w, Panel)]
    assert len(panels) == 1
    assert panels[0].renderable.plain == "hello there"
    assert "you" in str(panels[0].title)
    # a blank spacer precedes the card so exchanges breathe
    assert written[0] == ""


def test_tui_org_reply_renders_as_card(monkeypatch, tmp_path):
    from rich.panel import Panel

    from replicanta.organism import Organism

    org = Organism(tmp_path)
    org.load()
    app = OrganismApp(org)
    written = []

    class Rec:
        def write(self, r, *a, **k):
            written.append(r)

        def update(self, *a, **k):
            pass

    monkeypatch.setattr(app, "query_one", lambda *a, **k: Rec())
    app._set_reply("I am here.")
    panels = [w for w in written if isinstance(w, Panel)]
    assert len(panels) == 1
    assert panels[0].renderable.plain == "I am here."
    assert "org" in str(panels[0].title)


def test_tui_events_stay_flat_lines(monkeypatch, tmp_path):
    from rich.panel import Panel

    from replicanta.organism import Organism

    org = Organism(tmp_path)
    org.load()
    app = OrganismApp(org)
    written = []

    class Rec:
        def write(self, r, *a, **k):
            written.append(r)

        def update(self, *a, **k):
            pass

    monkeypatch.setattr(app, "query_one", lambda *a, **k: Rec())
    app._render_event({"kind": "learned", "text": "your name is sam"})
    assert not [w for w in written if isinstance(w, Panel)]


def test_tui_org_card_titled_by_dir_name_by_default(monkeypatch, tmp_path):
    from rich.panel import Panel

    from replicanta.organism import Organism

    org = Organism(tmp_path / "organisms" / "fern")
    org.load()
    app = OrganismApp(org)
    written = []

    class Rec:
        def write(self, r, *a, **k):
            written.append(r)

        def update(self, *a, **k):
            pass

    monkeypatch.setattr(app, "query_one", lambda *a, **k: Rec())
    app._log_chat("org", "hi")
    panels = [w for w in written if isinstance(w, Panel)]
    assert "fern" in str(panels[0].title)


def test_tui_org_card_uses_learned_name(monkeypatch, tmp_path):
    from rich.panel import Panel

    from replicanta.organism import Organism

    org = Organism(tmp_path)
    org.load()
    org.store.add(("self", "name", "sprig"), 0.8)
    app = OrganismApp(org)
    written = []

    class Rec:
        def write(self, r, *a, **k):
            written.append(r)

        def update(self, *a, **k):
            pass

    monkeypatch.setattr(app, "query_one", lambda *a, **k: Rec())
    app._log_chat("org", "hi")
    panels = [w for w in written if isinstance(w, Panel)]
    assert "sprig" in str(panels[0].title)


# -- goals + artifacts wiring ------------------------------------------------


def test_tui_want_goal_routes_to_form_goal(monkeypatch, tmp_path):
    app = _headless_app(monkeypatch, tmp_path)
    calls = []
    app._form_goal = lambda: calls.append("form")
    app._render_event({"kind": "want_goal"})
    assert calls == ["form"]


def test_tui_want_diary_routes_to_write_diary(monkeypatch, tmp_path):
    app = _headless_app(monkeypatch, tmp_path)
    calls = []
    app._write_diary = lambda: calls.append("write")
    app._render_event({"kind": "want_diary"})
    assert calls == ["write"]


def test_tui_goal_event_logs_completion(monkeypatch, tmp_path):
    app = _headless_app(monkeypatch, tmp_path)
    logged = []
    app._append_log = lambda text, style=None, stamp=False: logged.append(text)
    app.notify = lambda *a, **k: None
    app._render_event({"kind": "goal", "text": "learn about the user", "done": True})
    assert any("learn about the user" in line for line in logged)


def test_tui_set_goal_adds_and_logs(monkeypatch, tmp_path):
    app = _headless_app(monkeypatch, tmp_path)
    logged = []

    class Rec:
        def write(self, r, *a, **k):
            pass

        def update(self, *a, **k):
            pass

    monkeypatch.setattr(app, "query_one", lambda *a, **k: Rec())
    app._append_log = lambda text, style=None, stamp=False: logged.append(text)
    app.notify = lambda *a, **k: None
    app.refresh_status = lambda: None
    app._set_goal("learn five things about the user")
    goal = app.org.store.active_goal()
    assert goal is not None
    assert goal["text"] == "learn five things about the user"
    assert any("goal" in line for line in logged)


def test_tui_set_diary_writes_file_and_logs(monkeypatch, tmp_path):
    app = _headless_app(monkeypatch, tmp_path)
    logged = []

    class Rec:
        def write(self, r, *a, **k):
            pass

        def update(self, *a, **k):
            pass

    monkeypatch.setattr(app, "query_one", lambda *a, **k: Rec())
    app._append_log = lambda text, style=None, stamp=False: logged.append(text)
    app.refresh_status = lambda: None
    app._set_diary("today I learned about rain.")
    diary = tmp_path / "artifacts" / "diary.md"
    assert "today I learned about rain." in diary.read_text()
    assert any("diary" in line for line in logged)


def test_tui_want_reflect_routes_to_reflect_worker(monkeypatch, tmp_path):
    app = _headless_app(monkeypatch, tmp_path)
    calls = []
    app._reflect = lambda: calls.append("reflect")
    app._render_event({"kind": "want_reflect"})
    assert calls == ["reflect"]


def test_tui_set_reflection_logs_created_skill(monkeypatch, tmp_path):
    app = _headless_app(monkeypatch, tmp_path)
    logged = []

    class Rec:
        def write(self, r, *a, **k):
            pass

        def update(self, *a, **k):
            pass

    monkeypatch.setattr(app, "query_one", lambda *a, **k: Rec())
    app._append_log = lambda text, style=None, stamp=False: logged.append(text)
    app.notify = lambda *a, **k: None
    app.refresh_status = lambda: None
    app._set_reflection({"action": "created", "name": "rain talk"})
    assert any("rain talk" in line for line in logged)
    assert any(m["kind"] == "skill" for m in app.org.store.memory)


def test_tui_set_reflection_nothing_is_quiet(monkeypatch, tmp_path):
    app = _headless_app(monkeypatch, tmp_path)
    logged = []

    class Rec:
        def write(self, r, *a, **k):
            pass

        def update(self, *a, **k):
            pass

    monkeypatch.setattr(app, "query_one", lambda *a, **k: Rec())
    app._append_log = lambda text, style=None, stamp=False: logged.append(text)
    app._set_reflection({"action": "none"})
    assert logged == []


# -- tier B: approval commands ---------------------------------------------------


def _proposal_entry():
    return {
        "kind": "pattern",
        "regex": "i adore ([a-z '-]+)",
        "template": "user:like_{x}:true",
        "example": "i adore hiking",
        "why": "the user says adore",
    }


def _patch_app(monkeypatch, app, logged):
    class Rec:
        def write(self, r, *a, **k):
            pass

        def update(self, *a, **k):
            pass

    monkeypatch.setattr(app, "query_one", lambda *a, **k: Rec())
    app._append_log = lambda text, style=None, stamp=False: logged.append(text)
    app.notify = lambda *a, **k: None


def test_tui_set_reflection_proposal_shows_card(monkeypatch, tmp_path):
    from rich.panel import Panel

    app = _headless_app(monkeypatch, tmp_path)
    written = []

    class Rec:
        def write(self, r, *a, **k):
            written.append(r)

        def update(self, *a, **k):
            pass

    monkeypatch.setattr(app, "query_one", lambda *a, **k: Rec())
    app.notify = lambda *a, **k: None
    app.refresh_status = lambda: None
    app._set_reflection({"action": "proposal", "entry": _proposal_entry()})
    panels = [w for w in written if isinstance(w, Panel)]
    assert panels and "proposes a patch" in str(panels[0].title)
    assert any(m["kind"] == "skill" for m in app.org.store.memory)


def test_tui_approve_applies_pending(monkeypatch, tmp_path):
    app = _headless_app(monkeypatch, tmp_path)
    app.org.store.auto_apply_patches = False
    logged = []
    _patch_app(monkeypatch, app, logged)
    ext_mod.propose(
        app.org.dir_path / "artifacts" / "extensions.json",
        _proposal_entry(),
        auto_apply=False,
    )
    app.dispatch_command("/approve")
    assert ext_mod.active_entries("pattern")[0]["regex"] == "i adore ([a-z '-]+)"
    assert any("applied" in line for line in logged)


def test_tui_approve_without_pending(monkeypatch, tmp_path):
    app = _headless_app(monkeypatch, tmp_path)
    app.org.store.auto_apply_patches = False
    logged = []
    _patch_app(monkeypatch, app, logged)
    app.dispatch_command("/approve")
    assert any("no pending" in line for line in logged)


def test_tui_reject_discards_pending(monkeypatch, tmp_path):
    app = _headless_app(monkeypatch, tmp_path)
    app.org.store.auto_apply_patches = False
    logged = []
    _patch_app(monkeypatch, app, logged)
    ext_mod.propose(
        app.org.dir_path / "artifacts" / "extensions.json",
        _proposal_entry(),
        auto_apply=False,
    )
    app.dispatch_command("/reject")
    assert ext_mod.pending() is None
    assert ext_mod.active_entries("pattern") == []
    assert any("rejected" in line for line in logged)


def test_tui_revert_removes_last_patch(monkeypatch, tmp_path):
    app = _headless_app(monkeypatch, tmp_path)
    logged = []
    _patch_app(monkeypatch, app, logged)
    ext_mod.propose(
        app.org.dir_path / "artifacts" / "extensions.json",
        _proposal_entry(),
        auto_apply=False,
    )
    ext_mod.approve(app.org.dir_path / "artifacts" / "extensions.json")
    app.dispatch_command("/revert")
    assert ext_mod.active_entries("pattern") == []
    assert any("reverted" in line for line in logged)


def test_tui_auto_apply_patches_default_off(monkeypatch, tmp_path):
    app = _headless_app(monkeypatch, tmp_path)
    assert app.org.store.auto_apply_patches is False


def test_tui_auto_apply_toggle(monkeypatch, tmp_path):
    app = _headless_app(monkeypatch, tmp_path)
    logged = []
    _patch_app(monkeypatch, app, logged)
    app.dispatch_command("/auto-apply off")
    assert not app.org.store.auto_apply_patches
    assert any("auto-apply patches: off" in line for line in logged)
    app.dispatch_command("/auto-apply on")
    assert app.org.store.auto_apply_patches
    assert any("auto-apply patches: on" in line for line in logged)


def test_tui_proposal_auto_applies_when_setting_on(monkeypatch, tmp_path):
    app = _headless_app(monkeypatch, tmp_path)
    logged = []
    _patch_app(monkeypatch, app, logged)
    ext_mod.propose(
        app.org.dir_path / "artifacts" / "extensions.json",
        _proposal_entry(),
        auto_apply=True,
    )
    assert ext_mod.active_entries("pattern")[0]["regex"] == "i adore ([a-z '-]+)"


# -- nursery: /new, /swap, /organisms -----------------------------------------


def _nursery_app(monkeypatch, tmp_path):
    """An app whose organism lives in a real nursery: tmp_path is the root
    (with the seed genome), the organism at organisms/default/."""
    from replicanta import nursery
    from replicanta.organism import Organism

    root = tmp_path
    (root / "organism.scl").write_text("type bel(x: String, a: String, v: String)\n")
    nursery.create(root, "default", root / "organism.scl")
    org = Organism(nursery.organism_dir(root, "default"))
    org.load()
    app = OrganismApp(org, root)
    logged = []

    class Rec:
        def write(self, r, *a, **k):
            pass

        def update(self, *a, **k):
            pass

        def clear(self, *a, **k):
            pass

    monkeypatch.setattr(app, "query_one", lambda *a, **k: Rec())
    app._append_log = lambda text, style=None, stamp=False: logged.append(text)
    app.notify = lambda *a, **k: None
    return app, root, logged


def test_tui_new_births_and_swaps(monkeypatch, tmp_path):
    from replicanta import nursery

    app, root, logged = _nursery_app(monkeypatch, tmp_path)
    app.dispatch_command("/new fern")
    assert app.org.dir_path == nursery.organism_dir(root, "fern")
    assert (root / "organisms" / "fern" / "organism.scl").exists()
    assert nursery.current(root) == "fern"
    assert any("now living with fern" in line for line in logged)


def test_tui_new_bare_autonames(monkeypatch, tmp_path):
    app, _root, _logged = _nursery_app(monkeypatch, tmp_path)
    app.dispatch_command("/new")
    assert app.org.dir_path.name == "replicanta-2"


def test_tui_new_rejects_duplicate(monkeypatch, tmp_path):
    app, _root, logged = _nursery_app(monkeypatch, tmp_path)
    app.dispatch_command("/new default")
    assert app.org.dir_path.name == "default"  # stayed put
    assert any("already exists" in line for line in logged)


def test_tui_organisms_lists_with_current_marked(monkeypatch, tmp_path):
    app, _root, logged = _nursery_app(monkeypatch, tmp_path)
    app.dispatch_command("/new fern")
    logged.clear()
    app.dispatch_command("/organisms")
    assert any("*fern" in line and "default" in line for line in logged)


def test_tui_swap_roundtrip_and_unknown(monkeypatch, tmp_path):
    app, _root, logged = _nursery_app(monkeypatch, tmp_path)
    app.dispatch_command("/new fern")
    app.dispatch_command("/swap default")
    assert app.org.dir_path.name == "default"
    logged.clear()
    app.dispatch_command("/swap nope")
    assert app.org.dir_path.name == "default"
    assert any("no organism 'nope'" in line for line in logged)


def test_tui_swap_works_while_busy(monkeypatch, tmp_path):
    """Swaps are never blocked: in-flight workers belong to the old
    organism (their deliveries are dropped by identity checks), and the
    busy flags reset so the new organism can speak immediately."""
    app, root, _logged = _nursery_app(monkeypatch, tmp_path)
    app._responding = True
    app.dispatch_command("/new fern")
    assert app.org.dir_path.name == "fern"  # swapped anyway
    assert (root / "organisms" / "fern").exists()
    assert app._responding is False  # flags reset for the new org


def test_tui_swap_clears_queued_prompt(monkeypatch, tmp_path):
    """A user line queued for the old organism must not be answered by the
    new one after a swap."""
    app, _root, _logged = _nursery_app(monkeypatch, tmp_path)
    app._responding = True
    app._maybe_respond("old conversation line")
    assert app._queued_prompt is not None
    app.dispatch_command("/new fern")
    assert app.org.dir_path.name == "fern"
    assert app._queued_prompt is None


def test_tui_voice_toggles_speech(monkeypatch, tmp_path):
    """`/voice` flips the spoken voice; enabling it announces itself with a
    spoken greeting (patched out here)."""
    said = []
    monkeypatch.setattr(speech, "available", lambda: True)
    monkeypatch.setattr(speech, "ready", lambda: True)  # packages present (voice extra not installed here)
    monkeypatch.setattr(speech, "say", lambda text: said.append(text))
    app, _root, logged = _nursery_app(monkeypatch, tmp_path)
    app.dispatch_command("/voice on")
    assert speech.enabled is True
    assert said == ["I can speak now."]
    assert any("spoken voice on" in line for line in logged)
    app.dispatch_command("/voice off")
    assert speech.enabled is False
    assert any("spoken voice off" in line for line in logged)


def test_tui_voice_bare_toggles(monkeypatch, tmp_path):
    monkeypatch.setattr(speech, "available", lambda: True)
    monkeypatch.setattr(speech, "say", lambda text: None)
    app, _root, _logged = _nursery_app(monkeypatch, tmp_path)
    app.dispatch_command("/voice")
    assert speech.enabled is True
    app.dispatch_command("/voice")
    assert speech.enabled is False


def test_tui_voice_warns_without_model(monkeypatch, tmp_path):
    monkeypatch.setattr(speech, "available", lambda: False)
    monkeypatch.setattr(speech, "say", lambda text: None)
    app, _root, logged = _nursery_app(monkeypatch, tmp_path)
    app.dispatch_command("/voice on")
    assert speech.enabled is True  # flag set, but honest about it
    assert any("staying mute" in line for line in logged)


def test_tui_voice_rejects_bad_arg(monkeypatch, tmp_path):
    app, _root, logged = _nursery_app(monkeypatch, tmp_path)
    app.dispatch_command("/voice loudly")
    assert speech.enabled is False
    assert any("/voice list" in line for line in logged)


def test_tui_voice_list_marks_active(monkeypatch, tmp_path):
    monkeypatch.setattr(speech, "list_voices", lambda: ["en_GB-alan-low", "en_US-lessac-medium"])
    monkeypatch.setattr(speech, "voice_name", lambda: "en_US-lessac-medium")
    app, _root, logged = _nursery_app(monkeypatch, tmp_path)
    app.dispatch_command("/voice list")
    assert any("*en_US-lessac-medium" in line and "en_GB-alan-low" in line for line in logged)


def test_tui_voice_use_switches_and_speaks(monkeypatch, tmp_path):
    said = []
    monkeypatch.setattr(speech, "say", lambda text: said.append(text))
    monkeypatch.setattr(speech, "set_voice", lambda spec: Path(f"voices/{spec}.onnx"))
    monkeypatch.setattr(speech, "voice_name", lambda: "en_GB-alan-low")
    app, _root, logged = _nursery_app(monkeypatch, tmp_path)
    app.dispatch_command("/voice use en_GB-alan-low")
    assert any("voice: en_GB-alan-low" in line for line in logged)
    assert said == ["This is my new voice."]


def test_tui_voice_use_unknown_suggests_get(monkeypatch, tmp_path):
    monkeypatch.setattr(speech, "set_voice", lambda spec: None)
    monkeypatch.setattr(speech, "list_voices", lambda: ["en_US-lessac-medium"])
    app, _root, logged = _nursery_app(monkeypatch, tmp_path)
    app.dispatch_command("/voice use en_GB-alan-low")
    assert any("no voice 'en_GB-alan-low'" in line and "/voice get en_GB-alan-low" in line for line in logged)


def test_tui_voice_get_runs_download_worker(monkeypatch, tmp_path):
    got = []
    app, _root, _logged = _nursery_app(monkeypatch, tmp_path)
    app._voice_download = lambda name: got.append(name)
    app.dispatch_command("/voice get en_GB-alan-low")
    assert got == ["en_GB-alan-low"]


def test_tui_reply_speaks_only_when_enabled(monkeypatch, tmp_path):
    """The organism's own utterances route through speech.say — a no-op
    unless the user turned the spoken voice on."""
    import threading

    said = []
    spoke = threading.Event()

    def fake_speak(text):
        said.append(text)
        spoke.set()

    monkeypatch.setattr(speech, "available", lambda: True)
    monkeypatch.setattr(speech, "_speak", fake_speak)
    app, _root, _logged = _nursery_app(monkeypatch, tmp_path)
    app._set_reply("i am here")
    assert said == []  # disabled: silence
    speech.set_enabled(True)
    app._set_reply("i am here")
    assert spoke.wait(2.0)
    assert said == ["i am here"]


def test_load_tolerates_corrupt_state_json(tmp_path):
    store = BeliefStore(tmp_path)
    store.state_path.parent.mkdir(parents=True, exist_ok=True)
    store.state_path.write_text("{not json")
    store.load()  # must not raise; keeps fresh defaults
    assert store.cycle == 0


def test_load_tolerates_non_object_state_json(tmp_path):
    store = BeliefStore(tmp_path)
    store.state_path.parent.mkdir(parents=True, exist_ok=True)
    store.state_path.write_text('["just", "a", "list"]')
    store.load()  # valid JSON, wrong shape: keeps fresh defaults
    assert store.cycle == 0
    assert store.goals == []


def test_load_tolerates_corrupt_collection_shapes(tmp_path):
    """A syntactically valid state.json with wrong-shaped collections must
    filter, not crash: bad entries drop, good entries survive."""
    import json as json_module

    store = BeliefStore(tmp_path)
    store.state_path.parent.mkdir(parents=True, exist_ok=True)
    store.state_path.write_text(
        json_module.dumps(
            {
                "cycle": 7,
                "memory": [
                    {"cycle": 1, "kind": "born", "text": "woke into existence"},
                    "a bare string episode",
                    {"kind": "learned"},  # no text, no cycle
                    {"cycle": "soon", "kind": "x", "text": "bad cycle stamp"},
                ],
                "activity": {
                    "facts_learned": 3,
                    "sense_errors": None,  # uncountable -> dropped
                    "weird": "abc",  # uncountable -> dropped
                    "surprises": [],  # list-valued -> kept
                },
                "chat": [["user", "hello"], ["user"], "not-a-line", {"user": "x"}],
                "attention": [["color", "red"], ["solo"], "nope"],
                "thread_results": "oops",
            }
        )
    )
    store.load()
    assert store.cycle == 7
    assert [m["text"] for m in store.memory] == ["woke into existence"]
    assert store.activity == {"facts_learned": 3, "surprises": []}
    assert store.chat_log == [["user", "hello"]]
    assert store.attention == {("color", "red")}
    assert list(store.thread_results) == []
    store.save()  # filtered state persists cleanly
    reloaded = BeliefStore(tmp_path)
    reloaded.load()
    assert reloaded.chat_log == [["user", "hello"]]


def test_load_revalidates_beliefs_and_rules(tmp_path):
    """Tampered state.json must not inject into the rendered .scl genome."""
    import json as json_module

    store = BeliefStore(tmp_path)
    store.state_path.parent.mkdir(parents=True, exist_ok=True)
    store.state_path.write_text(
        json_module.dumps(
            {
                "beliefs": [
                    ["apple", "color", "red", 0.9],  # valid
                    ['evil"); rel 1.0::pwned("x', "color", "red", 0.9],  # injected
                    ["apple", "color"],  # malformed
                ],
                "archived": [["good", "shape", "round", 0.5], ["bad val", "x", "y", 0.5]],
                "rules": [
                    ["bel(o, a, v) :- ok(o)", 1],  # valid single line
                    ['x\nrel 1.0::injected("a", "b", "c")', 1],  # newline injection
                ],
            }
        )
    )
    store.load()
    assert store.beliefs_map == {("apple", "color", "red"): 0.9}
    assert store.archived_map == {("good", "shape", "round"): 0.5}
    assert store.rules == [("bel(o, a, v) :- ok(o)", 1)]
    genome = store.render_scl()
    assert "injected" not in genome
    assert "pwned" not in genome


def test_organism_git_probe_disabled_by_default(tmp_path):
    _seed_organism(tmp_path)
    org = Organism(tmp_path, probe=_dummy_probe())
    org.load()
    assert org.git_probe is None


def test_organism_git_probe_attached_when_enabled(tmp_path):
    _seed_organism(tmp_path)
    (tmp_path / "replicanta.toml").write_text("[git]\nenabled = true\n")
    org = Organism(tmp_path, probe=_dummy_probe())
    org.load()
    assert org.git_probe is not None


def test_organism_sense_folds_git_beliefs(tmp_path, monkeypatch):
    _seed_organism(tmp_path)
    from replicanta.gitstate import GitProbe

    fake = GitProbe(
        tmp_path,
        spawn=lambda _w, _a: subprocess.CompletedProcess(_a, 0, "true\n", ""),
    )
    monkeypatch.setattr(
        fake,
        "snapshot",
        lambda: {
            "is_repo": True,
            "branch": "main",
            "upstream": "origin/main",
            "dirty_count": 3,
            "unpushed_count": 2,
            "behind_count": 0,
        },
    )
    org = Organism(tmp_path, probe=_dummy_probe(), git_probe=fake)
    org.load()
    org.sense()
    assert ("git", "dirty", "few") in org.store.beliefs()
    assert ("git", "unpushed", "few") in org.store.beliefs()
    assert ("git", "behind", "none") in org.store.beliefs()


def test_organism_git_distress_records_memory(tmp_path, monkeypatch):
    _seed_organism(tmp_path)
    from replicanta.gitstate import GitProbe

    fake = GitProbe(
        tmp_path,
        spawn=lambda _w, _a: subprocess.CompletedProcess(_a, 0, "true\n", ""),
    )
    monkeypatch.setattr(
        fake,
        "snapshot",
        lambda: {
            "is_repo": True,
            "branch": "main",
            "upstream": "origin/main",
            "dirty_count": 3,
            "unpushed_count": 0,
            "behind_count": 0,
        },
    )
    org = Organism(tmp_path, probe=_dummy_probe(), git_probe=fake)
    org.load()
    org.sense()
    assert any("uncommitted" in m.get("text", "") for m in org.store.memory)


def test_organism_git_enable_disable_persist_config(tmp_path):
    _seed_organism(tmp_path)
    from replicanta import config

    org = Organism(tmp_path, probe=_dummy_probe())
    org.load()
    org.git_enable()
    assert org.git_probe is not None
    assert config.load_config(tmp_path)["git"]["enabled"] is True
    org.git_disable()
    assert org.git_probe is None
    assert config.load_config(tmp_path)["git"]["enabled"] is False


def test_organism_git_status(tmp_path, monkeypatch):
    _seed_organism(tmp_path)
    from replicanta.gitstate import GitProbe

    fake = GitProbe(
        tmp_path,
        spawn=lambda _w, _a: subprocess.CompletedProcess(_a, 0, "true\n", ""),
    )
    monkeypatch.setattr(
        fake,
        "snapshot",
        lambda: {
            "is_repo": True,
            "branch": "main",
            "upstream": "origin/main",
            "dirty_count": 3,
            "unpushed_count": 2,
            "behind_count": 1,
        },
    )
    org = Organism(tmp_path, probe=_dummy_probe(), git_probe=fake)
    org.load()
    assert org.git_status() == "main · 3△ · 2↑ · 1↓"


def test_organism_git_status_when_disabled(tmp_path):
    _seed_organism(tmp_path)
    org = Organism(tmp_path, probe=_dummy_probe())
    org.load()
    assert org.git_status() == "git sensing is off"


def test_organism_loads_modules(tmp_path, monkeypatch):
    _seed_organism(tmp_path)
    modules_dir = tmp_path / "modules" / "testmod"
    modules_dir.mkdir(parents=True)
    (modules_dir / "manifest.toml").write_text('name = "testmod"\nversion = "1.0.0"\n')
    (modules_dir / "init.lua").write_text(
        'function init(ctx)\n  ctx.services.get("commands"):register("/test", function(args) return "ok" end)\nend\n'
    )
    (tmp_path / "replicanta.toml").write_text('[modules]\nenabled = ["testmod"]\n')
    org = Organism(tmp_path, probe=_dummy_probe())
    org.load()
    result = org.module_loader.registry.get("commands").dispatch("/test", [])
    assert result == "ok"


# -- thread-safety: the store lock -------------------------------------------------


def test_store_lock_record_chat_and_save_do_not_raise(store):
    """A thread-bomb of worker-style mutators against the tick-thread save():
    without the store RLock this reliably dies with 'dictionary changed size
    during iteration' inside json.dumps."""
    import threading

    errors = []

    def mutate():
        try:
            for i in range(400):
                store.record_chat("org", f"worker line {i}")
                store.remember("test", f"episode {i}")
                tag = chr(97 + threading.get_ident() % 26)
                store.add(("worker", f"attr_{tag}", f"val_{chr(97 + i % 26)}"), 0.5)
        except Exception as exc:  # noqa: BLE001 — captured for the assertion
            errors.append(exc)

    def persist():
        try:
            for _ in range(60):
                store.save()
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=mutate) for _ in range(4)] + [threading.Thread(target=persist) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    assert not any(t.is_alive() for t in threads)
    assert errors == []
    # the persisted file is intact JSON and the chat log is uncorrupted
    loaded = BeliefStore(store.dir_path)
    loaded.load()
    assert len(loaded.chat_log) <= CHAT_LOG_LIMIT
    assert loaded.chat_log[-1] == store.chat_log[-1]


def test_record_chat_fires_utterance_hook_outside_the_lock(store):
    """on_utterance must see a consistent store but must not run while the
    lock is held (hooks take the Lua host lock; ABBA deadlock otherwise)."""
    seen = []

    def hook(role, text):
        # re-entering the store from inside the hook must not deadlock (RLock
        # is held nowhere) and must see the just-recorded line
        seen.append((role, text, list(store.chat_log)))

    store.on_utterance = hook
    store.record_chat("org", "hello there")
    assert seen == [("org", "hello there", [["org", "hello there"]])]


# -- corruption must not mean silent amnesia ---------------------------------------


def test_corrupt_state_json_is_quarantined_not_overwritten(store):
    store.state_path.write_text("{ not json !!!")
    store.load()
    # factory defaults, problem surfaced, damaged file preserved aside
    assert store.chaos == 0.5
    assert store.load_error and "state.json" in store.load_error
    quarantined = list(store.dir_path.glob("state.json.corrupt-*"))
    assert len(quarantined) == 1
    assert quarantined[0].read_text() == "{ not json !!!"
    assert not store.state_path.exists()  # the damage was renamed away, not rewritten


def test_non_object_state_json_is_quarantined(store):
    store.state_path.write_text("[1, 2, 3]")
    store.load()
    assert store.load_error
    assert list(store.dir_path.glob("state.json.corrupt-*"))
    assert store.cycle == 0  # defaults kept


def test_second_corruption_in_same_second_gets_distinct_name(store):
    store.state_path.write_text("garbage one")
    store.load()
    first = store.load_error
    store.state_path.write_text("garbage two")  # a fresh damage at the same path
    store.load()
    quarantined = list(store.dir_path.glob("state.json.corrupt-*"))
    assert len(quarantined) == 2
    assert store.load_error != first


def test_corrupt_organism_scl_is_quarantined_at_organism_load(tmp_path):
    (tmp_path / "organism.scl").write_text("rel this is not scallop at all (((\n")
    org = Organism(tmp_path, probe=_dummy_probe())
    org.load()  # must not raise
    assert org.store.load_error and "organism.scl" in org.store.load_error
    assert list(tmp_path.glob("organism.scl.corrupt-*"))
    assert org.mind.beliefs() == {}  # reasons on from an empty genome


# -- lifecycle + wall-clock persistence ---------------------------------------------


def test_lifecycle_state_persists_across_reload(tmp_path):
    _seed_organism(tmp_path)
    org = Organism(tmp_path, probe=_dummy_probe(), wake_seconds=3600)
    org.load()
    org.lifecycle.transition("sleep")
    org.flush(force=True)

    fresh = Organism(tmp_path, probe=_dummy_probe(), wake_seconds=3600)
    fresh.load()
    assert fresh.lifecycle.state == "sleep"


def _age_state_by(tmp_path, seconds):
    """Rewrite state.json as if the last save happened `seconds` ago and the
    lifecycle transitioned then — simulates the app being away."""
    import json as _json

    state = _json.loads((tmp_path / "state.json").read_text())
    state["last_wall"] = time.time() - seconds
    state["lifecycle_started"] = time.time() - seconds
    (tmp_path / "state.json").write_text(_json.dumps(state))


def test_wall_clock_catches_up_while_asleep(tmp_path):
    """An organism that slept hours ago away from the app wakes on boot:
    fatigue recovers by the elapsed sleep time and a sleep past its rise
    time transitions back to wake."""
    _seed_organism(tmp_path)
    org = Organism(tmp_path, probe=_dummy_probe(), wake_seconds=3600, sleep_seconds=60)
    org.load()
    org.lifecycle.transition("sleep")
    org.store.fatigue = 0.8
    org.flush(force=True)
    _age_state_by(tmp_path, 3600)

    fresh = Organism(tmp_path, probe=_dummy_probe(), wake_seconds=3600, sleep_seconds=60)
    fresh.load()
    # the organism slept with sleep_seconds=60: an hour later it must be awake
    assert fresh.lifecycle.state == "wake"
    # fatigue recovered during the elapsed sleep (0.8 -> recovered, then the
    # wake transition halves what little remained)
    assert fresh.store.fatigue < 0.8


def test_wall_clock_fatigue_accrues_while_away_awake(tmp_path):
    _seed_organism(tmp_path)
    org = Organism(tmp_path, probe=_dummy_probe(), wake_seconds=10 * 3600)
    org.load()
    org.flush(force=True)
    before = org.store.fatigue
    _age_state_by(tmp_path, 3600)

    fresh = Organism(tmp_path, probe=_dummy_probe(), wake_seconds=10 * 3600)
    fresh.load()
    assert fresh.lifecycle.state == "wake"
    assert fresh.store.fatigue > before


def test_fade_death_semantics_still_apply_on_reload(tmp_path):
    _seed_organism(tmp_path)
    org = Organism(tmp_path, probe=_dummy_probe())
    org.load()
    org.store.fade_streak = 3
    org.store.dirty = True
    org.flush(force=True)

    fresh = Organism(tmp_path, probe=_dummy_probe())
    fresh.load()
    assert fresh.lifecycle.state == "dead"


# -- contract for other agents -------------------------------------------------------


def test_entity_actuation_defaults_true_and_persists(tmp_path):
    store = BeliefStore(tmp_path)
    assert store.entity_actuation is True
    store.entity_actuation = False
    store.save()
    loaded = BeliefStore(tmp_path)
    loaded.load()
    assert loaded.entity_actuation is False


def test_close_shuts_down_module_registry(tmp_path):
    _seed_organism(tmp_path)
    org = Organism(tmp_path, probe=_dummy_probe())
    org.load()
    calls = []
    org.module_loader.registry.shutdown = lambda: calls.append(1)
    org.close()
    assert calls == [1]


def test_close_without_module_loader_is_safe(tmp_path):
    org = Organism.__new__(Organism)  # no load(): module_loader never wired
    org.thread_pool = None
    org.close()  # must not raise


def test_self_stated_goal_candidate_is_promoted_when_front_opens(tmp_path):
    """The speech->state loop closes: a self-stated intention (harvested from
    the entity's own reply) takes the open goal front instead of asking the
    voice to invent one."""
    _seed_organism(tmp_path)
    org = Organism(tmp_path, probe=_dummy_probe())
    org.load()
    org.store.cycle = 30  # past GOAL_COOLDOWN
    org.store.add_self_goal_candidate("explore the network")
    events = org._goals_tick()
    assert {"kind": "self_goal", "text": "explore the network"} in events
    assert org.store.active_goal()["text"] == "explore the network"
    assert org.store.self_goal_candidates == []


def test_goal_candidate_not_promoted_while_insane(tmp_path):
    _seed_organism(tmp_path)
    org = Organism(tmp_path, probe=_dummy_probe())
    org.load()
    org.store.cycle = 30
    org.store.insane = True
    org.store.add_self_goal_candidate("explore the network")
    events = org._goals_tick()
    assert not [e for e in events if e["kind"] == "self_goal"]


def test_recovery_boot_seeds_the_store_from_the_genome(tmp_path):
    """A quarantined state.json must not leave the organism mindless: the
    recovery boot treats the .scl genome as the source of truth, like a
    first boot."""
    _seed_organism(tmp_path)
    (tmp_path / "state.json").write_text("{ garbage")
    org = Organism(tmp_path, probe=_dummy_probe())
    org.load()
    assert org.store.load_error
    assert ("self", "mood", "calm") in org.store.beliefs()


def test_self_goal_candidate_truncates_at_word_boundary(store):
    """A long stated intention must be cut at a word boundary — a mid-word
    slice ('...asking for more details. What do') reads as gibberish in
    the prompt."""
    long_intention = (
        "start by understanding my current context and asking for more details about what the user wants me to do next"
    )
    cand = store.add_self_goal_candidate(long_intention)
    assert cand is not None
    assert len(cand["text"]) <= 81
    assert cand["text"].endswith("…")
    assert "What do" not in cand["text"]  # no dangling mid-word cut
    words = cand["text"].rstrip("…").split()
    assert " ".join(words) in long_intention  # a clean prefix, word for word


def test_wake_leaves_no_pending_futures(tmp_path):
    scl = tmp_path / "organism.scl"
    scl.write_text(
        'rel 0.9::bel("apple", "color", "red")\n'
        'rel 0.9::bel("apple", "shape", "round")\n'
        'rel 0.9::bel("ball", "color", "red")\n'
        'rel 0.9::bel("ball", "shape", "round")\n'
    )
    org = Organism(tmp_path)
    org.load()
    org._wake()
    assert org.thread_pool.pending == {}


def test_commit_rule_caps_rules(tmp_path):
    store = BeliefStore(tmp_path)
    for i in range(store.MAX_RULES + 10):
        store.commit_rule(f'q{i}(x) = bel(x, "a", "b")', 1)
    assert len(store.rules) == store.MAX_RULES
    # the oldest rules are evicted, newest kept
    assert store.rules[0][0].startswith("q10(")
