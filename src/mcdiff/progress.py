from __future__ import annotations

import itertools
import sys
import threading
import time
from typing import TextIO


def _human_bytes(value: int) -> str:
    amount = float(value)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if amount < 1024.0 or unit == "TB":
            if unit == "B":
                return f"{int(amount)} {unit}"
            return f"{amount:.1f} {unit}"
        amount /= 1024.0
    return f"{amount:.1f} PB"


class ByteProgressBar:
    def __init__(
        self,
        label: str,
        total_bytes: int | None,
        *,
        enabled: bool = True,
        stream: TextIO | None = None,
        width: int = 30,
    ) -> None:
        self.label = label
        self.total_bytes = total_bytes if total_bytes and total_bytes > 0 else None
        self.enabled = enabled
        self.stream = stream or sys.stderr
        self.width = width

        self.current_bytes = 0
        self._started_at = time.perf_counter()
        self._last_draw = 0.0
        self._last_line_length = 0
        self._is_tty = bool(getattr(self.stream, "isatty", lambda: False)())

        if self.enabled and not self._is_tty:
            self.stream.write(f"{self.label} ...\n")
            self.stream.flush()

    def _line(self) -> str:
        if self.total_bytes is not None:
            ratio = min(1.0, self.current_bytes / self.total_bytes)
            filled = int(self.width * ratio)
            bar = "#" * filled + "." * (self.width - filled)
            percent = f"{ratio * 100:6.2f}%"
            return (
                f"{self.label} [{bar}] {percent} "
                f"({_human_bytes(self.current_bytes)}/{_human_bytes(self.total_bytes)})"
            )
        return f"{self.label} {_human_bytes(self.current_bytes)}"

    def _draw(self, *, force: bool = False) -> None:
        if not self.enabled:
            return
        if not self._is_tty:
            return

        now = time.perf_counter()
        if not force and now - self._last_draw < 0.08:
            return

        line = self._line()
        padding = " " * max(0, self._last_line_length - len(line))
        self.stream.write("\r" + line + padding)
        self.stream.flush()
        self._last_line_length = len(line)
        self._last_draw = now

    def advance(self, chunk_bytes: int) -> None:
        if chunk_bytes <= 0:
            return
        self.current_bytes += chunk_bytes
        self._draw()

    def close(self) -> None:
        if not self.enabled:
            return

        elapsed = max(time.perf_counter() - self._started_at, 0.001)
        speed = _human_bytes(int(self.current_bytes / elapsed))

        if self._is_tty:
            line = f"{self._line()} at {speed}/s"
            padding = " " * max(0, self._last_line_length - len(line))
            self.stream.write("\r" + line + padding + "\n")
            self.stream.flush()
        else:
            self.stream.write(
                f"{self.label} complete: {_human_bytes(self.current_bytes)} at {speed}/s\n"
            )
            self.stream.flush()


class CountProgressBar:
    def __init__(
        self,
        label: str,
        total_steps: int,
        *,
        enabled: bool = True,
        stream: TextIO | None = None,
        width: int = 30,
    ) -> None:
        self.label = label
        self.total_steps = max(1, total_steps)
        self.enabled = enabled
        self.stream = stream or sys.stderr
        self.width = width

        self.current_step = 0
        self._last_line_length = 0
        self._is_tty = bool(getattr(self.stream, "isatty", lambda: False)())

        if self.enabled and not self._is_tty:
            self.stream.write(f"{self.label}: 0/{self.total_steps}\n")
            self.stream.flush()
        self._draw(force=True)

    def _line(self) -> str:
        ratio = min(1.0, self.current_step / self.total_steps)
        filled = int(self.width * ratio)
        bar = "#" * filled + "." * (self.width - filled)
        percent = f"{ratio * 100:6.2f}%"
        return f"{self.label} [{bar}] {percent} ({self.current_step}/{self.total_steps})"

    def _draw(self, *, force: bool = False) -> None:
        if not self.enabled or not self._is_tty:
            return
        line = self._line()
        padding = " " * max(0, self._last_line_length - len(line))
        self.stream.write("\r" + line + padding)
        if force and self.current_step >= self.total_steps:
            self.stream.write("\n")
        self.stream.flush()
        self._last_line_length = len(line)

    def advance(self, count: int = 1) -> None:
        self.current_step = min(self.total_steps, self.current_step + max(0, count))
        if not self.enabled:
            return
        if self._is_tty:
            self._draw()
        else:
            self.stream.write(f"{self.label}: {self.current_step}/{self.total_steps}\n")
            self.stream.flush()

    def close(self) -> None:
        if not self.enabled:
            return
        self.current_step = self.total_steps
        if self._is_tty:
            self._draw(force=True)
        else:
            self.stream.write(f"{self.label}: done ({self.total_steps}/{self.total_steps})\n")
            self.stream.flush()


class Spinner:
    _frames = ("|", "/", "-", "\\")

    def __init__(
        self,
        label: str,
        *,
        enabled: bool = True,
        stream: TextIO | None = None,
        interval_seconds: float = 0.1,
    ) -> None:
        self.label = label
        self.enabled = enabled
        self.stream = stream or sys.stderr
        self.interval_seconds = interval_seconds

        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._start_time = 0.0
        self._is_tty = bool(getattr(self.stream, "isatty", lambda: False)())
        self._last_line_length = 0

    def __enter__(self) -> "Spinner":
        self._start_time = time.perf_counter()
        if not self.enabled:
            return self

        if not self._is_tty:
            self.stream.write(f"{self.label} ...\n")
            self.stream.flush()
            return self

        self._thread = threading.Thread(target=self._spin, daemon=True)
        self._thread.start()
        return self

    def _spin(self) -> None:
        for frame in itertools.cycle(self._frames):
            if self._stop_event.is_set():
                break
            line = f"{self.label} {frame}"
            padding = " " * max(0, self._last_line_length - len(line))
            self.stream.write("\r" + line + padding)
            self.stream.flush()
            self._last_line_length = len(line)
            time.sleep(self.interval_seconds)

    def __exit__(self, exc_type, exc, exc_tb) -> bool:
        if not self.enabled:
            return False

        elapsed = max(time.perf_counter() - self._start_time, 0.0)

        if self._is_tty:
            self._stop_event.set()
            if self._thread is not None:
                self._thread.join(timeout=1.0)
            status = "failed" if exc_type else "done"
            line = f"{self.label} {status} in {elapsed:.1f}s"
            padding = " " * max(0, self._last_line_length - len(line))
            self.stream.write("\r" + line + padding + "\n")
            self.stream.flush()
            return False

        status = "failed" if exc_type else "done"
        self.stream.write(f"{self.label} {status} in {elapsed:.1f}s\n")
        self.stream.flush()
        return False
