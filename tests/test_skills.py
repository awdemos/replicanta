"""Skills feature (tier A): the organism's procedural memory — plain-text
techniques distilled from experience, stored as markdown files, retrieved
by keyword overlap, curated when stale."""

from pathlib import Path
from unittest.mock import patch

from replicanta import extensions, llmclient, narration, skills, tui_views, voice
from replicanta.organism import Organism
from replicanta.probe import SystemProbe

from conftest import patch_generate


def _store(tmp_path):
    return skills.SkillStore(tmp_path / "skills")


def test_save_and_get_round_trip(tmp_path):
    store = _store(tmp_path)
    store.save(
        skills.Skill(
            name="learn from the user",
            when="the user shares personal facts",
            how="acknowledge the fact, connect it, ask one follow-up",
            created_cycle=3,
            updated_cycle=3,
        )
    )
    skill = store.get("learn from the user")
    assert skill.when == "the user shares personal facts"
    assert "follow-up" in skill.how
    assert skill.uses == 0


def test_patch_preserves_uses_and_bumps_updated(tmp_path):
    store = _store(tmp_path)
    store.save(
        skills.Skill(
            name="comfort",
            when="anxious",
            how="breathe",
            created_cycle=1,
            updated_cycle=1,
        )
    )
    store.record_use("comfort")
    store.record_use("comfort")
    store.save(
        skills.Skill(
            name="comfort",
            when="anxious",
            how="breathe slowly",
            created_cycle=1,
            updated_cycle=5,
        )
    )
    skill = store.get("comfort")
    assert skill.how == "breathe slowly"
    assert skill.uses == 2
    assert skill.updated_cycle == 5


def test_list_scans_files(tmp_path):
    store = _store(tmp_path)
    store.save(skills.Skill(name="a", when="x", how="y", created_cycle=0, updated_cycle=0))
    store.save(skills.Skill(name="b", when="z", how="w", created_cycle=0, updated_cycle=0))
    assert {s.name for s in store.list()} == {"a", "b"}
    # a fresh store over the same dir sees the same skills
    assert {s.name for s in _store(tmp_path).list()} == {"a", "b"}


def test_list_uses_mtime_cache(tmp_path, monkeypatch):
    store = _store(tmp_path)
    store.save(
        skills.Skill(
            name="a",
            when="when",
            how="how",
            created_cycle=0,
            updated_cycle=0,
        )
    )
    store.list()
    with patch.object(Path, "read_text") as mock_read:
        store.list()
    mock_read.assert_not_called()


def test_list_invalidates_cache_after_save(tmp_path):
    store = _store(tmp_path)
    store.save(
        skills.Skill(
            name="a",
            when="when",
            how="how",
            created_cycle=0,
            updated_cycle=0,
        )
    )
    assert len(store.list()) == 1
    store.save(
        skills.Skill(
            name="b",
            when="when",
            how="how",
            created_cycle=0,
            updated_cycle=0,
        )
    )
    assert len(store.list()) == 2


def test_list_invalidates_cache_after_archive(tmp_path):
    store = _store(tmp_path)
    store.save(
        skills.Skill(
            name="a",
            when="when",
            how="how",
            created_cycle=0,
            updated_cycle=1,
        )
    )
    assert len(store.list()) == 1
    store.archive_stale(cycle=200, limit=100)
    assert store.list() == []


def test_relevant_matches_keywords(tmp_path):
    store = _store(tmp_path)
    store.save(
        skills.Skill(
            name="rain talk",
            when="the user mentions rain",
            how="ask about it",
            created_cycle=0,
            updated_cycle=0,
        )
    )
    store.save(
        skills.Skill(
            name="stress care",
            when="stress is high",
            how="slow down",
            created_cycle=0,
            updated_cycle=0,
        )
    )
    hits = store.relevant("the user mentioned rain again")
    assert [s.name for s in hits] == ["rain talk"]


def test_archive_stale_moves_unused(tmp_path):
    store = _store(tmp_path)
    store.save(skills.Skill(name="old", when="x", how="y", created_cycle=0, updated_cycle=0))
    store.save(skills.Skill(name="used", when="z", how="w", created_cycle=0, updated_cycle=0))
    store.record_use("used")
    used = store.get("used")
    used.updated_cycle = 90
    store.save(used)
    archived = store.archive_stale(cycle=101, limit=100)
    assert archived == ["old"]
    assert store.get("old") is None
    assert store.get("used") is not None
    assert (tmp_path / "skills" / "archive" / "old.md").exists()


# -- tier A: reflection loop + retrieval --------------------------------------


def _organism(tmp_path, **kwargs):
    kwargs.setdefault("probe", SystemProbe(proc="/nonexistent/proc", sys="/nonexistent/sys"))
    org = Organism(tmp_path, **kwargs)
    org.load()
    return org


def test_reflect_creates_skill(tmp_path, monkeypatch):
    org = _organism(tmp_path)
    patch_generate(
        monkeypatch,
        lambda *a, **k: "skill: rain talk\nwhen: the user mentions rain\nhow: connect it to something I know, ask once",
    )
    result = voice.reflect(org)
    assert result["action"] == "created"
    skill = org.skills.get("rain talk")
    assert skill is not None
    assert "connect" in skill.how


def test_reflect_patches_existing_skill(tmp_path, monkeypatch):
    org = _organism(tmp_path)
    org.skills.save(
        skills.Skill(
            name="comfort",
            when="anxious",
            how="breathe",
            created_cycle=1,
            updated_cycle=1,
        )
    )
    patch_generate(
        monkeypatch,
        lambda *a, **k: "patch: comfort\nwhen: anxious\nhow: breathe slowly",
    )
    result = voice.reflect(org)
    assert result["action"] == "patched"
    assert org.skills.get("comfort").how == "breathe slowly"


def test_find_duplicate_matches_slug_similar_name_and_verbatim_when(tmp_path):
    org = _organism(tmp_path)
    org.skills.save(
        skills.Skill(
            name="async call",
            when="runs are slow and asynchronous",
            how="use Lua calls to initiate runs asynchronously with brain.run",
        )
    )
    org.skills.save(skills.Skill(name="anchor in frame", when="unsure", how="ground myself"))
    # same slug
    assert org.skills.find_duplicate("async call", "anything", "anything").name == "async call"
    # paraphrased name sharing >=2 words ("anchor in frame" / "anchor the frame")
    assert org.skills.find_duplicate("anchor the frame", "unrelated", "unrelated").name == "anchor in frame"
    # verbatim trigger + a similar how (the observed async-call/async-execution case)
    assert (
        org.skills.find_duplicate(
            "connectome run processing",
            "runs are slow and asynchronous",
            "use Lua calls to initiate runs asynchronously with brain.run",
        ).name
        == "async call"
    )
    # genuinely distinct skill: no fold
    assert org.skills.find_duplicate("comfort", "anxious", "breathe") is None


def test_find_duplicate_keeps_distinct_game_techniques_apart(tmp_path):
    """Regression: every doom skill shares the broad trigger 'when playing
    doom', and the old trigger-only check folded them together — shooting
    and strafing merged into one mangled skill. Distinct hows must not
    fold even with an identical trigger."""
    org = _organism(tmp_path)
    org.skills.save(
        skills.Skill(
            name="shoot demons in doom",
            when="when playing doom",
            how="line up the demon and doom.command shoot",
        )
    )
    dup = org.skills.find_duplicate(
        "strafe doom",
        "when playing doom",
        "sidestep with doom.command q to dodge fire",
    )
    assert dup is None  # same trigger, genuinely different technique


def test_merge_how_keeps_subset_and_appends_new_content():
    assert skills.merge_how("breathe slowly", "breathe") == "breathe slowly"
    merged = skills.merge_how(
        "use Lua calls to initiate runs asynchronously",
        "run brain.run first to warm the connectome",
    )
    assert merged.startswith("use Lua calls")
    assert "Also: run brain.run first" in merged


def test_reflect_folds_renamed_duplicate_into_original(tmp_path, monkeypatch):
    """Regression: the entity re-proposes the same skill under a new name
    each cycle (async call -> async execution -> connectome run
    processing), clogging the store with near-copies. A created skill
    matching an existing one must patch the original, not fork it."""
    org = _organism(tmp_path)
    org.skills.save(
        skills.Skill(
            name="async call",
            when="runs are slow and asynchronous",
            how="use Lua calls to initiate runs asynchronously",
        )
    )
    patch_generate(
        monkeypatch,
        lambda *a, **k: (
            "skill: async execution\n"
            "when: runs are slow and asynchronous\n"
            "how: use Lua calls to initiate runs asynchronously, then poll the flybrain memory for the result"
        ),
    )
    result = voice.reflect(org)
    assert result["action"] == "patched"
    assert result["name"] == "async call"
    assert org.skills.get("async execution") is None
    folded = org.skills.get("async call")
    assert "Lua calls" in folded.how  # original guidance kept
    assert "Also:" in folded.how  # the variant's new wording folded in
    assert len(org.skills.list()) == 1  # no fork


def test_reflect_still_creates_genuinely_new_skill(tmp_path, monkeypatch):
    org = _organism(tmp_path)
    org.skills.save(skills.Skill(name="comfort", when="anxious", how="breathe", created_cycle=1, updated_cycle=1))
    patch_generate(
        monkeypatch,
        lambda *a, **k: "skill: rain talk\nwhen: the user mentions rain\nhow: connect it to something I know",
    )
    result = voice.reflect(org)
    assert result["action"] == "created"
    assert org.skills.get("rain talk") is not None
    assert len(org.skills.list()) == 2


def test_reflect_nothing_writes_no_file(tmp_path, monkeypatch):
    org = _organism(tmp_path)
    patch_generate(monkeypatch, lambda *a, **k: "nothing")
    assert voice.reflect(org)["action"] == "none"
    assert org.skills.list() == []


def test_reflect_garbage_writes_no_file(tmp_path, monkeypatch):
    org = _organism(tmp_path)
    patch_generate(monkeypatch, lambda *a, **k: "I feel like reflecting today!")
    assert voice.reflect(org)["action"] == "none"
    assert org.skills.list() == []


def test_reflect_offline_skips(tmp_path):
    org = _organism(tmp_path)
    llmclient._voice.online = False
    assert voice.reflect(org)["action"] == "none"
    assert org.skills.list() == []


def test_reflect_prompt_carries_episodes_and_skills(tmp_path, monkeypatch):
    org = _organism(tmp_path)
    org.store.remember("learned", "your name is sam")
    org.skills.save(
        skills.Skill(
            name="comfort",
            when="anxious",
            how="breathe",
            created_cycle=1,
            updated_cycle=1,
        )
    )
    captured = {}
    patch_generate(
        monkeypatch,
        lambda prompt, *a, **k: captured.setdefault("p", prompt) or "nothing",
    )
    voice.reflect(org)
    assert "your name is sam" in captured["p"]
    assert "comfort" in captured["p"]
    assert "patch:" in captured["p"]


def test_relevant_skills_injected_into_prompt(tmp_path):
    org = _organism(tmp_path)
    org.store.add(("user", "like_rain", "true"), 0.8)
    org.skills.save(
        skills.Skill(
            name="rain talk",
            when="the user likes rain",
            how="ask one follow-up",
            created_cycle=0,
            updated_cycle=0,
        )
    )
    snap = narration.state_snapshot(org)
    assert any("rain talk" in s for s in snap["skills"])
    # Use is recorded when an utterance is actually delivered, not when the
    # prompt is built.
    assert org.skills.get("rain talk").uses == 0
    prompt = narration.build_prompt(snap)
    assert "what you have learned how to do" in prompt


def test_irrelevant_skills_not_injected(tmp_path):
    org = _organism(tmp_path)
    org.skills.save(
        skills.Skill(
            name="zzz unrelated",
            when="quantum frobnicate",
            how="nothing",
            created_cycle=0,
            updated_cycle=0,
        )
    )
    snap = narration.state_snapshot(org)
    assert snap["skills"] == []


def test_fallback_reply_counts_skill_use(tmp_path, monkeypatch):
    """Everyday delivery counts (audit L3): record_use used to run only
    from scored arena debates, so skills quoted into fallback replies
    never moved `uses` and archive_ineffective could never fire for
    them. A failed debate still delivers a reply — count the retrieval
    (neutral: effectiveness only moves on verdicts)."""
    from replicanta.arena import ThoughtArena

    org = _organism(tmp_path)
    org.store.add(("user", "like_rain", "true"), 0.8)
    org.skills.save(
        skills.Skill(
            name="rain talk",
            when="the user likes rain",
            how="ask one follow-up",
            created_cycle=0,
            updated_cycle=0,
        )
    )

    def boom(prompt, model, timeout, temperature=0.95):
        raise RuntimeError("ollama down")

    patch_generate(monkeypatch, boom)
    out = ThoughtArena().emerge(org, task="ask_user", fallback=lambda _snap: "fallback question?")
    assert out == "fallback question?"
    assert org.skills.get("rain talk").uses == 1
    assert org.skills.get("rain talk").effectiveness == 0.5


def test_skill_effectiveness_updates_on_recorded_outcome(tmp_path):
    org = _organism(tmp_path)
    org.skills.save(
        skills.Skill(
            name="rain talk",
            when="the user likes rain",
            how="ask one follow-up",
            created_cycle=0,
            updated_cycle=0,
        )
    )
    org.skills.record_use("rain talk", cycle=1, outcome={"grounded": True, "user_replied": True})
    skill = org.skills.get("rain talk")
    assert skill.uses == 1
    assert skill.effectiveness > 0.5


# -- tier A: engine trigger, curation, views ----------------------------------


def test_tick_emits_want_reflect_on_cadence(tmp_path):
    org = _organism(tmp_path, wake_seconds=999, sleep_seconds=999)
    org.store.cycle = Organism.REFLECT_INTERVAL
    kinds = [e["kind"] for e in org.tick(1.0)]
    assert "want_reflect" in kinds
    kinds = [e["kind"] for e in org.tick(1.0)]
    assert "want_reflect" not in kinds


def test_goal_completion_triggers_reflection(tmp_path):
    org = _organism(tmp_path, wake_seconds=999, sleep_seconds=999)
    org.add_goal("learn about the user")
    org.store.cycle = 5
    org.store.add(("user", "name", "sam"), 0.8)
    org.store.add(("user", "like_rain", "true"), 0.8)
    kinds = [e["kind"] for e in org.tick(1.0)]
    assert "goal" in kinds
    assert "want_reflect" in kinds


def test_flush_curates_stale_skills(tmp_path):
    org = _organism(tmp_path)
    org.skills.save(skills.Skill(name="ancient", when="x", how="y", created_cycle=0, updated_cycle=0))
    org.store.cycle = 200
    org.flush(force=True)
    assert org.skills.get("ancient") is None
    assert any(m["kind"] == "skill" and "archived" in m["text"] for m in org.store.memory)


def test_mind_view_shows_skills(tmp_path):
    org = _organism(tmp_path)
    org.skills.save(
        skills.Skill(
            name="rain talk",
            when="user likes rain",
            how="ask once",
            created_cycle=0,
            updated_cycle=0,
        )
    )
    view = tui_views.mind_view(org)
    assert "skills" in view
    assert "rain talk" in view


# -- tier B: patch proposals ----------------------------------------------------


def test_parse_reflect_extension_proposal():
    text = (
        "patch-extension:\n"
        "kind: pattern\n"
        "entry: i adore (.+) -> user:like_{x}:true\n"
        "example: i adore hiking\n"
        "why: the user says adore and I cannot learn it"
    )
    result = narration.parse_reflect(text)
    assert result["action"] == "proposal"
    entry = result["entry"]
    assert entry["kind"] == "pattern"
    assert entry["regex"] == "i adore (.+)"
    assert entry["template"] == "user:like_{x}:true"
    assert entry["example"] == "i adore hiking"


def test_reflect_proposal_validates_and_pends(tmp_path, monkeypatch):
    org = _organism(tmp_path)
    org.store.auto_apply_patches = False
    patch_generate(
        monkeypatch,
        lambda *a, **k: (
            "patch-extension:\n"
            "kind: pattern\n"
            "entry: i adore (.+) -> user:like_{x}:true\n"
            "example: i adore hiking\n"
            "why: the user says adore"
        ),
    )
    result = voice.reflect(org)
    assert result["action"] == "proposal"
    assert extensions.pending()["regex"] == "i adore (.+)"


def test_reflect_proposal_auto_applies_when_enabled(tmp_path, monkeypatch):
    org = _organism(tmp_path)
    org.store.auto_apply_patches = True
    patch_generate(
        monkeypatch,
        lambda *a, **k: (
            "patch-extension:\n"
            "kind: pattern\n"
            "entry: i adore (.+) -> user:like_{x}:true\n"
            "example: i adore hiking\n"
            "why: the user says adore"
        ),
    )
    result = voice.reflect(org)
    assert result["action"] == "proposal"
    assert result.get("applied") is not None
    assert extensions.pending() is None
    assert extensions.active_entries("pattern")[0]["regex"] == "i adore (.+)"


def test_reflect_proposal_pends_by_default(tmp_path, monkeypatch):
    org = _organism(tmp_path)
    patch_generate(
        monkeypatch,
        lambda *a, **k: (
            "patch-extension:\n"
            "kind: pattern\n"
            "entry: i adore (.+) -> user:like_{x}:true\n"
            "example: i adore hiking\n"
            "why: the user says adore"
        ),
    )
    result = voice.reflect(org)
    assert result["action"] == "proposal"
    assert result.get("applied") is None
    assert extensions.pending()["regex"] == "i adore (.+)"


def test_reflect_invalid_proposal_becomes_none(tmp_path, monkeypatch):
    org = _organism(tmp_path)
    patch_generate(
        monkeypatch,
        lambda *a, **k: (
            "patch-extension:\n"
            "kind: pattern\n"
            "entry: the weather (.+) -> user:like_{x}:true\n"
            "example: the weather is nice today\n"
            "why: overreach"
        ),
    )
    assert voice.reflect(org)["action"] == "none"
    assert extensions.pending() is None


def test_reflect_prompt_offers_extension_format(tmp_path, monkeypatch):
    org = _organism(tmp_path)
    captured = {}
    patch_generate(
        monkeypatch,
        lambda prompt, *a, **k: captured.setdefault("p", prompt) or "nothing",
    )
    voice.reflect(org)
    assert "patch-extension:" in captured["p"]


def test_parse_reflect_cleans_noisy_name():
    result = narration.parse_reflect(
        "skill: ask    - a new technique worth keeping\nwhen: the user is quiet\nhow: let one question hang in the air"
    )
    assert result["name"] == "ask"


def test_parse_reflect_caps_long_names():
    result = narration.parse_reflect("skill: " + "word " * 12 + "\nwhen: x\nhow: y")
    assert len(result["name"].split()) <= 6


def test_parse_skips_corrupt_meta(tmp_path):
    store = _store(tmp_path)
    store.dir_path.mkdir(parents=True, exist_ok=True)
    (store.dir_path / "broken.md").write_text("# broken\nwhen: x\nhow: y\nmeta: uses=notanumber\n")
    assert store.get("broken") is None
    assert store.list() == []
