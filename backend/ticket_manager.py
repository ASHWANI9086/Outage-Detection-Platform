"""
Ticket Manager & Workflow
=========================
Manages the lifecycle of an incident ticket, enforcing human-in-the-loop
actions (Acknowledge, Assign, Resolve) and automated telemetry verification.

States:
  DETECTED      -> Ticket created by automated telemetry
  ACKNOWLEDGED  -> Operator acknowledges the fault
  CREW_ASSIGNED -> Crew dispatched
  RESOLVED      -> Crew marks repair complete (rejected if telemetry is dark)
  VERIFIED      -> Telemetry confirms power is restored
  CLOSED        -> Final state
"""

import time
import asyncio
import logging
from dataclasses import dataclass, field
from typing import Dict, List, Optional

from ai_summarizer import generate_incident_summary

logger = logging.getLogger(__name__)


@dataclass
class TicketHistoryEntry:
    state: str
    timestamp: float
    actor: str
    message: str


@dataclass
class Ticket:
    id: str
    incident_type: str
    target_id: str
    state: str
    parent_node: str
    child_node: str
    affected_poles_count: int
    confidence_score: float
    summary: str
    created_at: float
    
    crew_id: Optional[str] = None
    history: List[TicketHistoryEntry] = field(default_factory=list)

    def add_history(self, state: str, actor: str, message: str, ts: float = None, update_state: bool = True):
        """Append a history entry. Only updates self.state if update_state=True."""
        if update_state:
            self.state = state
        self.history.append(TicketHistoryEntry(
            state=state,
            timestamp=ts or time.time(),
            actor=actor,
            message=message
        ))


class TicketManager:
    def __init__(self):
        # ticket_id -> Ticket
        self._tickets: Dict[str, Ticket] = {}
        
        # Valid state transitions for human actions
        self._allowed_transitions = {
            "acknowledge": ["DETECTED"],
            "assign": ["DETECTED", "ACKNOWLEDGED"],
            "resolve": ["DETECTED", "ACKNOWLEDGED", "CREW_ASSIGNED"],
        }

    def sync_with_incidents(self, active_incidents: List[dict], current_time: float = None):
        """
        Called periodically with the output of IncidentManager.get_open_tickets().
        Creates new tickets for newly opened incidents.
        Automatically verifies and closes tickets if their incidents disappear.
        """
        if current_time is None:
            current_time = time.time()
            
        active_keys = {inc["incident_id"] for inc in active_incidents}
        
        # 1. Create or update tickets from active incidents
        for inc in active_incidents:
            t_id = inc["incident_id"]

            # If the same incident key reappears but its ticket was already CLOSED/VERIFIED,
            # retire the old ticket and create a fresh one (re-simulation / recurrence)
            if t_id in self._tickets and self._tickets[t_id].state in ("VERIFIED", "CLOSED"):
                old = self._tickets.pop(t_id)
                # Give it a unique archived key so history is preserved
                archived_key = f"{t_id}__archived_{int(old.created_at)}"
                self._tickets[archived_key] = old
                logger.info("Incident %s re-opened after close — archiving old ticket as %s", t_id, archived_key)

            if t_id not in self._tickets:
                ticket = Ticket(
                    id=t_id,
                    incident_type=inc["type"],
                    target_id=inc["target"],
                    state="DETECTED",
                    parent_node=inc["parent"],
                    child_node=inc["child"],
                    affected_poles_count=inc["affected_poles"],
                    confidence_score=inc["confidence"],
                    summary=inc["summary"],
                    created_at=inc["created_at"]
                )
                ticket.add_history("DETECTED", "System", "Incident detected by telemetry.", current_time)
                self._tickets[t_id] = ticket
                
                # Fire off async AI summarizer task (safe from sync context)
                try:
                    loop = asyncio.get_event_loop()
                    if loop.is_running():
                        loop.create_task(self._fetch_ai_summary(t_id, inc))
                    else:
                        logger.debug("No running event loop — skipping async AI summary for %s", t_id)
                except RuntimeError:
                    logger.debug("Could not schedule AI summary for %s — no event loop", t_id)
            else:
                # Update dynamic fields (affected poles might change as outage grows)
                ticket = self._tickets[t_id]
                ticket.affected_poles_count = inc["affected_poles"]
                ticket.confidence_score = inc["confidence"]

        # 2. Auto-Verify and Close tickets that are no longer actively detected
        for t_id, ticket in self._tickets.items():
            if ticket.state in ("VERIFIED", "CLOSED"):
                continue
                
            if t_id not in active_keys:
                # The fault disappeared from telemetry (power restored)
                logger.info("Telemetry cleared for %s. Auto-verifying.", t_id)
                ticket.add_history("VERIFIED", "System", "Telemetry confirms power restored.", current_time)
                ticket.add_history("CLOSED", "System", "Ticket auto-closed after verification.", current_time)

    async def _fetch_ai_summary(self, ticket_id: str, incident_data: dict):
        """Asynchronously fetches the AI summary and updates the ticket in-place."""
        try:
            summary = await generate_incident_summary(incident_data)
            if ticket_id in self._tickets:
                ticket = self._tickets[ticket_id]
                ticket.summary = summary
                # update_state=False: do NOT overwrite the workflow state (DETECTED/ACKNOWLEDGED/etc.)
                ticket.add_history("AI_ENRICHED", "System", "AI Dispatch Summary generated.", update_state=False)
                logger.info("AI Summary generated for %s", ticket_id)
        except Exception as e:
            logger.error("Failed to fetch AI summary for %s: %s", ticket_id, e)

    def acknowledge(self, ticket_id: str, operator_id: str = "Operator"):
        """Operator acknowledges the ticket."""
        ticket = self._get_ticket_for_action(ticket_id, "acknowledge")
        ticket.add_history("ACKNOWLEDGED", operator_id, "Ticket acknowledged.")
        return ticket

    def assign(self, ticket_id: str, crew_id: str, operator_id: str = "Operator"):
        """Dispatch a crew to the fault."""
        ticket = self._get_ticket_for_action(ticket_id, "assign")
        ticket.crew_id = crew_id
        ticket.add_history("CREW_ASSIGNED", operator_id, f"Dispatched {crew_id}.")
        return ticket

    def resolve(self, ticket_id: str, is_active_in_telemetry: bool, crew_id: str = "Crew", force: bool = False):
        """
        Crew marks the repair as complete.
        RULE: If telemetry still shows poles are dark, reject the request unless
              `force=True` is passed (crew override — sensors may lag behind).
        """
        ticket = self._get_ticket_for_action(ticket_id, "resolve")
        
        if is_active_in_telemetry and not force:
            # The physical grid is still dark. Prevent resolution!
            raise ValueError("Cannot resolve: Telemetry indicates poles are still dark.")
            
        ticket.add_history("RESOLVED", crew_id, "Crew marked repair complete.")
        
        if is_active_in_telemetry and force:
            # Crew override: sensors still dark but crew confirmed physical repair
            ticket.add_history(
                "VERIFIED", "System",
                "⚠️ Force-resolved by crew override. Telemetry sensors may still be reporting dark — monitor for auto-clearance.",
                update_state=False
            )
        else:
            # Telemetry already clear — normal path
            ticket.add_history("VERIFIED", "System", "Telemetry confirms power restored.")
        
        ticket.add_history("CLOSED", "System", "Ticket closed.")
        return ticket

    def get_all_tickets(self) -> List[dict]:
        """Returns all tickets for the API. Excludes archived (retired) tickets."""
        return [
            self._ticket_to_dict(t)
            for key, t in self._tickets.items()
            if "__archived_" not in key
        ]

    def _get_ticket_for_action(self, ticket_id: str, action: str) -> Ticket:
        if ticket_id not in self._tickets:
            raise KeyError(f"Ticket {ticket_id} not found.")
            
        ticket = self._tickets[ticket_id]
        if ticket.state not in self._allowed_transitions[action]:
            raise ValueError(
                f"Cannot {action} ticket in state {ticket.state}. "
                f"Allowed states: {self._allowed_transitions[action]}"
            )
        return ticket

    def _ticket_to_dict(self, t: Ticket) -> dict:
        return {
            "id": t.id,
            "type": t.incident_type,
            "target": t.target_id,
            "state": t.state,
            "parent": t.parent_node,
            "child": t.child_node,
            "affected_poles": t.affected_poles_count,
            "confidence": t.confidence_score,
            "summary": t.summary,
            "crew_id": t.crew_id,
            "created_at": t.created_at,
            "history": [
                {
                    "state": h.state,
                    "timestamp": h.timestamp,
                    "actor": h.actor,
                    "message": h.message
                } for h in t.history
            ]
        }
