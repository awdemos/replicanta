"""Spoken voice (speech.py): the piper TTS path is optional and contained —
disabled by default, no-ops without a model, serializes utterances on one
daemon thread, and swallows synthesis/playback failures so speech can
never take the organism down. Piper and soundcard are never imported in
these tests: _speak is patched out."""

import hashlib
import json
import sys
import threading
import time
from pathlib import Path

import numpy as np

from replicanta import speech


def test_speech_disabled_by_default(monkeypatch):
    called = []
    monkeypatch.setattr(speech, "_speak", lambda text: called.append(text))
    monkeypatch.setattr(speech, "available", lambda: True)
    speech.say("hello")
    assert called == []
    assert speech._queue.empty()


# -- readiness: model file + runtime packages ---------------------------------


def test_ready_false_without_model(tmp_path, monkeypatch):
    monkeypatch.setattr(speech, "model_path", lambda: tmp_path / "nope.onnx")
    assert speech.ready() is False


def test_ready_false_when_voice_packages_missing(tmp_path, monkeypatch):
    (tmp_path / "en_US-lessac-medium.onnx").write_text("fake")
    monkeypatch.setattr(speech, "model_path", lambda: tmp_path / "en_US-lessac-medium.onnx")
    real_find_spec = speech.importlib.util.find_spec
    monkeypatch.setattr(
        speech.importlib.util,
        "find_spec",
        lambda name: None if name == "piper" else real_find_spec(name),
    )
    assert speech.ready() is False


def test_ready_true_with_model_and_packages(tmp_path, monkeypatch):
    (tmp_path / "en_US-lessac-medium.onnx").write_text("fake")
    monkeypatch.setattr(speech, "model_path", lambda: tmp_path / "en_US-lessac-medium.onnx")
    real_find_spec = speech.importlib.util.find_spec
    monkeypatch.setattr(
        speech.importlib.util,
        "find_spec",
        lambda name: object() if name in ("piper", "soundcard") else real_find_spec(name),
    )
    assert speech.ready() is True


def test_speech_noop_without_model(monkeypatch):
    called = []
    monkeypatch.setattr(speech, "_speak", lambda text: called.append(text))
    monkeypatch.setattr(speech, "available", lambda: False)
    speech.set_enabled(True)
    speech.say("hello")
    assert called == []
    assert speech._queue.empty()


def test_speech_speaks_when_enabled(monkeypatch):
    done = threading.Event()
    said = []

    def fake_speak(text):
        said.append(text)
        if len(said) == 2:
            done.set()

    monkeypatch.setattr(speech, "_speak", fake_speak)
    monkeypatch.setattr(speech, "available", lambda: True)
    speech.set_enabled(True)
    speech.say("first utterance")
    speech.say("second utterance")
    assert done.wait(2.0)
    # one thread, queued in order — utterances never overlap
    assert said == ["first utterance", "second utterance"]


def test_speech_failures_are_contained(monkeypatch):
    done = threading.Event()
    said = []

    def flaky_speak(text):
        if text == "boom":
            raise RuntimeError("piper exploded")
        said.append(text)
        done.set()

    monkeypatch.setattr(speech, "_speak", flaky_speak)
    monkeypatch.setattr(speech, "available", lambda: True)
    speech.set_enabled(True)
    speech.say("boom")
    speech.say("still alive")
    assert done.wait(2.0)
    assert said == ["still alive"]  # failure didn't kill the worker


def test_speech_ignores_empty_text(monkeypatch):
    called = []
    monkeypatch.setattr(speech, "_speak", lambda text: called.append(text))
    monkeypatch.setattr(speech, "available", lambda: True)
    speech.set_enabled(True)
    speech.say("")
    speech.say(None)
    assert called == []
    assert speech._queue.empty()


def test_say_concurrent_calls_start_one_worker(monkeypatch):
    """say() checks and starts the drain worker under a lock: racing callers
    must not each spawn a worker for the same queue. The patched start()
    stalls so the second caller hits the check while the first worker is
    still mid-start (is_alive() False) — without the lock it would double."""
    monkeypatch.setattr(speech, "_speak", lambda _text: None)
    monkeypatch.setattr(speech, "available", lambda: True)
    speech.set_enabled(True)
    speech._worker = None  # a previous test's drain thread can still be in its 30s exit wait
    real_thread = threading.Thread
    created = []
    gate = threading.Event()

    class SlowStartThread(real_thread):
        def start(self):
            gate.wait(2.0)  # widen the check-and-start race window
            return real_thread.start(self)

    def factory(*args, **kwargs):
        t = SlowStartThread(*args, **kwargs)
        created.append(t)
        return t

    monkeypatch.setattr(speech.threading, "Thread", factory)
    racers = [real_thread(target=lambda i=i: speech.say(f"utterance {i}")) for i in range(4)]
    for t in racers:
        t.start()
    gate.set()
    for t in racers:
        t.join(5)
    workers = [t for t in created if t.name == "speech"]
    assert len(workers) == 1


def test_trim_for_speech_keeps_short_text_intact():
    text = "Hello, this is short."
    assert speech._trim_for_speech(text) == text


def test_trim_for_speech_ends_at_sentence_boundary():
    text = "First sentence. Second sentence. Third sentence."
    # force a cap by repeating until over the limit
    long_text = " ".join([text] * 20)
    trimmed = speech._trim_for_speech(long_text)
    assert len(trimmed) <= speech._MAX_SPEECH_CHARS
    # should end cleanly at a sentence boundary, not mid-word
    assert trimmed.endswith((".", "!", "?"))


def test_trim_for_speech_falls_back_to_ellipsis():
    # no sentence boundary in the cap window -> hard truncate with "..."
    text = "a" * speech._MAX_SPEECH_CHARS * 2
    trimmed = speech._trim_for_speech(text)
    assert len(trimmed) <= speech._MAX_SPEECH_CHARS + 3
    assert trimmed.endswith("...")


# -- speakable: console text -> natural spoken prose ---------------------------


def test_speakable_strips_doom_command_lines():
    text = 'The enemy is at distance 11.8.\ndoom.command("w")'
    assert speech.speakable(text) == "The enemy is at distance 11 point 8."


def test_speakable_strips_timestamps_urls_emoji_markup():
    text = "[14:17:15] > look at https://example.com/x 🪰 *bold* `code`"
    assert speech.speakable(text) == "> look at bold code"


def test_speakable_spells_stats_and_arrows():
    assert speech.speakable("hp=100") == "health 100"
    assert speech.speakable("state == idle -> wake") == "state is idle to wake"


def test_speakable_leaves_plain_prose_untouched():
    text = "I was wondering about the nature of minds."
    assert speech.speakable(text) == text


def test_speakable_empty_and_garbage_safe():
    assert speech.speakable("") == ""
    assert speech.speakable('doom.command("w")') == ""


def test_speak_with_timeout_abandons_hung_utterance(monkeypatch):
    started = threading.Event()

    def hung_speak(_text):
        started.set()
        time.sleep(10)

    monkeypatch.setattr(speech, "_speak", hung_speak)
    before = time.time()
    speech._speak_with_timeout("hello", timeout=0.1)
    after = time.time()
    assert started.is_set()
    assert after - before < 1.0  # returned before the 10s sleep finished


def test_speak_adds_preroll_silence(monkeypatch):
    """_speak prepends silence so the audio backend/DAC has time to start
    the stream before speech begins; without it the first word can be
    clipped on some PulseAudio/PipeWire setups."""
    played = []

    class FakeSpeaker:
        def play(self, data, samplerate):
            played.append((np.array(data, copy=True), samplerate))

    fake_soundcard = type(sys)("soundcard")
    fake_soundcard.default_speaker = lambda: FakeSpeaker()
    monkeypatch.setitem(sys.modules, "soundcard", fake_soundcard)

    # _speak also imports piper.config for the prosody config; stub it so
    # the test stays hermetic without the voice extra installed.
    class FakeSynthesisConfig:
        def __init__(self, **kwargs):
            self.kwargs = kwargs

    fake_piper = type(sys)("piper")
    fake_piper_config = type(sys)("piper.config")
    fake_piper_config.SynthesisConfig = FakeSynthesisConfig
    fake_piper.config = fake_piper_config
    monkeypatch.setitem(sys.modules, "piper", fake_piper)
    monkeypatch.setitem(sys.modules, "piper.config", fake_piper_config)

    class FakeVoice:
        def synthesize_wav(self, _text, wav_file, syn_config=None):
            assert syn_config is not None  # prosody config is always passed
            rate = 22050
            duration = 0.2
            frames = int(rate * duration)
            sine = (np.sin(2 * np.pi * 440 * np.arange(frames) / rate) * 32767).astype(np.int16)
            wav_file.setnchannels(1)
            wav_file.setsampwidth(2)
            wav_file.setframerate(rate)
            wav_file.writeframes(sine.tobytes())

    monkeypatch.setattr(speech, "_load_voice", lambda: FakeVoice())

    speech._speak("hello")

    assert len(played) == 1
    data, rate = played[0]
    preroll_frames = int(rate * speech._SPEECH_PREROLL_SECONDS)
    assert data.shape[0] >= preroll_frames + int(rate * 0.1)
    assert np.max(np.abs(data[:preroll_frames])) < 1e-6
    assert np.max(np.abs(data[preroll_frames:])) > 0.1


# -- voice management: list / switch / download ---------------------------


def _fake_voices_dir(tmp_path, monkeypatch, names=("en_US-lessac-medium",)):
    vdir = tmp_path / "voices"
    vdir.mkdir()
    for n in names:
        (vdir / f"{n}.onnx").write_text("fake")
        (vdir / f"{n}.onnx.json").write_text("{}")
    monkeypatch.setattr(speech, "voices_dir", lambda: vdir)
    return vdir


def test_list_voices_scans_voices_dir(tmp_path, monkeypatch):
    _fake_voices_dir(tmp_path, monkeypatch, ("en_US-lessac-medium", "en_GB-alan-low"))
    assert speech.list_voices() == ["en_GB-alan-low", "en_US-lessac-medium"]


def test_list_voices_empty_without_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(speech, "voices_dir", lambda: tmp_path / "nope")
    assert speech.list_voices() == []


def test_set_voice_by_name_filename_and_path(tmp_path, monkeypatch):
    vdir = _fake_voices_dir(tmp_path, monkeypatch, ("en_GB-alan-low",))
    assert speech.set_voice("en_GB-alan-low") == vdir / "en_GB-alan-low.onnx"
    assert speech.voice_name() == "en_GB-alan-low"
    assert speech.set_voice("en_GB-alan-low.onnx") is not None
    assert speech.set_voice(str(vdir / "en_GB-alan-low.onnx")) is not None


def test_set_voice_unknown_keeps_current(tmp_path, monkeypatch):
    _fake_voices_dir(tmp_path, monkeypatch)
    before = speech.model_path()
    assert speech.set_voice("en_GB-nope-low") is None
    assert speech.model_path() == before  # unchanged


def test_set_voice_drops_cached_model(tmp_path, monkeypatch):
    _fake_voices_dir(tmp_path, monkeypatch, ("en_GB-alan-low",))
    speech._voice = object()  # pretend a model is loaded
    speech.set_voice("en_GB-alan-low")
    assert speech._voice is None  # reloads on next speak


def test_set_voice_rejects_path_traversal(tmp_path, monkeypatch):
    """Voice paths must resolve inside voices_dir; arbitrary filesystem paths
    are ignored even when they exist."""
    vdir = _fake_voices_dir(tmp_path, monkeypatch, ("en_GB-alan-low",))
    outside = tmp_path / "evil.onnx"
    outside.write_text("fake")
    before = speech.model_path()
    assert speech.set_voice(str(outside)) is None
    assert speech.set_voice("../evil.onnx") is None
    assert speech.model_path() == before
    # relative names inside voices_dir still work
    assert speech.set_voice("en_GB-alan-low") == vdir / "en_GB-alan-low.onnx"


def test_env_model_path_rejects_outside_voices_dir(tmp_path, monkeypatch):
    vdir = _fake_voices_dir(tmp_path, monkeypatch, ("en_GB-alan-low",))
    outside = tmp_path / "evil.onnx"
    outside.write_text("fake")
    monkeypatch.setenv("REPLICANTA_VOICE_MODEL", str(outside))
    speech.reset()
    assert speech.model_path() == vdir / "en_US-lessac-medium.onnx"


def test_env_model_path_rejects_non_onnx(tmp_path, monkeypatch):
    vdir = _fake_voices_dir(tmp_path, monkeypatch, ("en_GB-alan-low",))
    bad = vdir / "not-a-voice.txt"
    bad.write_text("fake")
    monkeypatch.setenv("REPLICANTA_VOICE_MODEL", str(bad))
    speech.reset()
    assert speech.model_path() == vdir / "en_US-lessac-medium.onnx"


def test_env_model_path_allows_voice_inside_voices_dir(tmp_path, monkeypatch):
    vdir = _fake_voices_dir(tmp_path, monkeypatch, ("en_GB-alan-low",))
    monkeypatch.setenv("REPLICANTA_VOICE_MODEL", str(vdir / "en_GB-alan-low.onnx"))
    speech.reset()
    assert speech.model_path() == vdir / "en_GB-alan-low.onnx"


def test_voice_urls_parses_hf_layout():
    model, config = speech.voice_urls("en_US-lessac-medium")
    assert model == (
        "https://huggingface.co/rhasspy/piper-voices/resolve/v1.0.0/en/en_US/lessac/medium/en_US-lessac-medium.onnx"
    )
    assert config.endswith("en_US-lessac-medium.onnx.json")
    model, _ = speech.voice_urls("en_US-libritts_r-medium")
    assert "/en_US/libritts_r/medium/en_US-libritts_r-medium.onnx" in model


def test_voice_urls_rejects_bad_names():
    assert speech.voice_urls("lessac") is None
    assert speech.voice_urls("../etc/passwd") is None
    assert speech.voice_urls("EN_US-lessac-medium") is None
    # Prefix-valid spec embedding traversal must not reach curl -o.
    assert speech.voice_urls("en_US-x/../../../tmp/evil-low") is None
    assert speech.voice_urls("en_US-x/../evil-low") is None


def test_download_voice_invalid_name_never_calls_curl(monkeypatch):
    def boom(*a, **k):
        raise AssertionError("curl must not run for an invalid name")

    monkeypatch.setattr(speech.subprocess, "run", boom)
    assert speech.download_voice("not a voice") is None


def test_download_voice_success(tmp_path, monkeypatch):
    _fake_voices_dir(tmp_path, monkeypatch, ())
    written = []

    def fake_run(cmd, check, timeout):
        written.append(cmd[cmd.index("-o") + 1])
        Path(written[-1]).write_text("fake")

    monkeypatch.setattr(speech.subprocess, "run", fake_run)
    monkeypatch.setattr(
        speech,
        "_expected_sha256",
        lambda spec: hashlib.sha256(b"fake").hexdigest(),
    )
    model = speech.download_voice("en_GB-alan-low")
    assert model == tmp_path / "voices" / "en_GB-alan-low.onnx"
    assert len(written) == 2  # model + config


def test_download_voice_curl_failure_cleans_up(tmp_path, monkeypatch):
    import subprocess

    vdir = _fake_voices_dir(tmp_path, monkeypatch, ())

    def failing(cmd, check, timeout):
        raise subprocess.CalledProcessError(22, cmd)

    monkeypatch.setattr(speech.subprocess, "run", failing)
    # en_GB-alan-low is pinned, so no metadata lookup precedes the download.
    assert speech.download_voice("en_GB-alan-low") is None
    assert list(vdir.glob("*.onnx")) == []  # no half-downloaded voice


def test_download_voice_hash_mismatch_removes_both_files(tmp_path, monkeypatch):
    """A model whose SHA-256 doesn't match the expected value (pin or repo
    metadata) is deleted along with its config — never kept, never returned."""
    vdir = _fake_voices_dir(tmp_path, monkeypatch, ())

    def fake_run(cmd, check, timeout):
        Path(cmd[cmd.index("-o") + 1]).write_text("tampered")

    monkeypatch.setattr(speech.subprocess, "run", fake_run)
    monkeypatch.setattr(speech, "_expected_sha256", lambda spec: "0" * 64)
    assert speech.download_voice("en_GB-alan-low") is None
    assert list(vdir.glob("*.onnx*")) == []


def test_download_voice_refuses_when_unverifiable(tmp_path, monkeypatch):
    """Without a pin or repo metadata there is no integrity anchor: the
    download is refused before curl runs."""
    _fake_voices_dir(tmp_path, monkeypatch, ())

    def boom(*a, **k):
        raise AssertionError("curl must not run when the hash is unknown")

    monkeypatch.setattr(speech.subprocess, "run", boom)
    monkeypatch.setattr(speech, "_expected_sha256", lambda spec: None)
    assert speech.download_voice("en_GB-alan-low") is None


def test_expected_sha256_prefers_pin_over_metadata(monkeypatch):
    def boom(*a, **k):
        raise AssertionError("metadata lookup must not run for a pinned voice")

    monkeypatch.setattr(speech, "_metadata_sha256", boom)
    assert speech._expected_sha256("en_US-lessac-medium") == speech._PINNED_VOICE_SHA256["en_US-lessac-medium"]


def test_metadata_sha256_reads_lfs_oid(monkeypatch):
    payload = json.dumps(
        [
            {"path": "en/en_GB/alan/low/samples"},
            {
                "path": "en/en_GB/alan/low/en_GB-alan-low.onnx",
                "lfs": {"oid": "abc123"},
            },
            {"path": "en/en_GB/alan/low/en_GB-alan-low.onnx.json"},
        ]
    )

    class Result:
        stdout = payload

    monkeypatch.setattr(speech.subprocess, "run", lambda *a, **k: Result())
    assert speech._metadata_sha256("en_GB-alan-low") == "abc123"


def test_metadata_sha256_failure_returns_none(monkeypatch):
    import subprocess

    def failing(*a, **k):
        raise subprocess.CalledProcessError(22, "curl")

    monkeypatch.setattr(speech.subprocess, "run", failing)
    assert speech._metadata_sha256("en_GB-alan-low") is None


# -- voices directory resolution ---------------------------------------------


def test_voices_dir_prefers_project_root(tmp_path, monkeypatch):
    """After the src-layout migration, voices/ lives at the project root,
    not under src/replicanta/. The module must find the root directory."""
    root = tmp_path / "project"
    src_replicanta = root / "src" / "replicanta"
    src_replicanta.mkdir(parents=True)
    package_voices = src_replicanta / "voices"
    package_voices.mkdir()
    root_voices = root / "voices"
    root_voices.mkdir()

    fake_speech = root / "src" / "replicanta" / "speech.py"
    fake_speech.write_text(Path(speech.__file__).read_text())

    import importlib.util

    spec = importlib.util.spec_from_file_location("fake_speech", fake_speech)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    assert module.voices_dir() == root_voices


def test_voices_dir_falls_back_to_package_dir(tmp_path, monkeypatch):
    """When no project-root voices/ exists, use the package directory."""
    root = tmp_path / "project"
    src_replicanta = root / "src" / "replicanta"
    src_replicanta.mkdir(parents=True)
    package_voices = src_replicanta / "voices"
    package_voices.mkdir()

    fake_speech = root / "src" / "replicanta" / "speech.py"
    fake_speech.write_text(Path(speech.__file__).read_text())

    import importlib.util

    spec = importlib.util.spec_from_file_location("fake_speech2", fake_speech)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    assert module.voices_dir() == package_voices
