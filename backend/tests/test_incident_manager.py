"""
Unit Tests — Incident Manager
=============================
Covers debouncing, hierarchical topology grouping, and incident resolution.
"""

import sys
import os
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from localization_engine import Incident
from incident_manager import IncidentManager


def make_span_incident(target_id: str, feeder_id: str, dt_id: str) -> Incident:
    return Incident(
        incident_type="SPAN",
        target_id=target_id,
        feeder_id=feeder_id,
        dt_id=dt_id,
        parent_node="P-1",
        child_node="P-2",
        affected_poles_count=5,
        confidence_score=1.0,
        ai_summary="Span fault",
    )


def make_dt_incident(dt_id: str, feeder_id: str) -> Incident:
    return Incident(
        incident_type="DT",
        target_id=dt_id,
        feeder_id=feeder_id,
        dt_id=dt_id,
        parent_node="F-01",
        child_node=dt_id,
        affected_poles_count=20,
        confidence_score=1.0,
        ai_summary="DT fault",
    )


def make_feeder_incident(feeder_id: str) -> Incident:
    return Incident(
        incident_type="FEEDER",
        target_id=feeder_id,
        feeder_id=feeder_id,
        dt_id=None,
        parent_node="SUB",
        child_node=feeder_id,
        affected_poles_count=100,
        confidence_score=1.0,
        ai_summary="Feeder fault",
    )


class TestIncidentManager:
    
    def setup_method(self):
        # Use a short settling window for testing (e.g., 30s)
        self.manager = IncidentManager(settling_window_seconds=30.0)

    def test_debouncing_pending_to_open(self):
        """A fault remains PENDING until the settling window expires."""
        inc = make_span_incident("P1-P2", "F-01", "D-01")
        
        # T=0
        self.manager.update([inc], current_time=0.0)
        assert self.manager._tracked[inc.incident_key].status == "PENDING"
        assert len(self.manager.get_open_tickets()) == 0
        
        # T=15
        self.manager.update([inc], current_time=15.0)
        assert self.manager._tracked[inc.incident_key].status == "PENDING"
        assert len(self.manager.get_open_tickets()) == 0
        
        # T=30 (window expires)
        self.manager.update([inc], current_time=30.0)
        assert self.manager._tracked[inc.incident_key].status == "OPEN"
        tickets = self.manager.get_open_tickets()
        assert len(tickets) == 1
        assert tickets[0]["status"] == "DETECTED"
        assert tickets[0]["incident_id"] == inc.incident_key

    def test_transient_noise_silently_dropped(self):
        """A fault that disappears before the window is silently dropped."""
        inc = make_span_incident("P1-P2", "F-01", "D-01")
        
        # T=0
        self.manager.update([inc], current_time=0.0)
        assert self.manager._tracked[inc.incident_key].status == "PENDING"
        
        # T=10 (fault disappears)
        self.manager.update([], current_time=10.0)
        assert self.manager._tracked[inc.incident_key].status == "DROPPED"
        assert len(self.manager.get_open_tickets()) == 0

    def test_resolution_after_open(self):
        """An OPEN fault that disappears is marked RESOLVED/CLOSED."""
        inc = make_span_incident("P1-P2", "F-01", "D-01")
        
        # T=0 to T=30
        self.manager.update([inc], current_time=0.0)
        self.manager.update([inc], current_time=30.0)
        assert self.manager._tracked[inc.incident_key].status == "OPEN"
        
        # T=40 (fault disappears)
        self.manager.update([], current_time=40.0)
        assert self.manager._tracked[inc.incident_key].status == "RESOLVED"
        
        tickets = self.manager.get_open_tickets()
        assert len(tickets) == 1
        assert tickets[0]["status"] == "CLOSED"

    def test_topological_upgrade_span_to_dt(self):
        """A pending span fault is grouped into a new DT fault on the same DT."""
        span_inc = make_span_incident("P1-P2", "F-01", "D-01")
        dt_inc = make_dt_incident("D-01", "F-01")
        
        # T=0: Span fault appears
        self.manager.update([span_inc], current_time=0.0)
        
        # T=10: DT fault appears (span fault is still reported, or maybe not)
        # Assuming both are returned for a moment, or just DT
        self.manager.update([dt_inc], current_time=10.0)
        
        assert self.manager._tracked[span_inc.incident_key].status == "GROUPED"
        assert self.manager._tracked[span_inc.incident_key].grouped_into == dt_inc.incident_key
        
        dt_tracked = self.manager._tracked[dt_inc.incident_key]
        assert dt_tracked.status == "PENDING"
        
        # The DT fault should inherit the earliest start time!
        assert dt_tracked.first_seen == 0.0
        
        # Since it inherited T=0, it should open at T=30
        self.manager.update([dt_inc], current_time=30.0)
        assert dt_tracked.status == "OPEN"
        
        tickets = self.manager.get_open_tickets()
        assert len(tickets) == 1
        assert tickets[0]["incident_id"] == dt_inc.incident_key

    def test_topological_upgrade_dt_to_feeder(self):
        """A pending DT fault is grouped into a Feeder fault."""
        dt_inc = make_dt_incident("D-01", "F-01")
        feeder_inc = make_feeder_incident("F-01")
        
        self.manager.update([dt_inc], current_time=0.0)
        self.manager.update([feeder_inc], current_time=15.0)
        
        assert self.manager._tracked[dt_inc.incident_key].status == "GROUPED"
        feeder_tracked = self.manager._tracked[feeder_inc.incident_key]
        assert feeder_tracked.first_seen == 0.0

    def test_multiple_independent_faults(self):
        """Faults on different branches open independently."""
        span1 = make_span_incident("P1-P2", "F-01", "D-01")
        span2 = make_span_incident("P8-P9", "F-01", "D-02")
        
        self.manager.update([span1], current_time=0.0)
        self.manager.update([span1, span2], current_time=10.0)
        
        # At T=30, span1 opens, span2 is still pending
        self.manager.update([span1, span2], current_time=30.0)
        assert self.manager._tracked[span1.incident_key].status == "OPEN"
        assert self.manager._tracked[span2.incident_key].status == "PENDING"
        
        # At T=40, span2 opens
        self.manager.update([span1, span2], current_time=40.0)
        assert self.manager._tracked[span2.incident_key].status == "OPEN"
        
        assert len(self.manager.get_open_tickets()) == 2
