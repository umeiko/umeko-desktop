"""Phased startup scheduling and monotonic phase diagnostics for Umeko Desktop."""
from __future__ import annotations

from collections import OrderedDict
import logging
import os
import sys
import time

from PySide6.QtCore import QObject, Property, QTimer, Signal, Slot

log = logging.getLogger(__name__)

_PROCESS_START = time.monotonic()

DEFAULT_PHASE1_DELAY_MS = 120
DEFAULT_PHASE2_DELAY_MS = 1200
DEFAULT_PHASE3_DELAY_MS = 6000
DEFAULT_FALLBACK_DELAY_MS = 250


def set_process_start(timestamp: float | None = None) -> float:
    """Anchor the startup monotonic clock (typically at the top of main.py)."""
    global _PROCESS_START
    _PROCESS_START = time.monotonic() if timestamp is None else float(timestamp)
    return _PROCESS_START


def process_start() -> float:
    return _PROCESS_START


_FALSE_TOKENS = frozenset(("0", "false", "no", "off"))
_TRUE_TOKENS = frozenset(("1", "true", "yes"))


def _diagnostics_target() -> str | None:
    raw = os.environ.get("UMEKO_STARTUP_DIAGNOSTICS")
    if raw is None:
        return None
    stripped = raw.strip()
    if not stripped:
        return None
    lowered = stripped.lower()
    if lowered in _FALSE_TOKENS:
        return None
    if lowered in _TRUE_TOKENS:
        target = (os.environ.get("UMEKO_DIAGNOSTICS") or "").strip()
        return target or None
    return stripped


def diagnostics_enabled() -> bool:
    return _diagnostics_target() is not None


def _format_value(value) -> str:
    text = str(value).replace("\r", " ").replace("\n", " ").strip()
    if not text:
        return '""'
    if any(ch.isspace() for ch in text):
        return '"' + text.replace('"', "'") + '"'
    return text


def record_startup_phase(name: str, *, duration_ms: float | None = None, **fields) -> str | None:
    """Emit a structured STARTUP_PHASE line when UMEKO_STARTUP_DIAGNOSTICS is opted in."""
    target = _diagnostics_target()
    if not target:
        return None
    elapsed_ms = max(0.0, (time.monotonic() - _PROCESS_START) * 1000.0)
    parts = [f"STARTUP_PHASE name={name}", f"elapsed_ms={elapsed_ms:.1f}"]
    if duration_ms is not None:
        parts.append(f"duration_ms={max(0.0, float(duration_ms)):.1f}")
    for key, value in fields.items():
        if value is not None:
            parts.append(f"{key}={_format_value(value)}")
    line = " ".join(parts)
    try:
        with open(target, "a", encoding="utf-8") as handle:
            handle.write(line + "\n")
    except OSError:
        pass
    return line


def env_delay_ms(env_names: tuple[str, ...], default: int) -> int:
    for name in env_names:
        raw = os.environ.get(name)
        if raw is None or not raw.strip():
            continue
        try:
            return max(0, int(raw.strip()))
        except ValueError:
            continue
    return default


class StartupScheduler(QObject):
    """Coordinate post-first-frame phased startup tasks with on-demand wake-up.

    Phase 0 runs synchronously before first paint (minimal UI + cached state).
    Phase 1 runs shortly after first interactive frame (bridge/index/workers).
    Phase 2 runs after UI settles (warmups: sandbox status, local capabilities,
    transcript worker, SettingsPage async preload).
    Phase 3 runs during background idle (low-priority post-update cleanup,
    automatic update checks).

    Any registered task can be triggered immediately on demand via ``run_now``
    if the user interacts with that subsystem before its phase timer fires.
    """

    firstFrameReadyChanged = Signal()
    phase1ReadyChanged = Signal()
    phase2ReadyChanged = Signal()
    phase3ReadyChanged = Signal()

    def __init__(
        self,
        parent=None,
        *,
        phase1_delay_ms: int | None = None,
        phase2_delay_ms: int | None = None,
        phase3_delay_ms: int | None = None,
        fallback_delay_ms: int | None = None,
    ):
        super().__init__(parent)
        self._phase_delays = {
            1: (
                max(0, int(phase1_delay_ms))
                if phase1_delay_ms is not None
                else env_delay_ms(("UMEKO_STARTUP_PHASE1_DELAY_MS",), DEFAULT_PHASE1_DELAY_MS)
            ),
            2: (
                max(0, int(phase2_delay_ms))
                if phase2_delay_ms is not None
                else env_delay_ms(("UMEKO_STARTUP_PHASE2_DELAY_MS",), DEFAULT_PHASE2_DELAY_MS)
            ),
            3: (
                max(0, int(phase3_delay_ms))
                if phase3_delay_ms is not None
                else env_delay_ms(
                    ("UMEKO_UPDATE_CLEANUP_DELAY_MS", "UMEKO_STARTUP_PHASE3_DELAY_MS"),
                    DEFAULT_PHASE3_DELAY_MS,
                )
            ),
        }
        self._fallback_delay_ms = (
            max(0, int(fallback_delay_ms))
            if fallback_delay_ms is not None
            else env_delay_ms(("UMEKO_STARTUP_FALLBACK_DELAY_MS",), DEFAULT_FALLBACK_DELAY_MS)
        )
        self._tasks: dict[int, OrderedDict[str, object]] = {1: OrderedDict(), 2: OrderedDict(), 3: OrderedDict()}
        self._completed: set[str] = set()
        self._first_frame_ready = False
        self._reached_phase = 0
        self._closed = False
        self._fallback_timer = QTimer(self)
        self._fallback_timer.setSingleShot(True)
        self._fallback_timer.timeout.connect(lambda: self.notify_first_frame(source="fallback"))
        self._phase_timers: dict[int, QTimer] = {}
        for phase in (1, 2, 3):
            timer = QTimer(self)
            timer.setSingleShot(True)
            timer.timeout.connect(lambda p=phase: self._run_phase(p))
            self._phase_timers[phase] = timer

    @Property(bool, notify=firstFrameReadyChanged)
    def firstFrameReady(self) -> bool:
        return self._first_frame_ready

    @Property(bool, notify=phase1ReadyChanged)
    def phase1Ready(self) -> bool:
        return self._reached_phase >= 1

    @Property(bool, notify=phase2ReadyChanged)
    def phase2Ready(self) -> bool:
        return self._reached_phase >= 2

    @Property(bool, notify=phase3ReadyChanged)
    def phase3Ready(self) -> bool:
        return self._reached_phase >= 3

    def phase_delay_ms(self, phase: int) -> int:
        return self._phase_delays[phase]

    def has_pending(self, key: str) -> bool:
        return any(key in bucket for bucket in self._tasks.values())

    def completed(self, key: str) -> bool:
        return key in self._completed

    def schedule(self, phase: int, key: str, callback) -> None:
        if phase not in self._tasks:
            raise ValueError(f"Unsupported startup phase: {phase}")
        if self._closed or key in self._completed:
            return
        for bucket in self._tasks.values():
            bucket.pop(key, None)
        self._tasks[phase][key] = callback
        if self._reached_phase >= phase:
            QTimer.singleShot(0, self, lambda k=key: self.run_now(k))

    def cancel(self, key: str) -> bool:
        removed = False
        for bucket in self._tasks.values():
            if bucket.pop(key, None) is not None:
                removed = True
        self._completed.add(key)
        return removed

    def run_now(self, key: str) -> bool:
        """Immediately execute a scheduled task on demand (at most once)."""
        if self._closed or key in self._completed:
            return False
        callback = None
        for bucket in self._tasks.values():
            if key in bucket:
                callback = bucket.pop(key)
                break
        if callback is None:
            return False
        self._completed.add(key)
        started = time.monotonic()
        try:
            callback()
        except Exception:
            log.exception("Deferred startup task failed: %s", key)
            record_startup_phase(
                f"task_{key}",
                duration_ms=(time.monotonic() - started) * 1000.0,
                status="error",
            )
            return True
        record_startup_phase(
            f"task_{key}",
            duration_ms=(time.monotonic() - started) * 1000.0,
            status="ok",
        )
        return True

    def arm_fallback(self, delay_ms: int | None = None, *, reset: bool = False) -> None:
        """Start (or restart) a fallback timer in case the window is hidden/tray/offscreen."""
        if self._closed or self._first_frame_ready:
            return
        interval = self._fallback_delay_ms if delay_ms is None else max(0, int(delay_ms))
        if reset or not self._fallback_timer.isActive():
            self._fallback_timer.start(interval)

    @Slot()
    def notify_first_frame(self, source: str = "frame_swapped") -> None:
        if self._closed or self._first_frame_ready:
            return
        self._fallback_timer.stop()
        self._first_frame_ready = True
        record_startup_phase("first_frame_ready", source=source)
        self.firstFrameReadyChanged.emit()
        for phase in (1, 2, 3):
            self._phase_timers[phase].start(self._phase_delays[phase])

    def _run_phase(self, phase: int) -> None:
        if self._closed or phase <= self._reached_phase:
            return
        started = time.monotonic()
        self._reached_phase = phase
        if phase == 1:
            self.phase1ReadyChanged.emit()
        elif phase == 2:
            self.phase2ReadyChanged.emit()
        elif phase == 3:
            self.phase3ReadyChanged.emit()
        keys = list(self._tasks[phase].keys())
        executed = 0
        for key in keys:
            if self._closed:
                break
            if self.run_now(key):
                executed += 1
        phase_names = {
            1: "phase1_interactive",
            2: "phase2_warmups",
            3: "phase3_deferred_maintenance",
        }
        record_startup_phase(
            phase_names.get(phase, f"phase{phase}"),
            duration_ms=(time.monotonic() - started) * 1000.0,
            tasks=executed,
        )

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._fallback_timer.stop()
        for timer in self._phase_timers.values():
            timer.stop()
        for bucket in self._tasks.values():
            bucket.clear()
