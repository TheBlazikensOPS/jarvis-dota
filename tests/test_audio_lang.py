from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from jarvis import audio_io, config, installer, tts


def test_wake_word_per_language() -> None:
    assert audio_io.contains_wake_word("Эй, Джарвис, привет", "ru")
    assert audio_io.contains_wake_word("слушай ярвис", "ru")
    assert not audio_io.contains_wake_word("jarvis", "ru")
    assert audio_io.contains_wake_word("Hey Jarvis what now", "en")
    assert not audio_io.contains_wake_word("джарвис", "en")
    assert not audio_io.contains_wake_word("", "en")


def test_strip_wake_words() -> None:
    assert audio_io.strip_wake_words("Джарвис что купить", "ru") == "что купить"
    assert audio_io.strip_wake_words("jarvis  what to buy", "en") == "what to buy"


def test_custom_wake_word_only_for_matching_script() -> None:
    assert audio_io.contains_wake_word("эй компьютер", "ru", "компьютер")
    assert not audio_io.contains_wake_word("эй компьютер", "en", "компьютер")
    assert audio_io.contains_wake_word("hey friday", "en", "friday")
    assert audio_io.wake_variants("xx", "") == audio_io.WAKE_VARIANTS["ru"]


def test_state_lang_defaults_and_normalizes() -> None:
    assert audio_io.state_lang(SimpleNamespace()) == "ru"
    assert audio_io.state_lang(SimpleNamespace(get_lang=lambda: "EN")) == "en"
    assert audio_io.state_lang(SimpleNamespace(get_lang=lambda: "de")) == "ru"


def test_vosk_model_paths(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(config, "MODELS_DIR", tmp_path)
    assert config.vosk_model_dir("ru") == tmp_path / "vosk-model-small-ru-0.22"
    assert config.vosk_model_dir("en") == tmp_path / "vosk-model-small-en-us-0.15"
    assert audio_io.ensure_vosk_model("en") is None  # never downloads


def test_voice_selection_follows_language() -> None:
    assert tts.resolve_voice_id("piper_dmitri", "ru") == "piper_dmitri"
    assert tts.resolve_voice_id("piper_dmitri", "en") == "piper_ryan"
    assert tts.resolve_voice_id("edge_guy", "ru") == "piper_dmitri"
    assert tts.resolve_voice_id("edge_guy", "en") == "edge_guy"
    assert tts.resolve_voice_id("nonexistent", "en") == "piper_ryan"
    assert tts.resolve_voice_id("piper_ryan", "de") == "piper_dmitri"


def test_presets_complete() -> None:
    ru = ["piper_dmitri", "edge_dmitry", "edge_ultron", "piper_ruslan", "piper_denis", "edge_andrew", "edge_svetlana", "piper_irina"]
    en = ["piper_ryan", "piper_lessac", "piper_alan", "edge_guy", "edge_ryan", "edge_aria"]
    assert tts.voices_for_lang("ru") == ru
    assert tts.voices_for_lang("en") == en
    for vid, preset in tts.VOICE_PRESETS.items():
        assert preset["lang"] in ("ru", "en")
        assert preset["label"]["ru"] and preset["label"]["en"]
        assert (preset["engine"] == "piper") == ("repo_path" in preset)
        assert tts.voice_label(vid, "en")
    assert tts.VOICE_PRESETS["edge_guy"]["voice"] == "en-US-GuyNeural"
    assert tts.VOICE_PRESETS["edge_ryan"]["voice"] == "en-GB-RyanNeural"
    assert tts.VOICE_PRESETS["edge_aria"]["voice"] == "en-US-AriaNeural"
    assert tts.VOICE_PRESETS["piper_alan"]["repo_path"] == "en/en_GB/alan/medium/en_GB-alan-medium"


def test_piper_paths_under_models_dir(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(config, "MODELS_DIR", tmp_path)
    onnx, cfg = installer.piper_voice_paths("piper_ryan")
    assert onnx == tmp_path / "piper" / "en_US-ryan-medium.onnx"
    assert cfg == tmp_path / "piper" / "en_US-ryan-medium.onnx.json"


def test_mic_listener_wake_state_follows_language(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(config, "MODELS_DIR", tmp_path)
    started: list[str] = []
    monkeypatch.setattr(installer, "ensure_models_for_lang", lambda lang, **kw: started.append(lang) or True)
    events: list[tuple[bool, str]] = []
    lang = {"v": "ru"}
    state = SimpleNamespace(get_lang=lambda: lang["v"])
    mic = audio_io.MicListener(state, lambda wav, src: None, lambda: None, lambda ready, lg: events.append((ready, lg)))
    assert not mic.wake_ready and mic._needs_model_refresh()
    assert mic._load_recognizer() is None
    assert started == ["ru"] and not mic.wake_ready and events == []

    mic._set_wake_ready(True, "ru")
    assert mic.wake_ready and events == [(True, "ru")]
    lang["v"] = "en"
    assert mic._needs_model_refresh()
    mic._load_recognizer()
    assert started == ["ru", "en"] and not mic.wake_ready
    assert events[-1] == (False, "en")
    mic._on_models_ready("en", True)
    assert mic._needs_model_refresh()


def test_no_capture_before_lua_sync(monkeypatch):
    from jarvis.state import JarvisState

    state = JarvisState()
    state.update_from_lua({})
    assert not state.lua_session()
    assert not state.enqueue_command({"action": "find_match"})
    monkeypatch.setattr(audio_io, "get_pyaudio", lambda: pytest.fail("opened audio device"))
    mic = audio_io.MicListener(state, lambda *_: None, lambda: None)
    monkeypatch.setattr(mic, "_load_recognizer", lambda: pytest.fail("loaded recognizer"))
    for listener in (mic, audio_io.TeammateAudioBuffer(state)):
        monkeypatch.setattr(listener._stop_event, "wait", lambda seconds: listener.stop())
        listener._run()


def test_mic_closes_and_drops_recording_on_timeout(monkeypatch):
    from jarvis.state import JarvisState

    now = [0.0]
    state = JarvisState(lambda: now[0])
    state.update_from_lua({"in_game": False, "game": {"menu": {}}, "ptt": True})
    mic = audio_io.MicListener(state, lambda *_: pytest.fail("dispatched"), lambda: None)
    closed = []

    def read(*args, **kwargs):
        now[0] += 2
        return bytes(2048)

    stream = SimpleNamespace(read=read, stop_stream=lambda: None, close=lambda: closed.append(True))
    pa = SimpleNamespace(get_default_input_device_info=lambda: {"index": 1}, open=lambda **kw: stream)
    monkeypatch.setattr(audio_io, "get_pyaudio", lambda: pa)
    monkeypatch.setattr(audio_io, "pyaudio", SimpleNamespace(paInt16=8))
    monkeypatch.setattr(mic, "_load_recognizer", lambda: None)
    monkeypatch.setattr(mic._stop_event, "wait", lambda seconds: mic.stop())
    mic._run()
    assert closed == [True] and not state.lua_session()


def test_loopback_closes_and_clears_on_timeout(monkeypatch):
    from jarvis.state import JarvisState

    now = [0.0]
    state = JarvisState(lambda: now[0])
    state.update_from_lua({"in_game": False, "game": {"menu": {}}, "voice_spy_enabled": True})
    listener = audio_io.TeammateAudioBuffer(state)
    closed = []

    def open_stream(**kwargs):
        def start():
            kwargs["stream_callback"](bytes(2048), 1024, None, None)
            assert listener._chunks
            now[0] += 4

        return SimpleNamespace(start_stream=start, is_active=lambda: True, stop_stream=lambda: None,
                               close=lambda: closed.append(True))

    pa = SimpleNamespace(get_default_wasapi_loopback=lambda: {"index": 1, "maxInputChannels": 1,
                         "defaultSampleRate": 16000}, open=open_stream)
    monkeypatch.setattr(audio_io, "get_pyaudio", lambda: pa)
    monkeypatch.setattr(audio_io, "pyaudio", SimpleNamespace(paInt16=8, paContinue=0))
    monkeypatch.setattr(listener._stop_event, "wait", lambda seconds: listener.stop())
    listener._run()
    assert closed == [True] and not listener._chunks


def test_local_wav_decoder(monkeypatch):
    from jarvis.state import JarvisState

    mic = audio_io.MicListener(JarvisState(), lambda *_: None, lambda: None)
    mic._model, mic._model_lang = object(), "ru"
    decoder = SimpleNamespace(AcceptWaveform=lambda raw: False, FinalResult=lambda: '{"text":"джарвис найди игру"}')
    monkeypatch.setattr(audio_io, "KaldiRecognizer", lambda *a: decoder)
    wav = audio_io.pcm16_to_wav_bytes(bytes(16000), 16000)
    assert mic.transcribe_local(wav, "ru") == "найди игру"
    assert not mic.transcribe_local(wav, "en")
