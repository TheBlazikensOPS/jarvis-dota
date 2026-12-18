from __future__ import annotations

import asyncio
import concurrent.futures
import logging
import re
import socket
import threading
import time
from pathlib import Path
from typing import Any

import aiohttp
import edge_tts
import httpx
import miniaudio
import numpy as np
import pyaudiowpatch as pyaudio
from piper_tts.config import SynthesisConfig
from piper_tts.voice import PiperVoice

from jarvis.audio_io import get_pyaudio
from jarvis.config import MODELS_DIR
from jarvis.state import JarvisState

log = logging.getLogger("jarvis.tts")

EDGE_SAMPLE_RATE = 24000
CHUNK_FRAMES = 1024
PIPER_DIR = MODELS_DIR / "piper"
HF_PIPER_BASE = "https://huggingface.co/rhasspy/piper-voices/resolve/main"

VOICE_PRESETS: dict[str, dict[str, Any]] = {
    "piper_dmitri": {
        "engine": "piper",
        "label": "Дмитрий Турбо",
        "repo_path": "ru/ru_RU/dmitri/medium/ru_RU-dmitri-medium",
    },
    "edge_dmitry": {
        "engine": "edge",
        "label": "Дмитрий Neural",
        "voice": "ru-RU-DmitryNeural",
        "pitch_offset": 0,
    },
    "edge_ultron": {
        "engine": "edge",
        "label": "Дмитрий Альтрон",
        "voice": "ru-RU-DmitryNeural",
        "pitch_offset": -8,
    },
    "piper_ruslan": {
        "engine": "piper",
        "label": "Руслан Турбо",
        "repo_path": "ru/ru_RU/ruslan/medium/ru_RU-ruslan-medium",
    },
    "piper_denis": {
        "engine": "piper",
        "label": "Денис Турбо",
        "repo_path": "ru/ru_RU/denis/medium/ru_RU-denis-medium",
    },
    "edge_andrew": {
        "engine": "edge",
        "label": "Эндрю Neural",
        "voice": "en-US-AndrewMultilingualNeural",
        "pitch_offset": -2,
    },
    "edge_svetlana": {
        "engine": "edge",
        "label": "Светлана Neural",
        "voice": "ru-RU-SvetlanaNeural",
        "pitch_offset": 0,
    },
    "piper_irina": {
        "engine": "piper",
        "label": "Ирина Турбо",
        "repo_path": "ru/ru_RU/irina/medium/ru_RU-irina-medium",
    },
}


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
                self._synth_async("Готов.", "ru-RU-DmitryNeural", "+0%", "+0Hz"),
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
        self._piper_cache: dict[str, PiperVoice] = {}
        self._edge.warmup_async()

    def preload_default_voice(self) -> None:
        try:
            self._get_or_load_piper("piper_dmitri", notify_hud=False)
        except Exception as exc:
            log.warning("Default Piper preload failed: %s", exc)

    def stop(self) -> None:
        self._stop_event.set()

    def speak_test(self) -> None:
        voice_id, _, _ = self._state.get_voice_settings()
        preset = VOICE_PRESETS.get(voice_id, VOICE_PRESETS["piper_dmitri"])
        sample = f"Системы в норме, сэр. Голос {preset['label']} готов к бою."
        self.speak_async(sample, title="Тест голоса")

    def speak_async(self, text: str, title: str = "J.A.R.V.I.S.") -> None:
        if not text.strip():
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

    def _get_or_load_piper(self, voice_id: str, notify_hud: bool = True) -> PiperVoice | None:
        with self._piper_lock:
            cached = self._piper_cache.get(voice_id)
            if cached is not None:
                return cached

            preset = VOICE_PRESETS[voice_id]
            repo_path = str(preset["repo_path"])
            stem = repo_path.rsplit("/", 1)[-1]
            PIPER_DIR.mkdir(parents=True, exist_ok=True)
            onnx_path = PIPER_DIR / f"{stem}.onnx"
            json_path = PIPER_DIR / f"{stem}.onnx.json"

            if not onnx_path.exists() or not json_path.exists():
                if notify_hud:
                    self._state.set_hud(
                        status="thinking",
                        title="Загрузка голоса",
                        subtitle=f"Скачиваю {preset['label']}...",
                        audio_level=0.05,
                    )
                log.info("Downloading Piper voice %s...", stem)
                with httpx.Client(follow_redirects=True, timeout=120.0) as client:
                    for ext, dst in ((".onnx", onnx_path), (".onnx.json", json_path)):
                        if not dst.exists():
                            r = client.get(f"{HF_PIPER_BASE}/{repo_path}{ext}")
                            r.raise_for_status()
                            dst.write_bytes(r.content)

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
            voice_id, speed_pct, pitch_hz = self._state.get_voice_settings()
            preset = VOICE_PRESETS.get(voice_id, VOICE_PRESETS["piper_dmitri"])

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
                        self._speak_piper(text, "piper_dmitri", speed_pct)
                self._state.last_reply_time = time.time()
            except Exception as exc:
                log.warning("TTS playback error: %s", exc)
                time.sleep(1.5)
            finally:
                self._state.set_tts_active(False)
                if not self._stop_event.is_set():
                    self._state.set_hud(status="idle", title="J.A.R.V.I.S.", audio_level=0.0)
