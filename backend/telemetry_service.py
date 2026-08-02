"""
Telemetry Ingestion Service
============================
Production-grade two-tier telemetry pipeline for IoT device messages.

Tier 1 (Fast Path):  HTTP endpoint → validate → idempotency check → buffer append → 202
Tier 2 (Batch Proc): drain buffer → seq-based dedup → state tracking → store → publish events

Key invariants:
  - Device `ts` is NEVER used for ordering (±90s clock skew).
  - `seq` is the sole monotonic ordering key per device.
  - Boot events (`event="boot"`) reset seq tracking (device reboot).
  - Retries are safe: duplicate (device_id, seq) pairs are silently dropped.
"""

import enum
import logging
import re
import time
import threading
from collections import defaultdict, deque
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Deque, Dict, List, Optional, Set, Tuple

from pydantic import BaseModel, field_validator

from event_bus import EventBus

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

# Regex patterns for field validation
DEVICE_ID_PATTERN = re.compile(r"^KSPDB-P-\d{6}$")
POLE_ID_PATTERN = re.compile(r"^P-\d{6}$")

# Valid event types from IoT devices
VALID_EVENTS = {"heartbeat", "power_lost", "power_restored", "boot"}

# Ring buffer: how many readings to keep per device for dashboard queries
STORE_RING_SIZE = 100

# Event topics published by the processor
EVENT_STATE_CHANGED = "device.state_changed"
EVENT_HEARTBEAT = "device.heartbeat"
EVENT_BATCH_PROCESSED = "telemetry.batch_processed"


# ---------------------------------------------------------------------------
# Pydantic Payload Model
# ---------------------------------------------------------------------------

class TelemetryPayload(BaseModel):
    """
    Validated telemetry message from an IoT device.

    Field constraints enforce that only well-formed messages enter the
    pipeline. Malformed messages are rejected at the HTTP boundary with
    a 422 and never touch the buffer or state tracker.
    """

    device_id: str
    pole_id: str
    event: str
    energized: bool
    ts: str
    seq: int
    battery_mv: int
    rssi: int
    fw: str

    @field_validator("device_id")
    @classmethod
    def validate_device_id(cls, v: str) -> str:
        if not DEVICE_ID_PATTERN.match(v):
            raise ValueError(
                f"device_id must match KSPDB-P-NNNNNN, got '{v}'"
            )
        return v

    @field_validator("pole_id")
    @classmethod
    def validate_pole_id(cls, v: str) -> str:
        if not POLE_ID_PATTERN.match(v):
            raise ValueError(
                f"pole_id must match P-NNNNNN, got '{v}'"
            )
        return v

    @field_validator("event")
    @classmethod
    def validate_event(cls, v: str) -> str:
        if v not in VALID_EVENTS:
            raise ValueError(
                f"event must be one of {VALID_EVENTS}, got '{v}'"
            )
        return v

    @field_validator("seq")
    @classmethod
    def validate_seq(cls, v: int) -> int:
        if v < 0:
            raise ValueError(f"seq must be non-negative, got {v}")
        return v

    @field_validator("battery_mv")
    @classmethod
    def validate_battery(cls, v: int) -> int:
        if not (0 <= v <= 5000):
            raise ValueError(f"battery_mv must be 0-5000, got {v}")
        return v

    @field_validator("rssi")
    @classmethod
    def validate_rssi(cls, v: int) -> int:
        if not (-150 <= v <= 0):
            raise ValueError(f"rssi must be -150 to 0, got {v}")
        return v

    @field_validator("ts")
    @classmethod
    def validate_ts(cls, v: str) -> str:
        # Accept any ISO 8601 parseable string
        try:
            datetime.fromisoformat(v.replace("Z", "+00:00"))
        except (ValueError, AttributeError):
            raise ValueError(f"ts must be ISO 8601 datetime, got '{v}'")
        return v


# ---------------------------------------------------------------------------
# Accept Result Enum
# ---------------------------------------------------------------------------

class AcceptResult(enum.Enum):
    """Outcome of attempting to accept a telemetry message into device state."""
    ACCEPTED = "accepted"
    ACCEPTED_STATE_CHANGED = "accepted_state_changed"
    ACCEPTED_BOOT_RESET = "accepted_boot_reset"
    DROPPED_STALE = "dropped_stale"
    DROPPED_DUPLICATE = "dropped_duplicate"


# ---------------------------------------------------------------------------
# Per-Device State Tracker
# ---------------------------------------------------------------------------

@dataclass
class DeviceState:
    """Mutable state for a single IoT device."""
    device_id: str
    pole_id: str
    energized: bool
    current_seq: int
    last_heartbeat: float
    fw: str


class DeviceStateTracker:
    """
    Tracks the latest known state of every device.

    Uses sequence numbers for ordering. The `accept()` method implements
    the full dedup/ordering/boot-reset logic and returns a result enum
    indicating what happened.

    Thread safety: designed for single-threaded use inside the batch
    processor. The HTTP tier uses the IngestBuffer for thread safety.
    """

    def __init__(self) -> None:
        self._states: Dict[str, DeviceState] = {}

    def accept(self, payload: TelemetryPayload) -> AcceptResult:
        """
        Attempt to update device state from a telemetry payload.

        Decision tree:
          1. Boot event → always accept, reset seq tracking
          2. New device (never seen) → accept
          3. seq > current_seq → accept (normal progression)
          4. seq == current_seq → drop as duplicate
          5. seq < current_seq → drop as stale / out-of-order late arrival

        Returns:
            AcceptResult indicating what happened.
        """
        dev_id = payload.device_id
        now = time.time()

        # --- Boot event: always accept, reset everything ---
        if payload.event == "boot":
            old_state = self._states.get(dev_id)
            self._states[dev_id] = DeviceState(
                device_id=dev_id,
                pole_id=payload.pole_id,
                energized=payload.energized,
                current_seq=payload.seq,
                last_heartbeat=now,
                fw=payload.fw,
            )
            return AcceptResult.ACCEPTED_BOOT_RESET

        # --- First time seeing this device ---
        if dev_id not in self._states:
            self._states[dev_id] = DeviceState(
                device_id=dev_id,
                pole_id=payload.pole_id,
                energized=payload.energized,
                current_seq=payload.seq,
                last_heartbeat=now,
                fw=payload.fw,
            )
            return AcceptResult.ACCEPTED

        state = self._states[dev_id]

        # --- Duplicate: same seq as current ---
        if payload.seq == state.current_seq:
            return AcceptResult.DROPPED_DUPLICATE

        # --- Stale: seq older than current ---
        if payload.seq < state.current_seq:
            return AcceptResult.DROPPED_STALE

        # --- Normal progression: seq > current ---
        old_energized = state.energized

        state.pole_id = payload.pole_id
        state.energized = payload.energized
        state.current_seq = payload.seq
        state.last_heartbeat = now
        state.fw = payload.fw

        if payload.energized != old_energized:
            return AcceptResult.ACCEPTED_STATE_CHANGED

        return AcceptResult.ACCEPTED

    def get_state(self, device_id: str) -> Optional[DeviceState]:
        """Get the current state of a device, or None if never seen."""
        return self._states.get(device_id)

    def get_all_states(self) -> Dict[str, DeviceState]:
        """Return a reference to the full state dict (for localization)."""
        return self._states

    def device_count(self) -> int:
        """Number of unique devices tracked."""
        return len(self._states)


# ---------------------------------------------------------------------------
# Ingest Buffer (Tier 1)
# ---------------------------------------------------------------------------

class TelemetryIngestBuffer:
    """
    Thread-safe buffer between the HTTP endpoint (Tier 1) and the
    batch processor (Tier 2).

    The HTTP handler calls push() from the asyncio event loop. The
    batch processor calls flush() periodically to drain.

    Provides a fast idempotency check: if (device_id, seq) was already
    pushed in the current buffer window, the duplicate is silently
    accepted but not re-queued.
    """

    def __init__(self) -> None:
        self._buffer: List[TelemetryPayload] = []
        self._seen: Set[Tuple[str, int]] = set()
        self._lock = threading.Lock()

    def push(self, payload: TelemetryPayload) -> bool:
        """
        Add a validated payload to the buffer.

        Returns:
            True if the payload was queued (new).
            False if it was a duplicate within this buffer window.
        """
        key = (payload.device_id, payload.seq)

        with self._lock:
            if key in self._seen:
                return False  # Duplicate in current buffer — silently drop

            self._seen.add(key)
            self._buffer.append(payload)
            return True

    def flush(self) -> List[TelemetryPayload]:
        """
        Atomically drain the buffer and reset the idempotency set.

        Returns:
            All payloads accumulated since the last flush.
        """
        with self._lock:
            batch = self._buffer.copy()
            self._buffer.clear()
            self._seen.clear()
            return batch

    @property
    def size(self) -> int:
        """Number of payloads currently in the buffer."""
        with self._lock:
            return len(self._buffer)


# ---------------------------------------------------------------------------
# Telemetry Store (Append-Only Log + Ring Buffer)
# ---------------------------------------------------------------------------

class TelemetryStore:
    """
    In-memory telemetry storage.

    Two data structures:
      1. Per-device ring buffer (deque of last N readings) for dashboard queries.
      2. Global append-only log for audit/replay.

    In production, this would be backed by PostgreSQL (or TimescaleDB)
    with the ring buffer replaced by a materialized view. The in-memory
    implementation keeps the system self-contained for this exercise.
    """

    def __init__(self, ring_size: int = STORE_RING_SIZE) -> None:
        self._ring_size = ring_size
        self._rings: Dict[str, Deque[dict]] = defaultdict(
            lambda: deque(maxlen=ring_size)
        )
        self._log: List[dict] = []

    def append(self, payload: TelemetryPayload, accepted_at: float) -> None:
        """
        Store a telemetry reading.

        Args:
            payload: The validated payload.
            accepted_at: Server-side timestamp when the message was processed.
        """
        record = {
            "device_id": payload.device_id,
            "pole_id": payload.pole_id,
            "event": payload.event,
            "energized": payload.energized,
            "ts": payload.ts,
            "seq": payload.seq,
            "battery_mv": payload.battery_mv,
            "rssi": payload.rssi,
            "fw": payload.fw,
            "accepted_at": accepted_at,
        }
        self._rings[payload.device_id].append(record)
        self._log.append(record)

    def get_latest(self, device_id: str) -> Optional[dict]:
        """Get the most recent reading for a device."""
        ring = self._rings.get(device_id)
        if ring:
            return ring[-1]
        return None

    def get_history(self, device_id: str, limit: int = 10) -> List[dict]:
        """Get the last `limit` readings for a device."""
        ring = self._rings.get(device_id)
        if not ring:
            return []
        return list(ring)[-limit:]

    @property
    def total_records(self) -> int:
        """Total number of records in the global log."""
        return len(self._log)

    @property
    def device_count(self) -> int:
        """Number of unique devices with stored readings."""
        return len(self._rings)


# ---------------------------------------------------------------------------
# Batch Processor (Tier 2)
# ---------------------------------------------------------------------------

@dataclass
class ProcessorStats:
    """Statistics from a single batch processing cycle."""
    batch_size: int = 0
    accepted: int = 0
    state_changes: int = 0
    boot_resets: int = 0
    dropped_stale: int = 0
    dropped_duplicate: int = 0
    duration_ms: float = 0.0


class TelemetryProcessor:
    """
    Tier 2: Batch processor that drains the ingest buffer, applies
    seq-based dedup/ordering, updates device state, stores telemetry,
    and publishes events.

    Designed to be called periodically from an asyncio background task.
    """

    def __init__(
        self,
        buffer: TelemetryIngestBuffer,
        tracker: DeviceStateTracker,
        store: TelemetryStore,
        bus: EventBus,
    ) -> None:
        self._buffer = buffer
        self._tracker = tracker
        self._store = store
        self._bus = bus

    def process_batch(self) -> ProcessorStats:
        """
        Drain the buffer and process all pending messages.

        This is the core processing loop, called every ~2 seconds.

        Returns:
            ProcessorStats with counts of what happened.
        """
        stats = ProcessorStats()
        start = time.monotonic()

        batch = self._buffer.flush()
        stats.batch_size = len(batch)

        if not batch:
            return stats

        now = time.time()

        for payload in batch:
            result = self._tracker.accept(payload)

            if result == AcceptResult.DROPPED_STALE:
                stats.dropped_stale += 1
                continue

            if result == AcceptResult.DROPPED_DUPLICATE:
                stats.dropped_duplicate += 1
                continue

            # --- Accepted (normal, state_changed, or boot_reset) ---
            stats.accepted += 1

            # Store the reading
            self._store.append(payload, accepted_at=now)

            # Publish heartbeat for every accepted message
            self._bus.publish(EVENT_HEARTBEAT, {
                "device_id": payload.device_id,
                "pole_id": payload.pole_id,
                "seq": payload.seq,
                "battery_mv": payload.battery_mv,
                "rssi": payload.rssi,
                "fw": payload.fw,
            })

            if result == AcceptResult.ACCEPTED_BOOT_RESET:
                stats.boot_resets += 1
                # Boot is always a potential state change — publish it
                self._bus.publish(EVENT_STATE_CHANGED, {
                    "device_id": payload.device_id,
                    "pole_id": payload.pole_id,
                    "energized": payload.energized,
                    "seq": payload.seq,
                    "event": "boot_reset",
                })

            elif result == AcceptResult.ACCEPTED_STATE_CHANGED:
                stats.state_changes += 1
                self._bus.publish(EVENT_STATE_CHANGED, {
                    "device_id": payload.device_id,
                    "pole_id": payload.pole_id,
                    "energized": payload.energized,
                    "seq": payload.seq,
                    "event": payload.event,
                })

        elapsed = (time.monotonic() - start) * 1000
        stats.duration_ms = round(elapsed, 2)

        # Publish batch stats for observability
        self._bus.publish(EVENT_BATCH_PROCESSED, {
            "batch_size": stats.batch_size,
            "accepted": stats.accepted,
            "dropped": stats.dropped_stale + stats.dropped_duplicate,
            "state_changes": stats.state_changes,
            "duration_ms": stats.duration_ms,
        })

        if stats.batch_size > 0:
            logger.info(
                "Processed batch: %d msgs, %d accepted, %d state changes, "
                "%d dropped (%.1fms)",
                stats.batch_size,
                stats.accepted,
                stats.state_changes,
                stats.dropped_stale + stats.dropped_duplicate,
                stats.duration_ms,
            )

        return stats
