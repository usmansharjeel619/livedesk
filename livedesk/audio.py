"""Cross-platform 24 kHz mono PCM16 audio I/O (Windows & Linux).

Automatically chooses the best available backend:
  1. `sounddevice` (PortAudio — bundled automatically on Windows, works on Linux if installed)
  2. Linux PipeWire (`pw-record` / `pw-play`) — zero extra packages on Ubuntu 24.04+
  3. Linux PulseAudio (`parec` / `paplay`)
  4. Linux ALSA (`arecord` / `aplay`)
"""
from __future__ import annotations

import queue
import shutil
import subprocess
import threading
import time
from typing import Callable

import numpy as np


def _has_sounddevice() -> bool:
    try:
        import sounddevice  # noqa: F401
        return True
    except Exception:
        return False


class AudioIO:
    """Full-duplex 24 kHz mono s16le PCM microphone capture & speaker playback."""

    def __init__(self, sample_rate: int = 24000, chunk_ms: int = 40):
        self.sample_rate = sample_rate
        self.chunk_samples = int(sample_rate * chunk_ms / 1000)
        self.chunk_bytes = self.chunk_samples * 2
        self.muted = False
        self.mic_level = 0.0
        self.speaker_level = 0.0
        self._speaking_until = 0.0
        self.backend = "none"
        self._stop = threading.Event()
        self._play_q: queue.Queue[bytes | None] = queue.Queue(maxsize=250)
        self._threads: list[threading.Thread] = []
        self._procs: list[subprocess.Popen] = []
        self._sd_in = None
        self._sd_out = None
        self._on_mic: Callable[[bytes], None] | None = None

    def set_muted(self, muted: bool) -> None:
        self.muted = muted
        if muted:
            self.mic_level = 0.0

    @property
    def is_speaking(self) -> bool:
        return time.perf_counter() < (self._speaking_until + 0.22)

    def play_pcm(self, pcm_bytes: bytes) -> None:
        if not pcm_bytes or self._stop.is_set():
            return
        # Track live speaker energy + playback end ONLY for audible speech (rms > 0.004).
        # WebRTC remote audio tracks continuously stream 0.0 silence frames when idle —
        # ignoring silent frames prevents locking the Live Orb permanently on "Speaking"!
        if len(pcm_bytes) >= 2:
            n = len(pcm_bytes) - (len(pcm_bytes) % 2)
            arr = np.frombuffer(pcm_bytes[:n], dtype=np.int16).astype(np.float32)
            rms = float(np.sqrt(np.mean(arr * arr))) / 32768.0
            if rms > 0.004:
                self.speaker_level = min(1.0, rms * 4.5)
                dur = n / float(self.sample_rate * 2)
                now = time.perf_counter()
                self._speaking_until = max(self._speaking_until, now) + dur
            else:
                self.speaker_level *= 0.4
                if self.speaker_level < 0.01:
                    self.speaker_level = 0.0
        try:
            self._play_q.put_nowait(pcm_bytes)
        except queue.Full:
            try:
                self._play_q.get_nowait()
                self._play_q.put_nowait(pcm_bytes)
            except Exception:
                pass

    def clear_playback(self) -> None:
        """Drop queued playback audio immediately (used on user voice barge-in)."""
        self.speaker_level = 0.0
        self._speaking_until = 0.0
        while True:
            try:
                self._play_q.get_nowait()
            except queue.Empty:
                break

    def _update_level(self, pcm: bytes) -> None:
        if self.muted or len(pcm) < 2:
            self.mic_level = 0.0
            return
        arr = np.frombuffer(pcm, dtype=np.int16).astype(np.float32)
        rms = float(np.sqrt(np.mean(arr * arr))) / 32768.0
        # Gentle visual curve for VU meter (0..1)
        self.mic_level = min(1.0, rms * 5.0)

    def start(self, on_mic_chunk: Callable[[bytes], None], enable_mic: bool = True, enable_speaker: bool = True) -> str:
        self._on_mic = on_mic_chunk
        self._stop.clear()

        if _has_sounddevice():
            self.backend = "sounddevice"
            self._start_sounddevice(enable_mic, enable_speaker)
            return self.backend

        # Linux native PulseAudio (on PipeWire) / PipeWire / ALSA pipes.
        # Prefer `parec`/`paplay` with --latency-msec=20: delivers exact 20ms PCM frames
        # (matches WebRTC Opus 20ms RTP framing cleanly without 100ms buffering jitter).
        rec_cmd = play_cmd = None
        if shutil.which("parec") and shutil.which("paplay"):
            self.backend = "pulseaudio"
            rec_cmd = ["parec", "--raw", "--format=s16le", f"--rate={self.sample_rate}", "--channels=1", "--latency-msec=20"]
            play_cmd = ["paplay", "--raw", "--format=s16le", f"--rate={self.sample_rate}", "--channels=1", "--latency-msec=30"]
        elif shutil.which("pw-record") and shutil.which("pw-play"):
            self.backend = "pipewire"
            rec_cmd = ["pw-record", "--format=s16", f"--rate={self.sample_rate}", "--channels=1", "-"]
            play_cmd = ["pw-play", "--format=s16", f"--rate={self.sample_rate}", "--channels=1", "-"]
        elif shutil.which("arecord") and shutil.which("aplay"):
            self.backend = "alsa"
            rec_cmd = ["arecord", "-q", "-f", "S16_LE", "-r", str(self.sample_rate), "-c", "1", "-t", "raw"]
            play_cmd = ["aplay", "-q", "-f", "S16_LE", "-r", str(self.sample_rate), "-c", "1", "-t", "raw"]
        else:
            self.backend = "none"
            return self.backend

        if enable_mic and rec_cmd:
            t_in = threading.Thread(target=self._run_pipe_rec, args=(rec_cmd,), name="audio-mic", daemon=True)
            t_in.start()
            self._threads.append(t_in)
        if enable_speaker and play_cmd:
            t_out = threading.Thread(target=self._run_pipe_play, args=(play_cmd,), name="audio-spk", daemon=True)
            t_out.start()
            self._threads.append(t_out)
        return self.backend

    def _start_sounddevice(self, enable_mic: bool, enable_speaker: bool) -> None:
        import sounddevice as sd

        if enable_mic:
            def in_cb(indata, frames, time_info, status):
                if self._stop.is_set():
                    return
                pcm = bytes(indata)
                self._update_level(pcm)
                if not self.muted and self._on_mic:
                    self._on_mic(pcm)

            self._sd_in = sd.RawInputStream(
                samplerate=self.sample_rate, channels=1, dtype="int16",
                blocksize=self.chunk_samples, callback=in_cb,
            )
            self._sd_in.start()

        if enable_speaker:
            self._sd_out = sd.RawOutputStream(
                samplerate=self.sample_rate, channels=1, dtype="int16",
                blocksize=self.chunk_samples,
            )
            self._sd_out.start()
            t_out = threading.Thread(target=self._run_sd_play, name="sd-spk", daemon=True)
            t_out.start()
            self._threads.append(t_out)

    def _run_sd_play(self) -> None:
        while not self._stop.is_set():
            try:
                chunk = self._play_q.get(timeout=0.1)
            except queue.Empty:
                continue
            if chunk is None:
                break
            try:
                if self._sd_out:
                    self._sd_out.write(chunk)
            except Exception:
                pass

    def _run_pipe_rec(self, cmd: list[str]) -> None:
        while not self._stop.is_set():
            proc = None
            try:
                proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
                self._procs.append(proc)
                assert proc.stdout is not None
                buf = bytearray()
                while not self._stop.is_set():
                    need = self.chunk_bytes - len(buf)
                    part = proc.stdout.read(need)
                    if not part:
                        break
                    buf.extend(part)
                    if len(buf) >= self.chunk_bytes:
                        chunk = bytes(buf[: self.chunk_bytes])
                        del buf[: self.chunk_bytes]
                        self._update_level(chunk)
                        if not self.muted and self._on_mic:
                            self._on_mic(chunk)
            except Exception:
                pass
            finally:
                if proc is not None:
                    try:
                        self._procs.remove(proc)
                    except ValueError:
                        pass
                    if proc.poll() is None:
                        try:
                            proc.terminate()
                        except Exception:
                            pass
            if not self._stop.is_set():
                self._stop.wait(0.4)

    def _run_pipe_play(self, cmd: list[str]) -> None:
        while not self._stop.is_set():
            proc = None
            try:
                proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.DEVNULL)
                self._procs.append(proc)
                assert proc.stdin is not None
                while not self._stop.is_set():
                    try:
                        chunk = self._play_q.get(timeout=0.1)
                    except queue.Empty:
                        if proc.poll() is not None:
                            break
                        continue
                    if chunk is None:
                        return
                    try:
                        proc.stdin.write(chunk)
                        proc.stdin.flush()
                    except Exception:
                        break
            except Exception:
                pass
            finally:
                if proc is not None:
                    try:
                        self._procs.remove(proc)
                    except ValueError:
                        pass
                    if proc.poll() is None:
                        try:
                            proc.terminate()
                        except Exception:
                            pass
            if not self._stop.is_set():
                self._stop.wait(0.4)

    def stop(self) -> None:
        self._stop.set()
        self.mic_level = 0.0
        try:
            self._play_q.put_nowait(None)
        except Exception:
            pass
        for s in (self._sd_in, self._sd_out):
            if s is not None:
                try:
                    s.stop()
                    s.close()
                except Exception:
                    pass
        self._sd_in = self._sd_out = None
        for p in self._procs:
            if p.poll() is None:
                try:
                    p.terminate()
                    p.wait(timeout=0.5)
                except Exception:
                    try:
                        p.kill()
                    except Exception:
                        pass
        self._procs.clear()
        for t in self._threads:
            t.join(timeout=0.8)
        self._threads.clear()
