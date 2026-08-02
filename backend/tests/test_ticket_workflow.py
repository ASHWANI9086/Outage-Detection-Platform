"""
Unit Tests — Ticket Workflow
============================
Covers state transitions (DETECTED -> ACK -> ASSIGN -> RESOLVE -> VERIFIED -> CLOSED)
and the strict enforcement of telemetry-based verification.
"""

import sys
import os
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from ticket_manager import TicketManager


def make_active_incidents() -> list:
    return [
        {
            "incident_id": "SPAN-P1-P2",
            "type": "SPAN",
            "target": "P1-P2",
            "status": "DETECTED",
            "parent": "P-1",
            "child": "P-2",
            "affected_poles": 5,
            "confidence": 1.0,
            "created_at": 1000.0,
            "summary": "Span fault detected",
        }
    ]


class TestTicketWorkflow:
    def setup_method(self):
        self.manager = TicketManager()

    def test_sync_creates_ticket_in_detected_state(self):
        self.manager.sync_with_incidents(make_active_incidents(), 1000.0)
        
        tickets = self.manager.get_all_tickets()
        assert len(tickets) == 1
        t = tickets[0]
        assert t["id"] == "SPAN-P1-P2"
        assert t["state"] == "DETECTED"
        assert len(t["history"]) == 1

    def test_happy_path_workflow(self):
        # 1. Detect
        self.manager.sync_with_incidents(make_active_incidents(), 1000.0)
        
        # 2. Acknowledge
        self.manager.acknowledge("SPAN-P1-P2")
        t = self.manager._tickets["SPAN-P1-P2"]
        assert t.state == "ACKNOWLEDGED"
        
        # 3. Assign
        self.manager.assign("SPAN-P1-P2", "Crew-A")
        assert t.state == "CREW_ASSIGNED"
        assert t.crew_id == "Crew-A"
        
        # 4. Resolve (must not be active in telemetry to succeed)
        # Note: If they resolve, the actual implementation requires passing `is_active_in_telemetry=False`
        self.manager.resolve("SPAN-P1-P2", is_active_in_telemetry=False)
        assert t.state == "CLOSED" # Automatically verified and closed
        
        history_states = [h.state for h in t.history]
        assert history_states == ["DETECTED", "ACKNOWLEDGED", "CREW_ASSIGNED", "RESOLVED", "VERIFIED", "CLOSED"]

    def test_resolve_rejected_if_telemetry_dark(self):
        self.manager.sync_with_incidents(make_active_incidents(), 1000.0)
        self.manager.assign("SPAN-P1-P2", "Crew-A")
        
        # Attempt to resolve while telemetry is still detecting the fault
        with pytest.raises(ValueError, match="Telemetry indicates poles are still dark"):
            self.manager.resolve("SPAN-P1-P2", is_active_in_telemetry=True)
            
        t = self.manager._tickets["SPAN-P1-P2"]
        assert t.state == "CREW_ASSIGNED" # State did not advance

    def test_auto_verification_closes_ticket(self):
        """
        If telemetry clears BEFORE the crew explicitly marks it resolved,
        the ticket should automatically advance to VERIFIED and CLOSED.
        """
        self.manager.sync_with_incidents(make_active_incidents(), 1000.0)
        self.manager.assign("SPAN-P1-P2", "Crew-A")
        
        # Telemetry clears (empty incidents list)
        self.manager.sync_with_incidents([], 1020.0)
        
        t = self.manager._tickets["SPAN-P1-P2"]
        assert t.state == "CLOSED"
        
        history_states = [h.state for h in t.history]
        # Notice it skips RESOLVED, because the crew never hit the button!
        assert history_states == ["DETECTED", "CREW_ASSIGNED", "VERIFIED", "CLOSED"]

    def test_invalid_state_transitions(self):
        self.manager.sync_with_incidents(make_active_incidents(), 1000.0)
        
        # Cannot assign before acknowledging? Wait, the allowed transitions allow ASSIGN from DETECTED.
        # Let's test a truly invalid one: acknowledging a closed ticket
        self.manager.sync_with_incidents([], 1020.0) # auto-closes
        
        with pytest.raises(ValueError, match="Cannot acknowledge ticket in state CLOSED"):
            self.manager.acknowledge("SPAN-P1-P2")
