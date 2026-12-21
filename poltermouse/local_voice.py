"""Local zero-API-cost Voice Session (offline faster-whisper STT + Codex/Claude/Gemini Subscription + local TTS).

Runs 100% locally for speech recognition and speech synthesis, routing every spoken
non-local command to the user's configured subscription provider (`codex_sub`, `claude_code`,
`gemini_sub`, etc.) so ZERO paid OpenAI API credits are ever consumed.
"""
from __future__ import annotations

import collections
from concurrent.futures import Future, ThreadPoolExecutor
import logging
import math
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
import time
from typing import Callable

import numpy as np

from .audio import AudioIO
from .commands import plan_command

SAMPLE_RATE = 24000
FRAME_MS = 20
MIN_VOICE_MS = 200
DECODE_AFTER_MS = 160
SHORT_PAUSE_MS = 380
FINAL_PAUSE_MS = 620

_log = logging.getLogger("poltermouse.live")

_STOP_RE = re.compile(r"^\s*(?:stop|cancel|abort|halt|never\s*mind|stop\s+it|stop\s+now)\s*[.!?]*\s*$", re.I)
_PAUSE_RE = re.compile(
    r"^\s*(?:pause|hold\s+on|wait\s+a\s+(?:second|sec|moment)|hang\s+on|pause\s+(?:task|it))\s*[.!?]*\s*$",
    re.I,
)
_RESUME_RE = re.compile(
    r"^\s*(?:resume|continue|keep\s+going|go\s+ahead|carry\s+on|unpause|resume\s+task)\s*[.!?]*\s*$",
    re.I,
)
_END_SESSION_RE = re.compile(
    r"^\s*(?:end\s+(?:the\s+)?session|disconnect(?:\s+voice)?|stop\s+listening|"
    r"goodbye\s+polter\s*mouse|bye\s+polter\s*mouse|close\s+voice|turn\s+off\s+voice)\s*[.!?]*\s*$",
    re.I,
)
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
        on_early_transcript: Callable[[str], None] | None = None,
        on_steer_task: Callable[[str], str] | None = None,
        on_stop_task: Callable[[], str] | None = None,
        on_pause_task: Callable[[], str | None] | None = None,
        on_resume_task: Callable[[], str | None] | None = None,
        on_end_session: Callable[[], None] | None = None,
        on_clear_drawings: Callable[[], str] | None = None,
        on_status: Callable[[str], None] | None = None,
        on_transcript: Callable[[str, str], None] | None = None,
        on_error: Callable[[str], None] | None = None,
        on_disconnected: Callable[[str], None] | None = None,
        is_task_busy: Callable[[], bool] | None = None,
        speak_replies: bool = False,
        provider_label: str = "Local Voice",
    ):
        self.whisper_model_name = whisper_model or "base.en"
        self.input_device = input_device or ""
        self.on_run_task = on_run_task
        self.on_early_transcript = on_early_transcript
        self.on_steer_task = on_steer_task
        self.on_stop_task = on_stop_task
        self.on_pause_task = on_pause_task
        self.on_resume_task = on_resume_task
        self.on_end_session = on_end_session
        self.on_clear_drawings = on_clear_drawings
        self.on_status = on_status or (lambda _m: None)
        self.on_transcript = on_transcript or (lambda _s, _t: None)
        self.on_error = on_error or (lambda _e: None)
        self.on_disconnected = on_disconnected or (lambda _r: None)
        self._is_task_busy = is_task_busy or (lambda: False)
        self.speak_replies = bool(speak_replies)
        self.provider_label = (provider_label or "Local Voice").strip() or "Local Voice"

        self.audio = AudioIO(sample_rate=SAMPLE_RATE, chunk_ms=FRAME_MS, input_device=self.input_device)
        self._mic_q: queue.Queue[bytes] = queue.Queue(maxsize=200)
        self._dispatch_q: queue.Queue[str | None] = queue.Queue()
        self._dispatch_lock = threading.Lock()
        self._dispatch_thread: threading.Thread | None = None
        self._tts_thread: threading.Thread | None = None
        self._stop_evt = threading.Event()
        self._thread: threading.Thread | None = None
        self._whisper = None
        self._tts_proc: subprocess.Popen | None = None
        self._tts_lock = threading.Lock()
        self._tts_interrupted = False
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

    def _ensure_dispatch_worker(self) -> None:
        with self._dispatch_lock:
            if self._dispatch_thread is not None and self._dispatch_thread.is_alive():
                return
            self._dispatch_thread = threading.Thread(
                target=self._dispatch_worker,
                name="poltermouse-local-dispatch",
                daemon=True,
            )
            self._dispatch_thread.start()

    def _enqueue_dispatch(self, text: str) -> None:
        if self._stop_evt.is_set() or not text:
            return
        # The dispatch thread can be waiting on a long-running task. Keep voice
        # cancellation, pause and steering responsive while it waits.
        if self._is_task_busy():
            self._dispatch_utterance(text)
            return
        self._ensure_dispatch_worker()
        self._dispatch_q.put(text)

    def _dispatch_worker(self) -> None:
        while not self._stop_evt.is_set():
            try:
                txt = self._dispatch_q.get(timeout=0.1)
            except queue.Empty:
                continue
            if txt is None or self._stop_evt.is_set():
                break
            self._dispatch_utterance(txt)

    def _speak_async(self, text: str) -> None:
        if not self.speak_replies or self._stop_evt.is_set() or not text:
            return
        t = threading.Thread(target=self._speak, args=(text,), name="poltermouse-local-tts", daemon=True)
        self._tts_thread = t
        t.start()

    def send_text(self, text: str) -> None:
        txt = (text or "").strip()
        if txt:
            self._enqueue_dispatch(txt)

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_evt.clear()
        self._ensure_dispatch_worker()
        self._thread = threading.Thread(target=self._run, name="poltermouse-local-voice", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        if self._stop_evt.is_set() and not self.connected:
            return
        self._stop_evt.set()
        try:
            busy = bool(self._is_task_busy())
        except Exception:
            busy = False
        if busy and self.on_stop_task:
            try:
                self.on_stop_task()
            except Exception:
                pass
        self._stop_tts()
        try:
            self._dispatch_q.put_nowait(None)
        except Exception:
            pass
        try:
            self.audio.stop()
        except Exception:
            pass
        cur = threading.current_thread()
        for attr in ("_thread", "_dispatch_thread", "_tts_thread"):
            t = getattr(self, attr, None)
            if t is not None and t is not cur:
                t.join(timeout=2.0)
                setattr(self, attr, None)
        self.connected = False
        self.reconnecting = False

    def _stop_tts(self) -> None:
        with self._tts_lock:
            self._tts_interrupted = True
            proc = self._tts_proc
            self._tts_proc = None
            self._tts_end_t = 0.0
        if proc is not None:
            try:
                proc.terminate()
            except Exception:
                pass

    def _speak(self, text: str) -> None:
        if not self.speak_replies or self._stop_evt.is_set():
            return
        clean = re.sub(r"\s+", " ", (text or "")).strip()[:220]
        if not clean:
            return
        self._stop_tts()
        with self._tts_lock:
            if self._stop_evt.is_set():
                return
            self._tts_interrupted = False

        cmd = None
        env = None
        creationflags = 0
        if sys.platform == "win32":
            ps_exe = shutil.which("powershell") or shutil.which("pwsh")
            if ps_exe:
                cmd = [
                    ps_exe,
                    "-NoProfile",
                    "-NonInteractive",
                    "-WindowStyle",
                    "Hidden",
                    "-Command",
                    "Add-Type -AssemblyName System.Speech; "
                    "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
                    "$s.Rate = 1; "
                    "$s.Speak($env:POLTERMOUSE_TTS_TEXT)",
                ]
                env = os.environ.copy()
                env["POLTERMOUSE_TTS_TEXT"] = clean
                creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        elif shutil.which("spd-say"):
            cmd = ["spd-say", "-w", "-r", "12", clean]
        elif shutil.which("espeak-ng"):
            cmd = ["espeak-ng", "-s", "175", clean]
        elif shutil.which("espeak"):
            cmd = ["espeak", "-s", "175", clean]
        if not cmd:
            return

        proc = None
        completed_normally = False
        try:
            proc = subprocess.Popen(
                cmd,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                env=env,
                creationflags=creationflags,
            )
            with self._tts_lock:
                if self._tts_interrupted or self._stop_evt.is_set():
                    try:
                        proc.terminate()
                    except Exception:
                        pass
                    return
                self._tts_proc = proc
            rc = proc.wait(timeout=12.0)
            completed_normally = rc == 0
        except subprocess.TimeoutExpired:
            if proc is not None:
                try:
                    proc.terminate()
                except Exception:
                    pass
        except Exception:
            pass
        finally:
            with self._tts_lock:
                if proc is not None and self._tts_proc is proc:
                    self._tts_proc = None
                if completed_normally and not self._tts_interrupted and not self._stop_evt.is_set():
                    self._tts_end_t = time.perf_counter() + 0.35
                elif self._tts_interrupted or self._stop_evt.is_set():
                    self._tts_end_t = 0.0

    def _load_whisper(self):
        import ctranslate2
        from faster_whisper import WhisperModel

        threads = max(2, min(6, (os.cpu_count() or 4) // 2))
        if os.environ.get("POLTERMOUSE_WHISPER_DEVICE", "auto").lower() != "cpu":
            try:
                # Some CUDA installations load the model but abort the process on the
                # first convolution. Probe a cached model outside the desktop app.
                if ctranslate2.get_cuda_device_count() and self._cuda_works():
                    model = WhisperModel(self.whisper_model_name, device="cuda", compute_type="float16",
                                         cpu_threads=threads, local_files_only=True)
                    _log.info("LOCAL_VOICE using CUDA")
                    return model
            except (RuntimeError, ValueError, OSError, subprocess.SubprocessError):
                _log.info("LOCAL_VOICE CUDA unavailable, using CPU")
        return WhisperModel(self.whisper_model_name, device="cpu", compute_type="int8", cpu_threads=threads)

    def _cuda_works(self) -> bool:
        probe = (
            "import sys,numpy as np; from faster_whisper import WhisperModel; "
            "m=WhisperModel(sys.argv[1], device='cuda', compute_type='float16', local_files_only=True); "
            "list(m.transcribe(np.zeros(16000, dtype=np.float32), language='en', beam_size=1, temperature=0.0)[0])"
        )
        return subprocess.run(
            [sys.executable, "-c", probe, self.whisper_model_name], timeout=10,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
        ).returncode == 0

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
            temperature=0.0,
            without_timestamps=True,
            hotwords="Scroll up, scroll down, page up, page down, zoom in, zoom out, click, next tab, previous tab, stop.",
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
        if _END_SESSION_RE.match(text):
            self._stop_tts()
            self.on_transcript("Poltermouse", "Ending voice session.")
            if self.on_end_session:
                try:
                    self.on_end_session()
                except Exception:
                    pass
            elif threading.current_thread() is self._dispatch_thread:
                threading.Thread(target=self.stop, name="poltermouse-local-stop", daemon=True).start()
            else:
                self.stop()
            return
        if _STOP_RE.match(text):
            self._stop_tts()
            if self.on_stop_task:
                res = self.on_stop_task()
                self.on_transcript("Poltermouse", res or "Stopped.")
            return
        if _PAUSE_RE.match(text):
            self._stop_tts()
            if self.on_pause_task:
                res = self.on_pause_task()
                self.on_transcript("Poltermouse", res or "Paused.")
            return
        if _RESUME_RE.match(text):
            if self.on_resume_task:
                res = self.on_resume_task()
                self.on_transcript("Poltermouse", res or "Resumed.")
            return
        if _CLEAR_RE.match(text) and self.on_clear_drawings:
            res = self.on_clear_drawings()
            self.on_transcript("Poltermouse", res)
            self._speak_async("Cleared.")
            return
        if self._is_task_busy() and self.on_steer_task:
            res = self.on_steer_task(text)
            self.on_transcript("Poltermouse", res)
            return

        # Run full desktop task through the user's configured subscription provider ($0 API credits!)
        try:
            summary = self.on_run_task(text)
        except Exception as e:
            _log.warning("LOCAL_VOICE task error (%s)", type(e).__name__)
            self.on_error(f"Local Voice task error ({type(e).__name__})")
            return
        if summary:
            self.on_transcript("Poltermouse", summary)
            self._speak_async(summary)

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

    def _decode_ahead(self, audio: bytes) -> str:
        text = self._transcribe(audio)
        if text and self.on_early_transcript and not self._stop_evt.is_set() and not self.muted:
            try:
                self.on_early_transcript(text)
            except Exception:
                _log.debug("Could not prepare voice command", exc_info=True)
        return text

    def _run(self) -> None:
        # Whisper is single-owner. Partial decoding never blocks the mic reader.
        decoder = ThreadPoolExecutor(max_workers=1, thread_name_prefix="voice-decode")
        try:
            self.on_status(f"Loading local Whisper ({self.whisper_model_name}, $0 API)...")
            self._whisper = self._load_whisper()
            self.audio.start(on_mic_chunk=self._on_mic_chunk, enable_mic=True, enable_speaker=False)
            self.audio.set_muted(self.muted)
            self.connected = True
            self._connected_at = time.perf_counter()
            self.on_status(f"Local Voice Ready ($0 API · {self.provider_label})")
            _log.info("LOCAL_VOICE connected model=%s", self.whisper_model_name)

            pre_roll: collections.deque[bytes] = collections.deque(maxlen=280 // FRAME_MS)
            candidate: Future | None = None
            preview: Future | None = None
            preview_sent = False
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
                    if candidate:
                        candidate.cancel()
                        candidate = None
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
                        preview_sent = False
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
                        # A continuation invalidates the entire proposed utterance.
                        if candidate:
                            candidate.cancel()
                            candidate = None
                        if (self.on_early_transcript and not preview_sent and speech_frames * FRAME_MS >= 760
                                and (preview is None or preview.done())):
                            preview = decoder.submit(self._decode_ahead, bytes(speech_buf))
                            preview_sent = True
                    else:
                        silence_frames += 1

                    quiet_ms = silence_frames * FRAME_MS
                    min_ok = speech_frames * FRAME_MS >= MIN_VOICE_MS
                    if quiet_ms == DECODE_AFTER_MS and min_ok:
                        candidate = decoder.submit(self._decode_ahead, bytes(speech_buf))
                    end_ms = FINAL_PAUSE_MS
                    if candidate and candidate.done() and not candidate.exception():
                        draft = candidate.result()
                        command = plan_command(draft)
                        if (command and not command.label) or _STOP_RE.match(draft) or _PAUSE_RE.match(draft):
                            end_ms = SHORT_PAUSE_MS
                    if quiet_ms >= end_ms or len(speech_buf) >= SAMPLE_RATE * 2 * 12:
                        # Only reuse a transcript when no voiced frame has arrived since decoding.
                        text = ""
                        if min_ok:
                            if candidate is None:
                                candidate = decoder.submit(self._transcribe, bytes(speech_buf))
                            text = candidate.result()
                            if not text and quiet_ms >= FINAL_PAUSE_MS:
                                text = decoder.submit(self._transcribe, bytes(speech_buf)).result()
                        candidate = None
                        in_speech = False
                        speech_buf.clear()
                        speech_frames = silence_frames = 0
                        pre_roll.clear()
                        if text and not self._stop_evt.is_set() and not self.muted:
                            self._enqueue_dispatch(text)
        except Exception as e:
            _log.warning("LOCAL_VOICE error (%s)", type(e).__name__)
            self.on_error(f"Local Voice error ({type(e).__name__})")
        finally:
            decoder.shutdown(wait=False, cancel_futures=True)
            self.connected = False
            self.usage["voice_s"] = self.session_seconds
            try:
                self.audio.stop()
            except Exception:
                pass
            self._stop_tts()
            self.on_disconnected("stopped")
