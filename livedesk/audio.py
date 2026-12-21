"""Cross-platform 24 kHz mono PCM16 audio I/O (Windows & Linux).

Automatically chooses the best available backend:
  1. `sounddevice` (PortAudio — bundled automatically on Windows, works on Linux if installed)
  2. Linux PipeWire (`pw-record` / `pw-play`) — zero extra packages on Ubuntu 24.04+
  3. Linux PulseAudio (`parec` / `paplay`)
  4. Linux ALSA (`arecord` / `aplay`)
"""
from __future__ import annotations

import queue
import re
import shutil
import subprocess
import sys
import threading
import time
from typing import Callable

import numpy as np


def list_input_devices() -> list[tuple[str, str, int, bool]]:
    """Return available real microphones: [(device_id, label, volume_pct, muted), ...]."""
    out: list[tuple[str, str, int, bool]] = []
    if sys.platform != "win32" and shutil.which("pactl"):
        try:
            res = subprocess.run(["pactl", "list", "sources"], capture_output=True, text=True, timeout=2.0)
            if res.returncode == 0:
                cur_name = cur_desc = ""
                cur_vol = 100
                cur_muted = False

                def _flush():
                    if cur_name and not cur_name.endswith(".monitor"):
                        lbl = cur_desc or cur_name
                        out.append((cur_name, lbl, cur_vol, cur_muted))

                for raw in res.stdout.splitlines():
                    line = raw.strip()
                    if line.startswith("Source #"):
                        _flush()
                        cur_name = cur_desc = ""
                        cur_vol = 100
                        cur_muted = False
                    elif line.startswith("Name:"):
                        cur_name = line.split(":", 1)[1].strip()
                    elif line.startswith("Description:"):
                        cur_desc = line.split(":", 1)[1].strip()
                    elif line.startswith("Mute:"):
                        cur_muted = "yes" in line.lower()
                    elif line.startswith("Volume:"):
                        m = re.search(r"(\d+)%", line)
                        if m:
                            cur_vol = int(m.group(1))
                _flush()
                if out:
                    return out
        except Exception:
            pass
    if _has_sounddevice():
        try:
            import sounddevice as sd
            for idx, dev in enumerate(sd.query_devices()):
                if int(dev.get("max_input_channels", 0)) > 0:
                    out.append((str(idx), str(dev.get("name", f"Input {idx}")), 100, False))
        except Exception:
            pass
    return out


def check_mic_health(device_id: str = "") -> dict | str:
    """Check active/selected microphone health.

    On Windows returns a dict using `sounddevice` (never calls Linux-only `pactl`):
      {"ok": bool, "device": str, "device_id": str, "warning": str, "backend": str, "sample_rate": int}
    On Linux returns a concise warning string (or '' if healthy) via `pactl`.
    """
    if sys.platform == "win32":
        result: dict = {
            "ok": False,
            "device": "",
            "device_id": (device_id or "").strip(),
            "warning": "",
            "backend": "sounddevice",
            "sample_rate": 0,
        }
        if not _has_sounddevice():
            result["warning"] = "sounddevice is not available; microphone check skipped."
            return result
        try:
            import sounddevice as sd

            target = (device_id or "").strip()
            dev_info = None
            if target:
                if target.isdigit():
                    idx = int(target)
                    dev_info = sd.query_devices(idx, kind="input")
                    result["device_id"] = str(idx)
                else:
                    for idx, dev in enumerate(sd.query_devices()):
                        if int(dev.get("max_input_channels", 0)) > 0 and target.lower() in str(dev.get("name", "")).lower():
                            dev_info = dev
                            result["device_id"] = str(idx)
                            break
            else:
                default_in = None
                try:
                    pair = sd.default.device
                    try:
                        default_in = pair[0]
                    except (TypeError, IndexError):
                        default_in = pair
                except Exception:
                    default_in = None
                if default_in is not None and int(default_in) >= 0:
                    dev_info = sd.query_devices(int(default_in), kind="input")
                    result["device_id"] = str(int(default_in))
                else:
                    dev_info = sd.query_devices(kind="input")

            if not dev_info or int(dev_info.get("max_input_channels", 0)) <= 0:
                result["warning"] = "No microphone input device detected."
                return result

            result["ok"] = True
            result["device"] = str(dev_info.get("name", ""))
            result["sample_rate"] = int(round(float(dev_info.get("default_samplerate", 0) or 0)))
            return result
        except Exception as exc:
            result["warning"] = f"Microphone check failed: {exc}"
            return result

    if not shutil.which("pactl"):
        return ""
    try:
        target = device_id.strip()
        if not target:
            r = subprocess.run(["pactl", "get-default-source"], capture_output=True, text=True, timeout=1.5)
            if r.returncode == 0:
                target = r.stdout.strip()
        for dev_id, lbl, vol, muted in list_input_devices():
            if not target or dev_id == target:
                if muted:
                    return f"Microphone muted ({lbl[:36]}) — unmute in Sound Settings or pick another mic."
                if vol < 50:
                    return f"Mic input is low ({vol}% on {lbl[:32]}) — raise gain if Live misses soft speech."
                return ""
    except Exception:
        pass
    return ""


def _has_sounddevice() -> bool:
    try:
        import sounddevice  # noqa: F401
        return True
    except Exception:
        return False


class AudioIO:
    """Full-duplex 24 kHz mono s16le PCM microphone capture & speaker playback."""

    def __init__(self, sample_rate: int = 24000, chunk_ms: int = 40, input_device: str = ""):
        self.sample_rate = sample_rate
        self.chunk_samples = int(sample_rate * chunk_ms / 1000)
        self.chunk_bytes = self.chunk_samples * 2
        self.input_device = (input_device or "").strip()
        self.muted = False
        self.mic_level = 0.0
        self.speaker_level = 0.0
        self._speaking_until = 0.0
        self.backend = "none"
        self._stop = threading.Event()
        self._play_q: queue.Queue[bytes | None] = queue.Queue(maxsize=250)
        self._threads: list[threading.Thread] = []
        self._procs: list[subprocess.Popen] = []
        self._proc_lock = threading.Lock()
        self._out_lock = threading.Lock()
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
            if self.input_device:
                rec_cmd.append(f"--device={self.input_device}")
            play_cmd = ["paplay", "--raw", "--format=s16le", f"--rate={self.sample_rate}", "--channels=1", "--latency-msec=30"]
        elif shutil.which("pw-record") and shutil.which("pw-play"):
            self.backend = "pipewire"
            rec_cmd = ["pw-record", "--format=s16", f"--rate={self.sample_rate}", "--channels=1"]
            if self.input_device:
                rec_cmd.extend(["--target", self.input_device])
            rec_cmd.append("-")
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

            dev_arg = None
            if self.input_device:
                dev_arg = int(self.input_device) if self.input_device.isdigit() else self.input_device
            self._sd_in = sd.RawInputStream(
                samplerate=self.sample_rate, channels=1, dtype="int16",
                blocksize=self.chunk_samples, callback=in_cb, device=dev_arg,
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
                with self._out_lock:
                    sd_out = self._sd_out
                    if sd_out is not None and not self._stop.is_set():
                        sd_out.write(chunk)
            except Exception:
                pass

    def _run_pipe_rec(self, cmd: list[str]) -> None:
        while not self._stop.is_set():
            proc = None
            try:
                proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
                with self._proc_lock:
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
                    with self._proc_lock:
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
                with self._proc_lock:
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
                    with self._proc_lock:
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
        sd_in = self._sd_in
        self._sd_in = None
        if sd_in is not None:
            try:
                sd_in.stop()
                sd_in.close()
            except Exception:
                pass
        with self._out_lock:
            sd_out = self._sd_out
            self._sd_out = None
            if sd_out is not None:
                try:
                    sd_out.stop()
                    sd_out.close()
                except Exception:
                    pass
        with self._proc_lock:
            procs = list(self._procs)
            self._procs.clear()
        for p in procs:
            if p.poll() is None:
                try:
                    p.terminate()
                    p.wait(timeout=0.5)
                except Exception:
                    try:
                        p.kill()
                    except Exception:
                        pass
        for t in self._threads:
            t.join(timeout=0.8)
        self._threads.clear()
