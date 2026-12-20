from __future__ import annotations

import io
import json
import logging
import os
import re
import threading
import time
import wave
from collections import deque
from collections.abc import Callable
from typing import Any

import numpy as np

from jarvis.i18n import tr
from jarvis import config, installer
from jarvis.config import normalize_lang, settings
from jarvis.state import JarvisState

try:  # heavy native libs are absent on Linux/CI
    import pyaudiowpatch as pyaudio
except ImportError:  # pragma: no cover
    pyaudio = None  # type: ignore[assignment]
try:
    from vosk import KaldiRecognizer, Model, SetLogLevel
except ImportError:  # pragma: no cover
    KaldiRecognizer = Model = SetLogLevel = None  # type: ignore[assignment,misc]

log = logging.getLogger("jarvis.audio")

TARGET_RATE = 16000
MIC_CHUNK_FRAMES = 1600  # 100 ms at 16 kHz

WAKE_VARIANTS: dict[str, tuple[str, ...]] = {
    "ru": ("джарвис", "джарвиз", "ярвис", "жарвис", "джарвес"),
    "en": ("jarvis", "jarviz", "jarvice", "jarves", "jarvas"),
}

_pa_lock = threading.Lock()
_pa_instance: Any = None


def state_lang(state: object) -> str:
    """Current UI/voice language of the state (lead adds state.get_lang); defaults to ru."""
    getter = getattr(state, "get_lang", None)
    return normalize_lang(getter() if callable(getter) else config.DEFAULT_LANG)


def wake_variants(lang: str, custom: str = "") -> tuple[str, ...]:
    """Wake phrases for lang; a custom WAKE_WORD joins the list when its script matches the language."""
    lang = normalize_lang(lang)
    variants = WAKE_VARIANTS[lang]
    custom = custom.strip().lower()
    if custom and bool(re.search("[а-яё]", custom)) == (lang == "ru"):
        variants = (custom, *variants)
    return variants


def wake_regex(lang: str, custom: str = "") -> re.Pattern[str]:
    return re.compile("|".join(re.escape(v) for v in wake_variants(lang, custom)))


def contains_wake_word(text: str, lang: str, custom: str = "") -> bool:
    return bool(text) and wake_regex(lang, custom).search(text.lower()) is not None


def strip_wake_words(text: str, lang: str, custom: str = "") -> str:
    return " ".join(wake_regex(lang, custom).sub(" ", text.lower()).split())


def get_pyaudio() -> Any:
    global _pa_instance
    with _pa_lock:
        if _pa_instance is None:
            if pyaudio is None:
                raise RuntimeError("PyAudioWPatch is not available on this platform")
            _pa_instance = pyaudio.PyAudio()
        return _pa_instance


def pcm16_to_wav_bytes(pcm_bytes: bytes, sample_rate: int = TARGET_RATE) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm_bytes)
    return buf.getvalue()


def _resample_to_16k_mono(data: np.ndarray, src_rate: int, channels: int) -> np.ndarray:
    if channels > 1:
        data = data.reshape(-1, channels).mean(axis=1)
    if src_rate == TARGET_RATE or data.size == 0:
        return np.clip(data, -32768, 32767).astype(np.int16)

    duration = data.shape[0] / float(src_rate)
    target_len = max(1, int(round(duration * TARGET_RATE)))
    x_old = np.linspace(0.0, 1.0, num=data.shape[0], endpoint=False)
    x_new = np.linspace(0.0, 1.0, num=target_len, endpoint=False)
    resampled = np.interp(x_new, x_old, data)
    return np.clip(resampled, -32768, 32767).astype(np.int16)


class TeammateAudioBuffer:
    """Rolling WASAPI Loopback ring buffer capturing Dota 2 audio excluding Jarvis TTS."""

    def __init__(self, state: JarvisState) -> None:
        self._state = state
        self._loopback_seconds = settings.loopback_seconds
        self._max_chunks = max(40, self._loopback_seconds * 40)
        self._chunks: deque[tuple[float, np.ndarray]] = deque(maxlen=self._max_chunks)
        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self.device_name: str = tr("audio_search", state_lang(state))

    def start(self) -> None:
        self._stop_event.clear()
        self._thread = threading.Thread(
            target=self._run,
            name="jarvis-loopback",
            daemon=True,
        )
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()

    def extract_recent_speech_wav(self, max_seconds: float = 16.0) -> bytes | None:
        cutoff = time.monotonic() - min(float(self._loopback_seconds), max_seconds)
        with self._lock:
            items = [chunk for ts, chunk in self._chunks if ts >= cutoff]

        if not items:
            return None

        audio = np.concatenate(items)
        if audio.size < TARGET_RATE // 2:
            return None

        float_audio = audio.astype(np.float32) / 32768.0
        overall_rms = float(np.sqrt(np.mean(float_audio * float_audio)))
        if overall_rms < 0.0025:
            return None

        block_size = 1600
        n_blocks = audio.size // block_size
        active_indices: list[int] = []
        for idx in range(n_blocks):
            seg = float_audio[idx * block_size : (idx + 1) * block_size]
            if float(np.sqrt(np.mean(seg * seg))) >= 0.0045:
                active_indices.append(idx)

        if not active_indices:
            return None

        start_block = max(0, active_indices[0] - 3)
        end_block = min(n_blocks, active_indices[-1] + 4)
        trimmed = audio[start_block * block_size : end_block * block_size]
        if trimmed.size < TARGET_RATE // 3:
            return None

        return pcm16_to_wav_bytes(trimmed.tobytes(), TARGET_RATE)

    def _run(self) -> None:
        had_error = False
        while not self._stop_event.is_set():
            stream = None
            try:
                session = self._state.lua_session()
                if not session or not self._state.get_flags()[2]:
                    self._stop_event.wait(0.2)
                    continue
                pa = get_pyaudio()
                loopback = pa.get_default_wasapi_loopback()
                if not loopback:
                    self.device_name = tr("audio_missing", state_lang(self._state))
                    self._stop_event.wait(5.0)
                    continue

                dev_name = str(loopback.get("name", "WASAPI Loopback"))
                channels = max(1, int(loopback.get("maxInputChannels", 2)))
                src_rate = int(float(loopback.get("defaultSampleRate", 48000)))
                frames_per_buf = max(256, int(src_rate * 0.1))

                def _callback(in_data, frame_count, time_info, status):
                    if self._stop_event.is_set() or self._state.lua_session() != session:
                        return (None, pyaudio.paComplete)
                    _, _, spy_on = self._state.get_flags()
                    if not spy_on or self._state.is_tts_muted_window() or not in_data:
                        return (None, pyaudio.paContinue)
                    arr = np.frombuffer(in_data, dtype=np.int16).astype(np.float32)
                    mono_16k = _resample_to_16k_mono(arr, src_rate, channels)
                    if mono_16k.size:
                        with self._lock:
                            self._chunks.append((time.monotonic(), mono_16k))
                    return (None, pyaudio.paContinue)

                stream = pa.open(
                    format=pyaudio.paInt16,
                    channels=channels,
                    rate=src_rate,
                    input=True,
                    input_device_index=int(loopback["index"]),
                    frames_per_buffer=frames_per_buf,
                    stream_callback=_callback,
                )
                stream.start_stream()

                self.device_name = dev_name
                if had_error or self.device_name:
                    log.info("WASAPI loopback active: %s (%d Hz, %d ch)", dev_name, src_rate, channels)
                had_error = False

                while not self._stop_event.is_set() and stream.is_active():
                    if self._state.lua_session() != session or not self._state.get_flags()[2]:
                        break
                    self._stop_event.wait(0.2)

                if not self._stop_event.is_set() and self._state.lua_session() == session and self._state.get_flags()[2]:
                    raise RuntimeError("WASAPI loopback stream stopped")
            except Exception as exc:
                self.device_name = tr("audio_wait", state_lang(self._state))
                if not had_error:
                    log.info(self.device_name)
                    had_error = True
                self._stop_event.wait(5.0)
            finally:
                if stream is not None:
                    try:
                        stream.stop_stream()
                    except Exception:
                        pass
                    try:
                        stream.close()
                    except Exception:
                        pass
                    with self._lock:
                        self._chunks.clear()


def _vosk_path(lang: str) -> str:
    path = str(config.vosk_model_dir(lang))
    if os.name == "nt" and not path.isascii():
        # Some Windows Vosk builds use narrow paths. Never change process cwd.
        try:
            relative = os.path.relpath(path)
            if relative.isascii():
                return relative
        except ValueError:
            pass
        import ctypes
        buf = ctypes.create_unicode_buffer(32768)
        size = ctypes.windll.kernel32.GetShortPathNameW(path, buf, len(buf))
        if 0 < size < len(buf) and buf.value.isascii():
            return buf.value
    return path


def ensure_vosk_model(lang: str) -> Any | None:
    """Load the Vosk model of lang if it is already on disk. Downloading is installer's job."""
    if Model is None or not installer.vosk_ready(lang):
        return None
    SetLogLevel(-1)
    try:
        return Model(_vosk_path(lang))
    except Exception as exc:
        log.warning("Failed to load Vosk model (%s): %s", lang, exc)
        return None


class MicListener:
    """Listens to the default microphone for Push-to-Talk and the offline wake word of the current language."""

    def __init__(
        self,
        state: JarvisState,
        on_utterance: Callable[[bytes, str], None],
        on_interrupt: Callable[[], None],
        on_wake_state_changed: Callable[[bool, str], None] | None = None,
    ) -> None:
        self._state = state
        self._on_utterance = on_utterance
        self._on_interrupt = on_interrupt
        self._on_wake_state_changed = on_wake_state_changed
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._model: Any | None = None
        self._model_lang = ""
        self._fetching_lang = ""
        self._reload = threading.Event()
        self._wake_ready = False
        self._listen_pending = 0.0
        self._listen_until = 0.0
        self.mic_name: str = tr('audio_io_mic_search', state_lang(state))

    def open_listen_window(self, seconds: float) -> None:
        """Listen for one phrase without the wake word; counted from the end of the current speech."""
        self._listen_pending = max(0.0, float(seconds))

    @property
    def wake_ready(self) -> bool:
        """True when the wake-word model for the current language is loaded (else only Push-to-Talk works)."""
        return self._wake_ready

    def start(self) -> None:
        self._stop_event.clear()
        self._thread = threading.Thread(
            target=self._run,
            name="jarvis-mic",
            daemon=True,
        )
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()

    def _set_wake_ready(self, ready: bool, lang: str) -> None:
        changed = ready != self._wake_ready
        self._wake_ready = ready
        if changed and self._on_wake_state_changed is not None:
            try:
                self._on_wake_state_changed(ready, lang)
            except Exception:
                log.exception("on_wake_state_changed failed")

    def _on_models_ready(self, lang: str, ok: bool) -> None:
        self._fetching_lang = ""
        if ok:
            self._reload.set()

    def _needs_model_refresh(self) -> bool:
        return self._reload.is_set() or state_lang(self._state) != self._model_lang

    def _load_recognizer(self) -> Any | None:
        """(Re)load the model for the current language; fetch it in background if missing."""
        lang = state_lang(self._state)
        self._reload.clear()
        self._model_lang = lang
        self._model = ensure_vosk_model(lang)
        if self._model is None and self._fetching_lang != lang and installer.ensure_models_for_lang(
            lang, background=True, on_ready=self._on_models_ready
        ):
            self._fetching_lang = lang
        self._set_wake_ready(self._model is not None, lang)
        return KaldiRecognizer(self._model, TARGET_RATE) if self._model is not None else None

    def transcribe_local(self, wav_bytes: bytes, lang: str) -> str:
        model = self._model
        if model is None or lang != self._model_lang or KaldiRecognizer is None:
            return ""
        try:
            with wave.open(io.BytesIO(wav_bytes), "rb") as wav:
                if wav.getnchannels() != 1 or wav.getsampwidth() != 2 or wav.getframerate() != TARGET_RATE:
                    return ""
                decoder = KaldiRecognizer(model, TARGET_RATE)
                parts = []
                while data := wav.readframes(4000):
                    if decoder.AcceptWaveform(data):
                        parts.append(json.loads(decoder.Result()).get("text", ""))
                parts.append(json.loads(decoder.FinalResult()).get("text", ""))
                return self._strip_wake_words(" ".join(parts).strip())
        except (ValueError, RuntimeError, EOFError, wave.Error):
            return ""

    def _contains_wake_word(self, text: str) -> bool:
        return contains_wake_word(text, state_lang(self._state), settings.wake_word)

    def _strip_wake_words(self, text: str) -> str:
        return strip_wake_words(text, state_lang(self._state), settings.wake_word)

    def _run(self) -> None:
        while not self._stop_event.is_set():
            session = self._state.lua_session()
            if not session:
                self._stop_event.wait(0.2)
                continue
            stream = None
            try:
                recognizer = self._load_recognizer()
                if self._state.lua_session() != session:
                    continue
                pa = get_pyaudio()
                dev_info = pa.get_default_input_device_info()
                self.mic_name = str(dev_info.get("name", tr('audio_io_mic_default', state_lang(self._state))))
                dev_index = int(dev_info["index"])

                src_rate = TARGET_RATE
                try:
                    stream = pa.open(
                        format=pyaudio.paInt16,
                        channels=1,
                        rate=TARGET_RATE,
                        input=True,
                        input_device_index=dev_index,
                        frames_per_buffer=MIC_CHUNK_FRAMES,
                    )
                    src_frames = MIC_CHUNK_FRAMES
                except Exception:
                    src_rate = int(float(dev_info.get("defaultSampleRate", 48000)))
                    src_frames = max(256, int(src_rate * 0.1))
                    stream = pa.open(
                        format=pyaudio.paInt16,
                        channels=1,
                        rate=src_rate,
                        input=True,
                        input_device_index=dev_index,
                        frames_per_buffer=src_frames,
                    )

                pre_roll: deque[bytes] = deque(maxlen=7)

                mode = "idle"
                rec_chunks: list[bytes] = []
                rec_start = 0.0
                last_speech = 0.0
                speech_detected_after_wake = False
                prev_vosk_text = ""
                ambient_rms = 0.008

                log.info("Microphone active: %s (%d Hz)", self.mic_name, src_rate)

                while not self._stop_event.is_set() and self._state.lua_session() == session:
                    if self._needs_model_refresh():
                        recognizer = self._load_recognizer()
                    raw = stream.read(src_frames, exception_on_overflow=False)
                    if self._state.lua_session() != session:
                        break
                    if src_rate != TARGET_RATE:
                        arr = np.frombuffer(raw, dtype=np.int16).astype(np.float32)
                        pcm_16k = _resample_to_16k_mono(arr, src_rate, 1).tobytes()
                    else:
                        pcm_16k = raw

                    samples = np.frombuffer(pcm_16k, dtype=np.int16).astype(np.float32) / 32768.0
                    rms = float(np.sqrt(np.mean(samples * samples))) if samples.size else 0.0
                    mic_level = min(1.0, rms * 8.0)

                    ptt, wake_on, _ = self._state.get_flags()
                    now = time.time()

                    if self._listen_pending > 0 and not self._state.is_tts_muted_window():
                        self._listen_until = now + self._listen_pending
                        self._listen_pending = 0.0

                    if mode == "idle":
                        pre_roll.append(pcm_16k)
                        if self._listen_until > now and rms > max(0.02, ambient_rms * 2.5):
                            self._listen_until = 0.0
                            self._on_interrupt()
                            mode = "wake"
                            rec_chunks = list(pre_roll)
                            rec_chunks.append(pcm_16k)
                            rec_start = now
                            last_speech = now
                            speech_detected_after_wake = True
                            prev_vosk_text = ""
                            self._state.set_hud(
                                status="listening",
                                title="J.A.R.V.I.S.",
                                subtitle=tr('audio_io_listening', state_lang(self._state)),
                                audio_level=mic_level,
                            )
                            continue
                        if rms < 0.06:
                            ambient_rms = ambient_rms * 0.96 + rms * 0.04
                        if ptt:
                            self._on_interrupt()
                            mode = "ptt"
                            rec_chunks = list(pre_roll)[-2:]
                            rec_chunks.append(pcm_16k)
                            rec_start = now
                            self._state.set_hud(
                                status="listening",
                                title="J.A.R.V.I.S.",
                                subtitle=tr('audio_io_listening', state_lang(self._state)),
                                audio_level=mic_level,
                            )
                            continue

                        if wake_on and recognizer is not None and not self._state.is_tts_muted_window():
                            if recognizer.AcceptWaveform(pcm_16k):
                                res_text = json.loads(recognizer.Result()).get("text", "")
                            else:
                                res_text = json.loads(recognizer.PartialResult()).get("partial", "")

                            if self._contains_wake_word(res_text):
                                recognizer.Reset()
                                self._on_interrupt()
                                mode = "wake"
                                rec_chunks = list(pre_roll)
                                rec_chunks.append(pcm_16k)
                                rec_start = now
                                last_speech = now
                                speech_detected_after_wake = False
                                prev_vosk_text = ""
                                self._state.set_hud(
                                    status="listening",
                                    title="J.A.R.V.I.S.",
                                    subtitle=tr('audio_io_listening', state_lang(self._state)),
                                    audio_level=mic_level,
                                )
                                continue

                    elif mode == "ptt":
                        rec_chunks.append(pcm_16k)
                        self._state.set_audio_level(mic_level)
                        if not ptt or (now - rec_start) >= 20.0:
                            pcm_all = b"".join(rec_chunks)
                            rec_chunks.clear()
                            mode = "idle"
                            if recognizer is not None:
                                recognizer.Reset()
                            if len(pcm_all) >= TARGET_RATE * 2 * 0.35:
                                self._dispatch_utterance(pcm_all, "ptt", session)
                            else:
                                self._state.set_hud(status="idle", audio_level=0.0)

                    elif mode == "wake":
                        if ptt:
                            mode = "ptt"
                            rec_chunks.append(pcm_16k)
                            continue

                        rec_chunks.append(pcm_16k)
                        self._state.set_audio_level(mic_level)

                        speech_thresh = max(0.013, min(0.050, ambient_rms * 2.1))
                        if rms >= speech_thresh and (now - rec_start) > 0.25:
                            last_speech = now
                            speech_detected_after_wake = True

                        if recognizer is not None:
                            accepted = recognizer.AcceptWaveform(pcm_16k)
                            if accepted:
                                seg_text = json.loads(recognizer.Result()).get("text", "")
                                extra_words = self._strip_wake_words(seg_text)
                                if extra_words:
                                    last_speech = now
                                    speech_detected_after_wake = True
                                    prev_vosk_text = ""
                            else:
                                part_text = json.loads(recognizer.PartialResult()).get("partial", "")
                                extra_words = self._strip_wake_words(part_text)
                                if extra_words and extra_words != prev_vosk_text:
                                    prev_vosk_text = extra_words
                                    last_speech = now
                                    speech_detected_after_wake = True

                        post_speech_pause = self._state.get_wake_silence_sec()
                        silence_limit = (
                            post_speech_pause
                            if speech_detected_after_wake
                            else max(2.5, post_speech_pause + 1.1)
                        )
                        if (now - last_speech) >= silence_limit or (now - rec_start) >= 16.0:
                            pcm_all = b"".join(rec_chunks)
                            rec_chunks.clear()
                            mode = "idle"
                            if recognizer is not None:
                                recognizer.Reset()
                            if len(pcm_all) >= TARGET_RATE * 2 * 0.55:
                                self._dispatch_utterance(pcm_all, "wake", session)
                            else:
                                self._state.set_hud(status="idle", audio_level=0.0)

            except Exception as exc:
                self.mic_name = f"{tr('audio_io_mic_error', state_lang(self._state))} ({exc})"
                log.warning("Microphone error: %s; retrying in 3s", exc)
                time.sleep(3.0)
            finally:
                self._listen_pending = self._listen_until = 0.0
                if stream is not None:
                    try:
                        stream.stop_stream()
                        stream.close()
                    except Exception:
                        pass

    def _dispatch_utterance(self, pcm_bytes: bytes, source: str, session: int) -> None:
        def deliver() -> None:
            if self._state.lua_session() == session:
                self._on_utterance(wav_bytes, source)

        wav_bytes = pcm16_to_wav_bytes(pcm_bytes, TARGET_RATE)
        threading.Thread(
            target=deliver,
            name="jarvis-turn",
            daemon=True,
        ).start()
