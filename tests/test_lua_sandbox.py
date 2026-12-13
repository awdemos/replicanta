"""Direct unit tests for the Lua sandbox allow-list (audit H3).

test_hooks.py covers escape paths end-to-end; these pin the allow-list and
block-list themselves, so a regression that re-adds a dangerous global (or
drops an allowed one) fails CI immediately instead of hiding behind the
integration tests."""

import pytest
from lupa import LuaError

from replicanta.lua_sandbox import _ALLOWED_LUA_GLOBALS, _BLOCKED_GLOBALS, build_runtime


def test_allow_list_excludes_dangerous_globals():
    for name in ("os", "io", "load", "loadfile", "require", "dofile", "package", "debug", "python"):
        assert name not in _ALLOWED_LUA_GLOBALS, f"{name} must never be allow-listed"


def test_blocked_globals_are_nil_in_runtime():
    lua = build_runtime()
    globals_ = lua.globals()
    for name in _BLOCKED_GLOBALS:
        assert globals_[name] is None, f"{name} reachable in the sandbox"


def test_allow_listed_globals_survive_build():
    lua = build_runtime()
    globals_ = lua.globals()
    for name in _ALLOWED_LUA_GLOBALS:
        assert globals_[name] is not None, f"{name} missing from the sandbox"


def test_no_globals_leak_beside_the_allow_list():
    """Everything the runtime starts with is either allow-listed or nil —
    catches lupa/Python internals leaking in under a new name."""
    lua = build_runtime()
    globals_ = lua.globals()
    # .keys() not bare iteration: lupa LuaTable iteration semantics differ
    leaked = [
        key
        for key in globals_.keys()  # noqa: SIM118 — lupa LuaTable: bare iteration differs
        if key not in _ALLOWED_LUA_GLOBALS and globals_[key] is not None
    ]
    assert leaked == []


def test_io_usage_fails_at_runtime():
    lua = build_runtime()
    with pytest.raises(LuaError):
        lua.execute("io.open('/etc/passwd')")
    with pytest.raises(LuaError):
        lua.execute("require('os')")


def test_injected_python_objects_hide_private_and_dunder_attributes():
    """The attribute handler closes the __class__/__globals__ escape: public
    attributes pass through, underscore-prefixed ones raise."""

    class Thing:
        public = 1

        def __init__(self):
            self._hidden = 2

    lua = build_runtime()
    lua.globals()["obj"] = Thing()
    assert lua.eval("obj.public") == 1
    with pytest.raises(AttributeError):
        lua.eval("obj.__class__")
    with pytest.raises(AttributeError):
        lua.eval("obj._hidden")
