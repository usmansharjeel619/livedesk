"""Local zero-API-cost Voice Session (offline faster-whisper STT + Codex/Claude/Gemini Subscription + local TTS).

Runs 100% locally for speech recognition and speech synthesis, routing every spoken
command directly to the user's configured subscription provider (`codex_sub`, `claude_code`,
`gemini_sub`, etc.) so ZERO paid OpenAI API credits are ever consumed.
"""
from __future__ import annotations

import collections
import logging
import math
import os
import queue
import re
import shutil
import subprocess
import threading
import time
from typing import Callable

import numpy as np

from .audio import AudioIO

SAMPLE_RATE = 24000

_log = logging.getLogger("livedesk.live")

_STOP_RE = re.compile(r"^\s*(?:stop|cancel|abort|halt|never\s*mind|stop\s+it|stop\s+now)\s*[.!?]*\s*$", re.I)
_CLEAR_RE = re.compile(r"^\s*clear\s+(?:all\s+)?(?:screen\s+)?(?:drawings?|annotations?|marks?)\s*[.!?]*\s*$", re.I)
_HALLUCINATIONS = {
    "thank you", "thank you.", "thanks.", "thanks for watching", "thanks for watching.",
    "you", "bye", "bye.", "goodbye", "goodbye.", "okay", "ok", "hmm", "uh", "um",
    "...", ".", ",", "the", "a", "i", "so", "yeah", "yes", "no",
}


class LocalVoiceSession:
    """Drop-in local voice session with the same interface as GPTLiveSession ($0 API credits)."""

    def __init__(
        self,
        *,
        whisper_model: str = "base.en",
        input_device: str = "",
        on_run_task: Callable[[str], str],
        on_steer_task: Callable[[str], str] | None = None,
        on_stop_task: Callable[[], str] | None = None,
        on_clear_drawings: Callable[[], str] | None = None,
        on_status: Callable[[str], None] | None = None,
        on_transcript: Callable[[str, str], None] | None = None,
        on_error: Callable[[str], None] | None = None,
        on_disconnected: Callable[[str], None] | None = None,
        is_task_busy: Callable[[], bool] | None = None,
        speak_replies: bool = True,
    ):
        self.whisper_model_name = whisper_model or "base.en"
        self.input_device = input_device or ""
        self.on_run_task = on_run_task
        self.on_steer_task = on_steer_task
        self.on_stop_task = on_stop_task
        self.on_clear_drawings = on_clear_drawings
        self.on_status = on_status or (lambda _m: None)
        self.on_transcript = on_transcript or (lambda _s, _t: None)
        self.on_error = on_error or (lambda _e: None)
        self.on_disconnected = on_disconnected or (lambda _r: None)
        self._is_task_busy = is_task_busy or (lambda: False)
        self.speak_replies = bool(speak_replies)

        self.audio = AudioIO(sample_rate=SAMPLE_RATE, input_device=self.input_device)
        self._mic_q: queue.Queue[bytes] = queue.Queue(maxsize=200)
        self._stop_evt = threading.Event()
        self._thread: threading.Thread | None = None
        self._whisper = None
        self._tts_proc: subprocess.Popen | None = None
        self._tts_lock = threading.Lock()
        self._tts_end_t = 0.0

        self.connected = False
        self.reconnecting = False
        self.muted = False
        self._connected_at = 0.0
        self.usage: dict[str, int] = {
            "voice_s": 0,
            "backend_in": 0,
            "backend_cached": 0,
            "backend_out": 0,
            "backend_calls": 0,
            "standby": 0,
        }

    @property
    def mic_level(self) -> float:
        return self.audio.mic_level

    @property
    def speaker_level(self) -> float:
        return 0.45 if self.is_speaking else 0.0

    @property
    def is_speaking(self) -> bool:
        with self._tts_lock:
            if self._tts_proc is not None and self._tts_proc.poll() is None:
                return True
        return time.perf_counter() < self._tts_end_t

    @property
    def session_seconds(self) -> int:
        if not self.connected or not self._connected_at:
            return int(self.usage.get("voice_s", 0))
        return int(max(0.0, time.perf_counter() - self._connected_at))

    @property
    def backend_input(self) -> int:
        return 0

    @property
    def backend_cached(self) -> int:
        return 0

    @property
    def backend_output(self) -> int:
        return 0

    @property
    def usage_label(self) -> str:
        s = self.session_seconds
        return f"Local $0 · {s // 60}:{s % 60:02d}"

    def stop_actions(self) -> None:
        self._stop_tts()
        if self.on_stop_task:
            try:
                self.on_stop_task()
            except Exception:
                pass

    def set_muted(self, muted: bool) -> None:
        self.muted = bool(muted)
        self.audio.set_muted(self.muted)

    def send_text(self, text: str) -> None:
        txt = (text or "").strip()
        if txt:
            threading.Thread(target=self._dispatch_utterance, args=(txt,), daemon=True).start()

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_evt.clear()
        self._thread = threading.Thread(target=self._run, name="livedesk-local-voice", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_evt.set()
        self._stop_tts()
        try:
            self.audio.stop()
        except Exception:
            pass
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None
        self.connected = False
        self.reconnecting = False

    def _stop_tts(self) -> None:
        with self._tts_lock:
            if self._tts_proc is not None:
                try:
                    self._tts_proc.terminate()
                except Exception:
                    pass
                self._tts_proc = None
            self._tts_end_t = 0.0

    def _speak(self, text: str) -> None:
        if not self.speak_replies or self._stop_evt.is_set():
            return
        clean = re.sub(r"\s+", " ", (text or "")).strip()[:220]
        if not clean:
            return
        self._stop_tts()
        cmd = None
        if shutil.which("spd-say"):
            cmd = ["spd-say", "-w", "-r", "12", clean]
        elif shutil.which("espeak-ng"):
            cmd = ["espeak-ng", "-s", "175", clean]
        elif shutil.which("espeak"):
            cmd = ["espeak", "-s", "175", clean]
        if not cmd:
            return
        try:
            with self._tts_lock:
                self._tts_proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            self._tts_proc.wait(timeout=12.0)
        except Exception:
            pass
        finally:
            with self._tts_lock:
                self._tts_proc = None
                self._tts_end_t = time.perf_counter() + 0.35

    def _load_whisper(self):
        from faster_whisper import WhisperModel
        threads = max(2, min(6, (os.cpu_count() or 4) // 2))
        return WhisperModel(
            self.whisper_model_name,
            device="cpu",
            compute_type="int8",
            cpu_threads=threads,
        )

    @staticmethod
    def _resample_24k_to_16k(pcm16_24k: bytes) -> np.ndarray:
        arr = np.frombuffer(pcm16_24k, dtype=np.int16).astype(np.float32) / 32768.0
        if arr.size == 0:
            return arr
        out_len = int(round(arr.size * 16000.0 / float(SAMPLE_RATE)))
        if out_len <= 0:
            return np.zeros(0, dtype=np.float32)
        xp = np.linspace(0.0, 1.0, arr.size, endpoint=False)
        x = np.linspace(0.0, 1.0, out_len, endpoint=False)
        return np.interp(x, xp, arr).astype(np.float32)

    def _transcribe(self, pcm_bytes: bytes) -> str:
        if self._whisper is None or len(pcm_bytes) < int(SAMPLE_RATE * 2 * 0.25):
            return ""
        audio_16k = self._resample_24k_to_16k(pcm_bytes)
        if audio_16k.size < 3200:
            return ""
        t0 = time.perf_counter()
        segs, _info = self._whisper.transcribe(
            audio_16k,
            language="en",
            beam_size=1,
            best_of=1,
            vad_filter=True,
            condition_on_previous_text=False,
        )
        txt = " ".join((s.text or "").strip() for s in segs).strip()
        dt_ms = (time.perf_counter() - t0) * 1000.0
        _log.info("LOCAL_VOICE stt %.0f ms len=%d", dt_ms, len(txt))
        if not txt or txt.lower() in _HALLUCINATIONS:
            return ""
        # Drop pure bracketed noise tokens like "[Music]" / "(coughing)"
        if re.fullmatch(r"[\[\(][^\]\)]+[\]\)]", txt):
            return ""
        return txt

    def _dispatch_utterance(self, text: str) -> None:
        self.on_transcript("You", text)
        _log.info("LOCAL_VOICE utterance (%d chars)", len(text))
        if _STOP_RE.match(text):
            self._stop_tts()
            if self.on_stop_task:
                res = self.on_stop_task()
                self.on_transcript("LiveDesk", res or "Stopped.")
            return
        if _CLEAR_RE.match(text) and self.on_clear_drawings:
            res = self.on_clear_drawings()
            self.on_transcript("LiveDesk", res)
            threading.Thread(target=self._speak, args=("Cleared.",), daemon=True).start()
            return
        if self._is_task_busy() and self.on_steer_task:
            res = self.on_steer_task(text)
            self.on_transcript("LiveDesk", res)
            return

        # Run full desktop task through the user's configured subscription provider ($0 API credits!)
        try:
            summary = self.on_run_task(text)
        except Exception as e:
            self.on_error(str(e))
            return
        if summary:
            self.on_transcript("LiveDesk", summary)
            threading.Thread(target=self._speak, args=(summary,), daemon=True).start()

    def _on_mic_chunk(self, chunk: bytes) -> None:
        if self._stop_evt.is_set() or not chunk:
            return
        try:
            self._mic_q.put_nowait(chunk)
        except queue.Full:
            try:
                self._mic_q.get_nowait()
                self._mic_q.put_nowait(chunk)
            except Exception:
                pass

    def _run(self) -> None:
        try:
            self.on_status(f"Loading local Whisper ({self.whisper_model_name}, $0 API)...")
            self._whisper = self._load_whisper()
            self.audio.start(on_mic_chunk=self._on_mic_chunk, enable_mic=True, enable_speaker=False)
            self.audio.set_muted(self.muted)
            self.connected = True
            self._connected_at = time.perf_counter()
            self.on_status("Local Voice Ready ($0 API · Codex Subscription)")
            _log.info("LOCAL_VOICE connected model=%s", self.whisper_model_name)

            # Adaptive VAD over 20 ms PCM16 frames (480 samples @ 24 kHz)
            pre_roll: collections.deque[bytes] = collections.deque(maxlen=14)  # ~280ms pre-roll
            speech_buf = bytearray()
            in_speech = False
            speech_frames = 0
            silence_frames = 0
            noise_rms = 0.012

            while not self._stop_evt.is_set():
                try:
                    chunk = self._mic_q.get(timeout=0.05)
                except queue.Empty:
                    continue
                if not chunk:
                    continue
                if self.muted or self.is_speaking:
                    in_speech = False
                    speech_buf.clear()
                    speech_frames = 0
                    silence_frames = 0
                    pre_roll.clear()
                    continue

                arr = np.frombuffer(chunk, dtype=np.int16).astype(np.float32) / 32768.0
                rms = float(math.sqrt(float(np.mean(arr * arr)) + 1e-12))

                # Adaptive noise threshold so quiet fan hum never triggers false transcription
                thresh = max(0.018, noise_rms * 2.5)
                if not in_speech:
                    pre_roll.append(chunk)
                    if rms > thresh:
                        in_speech = True
                        speech_buf.clear()
                        for prev in pre_roll:
                            speech_buf.extend(prev)
                        speech_frames = 1
                        silence_frames = 0
                    else:
                        noise_rms = noise_rms * 0.96 + min(rms, 0.08) * 0.04
                else:
                    speech_buf.extend(chunk)
                    if rms > thresh * 0.72:
                        speech_frames += 1
                        silence_frames = 0
                    else:
                        silence_frames += 1

                    # End of speech: ~0.72s silence (36 frames) or 12s max utterance (600 frames)
                    if silence_frames >= 36 or len(speech_buf) >= SAMPLE_RATE * 2 * 12:
                        pcm_out = bytes(speech_buf)
                        min_ok = speech_frames >= 10  # >= 200ms of voiced energy
                        in_speech = False
                        speech_buf.clear()
                        speech_frames = 0
                        silence_frames = 0
                        pre_roll.clear()
                        if min_ok:
                            txt = self._transcribe(pcm_out)
                            if txt and not self._stop_evt.is_set():
                                threading.Thread(
                                    target=self._dispatch_utterance, args=(txt,), daemon=True
                                ).start()
        except Exception as e:
            _log.exception("LOCAL_VOICE error")
            self.on_error(f"Local Voice error: {e}")
        finally:
            self.connected = False
            self.usage["voice_s"] = self.session_seconds
            try:
                self.audio.stop()
            except Exception:
                pass
            self._stop_tts()
            self.on_disconnected("stopped")
