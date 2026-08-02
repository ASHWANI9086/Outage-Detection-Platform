"""
Unit Tests — Telemetry Ingestion Service
=========================================
Covers payload validation, sequence-based dedup, out-of-order handling,
boot resets, retry safety, buffer idempotency, store ring buffer,
event bus, and end-to-end processor pipeline.

Run: python -m pytest tests/test_telemetry_service.py -v
"""

import sys
import os
import time

import pytest

# Ensure the backend directory is on the path
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from telemetry_service import (
    TelemetryPayload,
    AcceptResult,
    DeviceStateTracker,
    TelemetryIngestBuffer,
    TelemetryStore,
    TelemetryProcessor,
)
from event_bus import EventBus


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def make_payload(**overrides) -> TelemetryPayload:
    """Create a valid TelemetryPayload with sensible defaults."""
    defaults = {
        "device_id": "KSPDB-P-000010",
        "pole_id": "P-000010",
        "event": "heartbeat",
        "energized": True,
        "ts": "2026-08-02T10:00:00+00:00",
        "seq": 1,
        "battery_mv": 3480,
        "rssi": -91,
        "fw": "1.4.2",
    }
    defaults.update(overrides)
    return TelemetryPayload(**defaults)


# ===================================================================
# 1. Payload Validation
# ===================================================================

class TestPayloadValidation:
    """Pydantic field validators on TelemetryPayload."""

    def test_valid_payload(self):
        """Well-formed payload passes validation."""
        p = make_payload()
        assert p.device_id == "KSPDB-P-000010"
        assert p.seq == 1

    def test_bad_device_id_format(self):
        """Rejects device_id that doesn't match KSPDB-P-NNNNNN."""
        with pytest.raises(Exception, match="device_id"):
            make_payload(device_id="BAD-DEVICE")

    def test_bad_device_id_short(self):
        """Rejects device_id with wrong digit count."""
        with pytest.raises(Exception, match="device_id"):
            make_payload(device_id="KSPDB-P-01")

    def test_bad_pole_id(self):
        """Rejects pole_id that doesn't match P-NNNNNN."""
        with pytest.raises(Exception, match="pole_id"):
            make_payload(pole_id="POLE-1")

    def test_bad_event_type(self):
        """Rejects unknown event types."""
        with pytest.raises(Exception, match="event"):
            make_payload(event="exploded")

    def test_valid_event_types(self):
        """All four valid event types are accepted."""
        for event in ("heartbeat", "power_lost", "power_restored", "boot"):
            p = make_payload(event=event)
            assert p.event == event

    def test_negative_seq(self):
        """Rejects negative sequence numbers."""
        with pytest.raises(Exception, match="seq"):
            make_payload(seq=-1)

    def test_battery_too_high(self):
        """Rejects battery_mv above 5000."""
        with pytest.raises(Exception, match="battery_mv"):
            make_payload(battery_mv=6000)

    def test_battery_too_low(self):
        """Rejects negative battery_mv."""
        with pytest.raises(Exception, match="battery_mv"):
            make_payload(battery_mv=-100)

    def test_rssi_too_low(self):
        """Rejects rssi below -150."""
        with pytest.raises(Exception, match="rssi"):
            make_payload(rssi=-200)

    def test_rssi_too_high(self):
        """Rejects positive rssi."""
        with pytest.raises(Exception, match="rssi"):
            make_payload(rssi=10)

    def test_bad_timestamp(self):
        """Rejects unparseable timestamp."""
        with pytest.raises(Exception, match="ts"):
            make_payload(ts="not-a-date")

    def test_iso_timestamp_with_z(self):
        """Accepts ISO timestamp with Z suffix."""
        p = make_payload(ts="2026-08-02T10:00:00Z")
        assert p.ts == "2026-08-02T10:00:00Z"


# ===================================================================
# 2. Device State Tracker — Dedup & Ordering
# ===================================================================

class TestDeviceStateTracker:
    """Sequence-based dedup, ordering, and boot reset logic."""

    def setup_method(self):
        self.tracker = DeviceStateTracker()

    def test_first_message_accepted(self):
        """First message from a new device is always accepted."""
        result = self.tracker.accept(make_payload(seq=1))
        assert result == AcceptResult.ACCEPTED

    def test_higher_seq_accepted(self):
        """Higher seq than current is accepted (normal progression)."""
        self.tracker.accept(make_payload(seq=1))
        result = self.tracker.accept(make_payload(seq=2))
        assert result == AcceptResult.ACCEPTED

    def test_duplicate_seq_dropped(self):
        """Same seq as current is dropped as duplicate."""
        self.tracker.accept(make_payload(seq=5))
        result = self.tracker.accept(make_payload(seq=5))
        assert result == AcceptResult.DROPPED_DUPLICATE

    def test_stale_seq_dropped(self):
        """Lower seq than current is dropped as stale."""
        self.tracker.accept(make_payload(seq=10))
        result = self.tracker.accept(make_payload(seq=8))
        assert result == AcceptResult.DROPPED_STALE

    def test_out_of_order_late_arrival(self):
        """
        Out-of-order scenario: received seq=10, then seq=12 (gap),
        then seq=11 arrives late — should be dropped.
        """
        self.tracker.accept(make_payload(seq=10))
        self.tracker.accept(make_payload(seq=12))
        result = self.tracker.accept(make_payload(seq=11))
        assert result == AcceptResult.DROPPED_STALE

    def test_boot_resets_seq(self):
        """
        Boot event always resets device state, even if seq is lower
        than current. This handles device reboots where seq resets to 0.
        """
        self.tracker.accept(make_payload(seq=100))
        result = self.tracker.accept(make_payload(seq=0, event="boot"))
        assert result == AcceptResult.ACCEPTED_BOOT_RESET

        # Verify seq was reset — seq=1 should now be accepted
        result = self.tracker.accept(make_payload(seq=1))
        assert result == AcceptResult.ACCEPTED

    def test_state_transition_detected(self):
        """Detects when energized changes from True to False."""
        self.tracker.accept(make_payload(seq=1, energized=True))
        result = self.tracker.accept(make_payload(seq=2, energized=False))
        assert result == AcceptResult.ACCEPTED_STATE_CHANGED

    def test_no_state_change_same_value(self):
        """Same energized value = normal accept, not state_changed."""
        self.tracker.accept(make_payload(seq=1, energized=True))
        result = self.tracker.accept(make_payload(seq=2, energized=True))
        assert result == AcceptResult.ACCEPTED

    def test_state_restoration_detected(self):
        """Detects power restoration (False → True)."""
        self.tracker.accept(make_payload(seq=1, energized=True))
        self.tracker.accept(make_payload(seq=2, energized=False))
        result = self.tracker.accept(make_payload(seq=3, energized=True))
        assert result == AcceptResult.ACCEPTED_STATE_CHANGED

    def test_get_state_returns_latest(self):
        """get_state() reflects the latest accepted values."""
        self.tracker.accept(make_payload(seq=1, energized=True, fw="1.0"))
        self.tracker.accept(make_payload(seq=5, energized=False, fw="2.0"))

        state = self.tracker.get_state("KSPDB-P-000010")
        assert state is not None
        assert state.current_seq == 5
        assert state.energized is False
        assert state.fw == "2.0"

    def test_get_state_unknown_device(self):
        """get_state() returns None for never-seen devices."""
        assert self.tracker.get_state("KSPDB-P-999999") is None

    def test_multiple_devices_independent(self):
        """Each device has independent seq tracking."""
        self.tracker.accept(make_payload(device_id="KSPDB-P-000001",
                                         pole_id="P-000001", seq=10))
        self.tracker.accept(make_payload(device_id="KSPDB-P-000002",
                                         pole_id="P-000002", seq=5))

        # seq=8 for device 1 should be stale (current=10)
        result1 = self.tracker.accept(make_payload(device_id="KSPDB-P-000001",
                                                    pole_id="P-000001", seq=8))
        assert result1 == AcceptResult.DROPPED_STALE

        # seq=6 for device 2 should be accepted (current=5)
        result2 = self.tracker.accept(make_payload(device_id="KSPDB-P-000002",
                                                    pole_id="P-000002", seq=6))
        assert result2 == AcceptResult.ACCEPTED

    def test_device_count(self):
        """device_count() tracks unique devices."""
        self.tracker.accept(make_payload(device_id="KSPDB-P-000001",
                                         pole_id="P-000001", seq=1))
        self.tracker.accept(make_payload(device_id="KSPDB-P-000002",
                                         pole_id="P-000002", seq=1))
        assert self.tracker.device_count() == 2


# ===================================================================
# 3. Ingest Buffer — Thread-Safety & Idempotency
# ===================================================================

class TestIngestBuffer:
    """Buffer push/flush and intra-buffer idempotency."""

    def setup_method(self):
        self.buffer = TelemetryIngestBuffer()

    def test_push_and_flush(self):
        """Push N items, flush returns all, buffer is then empty."""
        for i in range(5):
            self.buffer.push(make_payload(seq=i))

        batch = self.buffer.flush()
        assert len(batch) == 5
        assert self.buffer.size == 0

    def test_buffer_idempotency(self):
        """Duplicate (device_id, seq) in same buffer window is rejected."""
        p = make_payload(seq=42)
        assert self.buffer.push(p) is True   # First push: queued
        assert self.buffer.push(p) is False  # Duplicate: silently dropped
        assert self.buffer.size == 1

    def test_flush_resets_idempotency(self):
        """
        After flush, the idempotency set is cleared.
        The same (device_id, seq) can be pushed again — but the
        DeviceStateTracker in Tier 2 will still catch it.
        """
        p = make_payload(seq=42)
        self.buffer.push(p)
        self.buffer.flush()

        # Same payload can enter the buffer again after flush
        assert self.buffer.push(p) is True

    def test_different_devices_same_seq(self):
        """Different devices with the same seq are NOT duplicates."""
        p1 = make_payload(device_id="KSPDB-P-000001", pole_id="P-000001", seq=1)
        p2 = make_payload(device_id="KSPDB-P-000002", pole_id="P-000002", seq=1)

        assert self.buffer.push(p1) is True
        assert self.buffer.push(p2) is True
        assert self.buffer.size == 2

    def test_empty_flush(self):
        """Flushing an empty buffer returns empty list."""
        assert self.buffer.flush() == []


# ===================================================================
# 4. Telemetry Store — Ring Buffer
# ===================================================================

class TestTelemetryStore:
    """In-memory store with per-device ring buffer."""

    def setup_method(self):
        self.store = TelemetryStore(ring_size=5)

    def test_append_and_get_latest(self):
        """Stored record is retrievable via get_latest()."""
        p = make_payload(seq=1)
        self.store.append(p, accepted_at=time.time())

        latest = self.store.get_latest("KSPDB-P-000010")
        assert latest is not None
        assert latest["seq"] == 1

    def test_ring_buffer_eviction(self):
        """Ring buffer evicts oldest when full (size=5)."""
        for i in range(10):
            self.store.append(make_payload(seq=i), accepted_at=time.time())

        history = self.store.get_history("KSPDB-P-000010", limit=100)
        assert len(history) == 5  # Only last 5 kept
        assert history[0]["seq"] == 5   # Oldest remaining
        assert history[-1]["seq"] == 9  # Newest

    def test_global_log_keeps_all(self):
        """Global log keeps all records regardless of ring size."""
        for i in range(10):
            self.store.append(make_payload(seq=i), accepted_at=time.time())

        assert self.store.total_records == 10

    def test_get_history_unknown_device(self):
        """get_history() returns empty list for unknown devices."""
        assert self.store.get_history("KSPDB-P-999999") == []

    def test_get_latest_unknown_device(self):
        """get_latest() returns None for unknown devices."""
        assert self.store.get_latest("KSPDB-P-999999") is None


# ===================================================================
# 5. Event Bus
# ===================================================================

class TestEventBus:
    """In-process synchronous pub/sub."""

    def setup_method(self):
        self.bus = EventBus()

    def test_subscribe_and_publish(self):
        """Subscriber receives published events."""
        received = []
        self.bus.subscribe("test.event", lambda p: received.append(p))

        self.bus.publish("test.event", {"key": "value"})

        assert len(received) == 1
        assert received[0]["key"] == "value"

    def test_multiple_subscribers(self):
        """Multiple subscribers on the same topic all receive the event."""
        count = [0]
        self.bus.subscribe("test.event", lambda p: count.__setitem__(0, count[0] + 1))
        self.bus.subscribe("test.event", lambda p: count.__setitem__(0, count[0] + 1))

        self.bus.publish("test.event", {})
        assert count[0] == 2

    def test_publish_returns_notified_count(self):
        """publish() returns the number of subscribers notified."""
        self.bus.subscribe("a", lambda p: None)
        self.bus.subscribe("a", lambda p: None)

        assert self.bus.publish("a", {}) == 2
        assert self.bus.publish("b", {}) == 0  # No subscribers

    def test_subscriber_exception_isolated(self):
        """A failing subscriber doesn't block others."""
        received = []

        def bad_handler(p):
            raise RuntimeError("boom")

        def good_handler(p):
            received.append(p)

        self.bus.subscribe("test.event", bad_handler)
        self.bus.subscribe("test.event", good_handler)

        notified = self.bus.publish("test.event", {"ok": True})

        # good_handler still received the event
        assert len(received) == 1
        # bad_handler failed, so only 1 notified
        assert notified == 1

    def test_unsubscribe(self):
        """Unsubscribed callback no longer receives events."""
        received = []
        handler = lambda p: received.append(p)

        self.bus.subscribe("test.event", handler)
        self.bus.unsubscribe("test.event", handler)
        self.bus.publish("test.event", {})

        assert len(received) == 0

    def test_clear(self):
        """clear() removes all subscriptions."""
        self.bus.subscribe("a", lambda p: None)
        self.bus.subscribe("b", lambda p: None)
        self.bus.clear()

        assert self.bus.subscriber_count == 0


# ===================================================================
# 6. End-to-End Processor Pipeline
# ===================================================================

class TestProcessorEndToEnd:
    """Full pipeline: push → process → verify state + events."""

    def setup_method(self):
        self.bus = EventBus()
        self.buffer = TelemetryIngestBuffer()
        self.tracker = DeviceStateTracker()
        self.store = TelemetryStore()
        self.processor = TelemetryProcessor(
            buffer=self.buffer,
            tracker=self.tracker,
            store=self.store,
            bus=self.bus,
        )

    def test_end_to_end_normal(self):
        """Normal message flow: push → process → state updated."""
        self.buffer.push(make_payload(seq=1, energized=True))
        stats = self.processor.process_batch()

        assert stats.batch_size == 1
        assert stats.accepted == 1
        assert stats.dropped_stale == 0
        assert stats.dropped_duplicate == 0

        state = self.tracker.get_state("KSPDB-P-000010")
        assert state is not None
        assert state.energized is True
        assert state.current_seq == 1

    def test_end_to_end_state_change_publishes_event(self):
        """State change triggers device.state_changed event."""
        state_changes = []
        self.bus.subscribe("device.state_changed", lambda p: state_changes.append(p))

        # First: energized
        self.buffer.push(make_payload(seq=1, energized=True))
        self.processor.process_batch()

        # Second: power lost
        self.buffer.push(make_payload(seq=2, energized=False, event="power_lost"))
        stats = self.processor.process_batch()

        assert stats.state_changes == 1
        assert len(state_changes) == 1
        assert state_changes[0]["energized"] is False
        assert state_changes[0]["event"] == "power_lost"

    def test_end_to_end_dedup_across_batches(self):
        """
        Retry safety across buffer flushes:
        Batch 1 processes seq=5. Batch 2 receives seq=5 again (retry
        that slipped past buffer idempotency after flush). DeviceStateTracker
        drops it.
        """
        self.buffer.push(make_payload(seq=5))
        self.processor.process_batch()

        # Retry arrives after flush — buffer idempotency was reset
        self.buffer.push(make_payload(seq=5))
        stats = self.processor.process_batch()

        assert stats.dropped_duplicate == 1
        assert stats.accepted == 0

    def test_end_to_end_stale_dropped(self):
        """Out-of-order message with old seq is dropped."""
        self.buffer.push(make_payload(seq=10))
        self.processor.process_batch()

        self.buffer.push(make_payload(seq=7))
        stats = self.processor.process_batch()

        assert stats.dropped_stale == 1

    def test_end_to_end_boot_reset(self):
        """Boot event resets device and publishes state_changed."""
        state_changes = []
        self.bus.subscribe("device.state_changed", lambda p: state_changes.append(p))

        self.buffer.push(make_payload(seq=50, energized=True))
        self.processor.process_batch()

        self.buffer.push(make_payload(seq=0, event="boot", energized=True))
        stats = self.processor.process_batch()

        assert stats.boot_resets == 1
        # Boot always publishes a state_changed event
        assert any(e["event"] == "boot_reset" for e in state_changes)

    def test_end_to_end_store_populated(self):
        """Accepted messages are written to the telemetry store."""
        for i in range(3):
            self.buffer.push(make_payload(seq=i))

        self.processor.process_batch()

        assert self.store.total_records == 3
        latest = self.store.get_latest("KSPDB-P-000010")
        assert latest["seq"] == 2

    def test_end_to_end_heartbeat_published(self):
        """Every accepted message publishes a heartbeat event."""
        heartbeats = []
        self.bus.subscribe("device.heartbeat", lambda p: heartbeats.append(p))

        self.buffer.push(make_payload(seq=1))
        self.processor.process_batch()

        assert len(heartbeats) == 1
        assert heartbeats[0]["battery_mv"] == 3480

    def test_end_to_end_batch_stats_published(self):
        """Batch processing publishes telemetry.batch_processed event."""
        batch_events = []
        self.bus.subscribe("telemetry.batch_processed",
                           lambda p: batch_events.append(p))

        self.buffer.push(make_payload(seq=1))
        self.buffer.push(make_payload(seq=2))
        self.processor.process_batch()

        assert len(batch_events) == 1
        assert batch_events[0]["batch_size"] == 2
        assert batch_events[0]["accepted"] == 2

    def test_empty_batch_no_events(self):
        """Empty buffer produces no events."""
        heartbeats = []
        self.bus.subscribe("device.heartbeat", lambda p: heartbeats.append(p))

        stats = self.processor.process_batch()

        assert stats.batch_size == 0
        assert len(heartbeats) == 0
