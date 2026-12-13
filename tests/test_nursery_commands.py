"""App-level tests for the nursery selection commands: /compare (ranking
table from persisted metrics history, graceful with one organism) and
/breed (explicit-command-only crossover), dispatched exactly as the chat bar
or the ctrl+g key would dispatch them."""

import asyncio

from textual.widgets import RichLog

from replicanta import nursery, nursery_stats
from replicanta.organism import BeliefStore


def _log_lines(app):
    return [str(line.text) for line in app.query_one("#dreams", RichLog).lines]


def _seed_history(root, name, scores, goals_done=0, namespaces=1):
    for i, score in enumerate(scores):
        nursery_stats.append_metrics(
            nursery.organism_dir(root, name),
            {
                "name": name,
                "cycle": i + 1,
                "ts": 1000.0 + i,
                "score": score,
                "goals_done": goals_done,
                "namespaces": namespaces,
                "skills": 0,
                "skill_uses": 0,
            },
        )


def test_compare_ranks_three_organisms(nursery_app):
    app = nursery_app
    seed = app.root / "organism.scl"
    nursery.create(app.root, "second", seed)
    nursery.create(app.root, "third", seed)
    # 'third' grows and completes goals; 'second' is flat; 'default' unmeasured
    _seed_history(app.root, "third", [1.0, 3.0], goals_done=1, namespaces=4)
    _seed_history(app.root, "second", [2.0, 2.0])

    async def check():
        async with app.run_test():
            app.dispatch_command("/compare")
            text = "\n".join(_log_lines(app))
            assert "nursery ranking" in text
            order = [text.index(name) for name in ("third", "second", "default")]
            assert order == sorted(order), f"ranking order wrong:\n{text}"

    asyncio.run(check())


def test_compare_degrades_gracefully_with_one_organism(nursery_app):
    app = nursery_app

    async def check():
        async with app.run_test():
            app.dispatch_command("/compare")
            text = "\n".join(_log_lines(app))
            assert "default" in text  # the lone organism still gets its row
            assert "no metrics history" in text  # …and its absence is stated, not crashed on

    asyncio.run(check())


def test_breed_command_creates_child(nursery_app):
    app = nursery_app
    seed = app.root / "organism.scl"
    nursery.create(app.root, "second", seed)
    second = BeliefStore(nursery.organism_dir(app.root, "second"))
    second.add(("beta", "color", "blue"), 0.7)
    second.save()
    app.org.store.add(("alpha", "color", "red"), 0.9)  # the live parent's contribution

    async def check():
        async with app.run_test():
            app.dispatch_command("/breed default second kid")
            text = "\n".join(_log_lines(app))
            assert "bred kid from default x second" in text
            assert "kid" in nursery.list_organisms(app.root)

    asyncio.run(check())


def test_breed_command_reports_errors(nursery_app):
    app = nursery_app

    async def check():
        async with app.run_test():
            app.dispatch_command("/breed")
            assert any("two parent names" in line for line in _log_lines(app))
            app.dispatch_command("/breed ghost1 ghost2")
            assert any("/breed: no organism" in line for line in _log_lines(app))

    asyncio.run(check())
