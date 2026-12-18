from __future__ import annotations

import io
import json
import logging
import shutil
import threading
import time
import urllib.request
import wave
import zipfile
from collections import deque
from typing import Callable

import numpy as np
import pyaudiowpatch as pyaudio
from vosk import KaldiRecognizer, Model, SetLogLevel

from jarvis.config import MODELS_DIR, VOSK_MODEL_DIR, VOSK_MODEL_URL, settings
from jarvis.state import JarvisState

log = logging.getLogger("jarvis.audio")

TARGET_RATE = 16000
MIC_CHUNK_FRAMES = 1600  # 100 ms at 16 kHz

WAKE_VARIANTS = ("джарвис", "джарвиз", "ярвис", "жарвис", "джарвес")

_pa_lock = threading.Lock()
_pa_instance: pyaudio.PyAudio | None = None


def get_pyaudio() -> pyaudio.PyAudio:
    global _pa_instance
    with _pa_lock:
        if _pa_instance is None:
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
        self.device_name: str = "Поиск WASAPI Loopback..."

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
                pa = get_pyaudio()
                loopback = pa.get_default_wasapi_loopback()
                if not loopback:
                    self.device_name = "Не найдено (WASAPI Loopback)"
                    self._stop_event.wait(5.0)
                    continue

                dev_name = str(loopback.get("name", "WASAPI Loopback"))
                channels = max(1, int(loopback.get("maxInputChannels", 2)))
                src_rate = int(float(loopback.get("defaultSampleRate", 48000)))
                frames_per_buf = max(256, int(src_rate * 0.1))

                def _callback(in_data, frame_count, time_info, status):
                    if self._stop_event.is_set():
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
                    self._stop_event.wait(0.5)

                if not self._stop_event.is_set():
                    raise RuntimeError("WASAPI loopback stream stopped")
            except Exception as exc:
                self.device_name = f"Ожидание аудиовыхода ({exc})"
                if not had_error:
                    log.info("WASAPI loopback временно недоступен (аудиовыход в спящем режиме), жду пробуждения...")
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


def ensure_vosk_model() -> Model | None:
    SetLogLevel(-1)
    if VOSK_MODEL_DIR.exists():
        try:
            return Model(str(VOSK_MODEL_DIR))
        except Exception as exc:
            log.warning("Failed to load existing Vosk model: %s", exc)

    MODELS_DIR.mkdir(parents=True, exist_ok=True)
    zip_path = MODELS_DIR / "vosk-model-small-ru-0.22.zip"
    try:
        log.info("Downloading offline Russian wake-word model (~45 MB)...")
        urllib.request.urlretrieve(VOSK_MODEL_URL, zip_path)
        with zipfile.ZipFile(zip_path, "r") as zf:
            zf.extractall(MODELS_DIR)
        zip_path.unlink(missing_ok=True)
        if VOSK_MODEL_DIR.exists():
            log.info("Russian wake-word model ready.")
            return Model(str(VOSK_MODEL_DIR))
    except Exception as exc:
        log.warning("Could not download Vosk wake-word model (Push-to-Talk still works): %s", exc)
        if zip_path.exists():
            zip_path.unlink(missing_ok=True)
        if VOSK_MODEL_DIR.exists():
            shutil.rmtree(VOSK_MODEL_DIR, ignore_errors=True)
    return None


class MicListener:
    """Listens to the default microphone for Push-to-Talk and offline Russian wake-word."""

    def __init__(
        self,
        state: JarvisState,
        on_utterance: Callable[[bytes, str], None],
        on_interrupt: Callable[[], None],
    ) -> None:
        self._state = state
        self._on_utterance = on_utterance
        self._on_interrupt = on_interrupt
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self.mic_name: str = "Поиск микрофона..."
        self.wake_ready: bool = False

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

    @staticmethod
    def _contains_wake_word(text: str) -> bool:
        if not text:
            return False
        low = text.lower()
        custom = settings.wake_word
        if custom and custom in low:
            return True
        return any(variant in low for variant in WAKE_VARIANTS)

    @staticmethod
    def _strip_wake_words(text: str) -> str:
        out = text.lower()
        custom = settings.wake_word
        if custom:
            out = out.replace(custom, " ")
        for variant in WAKE_VARIANTS:
            out = out.replace(variant, " ")
        return " ".join(out.split()).strip()

    def _run(self) -> None:
        vosk_model = ensure_vosk_model()
        self.wake_ready = vosk_model is not None

        while not self._stop_event.is_set():
            stream = None
            try:
                pa = get_pyaudio()
                dev_info = pa.get_default_input_device_info()
                self.mic_name = str(dev_info.get("name", "Микрофон по умолчанию"))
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

                recognizer = KaldiRecognizer(vosk_model, TARGET_RATE) if vosk_model else None
                pre_roll: deque[bytes] = deque(maxlen=7)

                mode = "idle"
                rec_chunks: list[bytes] = []
                rec_start = 0.0
                last_speech = 0.0
                speech_detected_after_wake = False
                prev_vosk_text = ""
                ambient_rms = 0.008

                log.info("Microphone active: %s (%d Hz)", self.mic_name, src_rate)

                while not self._stop_event.is_set():
                    raw = stream.read(src_frames, exception_on_overflow=False)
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

                    if mode == "idle":
                        pre_roll.append(pcm_16k)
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
                                subtitle="Слушаю вас, сэр...",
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
                                    subtitle="Слушаю вас, сэр...",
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
                                self._dispatch_utterance(pcm_all, "ptt")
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
                                self._dispatch_utterance(pcm_all, "wake")
                            else:
                                self._state.set_hud(status="idle", audio_level=0.0)

            except Exception as exc:
                self.mic_name = f"Ошибка микрофона ({exc})"
                log.warning("Microphone error: %s; retrying in 3s", exc)
                time.sleep(3.0)
            finally:
                if stream is not None:
                    try:
                        stream.stop_stream()
                        stream.close()
                    except Exception:
                        pass

    def _dispatch_utterance(self, pcm_bytes: bytes, source: str) -> None:
        wav_bytes = pcm16_to_wav_bytes(pcm_bytes, TARGET_RATE)
        threading.Thread(
            target=self._on_utterance,
            args=(wav_bytes, source),
            name="jarvis-turn",
            daemon=True,
        ).start()
