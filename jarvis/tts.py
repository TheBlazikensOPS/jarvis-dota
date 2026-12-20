from __future__ import annotations

import asyncio
import concurrent.futures
import logging
import re
import socket
import threading
import time
from typing import Any

import numpy as np

from jarvis.i18n import tr
from jarvis import config, installer
from jarvis.audio_io import get_pyaudio, state_lang
from jarvis.state import JarvisState

try:  # heavy libs are absent on Linux/CI
    import aiohttp
    import edge_tts
    import miniaudio
    import pyaudiowpatch as pyaudio
    from piper_tts.config import SynthesisConfig
    from piper_tts.voice import PiperVoice
except ImportError:  # pragma: no cover
    aiohttp = edge_tts = miniaudio = pyaudio = SynthesisConfig = PiperVoice = None  # type: ignore[assignment,misc]

log = logging.getLogger("jarvis.tts")

EDGE_SAMPLE_RATE = 24000
CHUNK_FRAMES = 1024

DEFAULT_VOICE: dict[str, str] = {"ru": "piper_dmitri", "en": "piper_ryan"}


def _piper(lang: str, ru: str, en: str, repo_path: str) -> dict[str, Any]:
    return {"engine": "piper", "lang": lang, "label": {"ru": ru, "en": en}, "repo_path": repo_path}


def _edge(lang: str, ru: str, en: str, voice: str, pitch: int = 0) -> dict[str, Any]:
    return {"engine": "edge", "lang": lang, "label": {"ru": ru, "en": en}, "voice": voice, "pitch_offset": pitch}


VOICE_PRESETS: dict[str, dict[str, Any]] = {
    "piper_dmitri": _piper("ru", "Дмитрий Турбо", "Dmitri Turbo", "ru/ru_RU/dmitri/medium/ru_RU-dmitri-medium"),
    "edge_dmitry": _edge("ru", "Дмитрий Neural", "Dmitry Neural", "ru-RU-DmitryNeural"),
    "edge_ultron": _edge("ru", "Дмитрий Альтрон", "Dmitry Ultron", "ru-RU-DmitryNeural", -8),
    "piper_ruslan": _piper("ru", "Руслан Турбо", "Ruslan Turbo", "ru/ru_RU/ruslan/medium/ru_RU-ruslan-medium"),
    "piper_denis": _piper("ru", "Денис Турбо", "Denis Turbo", "ru/ru_RU/denis/medium/ru_RU-denis-medium"),
    "edge_andrew": _edge("ru", "Эндрю Neural", "Andrew Neural", "en-US-AndrewMultilingualNeural", -2),
    "edge_svetlana": _edge("ru", "Светлана Neural", "Svetlana Neural", "ru-RU-SvetlanaNeural"),
    "piper_irina": _piper("ru", "Ирина Турбо", "Irina Turbo", "ru/ru_RU/irina/medium/ru_RU-irina-medium"),
    "piper_ryan": _piper("en", "Райан Турбо", "Ryan Turbo", "en/en_US/ryan/medium/en_US-ryan-medium"),
    "piper_lessac": _piper("en", "Лессак Турбо", "Lessac Turbo", "en/en_US/lessac/medium/en_US-lessac-medium"),
    "piper_alan": _piper("en", "Алан Турбо", "Alan Turbo", "en/en_GB/alan/medium/en_GB-alan-medium"),
    "edge_guy": _edge("en", "Гай Neural", "Guy Neural", "en-US-GuyNeural"),
    "edge_ryan": _edge("en", "Райан Neural", "Ryan Neural", "en-GB-RyanNeural"),
    "edge_aria": _edge("en", "Ария Neural", "Aria Neural", "en-US-AriaNeural"),
}


def resolve_voice_id(voice_id: str, lang: str) -> str:
    """The voice itself if it exists and matches lang, else the default voice of lang."""
    lang = config.normalize_lang(lang)
    preset = VOICE_PRESETS.get(voice_id)
    return voice_id if preset is not None and preset["lang"] == lang else DEFAULT_VOICE[lang]


def voice_label(voice_id: str, lang: str) -> str:
    return str(VOICE_PRESETS[voice_id]["label"][config.normalize_lang(lang)])


def voices_for_lang(lang: str) -> list[str]:
    lang = config.normalize_lang(lang)
    return [vid for vid, p in VOICE_PRESETS.items() if p["lang"] == lang]


def decode_mp3_to_pcm16(mp3_bytes: bytes) -> bytes:
    decoded = miniaudio.decode(
        mp3_bytes,
        output_format=miniaudio.SampleFormat.SIGNED16,
        nchannels=1,
        sample_rate=EDGE_SAMPLE_RATE,
    )
    return bytes(decoded.samples)


def split_sentences(text: str) -> list[str]:
    parts = [p.strip() for p in re.split(r"(?<=[.!?])\s+", text.strip()) if p.strip()]
    return parts if parts else [text.strip()]


class _EdgeLoopWorker:
    """Keeps one persistent asyncio loop + warm IPv4 connector for low-latency Edge-TTS."""

    def __init__(self) -> None:
        self._loop: asyncio.AbstractEventLoop | None = None
        self._connector: aiohttp.TCPConnector | None = None
        self._ready = threading.Event()
        self._thread = threading.Thread(target=self._run_loop, name="jarvis-edge-loop", daemon=True)
        self._thread.start()
        self._ready.wait(timeout=3.0)

    def _run_loop(self) -> None:
        self._loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self._loop)
        self._ready.set()
        self._loop.run_forever()

    async def _synth_async(self, text: str, voice: str, rate: str, pitch: str) -> bytes:
        if self._connector is None or self._connector.closed:
            self._connector = aiohttp.TCPConnector(
                family=socket.AF_INET,
                ttl_dns_cache=600,
                keepalive_timeout=300,
            )
        comm = edge_tts.Communicate(
            text=text,
            voice=voice,
            rate=rate,
            pitch=pitch,
            connector=self._connector,
            connect_timeout=8,
            receive_timeout=20,
        )
        chunks: list[bytes] = []
        async for msg in comm.stream():
            if msg["type"] == "audio":
                chunks.append(msg["data"])
        return b"".join(chunks)

    def synthesize_mp3(self, text: str, voice: str, rate: str, pitch: str, timeout: float = 18.0) -> bytes:
        if self._loop is None:
            return b""
        fut: concurrent.futures.Future[bytes] = asyncio.run_coroutine_threadsafe(
            self._synth_async(text, voice, rate, pitch),
            self._loop,
        )
        return fut.result(timeout=timeout)

    def warmup_async(self) -> None:
        if self._loop is None:
            return
        try:
            asyncio.run_coroutine_threadsafe(
                self._synth_async("Ready.", "en-US-GuyNeural", "+0%", "+0Hz"),
                self._loop,
            )
        except Exception:
            pass


class JarvisSpeaker:
    """Multi-voice TTS engine supporting instant Piper ONNX and warm persistent Edge-TTS."""

    def __init__(self, state: JarvisState) -> None:
        self._state = state
        self._stop_event = threading.Event()
        self._play_lock = threading.Lock()
        self._speak_thread: threading.Thread | None = None
        self._edge = _EdgeLoopWorker()
        self._piper_lock = threading.Lock()
        self._piper_cache: dict[str, Any] = {}
        self._edge.warmup_async()

    def _lang(self) -> str:
        return state_lang(self._state)

    def _current_voice_id(self) -> str:
        voice_id, _, _ = self._state.get_voice_settings()
        return resolve_voice_id(voice_id, self._lang())

    def preload_default_voice(self) -> None:
        try:
            self._get_or_load_piper(DEFAULT_VOICE[self._lang()], notify_hud=False)
        except Exception as exc:
            log.warning("Default Piper preload failed: %s", exc)

    def stop(self) -> None:
        self._stop_event.set()

    def speak_test(self) -> None:
        lang = self._lang()
        label = voice_label(self._current_voice_id(), lang)
        self.speak_async(tr("tts_test", lang, label=label), title=tr("tts_test_title", lang))

    def speak_async(self, text: str, title: str = "J.A.R.V.I.S.") -> None:
        if not text.strip() or not self._state.lua_session():
            return
        self.stop()
        if self._speak_thread and self._speak_thread.is_alive():
            self._speak_thread.join(timeout=0.4)

        self._stop_event.clear()
        self._speak_thread = threading.Thread(
            target=self._speak_worker,
            args=(text, title),
            name="jarvis-tts",
            daemon=True,
        )
        self._speak_thread.start()

    def _get_or_load_piper(self, voice_id: str, notify_hud: bool = True) -> Any | None:
        with self._piper_lock:
            cached = self._piper_cache.get(voice_id)
            if cached is not None:
                return cached
            if PiperVoice is None:
                return None

            if not installer.piper_voice_ready(voice_id):
                if notify_hud:
                    lang = self._lang()
                    self._state.set_hud(
                        status="thinking",
                        title=tr("tts_loading", lang),
                        subtitle=tr("tts_downloading", lang, label=voice_label(voice_id, lang)),
                        audio_level=0.05,
                    )
                if not installer.ensure_piper_voice(voice_id):
                    return None

            onnx_path, json_path = installer.piper_voice_paths(voice_id)
            voice = PiperVoice.load(onnx_path, config_path=json_path)
            self._piper_cache[voice_id] = voice
            return voice

    def _stream_pcm(self, stream: Any, pcm_bytes: bytes) -> None:
        step = CHUNK_FRAMES * 2
        for idx in range(0, len(pcm_bytes), step):
            if self._stop_event.is_set():
                break
            chunk = pcm_bytes[idx : idx + step]
            samples = np.frombuffer(chunk, dtype=np.int16).astype(np.float32) / 32768.0
            rms = float(np.sqrt(np.mean(samples * samples))) if samples.size else 0.0
            self._state.set_audio_level(min(1.0, rms * 4.2))
            stream.write(chunk)

    def _speak_piper(self, text: str, voice_id: str, speed_pct: int) -> None:
        voice = self._get_or_load_piper(voice_id)
        if voice is None or self._stop_event.is_set():
            return

        length_scale = 1.0 / max(0.65, min(1.5, 1.0 + speed_pct / 100.0))
        syn_cfg = SynthesisConfig(length_scale=length_scale)
        pa = get_pyaudio()
        stream = None
        sample_rate = 0
        try:
            for chunk in voice.synthesize(text, syn_cfg):
                if self._stop_event.is_set():
                    break
                if stream is None:
                    sample_rate = int(chunk.sample_rate)
                    stream = pa.open(
                        format=pyaudio.paInt16,
                        channels=1,
                        rate=sample_rate,
                        output=True,
                        frames_per_buffer=CHUNK_FRAMES,
                    )
                self._stream_pcm(stream, chunk.audio_int16_bytes)
        finally:
            if stream is not None:
                try:
                    stream.stop_stream()
                    stream.close()
                except Exception:
                    pass

    def _speak_edge(self, text: str, preset: dict[str, Any], speed_pct: int, pitch_hz: int) -> None:
        voice_name = str(preset["voice"])
        total_pitch = int(preset.get("pitch_offset", 0)) + pitch_hz
        rate_str = f"{speed_pct:+d}%"
        pitch_str = f"{total_pitch:+d}Hz"
        sentences = split_sentences(text)

        pa = get_pyaudio()
        stream = pa.open(
            format=pyaudio.paInt16,
            channels=1,
            rate=EDGE_SAMPLE_RATE,
            output=True,
            frames_per_buffer=CHUNK_FRAMES,
        )
        try:
            with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
                futures = [
                    pool.submit(self._edge.synthesize_mp3, sent, voice_name, rate_str, pitch_str)
                    for sent in sentences
                ]
                for fut in futures:
                    if self._stop_event.is_set():
                        break
                    mp3_bytes = fut.result(timeout=20.0)
                    if not mp3_bytes or self._stop_event.is_set():
                        continue
                    pcm_bytes = decode_mp3_to_pcm16(mp3_bytes)
                    if pcm_bytes:
                        self._stream_pcm(stream, pcm_bytes)
        finally:
            try:
                stream.stop_stream()
                stream.close()
            except Exception:
                pass

    def _speak_worker(self, text: str, title: str) -> None:
        with self._play_lock:
            if self._stop_event.is_set():
                return
            _, speed_pct, pitch_hz = self._state.get_voice_settings()
            voice_id = self._current_voice_id()
            preset = VOICE_PRESETS[voice_id]

            self._state.set_hud(status="speaking", title=title, subtitle=text, audio_level=0.1)
            self._state.set_tts_active(True)
            try:
                if preset["engine"] == "piper":
                    self._speak_piper(text, voice_id, speed_pct)
                else:
                    try:
                        self._speak_edge(text, preset, speed_pct, pitch_hz)
                    except Exception as exc:
                        log.warning("Edge-TTS failed (%s), falling back to Piper", exc)
                        self._speak_piper(text, DEFAULT_VOICE[self._lang()], speed_pct)
                self._state.last_reply_time = time.time()
            except Exception as exc:
                log.warning("TTS playback error: %s", exc)
                time.sleep(1.5)
            finally:
                self._state.set_tts_active(False)
                if not self._stop_event.is_set():
                    self._state.set_hud(status="idle", title="J.A.R.V.I.S.", audio_level=0.0)
