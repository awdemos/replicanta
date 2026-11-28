"""MUD mode: the deterministic half (rooms, inventory, locked gate, the
win) plus the decision chain (prompt -> parse -> wanderer fallback).
No LLM and no network: generate is always injected."""

import random
from pathlib import Path
from types import SimpleNamespace

import pytest

from replicanta import fileutil, mud
from replicanta.mud import MudGame, Room


def _at(room="cave mouth"):
    game = MudGame()
    game.room = room
    return game


def _org(name="Testling", user="Tester"):
    """Minimal organism-like stub for premise/scenario tests."""
    beliefs = [("self", "name", name), ("user", "name", user)]
    return SimpleNamespace(
        store=SimpleNamespace(
            beliefs=lambda: beliefs,
            belief_value=lambda obj, attr, default=None: next(
                (v for (o, _a, v) in beliefs if (o, _a) == (obj, attr)), default
            ),
        ),
        dir_path=Path("testling"),
    )


# -- the world -----------------------------------------------------------------


def test_look_describes_room_and_exits():
    game = MudGame()
    out = game.look()
    assert "A mossy clearing" in out
    assert "Exits: north." in out


def test_look_lists_items_present():
    out = _at().look()
    assert "You see: torch." in out


def test_go_moves_between_rooms():
    game = MudGame()
    game.act("go north")
    assert game.room == "cave mouth"


def test_bare_direction_and_alias_work():
    for cmd in ("north", "n"):
        game = MudGame()
        game.act(cmd)
        assert game.room == "cave mouth", cmd


def test_cant_go_nowhere():
    game = MudGame()
    out = game.act("go south")
    assert "can't go south from here" in out
    assert game.room == "clearing"


def test_locked_gate_blocks_without_key():
    game = _at("dark hall")
    out = game.act("go north")
    assert "locked tight" in out
    assert game.room == "dark hall"


def test_locked_gate_opens_with_key():
    game = _at("dark hall")
    game.inventory.append("brass key")
    game.act("go north")
    assert game.room == "treasury"


def test_take_places_item_in_inventory():
    game = _at()
    out = game.act("take torch")
    assert out == "You take the torch."
    assert game.inventory == ["torch"]
    assert game.rooms["cave mouth"].items == []


def test_take_partial_and_filled_names():
    game = _at()
    assert game.act("take the tor") == "You take the torch."
    game = _at()
    assert game.act("grab torch") == "You take the torch."


def test_take_missing_item():
    out = _at().act("take sword")
    assert out == "There is no sword here."


def test_inventory_report():
    game = MudGame()
    assert game.act("inventory") == "You carry nothing."
    game.inventory.append("torch")
    assert game.act("inv") == "You carry: torch."


def test_look_command_matches_look():
    game = _at()
    assert game.act("look") == game.look()


def test_nonsense_command_is_ignored():
    out = _at().act("sing a song")
    assert "The dungeon ignores that." in out


def test_empty_command():
    assert MudGame().act("the a an to") == "Nothing happens."


def test_each_action_counts_as_a_turn():
    game = MudGame()
    game.act("go north")
    game.act("take torch")
    assert game.turns == 2


def test_rooms_are_copied_per_game():
    one, two = MudGame(), MudGame()
    one.act("go north")
    one.act("take torch")
    assert two.rooms["cave mouth"].items == ["torch"]
    assert two.inventory == []


def test_full_walkthrough_wins():
    game = MudGame()
    plan = [
        "go north",
        "take torch",
        "go east",
        "go down",
        "take brass key",
        "go up",
        "go north",
        "take amulet",
    ]
    for cmd in plan:
        out = game.act(cmd)
    assert game.won and game.finished
    assert "you have won, in 8 turns" in out


def test_default_scenario_walkthrough():
    """The new Scenario dataclass path still supports the classic 8-turn win."""
    game = MudGame(mud.default_scenario())
    plan = [
        "go north",
        "take torch",
        "go east",
        "go down",
        "take brass key",
        "go up",
        "go north",
        "take amulet",
    ]
    for cmd in plan:
        game.act(cmd)
    assert game.won and game.finished
    assert game.turns == 8


# -- act_event / session -------------------------------------------------------


def test_act_event_returns_turn_result():
    game = MudGame()
    result = game.act_event("go north", actor_name="user")
    assert isinstance(result, mud.TurnResult)
    assert result.moved
    assert result.text == game.look()
    assert game.session.command_log == [("user", "go north", 1)]
    assert "clearing" in game.session.visited
    assert "cave mouth" in game.session.visited


def test_plot_trigger_recorded():
    scenario = mud.default_scenario()
    scenario.rooms["cave mouth"].plot_trigger = "A bat flutters past."
    game = MudGame(scenario)
    game.act_event("go north")
    assert "A bat flutters past." in game.session.plot_beats


def test_mud_session_json_roundtrip():
    session = mud.MudSession(
        scenario_id="test",
        scenario_title="Test",
        premise="A test.",
    )
    session.visited = {"a", "b"}
    session.known_exits = {"a": {"north"}, "b": {"south", "east"}}
    session.plot_beats = ["twist"]
    session.inventory_log = [("torch", 2)]
    session.command_log = [("organism", "go north", 1)]
    session.outcome = "won"
    recovered = mud.MudSession.from_json(session.to_json())
    assert recovered.scenario_id == "test"
    assert recovered.visited == {"a", "b"}
    assert recovered.known_exits == {"a": {"north"}, "b": {"south", "east"}}
    assert recovered.plot_beats == ["twist"]
    assert recovered.inventory_log == [("torch", 2)]
    assert recovered.command_log == [("organism", "go north", 1)]
    assert recovered.outcome == "won"


# -- rendering -----------------------------------------------------------------


def test_render_map():
    game = MudGame()
    game.act("go north")
    text = mud.render_map(game)
    assert text.startswith("Known rooms (2): cave mouth, clearing")
    assert "You are in: cave mouth" in text
    assert "Exits seen from here: east, south" in text


def test_render_story():
    scenario = mud.default_scenario()
    scenario.rooms["cave mouth"].plot_trigger = "The air grows cold."
    game = MudGame(scenario)
    game.act("go north")
    text = mud.render_story(game)
    assert game.scenario.premise in text
    assert "The air grows cold." in text


def test_render_quest():
    game = MudGame()
    text = mud.render_quest(game)
    assert "Quest: The Amulet of Vatox" in text
    assert "Find the amulet." in text
    assert game.scenario.premise in text


# -- parse ---------------------------------------------------------------------


def test_parse_clean_command():
    assert mud.parse_action("go north") == "go north"


def test_parse_strips_fillers_and_punctuation():
    assert mud.parse_action("Take the torch.") == "take torch"


def test_parse_accepts_bare_alias():
    assert mud.parse_action("n") == "n"


def test_parse_tolerates_prompt_prefix_and_quotes():
    assert mud.parse_action('> "go east"') == "go east"


def test_parse_rejects_prose():
    assert mud.parse_action("The torch is warm and comforting.") is None


def test_parse_rejects_empty():
    assert mud.parse_action("") is None
    assert mud.parse_action("   \n  ") is None


def test_parse_player_command_bare_directions():
    assert mud.parse_player_command("north") == "north"
    assert mud.parse_player_command("n") == "n"


def test_parse_player_command_natural_prefixes():
    assert mud.parse_player_command("go north") == "go north"
    assert mud.parse_player_command("take the torch") == "take torch"
    assert mud.parse_player_command("I want to go east") == "go east"
    assert mud.parse_player_command("Please pick up the key") == "take key"


def test_parse_player_command_rejects_prose():
    assert mud.parse_player_command("The torch is warm.") is None


# -- premise + prompt ----------------------------------------------------------


def test_build_premise_names_organism_and_user():
    premise = mud.build_premise(_org(name="Glip", user="Ada"))
    assert "Glip" in premise
    assert "Ada" in premise
    assert "The Amulet of Vatox" in premise


def test_action_prompt_includes_context():
    game = MudGame()
    game.act("go north")
    prompt = mud.action_prompt(game, org=_org(), hint="go east!")
    assert game.scenario.premise in prompt
    assert "Known map:" in prompt
    assert "Recent moves:" in prompt
    assert "go east!" in prompt
    assert "Testling" in prompt
    assert "Tester" in prompt


# -- fallback + choose ---------------------------------------------------------


def test_fallback_prefers_unvisited_exits():
    game = _at()
    assert mud.fallback_action(game, random.Random(0)) == "go east"


def test_fallback_takes_what_is_here():
    game = _at()
    game.session.visited.add("dark hall")  # east exit no longer unvisited
    assert mud.fallback_action(game, random.Random(0)) == "take torch"


def test_fallback_wanders_elsewhere():
    game = MudGame()  # clearing: only exit is north
    assert mud.fallback_action(game, random.Random(0)) == "go north"


def test_choose_uses_generated_command():
    game = MudGame()
    cmd, _reason = mud._choose_from_raw(generate=lambda p: "go north", game=game)
    assert cmd == "go north"


def test_choose_falls_back_on_nonsense():
    game = MudGame()
    cmd, _reason = mud._choose_from_raw(rng=random.Random(0), generate=lambda p: "purple elephants", game=game)
    assert cmd == "go north"  # wanderer in the clearing


def test_choose_falls_back_on_exception():
    game = MudGame()

    def boom(prompt):
        raise RuntimeError("voice offline")

    assert mud._choose_from_raw(generate=boom, game=game)[0] == "go north"


def test_choose_passes_hint_into_prompt():
    game = MudGame()
    seen = {}

    def spy(prompt):
        seen["prompt"] = prompt
        return "go north"

    mud._choose_from_raw(hint="go east!", generate=spy, game=game)
    assert "go east!" in seen["prompt"]


# -- reasons ---------------------------------------------------------------------


def test_parse_action_with_reason_splits_chatter():
    raw = "because the torch glows like a promise\ngo north"
    assert mud.parse_action_with_reason(raw) == (
        "go north",
        "because the torch glows like a promise",
    )


def test_parse_action_with_reason_none_when_only_command():
    assert mud.parse_action_with_reason("go north") == ("go north", None)


def test_choose_captures_stated_reason():
    game = MudGame()
    cmd, reason = mud._choose_from_raw(generate=lambda p: "because the dark hall pulls at me\ngo north", game=game)
    assert cmd == "go north"
    assert reason == "because the dark hall pulls at me"


def test_choose_reason_none_when_voice_gives_only_command():
    game = MudGame()
    _cmd, reason = mud._choose_from_raw(generate=lambda p: "go north", game=game)
    assert reason is None


def test_choose_uses_org_voice_when_org_is_given():
    """When an organism is supplied and no generate stub, the decision is
    routed through voice.mud_decide (tested here with a patched arena)."""
    game = MudGame()
    calls = []

    class FakeArena:
        def __init__(self, *args, **kwargs):
            pass

        def emerge(self, org, task, user_message, fallback, **kwargs):
            calls.append((task, user_message))
            return "because the cave mouth feels safer\ngo north"

    patch = mud.voice
    old_arena = patch.ThoughtArena
    try:
        patch.ThoughtArena = FakeArena
        cmd, reason = mud.choose_action(game, org=_org(name="Glip", user="Ada"))
    finally:
        patch.ThoughtArena = old_arena
    assert cmd == "go north"
    assert reason == "because the cave mouth feels safer"
    assert calls == [("mud", mud.situation_text(game, hint=None))]


def test_choose_uses_injected_generate_even_when_org_given():
    """An explicit generate= still takes precedence over the organism
    voice so tests and standalone callers can bypass it via
    _choose_from_raw."""
    game = MudGame()

    class FakeArena:
        def __init__(self, *args, **kwargs):
            pass

        def emerge(self, **kwargs):
            raise AssertionError("should not call the voice with generate=")

    patch = mud.voice
    old_arena = patch.ThoughtArena
    try:
        patch.ThoughtArena = FakeArena
        cmd, _reason = mud._choose_from_raw(org=_org(), generate=lambda p: "go east", game=game)
    finally:
        patch.ThoughtArena = old_arena
    assert cmd == "go east"


def test_choose_action_without_org_routes_through_voice_seam(monkeypatch):
    """The direct-llm fallback must go through voice.generate_small (the
    transport seam), not import llmclient itself."""
    game = MudGame()
    calls = []

    def fake_generate(prompt, model, timeout=None, temperature=0.95):
        calls.append((prompt, model, timeout, temperature))
        return "go north"

    monkeypatch.setattr("replicanta.llmclient.generate", fake_generate)
    cmd, _reason = mud.choose_action(game)
    assert cmd == "go north"
    assert len(calls) == 1
    assert calls[0][1] == mud._mud_model()
    assert calls[0][2] == mud._mud_timeout()


def test_generate_scenario_without_generate_routes_through_voice_seam(monkeypatch):
    """The default generator must route through the voice seam."""
    import json as _json

    payload = {
        "title": "t",
        "premise": "p",
        "start_room": "r1",
        "win_condition": {"item": "amulet"},
        "rooms": {"r1": {"desc": "a room", "items": ["amulet"]}},
    }
    monkeypatch.setattr("replicanta.llmclient.generate", lambda *a, **k: _json.dumps(payload))
    scenario = mud.generate_scenario("tower", _org())
    assert scenario.title == "t"


def test_actor_state_dict_tolerates_missing_fields():
    """ActorStateDict is total=False: from_json reads every field via
    .get() with defaults so legacy saves missing fields still load."""
    assert mud.ActorStateDict.__optional_keys__ == {"room", "inventory", "kind"}
    session = mud.MudSession.from_json(
        {
            "scenario_id": "default",
            "actors": {"organism": {}},
        }
    )
    actor = session.actors["organism"]
    assert actor.room == ""
    assert actor.inventory == []
    assert actor.kind == "organism"


def test_choose_fallback_reason_is_honest():
    game = MudGame()
    cmd, reason = mud._choose_from_raw(rng=random.Random(0), generate=lambda p: "purple elephants", game=game)
    assert cmd == "go north"
    assert "silent" in reason


def test_choose_reason_scrubs_prompt_echoes():
    game = MudGame()
    raw = "Draft a candidate answer, following the task instruction above exactly.\nbecause the key glints\ngo down"
    cmd, reason = mud._choose_from_raw(generate=lambda p: raw, game=game)
    assert cmd == "go down"
    assert reason == "because the key glints"


# -- scenario generation -------------------------------------------------------


def test_validate_scenario():
    data = {
        "title": "The Tiny Tower",
        "premise": "Climb to the top.",
        "start_room": "foyer",
        "win_condition": {"item": "crown"},
        "rooms": {
            "foyer": {
                "desc": "A small foyer.",
                "exits": {"up": "tower"},
                "items": [],
            },
            "tower": {
                "desc": "The top.",
                "exits": {"down": "foyer"},
                "items": ["crown"],
            },
        },
    }
    scenario = mud.scenario_or_default(data)
    assert scenario.title == "The Tiny Tower"
    assert scenario.rooms["foyer"].exits["up"] == "tower"


def test_validate_scenario_falls_back_on_bad_exits():
    data = {
        "title": "Broken",
        "premise": "Nope.",
        "start_room": "foyer",
        "win_condition": {"item": "crown"},
        "rooms": {
            "foyer": {
                "desc": "A foyer.",
                "exits": {"up": "nowhere"},
                "items": ["crown"],
            },
        },
    }
    scenario = mud.scenario_or_default(data)
    assert scenario.title == "The Amulet of Vatox"


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"title": "x"},
        {"title": "x", "premise": "y"},
        {"title": "x", "premise": "y", "start_room": "z"},
        {"title": "x", "premise": "y", "start_room": "z", "win_condition": {}},
        {"title": "x", "premise": "y", "start_room": "z", "win_condition": {"item": "a"}},
        {
            "title": "x",
            "premise": "y",
            "start_room": "z",
            "win_condition": {"item": "a"},
            "rooms": {"foyer": {"exits": {}}},
        },
        {
            "title": "x",
            "premise": "y",
            "start_room": "z",
            "win_condition": {"item": "a"},
            "rooms": {"foyer": "not a mapping"},
        },
        {
            "title": "x",
            "premise": "y",
            "start_room": "z",
            "win_condition": {"item": "a"},
            "rooms": ["foyer"],
        },
        {
            "title": "x",
            "premise": "y",
            "start_room": "z",
            "win_condition": {"item": "a"},
            "rooms": {"foyer": {"desc": "A foyer.", "exits": 5}},
        },
        {
            "title": "x",
            "premise": "y",
            "start_room": "z",
            "win_condition": {"item": "a"},
            "rooms": {"foyer": {"desc": "A foyer.", "locked": []}},
        },
    ],
)
def test_validate_scenario_raises_valueerror_on_bad_input(payload):
    with pytest.raises(ValueError):
        mud.validate_scenario(payload)


def test_generate_scenario_uses_default_on_bad_json():
    scenario = mud.generate_scenario("haunted space station", _org(), generate=lambda p: "not json")
    assert scenario.title == "The Amulet of Vatox"


def test_generate_scenario_uses_default_on_exception():
    def boom(prompt):
        raise RuntimeError("ollama down")

    scenario = mud.generate_scenario("haunted space station", _org(), generate=boom)
    assert scenario.title == "The Amulet of Vatox"


def test_generate_scenario_parses_valid_json():
    data = {
        "title": "The Tiny Tower",
        "premise": "Climb to the top.",
        "start_room": "foyer",
        "win_condition": {"item": "crown"},
        "rooms": {
            "foyer": {
                "desc": "A small foyer.",
                "exits": {"up": "tower"},
                "items": [],
            },
            "tower": {
                "desc": "The top.",
                "exits": {"down": "foyer"},
                "items": ["crown"],
            },
        },
    }
    scenario = mud.generate_scenario("tower", _org(), generate=lambda p: __import__("json").dumps(data))
    assert scenario.title == "The Tiny Tower"


def test_scenario_json_roundtrip():
    """Generated scenarios can be saved to disk and loaded back."""
    import json

    scenario = mud.default_scenario()
    data = mud.scenario_to_json(scenario)
    blob = json.dumps(data)  # must be JSON-safe
    recovered = mud.validate_scenario(json.loads(blob))
    assert recovered.title == scenario.title
    assert recovered.premise == scenario.premise
    assert recovered.start_room == scenario.start_room
    assert recovered.win_condition == scenario.win_condition
    assert set(recovered.rooms) == set(scenario.rooms)
    assert recovered.rooms["dark hall"].locked["north"] == (
        "brass key",
        "The rusty gate is locked tight.",
    )


def test_loaded_scenario_is_playable(tmp_path):
    """A scenario saved and reloaded still supports the classic win path."""
    import json

    path = tmp_path / "scenario.json"
    path.write_text(json.dumps(mud.scenario_to_json(mud.default_scenario())))
    scenario = mud.validate_scenario(json.loads(path.read_text()))
    game = MudGame(scenario)
    plan = [
        "go north",
        "take torch",
        "go east",
        "go down",
        "take brass key",
        "go up",
        "go north",
        "take amulet",
    ]
    for cmd in plan:
        game.act(cmd)
    assert game.won and game.finished
    assert game.turns == 8


# -- scenario persistence ------------------------------------------------------


def test_save_and_load_scenario_roundtrip(tmp_path):
    """The domain persistence layer owns the artifacts/mud/scenarios layout."""
    scenario = mud.default_scenario()
    message = mud.save_scenario(scenario, tmp_path)
    slug = fileutil.slug(scenario.title)
    assert message == f"scenario saved: artifacts/mud/scenarios/{slug}.json"
    loaded = mud.load_scenario(slug, tmp_path)
    assert loaded is not None
    assert loaded.title == scenario.title
    assert loaded.rooms["dark hall"].locked["north"] == scenario.rooms["dark hall"].locked["north"]


def test_load_scenario_missing_file(tmp_path):
    """Unknown slugs and never-saved files load as None."""
    assert mud.load_scenario("no-such-scenario", tmp_path) is None
    assert mud.load_scenario(None, tmp_path) is None
    assert mud.load_scenario("not a slug!", tmp_path) is None


def test_load_scenario_default_slug_falls_back(tmp_path):
    """The default scenario's slug resolves to the default even without a file."""
    slug = fileutil.slug(mud.default_scenario().title)
    assert mud.load_scenario(slug, tmp_path) == mud.default_scenario()
    assert mud.default_scenario_for_slug(slug) == mud.default_scenario()
    assert mud.default_scenario_for_slug("other-slug") is None


def test_load_scenario_invalid_file_raises_valueerror(tmp_path):
    """A present but invalid file raises ValueError (never KeyError/TypeError)."""
    import json

    directory = tmp_path / "mud" / "scenarios"
    directory.mkdir(parents=True)
    (directory / "broken.json").write_text(json.dumps({"title": "Broken"}))
    with pytest.raises(ValueError):
        mud.load_scenario("broken", tmp_path)


# -- win conditions ------------------------------------------------------------


def test_room_based_win_condition():
    scenario = mud.Scenario(
        title="Reach the Goal",
        premise="Walk to the goal.",
        start_room="start",
        rooms={
            "start": Room(desc="Start.", exits={"north": "goal"}),
            "goal": Room(desc="Goal.", exits={"south": "start"}, is_goal=True),
        },
        win_condition={"room": "goal"},
    )
    game = MudGame(scenario)
    result = game.act_event("go north")
    assert result.finished and result.won
    assert "won" in result.text


# -- multi-actor sessions ------------------------------------------------------


def test_default_game_has_single_organism_actor():
    game = MudGame()
    assert "organism" in game.actors
    assert game.current_actor_name() == "organism"
    assert game.current_actor().kind == "organism"


def test_multi_actor_game_advances_turns_round_robin():
    game = MudGame()
    game.add_actor("alice", kind="user")
    game.add_actor("bob", kind="organism")
    assert game.turn_order == ["organism", "alice", "bob"]
    assert game.current_actor_name() == "organism"
    game.act("go north")  # organism
    assert game.current_actor_name() == "alice"
    game.act("go north")  # alice
    assert game.current_actor_name() == "bob"


def test_actors_have_separate_rooms_and_inventories():
    game = MudGame()
    game.add_actor("alice", kind="user")
    game.act("go north")  # organism moves to cave mouth
    assert game.actors["organism"].room == "cave mouth"
    assert game.actors["alice"].room == "clearing"
    game.act("go north")  # alice moves to cave mouth
    game.act("take torch", actor_name="alice")
    assert "torch" in game.actors["alice"].inventory
    assert "torch" not in game.actors["organism"].inventory


def test_items_removed_from_room_are_unavailable_to_other_actors():
    game = MudGame()
    game.add_actor("alice", kind="user")
    game.act("go north")  # organism moves to cave mouth
    game.act("go north")  # alice moves to cave mouth
    game.act("take torch")  # organism takes torch
    result = game.act_event("take torch", actor_name="alice")
    assert "no torch" in result.text.lower()


def test_multi_actor_command_log_records_actor_name():
    game = MudGame()
    game.add_actor("alice", kind="user")
    game.act("go north")  # organism
    game.act("go north")  # alice
    log = game.session.command_log
    assert log[0] == ("organism", "go north", 1)
    assert log[1] == ("alice", "go north", 2)


def test_session_migration_from_single_actor_save():
    """Old saves have no actors dict; loading should create a default organism actor."""
    old = {
        "scenario_id": "amulet-of-vatox",
        "scenario_title": "The Amulet of Vatox",
        "premise": "A mossy clearing...",
        "visited": ["clearing"],
        "known_exits": {"clearing": ["north"]},
        "plot_beats": [],
        "inventory_log": [],
        "command_log": [["organism", "go north", 1]],
        "outcome": None,
    }
    session = mud.MudSession.from_json(old)
    assert "organism" in session.actors
    assert session.actors["organism"].room == "cave mouth"


def test_multi_actor_session_serialization_roundtrip():
    game = MudGame()
    game.add_actor("alice", kind="user")
    game.act("go north")
    game.act("go north")
    data = game.session.to_json()
    restored = mud.MudSession.from_json(data)
    assert "organism" in restored.actors
    assert "alice" in restored.actors
    assert restored.turn_order == ["organism", "alice"]


def test_choose_action_org_path_uses_mud_timeout(monkeypatch):
    """The organism voice path must carry the same per-decision timeout as
    the small-model fallback, or a wedged backend parks the game loop."""
    captured = {}

    def fake_decide(org, message, **kwargs):
        captured.update(kwargs)
        return "go north"

    monkeypatch.setattr(mud.voice, "mud_decide", fake_decide)
    game = MudGame()
    choice = mud.choose_action(game, org=_org())
    assert captured["timeout"] == mud._mud_timeout()
    assert choice.command == "go north"


def test_command_log_is_capped():
    game = MudGame()
    for _ in range(mud.COMMAND_LOG_CAP + 25):
        game.act_event("look")
    assert len(game.session.command_log) == mud.COMMAND_LOG_CAP
