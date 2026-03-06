#!/usr/bin/env python3

import queue
import shutil
import subprocess
import threading
import time
from array import array
from math import sqrt

SAMPLE_RATE = 16000
CHANNELS = 1
CHUNK_MS = 100
PIPEWIRE_TARGET = "alsa_input.usb-0600_ABKO_N550-00.mono-fallback"
WAV_HEADER_BYTES = 44
QUEUE_SIZE = 50


def pcm16_rms(data: bytes) -> int:
    samples = array("h")
    samples.frombytes(data)
    if not samples:
        return 0
    total = 0
    for sample in samples:
        total += sample * sample
    return int(sqrt(total / len(samples)))


class MicCapture:
    def __init__(self):
        self.q = queue.Queue(maxsize=QUEUE_SIZE)
        self.stop = threading.Event()
        self.proc = None
        self.stream_skip_bytes = 0
        self.reader = threading.Thread(target=self._reader, daemon=True)
        self.worker = threading.Thread(target=self._worker, daemon=True)

    def _start_recorder(self):
        if shutil.which("pw-record") is None:
            raise SystemExit("pw-record 없음 (pipewire-bin 설치 필요)")

        self.stream_skip_bytes = WAV_HEADER_BYTES
        self.proc = subprocess.Popen(
            [
                "pw-record",
                "--target",
                PIPEWIRE_TARGET,
                "--media-category",
                "Capture",
                "--media-role",
                "Communication",
                "--rate",
                str(SAMPLE_RATE),
                "--channels",
                str(CHANNELS),
                "--format",
                "s16",
                "-",
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            bufsize=0,
        )

        time.sleep(0.1)
        if self.proc.poll() is not None:
            message = self.proc.stderr.read().decode("utf-8", errors="replace").strip()
            raise SystemExit(message or f"pw-record 시작 실패: {PIPEWIRE_TARGET}")

    def _reader(self):
        chunk = int(SAMPLE_RATE * (CHUNK_MS / 1000.0)) * CHANNELS * 2
        out = self.proc.stdout
        skip = self.stream_skip_bytes

        while not self.stop.is_set():
            data = out.read(chunk)
            if not data:
                if self.proc.poll() is not None:
                    break
                continue

            if skip:
                if len(data) <= skip:
                    skip -= len(data)
                    continue
                data = data[skip:]
                skip = 0

            try:
                self.q.put_nowait(data)
            except queue.Full:
                try:
                    self.q.get_nowait()
                except queue.Empty:
                    pass
                try:
                    self.q.put_nowait(data)
                except queue.Full:
                    pass

    def _worker(self):
        last_print = 0.0

        while not self.stop.is_set():
            try:
                data = self.q.get(timeout=0.5)
            except queue.Empty:
                continue

            rms = pcm16_rms(data)
            now = time.time()
            if now - last_print >= 0.5:
                bar_len = min(30, rms // 800)
                print(f"rms={rms:5d} |" + ("#" * bar_len), flush=True)
                last_print = now

            _ = data

    def run(self):
        self._start_recorder()
        self.reader.start()
        self.worker.start()
        print(f"capture start from {PIPEWIRE_TARGET} (Ctrl+C to stop)", flush=True)
        print("say something -> rms number should go up", flush=True)

        while not self.stop.is_set():
            self.stop.wait(timeout=0.5)

    def shutdown(self):
        self.stop.set()

        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=1)
            except subprocess.TimeoutExpired:
                self.proc.kill()

        self.reader.join(timeout=1)
        self.worker.join(timeout=1)


if __name__ == "__main__":
    app = MicCapture()
    try:
        app.run()
    except KeyboardInterrupt:
        pass
    finally:
        app.shutdown()
        print("capture stop", flush=True)
