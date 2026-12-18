"""Transfer controller independent of Tkinter.

The native engine runs on a worker thread. Progress callbacks arrive on that
thread and are placed in a bounded queue; the GUI drains the queue from the Tk
main thread only. Payload data never enters Python.
"""

from __future__ import annotations

import math
import os
import sys
from types import ModuleType
from collections import deque
import stat
import threading
import time
from dataclasses import dataclass, replace
from pathlib import Path, PureWindowsPath
from typing import Any, Callable, Optional

STRATEGIES = ("buffered", "preallocate", "kernel", "async", "pipeline", "direct")
NATIVE_API_VERSION = 2


class NativeCompatibilityError(RuntimeError):
    """The loaded extension cannot satisfy the GUI's planning contract."""


def _native_identity(engine: Any) -> str:
    path = getattr(engine, "__file__", None) or "unknown module path"
    version = getattr(engine, "API_VERSION", None)
    return f"API_VERSION={version if version is not None else 'missing'}, module={path}, Python ABI={sys.implementation.cache_tag}"
FLUSHING_CHECKPOINT = "flushing_checkpoint"
SAVING_CHECKPOINT = "saving_checkpoint"
PHASES = (
    "copying",
    FLUSHING_CHECKPOINT,
    SAVING_CHECKPOINT,
    "flushing",
    "publishing",
    "verifying",
    "verified",
)

IDLE = "idle"
PLANNING = "planning"
COPYING = "copying"
FLUSHING = "flushing"
PUBLISHING = "publishing"
VERIFYING = "verifying"
COMPLETED = "completed"
PAUSED = "paused"
CANCELLED = "cancelled"
FAILED = "failed"

TERMINAL = frozenset({COMPLETED, PAUSED, CANCELLED, FAILED})


def destination_path(source: str, folder: str, custom_name: str) -> str:
    if not source or not folder:
        raise ValueError("Choose a source and a destination folder.")
    name = custom_name or Path(source).name
    if not name or name in (".", "..") or Path(name).name != name:
        raise ValueError("Enter a single destination name.")
    if os.name == "nt" and (any(ch in '<>"|?*:' or ord(ch) < 32 for ch in name)
                            or name.endswith((" ", ".")) or
                            (os.path.isreserved(name) if hasattr(os.path, "isreserved")
                             else PureWindowsPath(name).is_reserved())):
        raise ValueError("Choose a filename supported by Windows.")
    return str(Path(folder) / name)


@dataclass(frozen=True)
class Snapshot:
    state: str = IDLE
    bytes_done: int = 0
    bytes_total: int = 0
    files_done: int = 0
    files_total: int = 0
    current: str = ""
    speed_bps: float = 0.0
    eta_seconds: Optional[float] = None
    display_speed_bps: float = 0.0
    display_eta_seconds: Optional[float] = None
    message: str = ""
    strategy_requested: str = ""
    strategy_used: str = ""
    fallback: bool = False
    notes: str = ""
    planned_strategy: str = ""
    reason: str = ""
    average_bps: Optional[float] = None
    peak_bps: Optional[float] = None
    end_to_end_bps: Optional[float] = None
    elapsed_seconds: float = 0
    active_seconds: float = 0
    paused_seconds: float = 0
    started: float = 0
    sampled_at: float = 0
    last_progress_at: float = 0
    samples: tuple[tuple[float, float], ...] = ()
    verification: str = "—"
    pause_available: bool = False
    resumed: bool = False
    resumed_from: int = 0

    @property
    def fraction(self) -> float:
        if self.bytes_total <= 0:
            return 1.0 if self.state == COMPLETED else 0.0
        return min(1.0, self.bytes_done / self.bytes_total)

    @property
    def wall_seconds(self) -> float:
        return self.elapsed_seconds + self.paused_seconds

    @property
    def running(self) -> bool:
        return self.state in (
            PLANNING,
            COPYING,
            FLUSHING_CHECKPOINT,
            SAVING_CHECKPOINT,
            FLUSHING,
            PUBLISHING,
            VERIFYING,
        )

    @property
    def resumable(self) -> bool:
        return self.state == PAUSED


def _format_bytes(value: float) -> str:
    units = ("B", "KiB", "MiB", "GiB", "TiB")
    amount = float(value)
    for unit in units:
        if amount < 1024.0 or unit == units[-1]:
            return f"{amount:.1f} {unit}" if unit != "B" else f"{int(amount)} B"
        amount /= 1024.0
    return f"{amount:.1f} TiB"


def describe(snapshot: Snapshot) -> str:
    """Single human-readable status line; contains no completion claim early."""
    labels = {
        IDLE: "Ready",
        PLANNING: "Planning",
        COPYING: "Copying",
        FLUSHING_CHECKPOINT: "Flushing checkpoint",
        SAVING_CHECKPOINT: "Saving checkpoint",
        FLUSHING: "Finalizing destination",
        PUBLISHING: "Publishing",
        VERIFYING: "Verifying",
        COMPLETED: "Completed",
        PAUSED: "Paused (resumable)",
        CANCELLED: "Cancelled",
        FAILED: "Failed",
    }
    label = labels.get(snapshot.state, snapshot.state)
    if snapshot.running and snapshot.bytes_total:
        detail = (
            f"{_format_bytes(snapshot.bytes_done)} of {_format_bytes(snapshot.bytes_total)}"
        )
        if snapshot.files_total > 1:
            detail += f" ({snapshot.files_done}/{snapshot.files_total} files)"
        return f"{label}: {detail}"
    return label


class TransferController:
    """Owns one worker transfer and exposes a queue of UI events.

    ``engine`` is any object with a ``copy`` method matching the
    ``turbotransfer.copy`` signature. Tests inject a fake; the app uses the
    native module.
    """

    def __init__(
        self,
        engine: Any = None,
        *,
        queue_size: int = 256,
        on_event: Optional[Callable[[dict], None]] = None,
    ) -> None:
        self._engine = engine
        if queue_size < 1:
            raise ValueError("The event queue must have a positive capacity.")
        # A planned event, a pause and a terminal event have reserved space
        # even when the renderer requests only one progress slot.
        self._events = deque()
        self._event_limit = queue_size + 3
        self._event_ready = threading.Condition()
        self._on_event = on_event
        self._lock = threading.Lock()
        self._thread: Optional[threading.Thread] = None
        self._cancel = threading.Event()
        self._continue_tree = threading.Event()
        self._continue_tree.set()
        self._tree = False
        self._discard = False
        self._resume = False
        self._verify = False
        self._snapshot = Snapshot()
        self._request = None
        self._started = time.monotonic()
        self._initial_offset = None
        self._copy_bytes = 0
        self._copy_seconds = 0.0
        self._paused_seconds = 0.0
        self._pause_started: Optional[float] = None
        self._smooth_bps: Optional[float] = None
        self._smooth_eta: Optional[float] = None
        self._smooth_at: Optional[float] = None
        self._samples: deque[tuple[float, float]] = deque(maxlen=120)

    # -- engine ---------------------------------------------------------
    def _module(self) -> Any:
        if self._engine is None:
            try:
                import turbotransfer  # imported lazily; native extension
            except (ImportError, OSError) as error:
                raise NativeCompatibilityError(
                    f"Native engine unavailable: {error}. Python ABI={sys.implementation.cache_tag}."
                ) from error

            self._engine = turbotransfer
        # Plain Python test engines can implement the same protocol without an
        # extension version. Actual native modules must declare the ABI contract.
        if isinstance(self._engine, ModuleType) or getattr(self._engine, "__file__", ""):
            version = getattr(self._engine, "API_VERSION", None)
            if type(version) is not int or version != NATIVE_API_VERSION:
                raise NativeCompatibilityError(
                    f"Incompatible native engine: {_native_identity(self._engine)} "
                    f"(requires API_VERSION={NATIVE_API_VERSION}). Install the matching native extension."
                )
        return self._engine

    def check_native(self) -> str:
        """Validate the packaged extension and return its loaded identity."""
        return _native_identity(self._module())

    def preview(self, source, folder, name, strategy, allow_fallback, smart=True,
                chunk_kib=0, preallocate=False, cancelled=None):
        """Read metadata for the current selection on a background thread."""
        info = {}
        try:
            if source:
                status = Path(source).stat()
                if stat.S_ISREG(status.st_mode):
                    info["size"] = status.st_size
            engine = self._module()
            if source and folder:
                destination = destination_path(source, folder, name)
                if not Path(folder).is_dir():
                    raise ValueError("Choose an existing destination folder.")
                try:
                    plan = engine.plan(source, destination, strategy, allow_fallback, True,
                                       smart=smart and not strategy,
                                       chunk_kib=0 if smart else chunk_kib,
                                       preallocate=preallocate, cancelled=cancelled)
                except TypeError as error:
                    raise NativeCompatibilityError(
                        f"Native planning API mismatch: {_native_identity(engine)}. "
                        "The extension must support the cancelled callback."
                    ) from error
                info["plan"] = plan
                if plan.get("valid"):
                    info["capabilities"] = plan.get("capabilities", {})
                    info["smart"] = plan.get("smart_config", {})
                    return info
                if cancelled and cancelled():
                    return {}
                info["error"] = plan.get("error", "Unable to plan this transfer.")
                plan_caps = plan.get("capabilities") or {}
                if any((vol or {}).get("filesystem") or (vol or {}).get("total_bytes")
                       for vol in plan_caps.values() if isinstance(vol, dict)):
                    info["capabilities"] = plan_caps
                    if plan.get("smart_config"):
                        info["smart"] = plan["smart_config"]
                    return info
            detect = getattr(engine, "detect_volume", None)
            if (source or folder) and detect is not None:
                capabilities = {}
                for key, path in (("source", source), ("destination", folder)):
                    if path:
                        capabilities[key] = detect(path)
                info["capabilities"] = capabilities
            elif (source or folder) and hasattr(engine, "detect_capabilities"):
                caps = engine.detect_capabilities(source or folder, folder or source)
                info["capabilities"] = {key: caps[key] for key, path in
                                        (("source", source), ("destination", folder)) if path}
        except (OSError, ValueError, ImportError, RuntimeError) as error:
            info["error"] = str(error)
        return info

    # -- public state ---------------------------------------------------
    @property
    def snapshot(self) -> Snapshot:
        with self._lock:
            return self._snapshot

    @property
    def busy(self) -> bool:
        thread = self._thread
        return thread is not None and thread.is_alive()

    @property
    def can_resume(self) -> bool:
        return self._request is not None and self.snapshot.state == PAUSED and (
            (self._tree and not self._continue_tree.is_set()) or not self.busy
        )

    def drain(self) -> list[dict]:
        """Returns all pending events and updates the snapshot. Call on the
        main thread only; it never blocks."""
        with self._event_ready:
            events = list(self._events)
            self._events.clear()
            self._event_ready.notify_all()
        if self._on_event is not None:
            for event in events:
                self._on_event(event)
        return events

    # -- commands -------------------------------------------------------
    def start(
        self,
        source: str,
        destination: str,
        *,
        strategy: str = "",
        allow_fallback: bool = False,
        use_profile: bool = True,
        verify: bool = False,
        resume: bool = False,
        preallocate: bool = False,
        retries: int = 0,
        chunk_kib: int = 4096,
        smart: bool = False,
    ) -> bool:
        if self.busy:
            return False
        if strategy and strategy not in STRATEGIES:
            raise ValueError(f"unknown strategy {strategy!r}")
        if not (0 if smart else 1) <= chunk_kib <= 65536:
            raise ValueError("Use 1–65536 KiB per chunk and 0–5 retries.")
        if not 0 <= retries <= 5:
            raise ValueError("Use 1–65536 KiB per chunk and 0–5 retries.")
        self._cancel.clear()
        self._discard = False
        self._resume = resume
        self._verify = verify
        self._continue_tree.set()
        self._tree = False
        previous = self.snapshot
        request = (source, destination, strategy, allow_fallback, use_profile, verify, resume,
                   preallocate, retries, chunk_kib, smart)
        self._continuation = previous.state == PAUSED and request == self._request
        self._request = request
        if not self._continuation:
            self._effective = None
            self._started = time.monotonic()
            self._initial_offset = None
            self._copy_bytes = 0
            self._copy_seconds = 0.0
            self._paused_seconds = 0.0
            self._pause_started = None
            self._smooth_bps = None
            self._smooth_eta = None
            self._smooth_at = None
            self._samples.clear()
        elif self._pause_started is not None:
            self._paused_seconds += max(0.0, time.monotonic() - self._pause_started)
            self._pause_started = None
        self._segment = None
        self._sample_file = None
        self._last_emit = 0.0
        self._last_bytes = 0
        with self._lock:
            self._snapshot = Snapshot(
                state=PLANNING,
                bytes_done=previous.bytes_done if self._continuation else 0,
                bytes_total=previous.bytes_total if self._continuation else 0,
                files_done=previous.files_done if self._continuation else 0,
                files_total=previous.files_total if self._continuation else 0,
                strategy_requested=strategy or "automatic",
                started=self._started,
                last_progress_at=self._started,
                samples=tuple(self._samples),
                verification="Pending" if verify else "Off",
                current=source,
                peak_bps=previous.peak_bps if self._continuation else None,
                average_bps=previous.average_bps if self._continuation else None,
                active_seconds=previous.active_seconds if self._continuation else 0,
                paused_seconds=self._paused_seconds,
            )
        self._thread = threading.Thread(
            target=self._worker,
            args=request,
            name="turbo-transfer",
            daemon=True,
        )
        self._thread.start()
        return True

    def pause(self) -> bool:
        """Stops at the next safe point and keeps a validated checkpoint."""
        if not self.busy or not self._resume:
            return False
        with self._lock:
            if (self._cancel.is_set() or not self._continue_tree.is_set() or
                    not self._snapshot.pause_available):
                return False
        self._discard = False
        if self._tree:
            self._continue_tree.clear()
        else:
            self._cancel.set()
        return True

    def resume(self) -> bool:
        """Continues exactly the paused request or held folder worker."""
        if self.busy:
            return self.continue_tree()
        if self.snapshot.state != PAUSED or self._request is None:
            return False
        (source, destination, strategy, allow_fallback, use_profile, verify, resume,
         preallocate, retries, chunk_kib, smart) = self._request
        return self.start(source, destination, strategy=strategy, allow_fallback=allow_fallback,
                          use_profile=use_profile, verify=verify, resume=resume,
                          preallocate=preallocate, retries=retries, chunk_kib=chunk_kib,
                          smart=smart)

    def continue_tree(self) -> bool:
        if not self._tree or not self.busy or not self.can_resume:
            return False
        if self._pause_started is not None:
            self._paused_seconds += max(0.0, time.monotonic() - self._pause_started)
            self._pause_started = None
        self._continue_tree.set()
        return True

    def cancel(self) -> bool:
        """Stops at the next safe point and discards partial staging.

        A single-file worker that already stopped on a pause can be discarded
        from the main thread: no worker remains, so only its validated
        checkpoint and staging file are removed.
        """
        if self.busy:
            self._discard = True
            self._cancel.set()
            self._continue_tree.set()
            return True
        if self.snapshot.state == PAUSED and self._request is not None:
            self._thread = threading.Thread(target=self._discard_paused, name="turbo-discard",
                                            daemon=True)
            self._thread.start()
            return True
        return False

    def _discard_paused(self) -> bool:
        request = self._request
        self._request = None
        now = time.monotonic()
        if self._pause_started is not None:
            self._paused_seconds += max(0.0, now - self._pause_started)
            self._pause_started = None
        error = ""
        if request is not None:
            engine = self._engine
            if engine is None:
                try:
                    engine = self._module()
                except (ImportError, OSError):
                    engine = None
            discard = getattr(engine, "discard_checkpoint", None) if engine is not None else None
            if discard is not None:
                try:
                    if not discard(request[0], request[1]):
                        error = "No owned checkpoint could be removed."
                except Exception as failure:  # noqa: BLE001 - surfaced in the notice
                    error = str(failure)
        message = "Paused transfer discarded."
        if error:
            message = f"Cancelled. The checkpoint may remain. {error}"
        self._publish({
            "kind": "finished",
            "state": CANCELLED,
            "message": message,
            "bytes_done": 0,
            "files_done": 0,
            "verification": "Incomplete" if self._verify else "Off",
            "elapsed_seconds": now - self._started - self._paused_seconds,
            "paused_seconds": self._paused_seconds,
            "active_seconds": self._copy_seconds,
            "end_to_end_bps": None,
            "average_bps": self._copy_bytes / self._copy_seconds if self._copy_seconds else None,
            "pause_available": False,
        })
        return True

    def reset(self) -> None:
        if self.busy:
            raise RuntimeError("cannot reset while a transfer is running")
        self._request = None
        self._paused_seconds = 0.0
        self._pause_started = None
        self._samples.clear()
        with self._lock:
            self._snapshot = Snapshot()

    # -- worker ---------------------------------------------------------
    def _worker(
        self,
        source: str,
        destination: str,
        strategy: str,
        allow_fallback: bool,
        use_profile: bool,
        verify: bool,
        resume: bool,
        preallocate: bool,
        retries: int,
        chunk_kib: int,
        smart: bool,
    ) -> None:
        try:
            engine = self._module()
            if self._effective is not None:
                strategy, chunk_kib, preallocate, allow_fallback = self._effective
                smart = use_profile = False
            if hasattr(engine, "plan"):
                try:
                    plan = engine.plan(
                        source, destination, strategy, allow_fallback, use_profile, smart=smart,
                        chunk_kib=chunk_kib, preallocate=preallocate, cancelled=self._cancel.is_set
                    )
                except TypeError as error:
                    raise NativeCompatibilityError(
                        f"Native planning API mismatch: {_native_identity(engine)}. "
                        "The extension must support the cancelled callback."
                    ) from error
                if self._cancel.is_set():
                    self._finish({"cancelled": True})
                    return
                if not plan.get("valid", False):
                    self._publish(
                        {
                            "kind": "failed",
                            "state": FAILED,
                            "error": str(plan.get("error", "the transfer plan is not valid")),
                            "error_type": "PlanError",
                        }
                    )
                    return
                total = int(plan.get("bytes", 0) or 0)
                capabilities = plan.get("capabilities") or {}
                volume = capabilities.get("destination") or {}
                free = int(volume.get("free_bytes", 0) or 0)
                self._tree = bool(plan.get("source_is_directory"))
                required = total
                if resume and not self._tree and free < total and hasattr(engine, "inspect_checkpoint"):
                    checkpoint = engine.inspect_checkpoint(source, destination)
                    if checkpoint.get("usable"):
                        required -= checkpoint["offset"]
                if (free or volume.get("total_bytes")) and free < required:
                    self._publish(
                        {
                            "kind": "failed",
                            "state": FAILED,
                            "error": (
                                f"destination has {_format_bytes(free)} free but "
                                f"{_format_bytes(required)} is required"
                            ),
                            "error_type": "InsufficientSpace",
                        }
                    )
                    return
                if smart:
                    strategy = plan.get("strategy") or strategy or "buffered"
                    chunk_kib = int(plan.get("chunk_kib") or chunk_kib or 4096)
                    preallocate = bool(plan.get("preallocate", preallocate))
                    allow_fallback = bool(plan.get("allow_fallback", True))
                    self._effective = (strategy, chunk_kib, preallocate, allow_fallback)
                    smart = use_profile = False
                raw_notes = plan.get("notes", "")
                if isinstance(raw_notes, (list, tuple)):
                    notes = "; ".join(str(item) for item in raw_notes if item)
                else:
                    notes = str(raw_notes)
                reason = str(plan.get("reason", ""))
                if reason:
                    notes = f"{reason}; {notes}" if notes else reason
                self._publish(
                    {
                        "kind": "planned",
                        "state": PLANNING,
                        "bytes_total": total,
                        "files_total": int(plan.get("files", 0) or 0),
                        "planned_strategy": str(plan.get("strategy", "")),
                        "reason": reason,
                        "plan": plan,
                        "fallback": bool(plan.get("fallback", False)),
                        "notes": notes,
                    }
                )
            outcome = engine.copy(
                source,
                destination,
                strategy,
                allow_fallback,
                use_profile,
                verify,
                resume,
                preallocate,
                retries,
                chunk_kib,
                self._progress,
                self._cancel.is_set,
                self._discard_partial,
                smart=smart,
            )
            if outcome.get("cancelled") and not self._discard and resume and not self._tree:
                if hasattr(engine, "inspect_checkpoint"):
                    checkpoint = engine.inspect_checkpoint(source, destination)
                    if not checkpoint.get("usable"):
                        raise RuntimeError(checkpoint.get("reason") or "No usable checkpoint for Resume.")
                    outcome["checkpoint_bytes"] = checkpoint["offset"]
        except BaseException as error:  # noqa: BLE001 - reported to the UI
            name = type(error).__name__
            message = str(error) or name
            self._publish(
                {
                    "kind": "failed",
                    "error": message,
                    "error_type": name,
                    "state": FAILED,
                }
            )
            return
        self._finish(outcome)

    def _finish(self, outcome: dict) -> None:
        previous = self.snapshot
        message = ""
        if outcome.get("errors"):
            state = FAILED
            message = outcome.get("first_error") or f"{outcome['errors']} file(s) failed"
        elif outcome.get("cancelled"):
            state = CANCELLED if self._discard or not self._resume else PAUSED
        elif self._verify and not outcome.get("verified"):
            state = FAILED
            message = "Verification did not complete. The destination is not confirmed."
        else:
            state = COMPLETED
        now = time.monotonic()
        if self._pause_started is not None and state != PAUSED:
            self._paused_seconds += max(0.0, now - self._pause_started)
            self._pause_started = None
        elapsed = now - self._started - self._paused_seconds
        size = int(outcome.get("bytes", 0))
        prefix = (self._initial_offset or 0) if self._continuation else int(outcome.get("resumed_from", 0))
        if state == PAUSED:
            size = outcome.get("checkpoint_bytes", previous.bytes_done)
            self._copy_average(size, now, commit=True)
            self._pause_started = now
        rate = None
        if state == COMPLETED and elapsed > 0 and not (self._tree and outcome.get("resumed")):
            rate = max(0, size - prefix) / elapsed
        resumed = bool(outcome.get("resumed")) or previous.resumed
        resumed_from = int(outcome.get("resumed_from") or previous.resumed_from)
        self._publish({
            "kind": "failed" if state == FAILED else "finished", "state": state,
            "outcome": outcome, "message": message,
            "bytes_done": size, "files_done": int(outcome.get("files", 0)),
            "strategy_used": outcome.get("strategy_used", ""),
            "fallback": previous.fallback or bool(outcome.get("fallback")),
            "notes": outcome.get("notes") or previous.reason,
            "elapsed_seconds": elapsed, "end_to_end_bps": rate,
            "average_bps": self._copy_bytes / self._copy_seconds if self._copy_seconds else previous.average_bps,
            "active_seconds": self._active_copy_seconds(now),
            "paused_seconds": self._paused_seconds,
            "resumed": resumed,
            "resumed_from": resumed_from,
            "verification": ("Verified" if state == COMPLETED and outcome.get("verified")
                             else "Incomplete" if self._verify else "Off"),
        })

    def _discard_partial(self) -> bool:
        return self._discard

    def _copy_average(self, done, now, commit=False):
        if self._segment is None:
            return self._copy_bytes / self._copy_seconds if self._copy_seconds else None
        _, offset, start = self._segment
        size = self._copy_bytes + max(0, done - offset)
        seconds = self._copy_seconds + now - start
        if commit:
            self._copy_bytes, self._copy_seconds = size, seconds
            self._segment = None
        return size / seconds if seconds else None

    def _active_copy_seconds(self, now: float) -> float:
        if self._segment is None:
            return self._copy_seconds
        return self._copy_seconds + max(0.0, now - self._segment[2])

    def _progress(self, update: dict) -> None:
        phase = str(update.get("phase", COPYING))
        subphase = str(update.get("subphase") or update.get("sub_phase") or "")
        if subphase in (FLUSHING_CHECKPOINT, SAVING_CHECKPOINT):
            state = subphase
        else:
            state = VERIFYING if phase == "verified" else phase
        if state not in PHASES:
            state = COPYING
        if self._tree and not self._continue_tree.is_set() and not self._cancel.is_set():
            held_at = time.monotonic()
            self._pause_started = held_at
            self._publish({"kind": "held", "state": PAUSED, "speed_bps": 0.0,
                           "eta_seconds": None, "display_speed_bps": 0.0,
                           "display_eta_seconds": None, "pause_available": False,
                           "elapsed_seconds": held_at - self._started - self._paused_seconds,
                           "active_seconds": self._active_copy_seconds(held_at),
                           "paused_seconds": self._paused_seconds})
            self._continue_tree.wait()
            self._sample_file = None
            if self._segment:
                path, offset, start = self._segment
                self._segment = (path, offset, start + (time.monotonic() - held_at))

        now = time.monotonic()
        done = int(update.get("bytes_done", 0))
        total = int(update.get("bytes_total", 0))
        current = str(update.get("current", ""))
        if state == COPYING and (self._segment is None or self._segment[0] != current):
            self._segment = (current, done, now)
            if self._initial_offset is None:
                self._initial_offset = done
        previous = self.snapshot
        last_progress_at = previous.last_progress_at or self._started
        if state != previous.state or done > previous.bytes_done:
            last_progress_at = now
        speed = previous.speed_bps
        sample = {}
        # Only measure deltas observed within the same file. The first callback
        # may already include a checkpoint prefix or a throttled burst of writes.
        # Checkpoint flush/save transitions clear _sample_file so their duration
        # is never charged to the next chunk's instantaneous speed.
        if self._sample_file == current and state in (COPYING, FLUSHING):
            interval = now - self._last_emit
            if interval >= .2 and done >= self._last_bytes:
                delta = done - self._last_bytes
                speed = delta / interval
                self._samples.append((now, speed))
                sample = {"sampled_at": now, "sample_bps": speed,
                          "samples": tuple(self._samples),
                          "peak_bps": max(previous.peak_bps or 0.0, speed)}
                self._last_emit, self._last_bytes = now, done
        elif state == COPYING:
            self._last_emit, self._last_bytes = now, done
            speed = 0.0
        self._sample_file = current if state == COPYING else None
        if state != COPYING:
            speed = 0.0
        average = self._copy_average(done, now, commit=state == PUBLISHING)
        raw_eta = (total - done) / speed if speed and total > done else None
        display_speed, display_eta = self._display_values(now, state, speed, raw_eta)
        self._publish({
            "kind": "progress", "state": state, "bytes_done": done, "bytes_total": total,
            "files_done": int(update.get("files_done", 0)),
            "files_total": int(update.get("files_total", 0)), "current": current,
            "speed_bps": speed, "eta_seconds": raw_eta,
            "display_speed_bps": display_speed, "display_eta_seconds": display_eta,
            "pause_available": self._resume and state == COPYING and not self._cancel.is_set(),
            "elapsed_seconds": now - self._started - self._paused_seconds,
            "last_progress_at": last_progress_at,
            "average_bps": average,
            "active_seconds": self._active_copy_seconds(now),
            "paused_seconds": self._paused_seconds, **sample,
        })

    def _display_values(self, now, state, speed, eta):
        """Light smoothing for display only; raw samples stay in the snapshot."""
        if state != COPYING:
            self._smooth_bps = None
            self._smooth_eta = None
            self._smooth_at = None
            self._samples.clear()
            return 0.0, None
        elapsed = 0.0 if self._smooth_at is None else max(0.0, now - self._smooth_at)
        self._smooth_at = now
        if self._smooth_bps is None:
            self._smooth_bps = speed
        else:
            # ~0.7 s time constant: responsive without chasing every sample.
            alpha = min(1.0, 1.0 - math.exp(-elapsed / 0.7))
            self._smooth_bps += (speed - self._smooth_bps) * alpha
        if eta is None:
            self._smooth_eta = None
            return self._smooth_bps, None
        if self._smooth_eta is None:
            self._smooth_eta = eta
        else:
            alpha = min(1.0, 1.0 - math.exp(-elapsed / 1.4))
            self._smooth_eta += (eta - self._smooth_eta) * alpha
        return self._smooth_bps, self._smooth_eta

    def _publish(self, event: dict) -> None:
        changes = {k: v for k, v in event.items() if k in Snapshot.__dataclass_fields__}
        with self._lock:
            if event["kind"] in ("failed", "finished"):
                changes.setdefault("elapsed_seconds",
                                   time.monotonic() - self._started - self._paused_seconds)
                changes.update(speed_bps=0.0, eta_seconds=None, display_speed_bps=0.0,
                               display_eta_seconds=None, pause_available=False)
                if event["kind"] == "failed":
                    changes.setdefault("bytes_done", 0)
                    changes.setdefault("files_done", 0)
                    verification = "Incomplete" if self._verify else "Off"
                    if event.get("error_type") == "VerificationError":
                        verification = "Failed"
                    changes.setdefault("verification", verification)
            if "error" in event:
                changes["message"] = event["error"]
            self._snapshot = replace(self._snapshot, **changes)
        with self._event_ready:
            if event["kind"] == "progress":
                if self._events and self._events[-1]["kind"] == "progress":
                    previous = self._events.pop()
                    if "sample_bps" in previous and "sample_bps" not in event:
                        event = {**event, "sample_bps": previous["sample_bps"],
                                 "sampled_at": previous["sampled_at"]}
                if len(self._events) >= self._event_limit - 3:
                    return
            else:
                self._event_ready.wait_for(lambda: len(self._events) < self._event_limit)
            self._events.append(event)
