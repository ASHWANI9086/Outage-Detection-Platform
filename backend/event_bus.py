"""
Event Bus — Lightweight In-Process Pub/Sub
==========================================
Synchronous publish/subscribe for decoupling telemetry ingestion from
downstream consumers (localization, alerting, metrics).

Subscribers are plain callables invoked inline during publish().
No network, no serialization — designed for single-process FastAPI.

Usage:
    bus = EventBus()
    bus.subscribe("device.state_changed", my_handler)
    bus.publish("device.state_changed", {"device_id": "X", ...})
"""

import logging
from collections import defaultdict
from typing import Any, Callable, Dict, List

logger = logging.getLogger(__name__)


class EventBus:
    """
    In-process synchronous event bus.

    Events are string-typed topics. Subscribers are callables that receive
    a single `payload` argument. Multiple subscribers per topic are supported
    and invoked in registration order.

    Thread safety: This is designed for use within a single asyncio event loop.
    All publish() calls happen inside the batch processor's async task, so
    there are no concurrent mutation concerns.
    """

    def __init__(self) -> None:
        self._subscribers: Dict[str, List[Callable]] = defaultdict(list)

    def subscribe(self, event_type: str, callback: Callable) -> None:
        """
        Register a callback for an event type.

        Args:
            event_type: Topic string, e.g. "device.state_changed"
            callback: Callable that accepts a single payload argument.
                      Must not raise — exceptions are logged and swallowed
                      to prevent one bad subscriber from blocking others.
        """
        self._subscribers[event_type].append(callback)
        logger.debug("Subscribed %s to '%s'", callback.__name__, event_type)

    def unsubscribe(self, event_type: str, callback: Callable) -> None:
        """Remove a previously registered callback."""
        try:
            self._subscribers[event_type].remove(callback)
        except ValueError:
            pass  # Not subscribed — no-op

    def publish(self, event_type: str, payload: Any) -> int:
        """
        Publish an event to all subscribers of the given type.

        Args:
            event_type: Topic string.
            payload: Arbitrary data passed to each subscriber.

        Returns:
            Number of subscribers that were notified.
        """
        subscribers = self._subscribers.get(event_type, [])
        notified = 0

        for callback in subscribers:
            try:
                callback(payload)
                notified += 1
            except Exception:
                # Log and swallow — never let a subscriber crash the pipeline
                logger.exception(
                    "Subscriber %s failed on event '%s'",
                    callback.__name__,
                    event_type,
                )

        return notified

    def clear(self) -> None:
        """Remove all subscriptions. Useful for testing."""
        self._subscribers.clear()

    @property
    def subscriber_count(self) -> int:
        """Total number of registered subscriptions across all topics."""
        return sum(len(subs) for subs in self._subscribers.values())

    def topics(self) -> List[str]:
        """Return list of topics that have at least one subscriber."""
        return [t for t, subs in self._subscribers.items() if subs]
