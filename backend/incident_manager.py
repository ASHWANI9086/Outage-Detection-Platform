"""
Incident Manager
================
Debounces and groups raw incidents output by the FaultDetector.

Prevents alert storms by:
1. Time-Window Debouncing: A fault must persist for a "settling window"
   (e.g., 30s) before it becomes an OPEN ticket.
2. Topological Upgrades: If a higher-level fault (like a Feeder) appears
   during the window, lower-level faults (like Spans) on the same feeder
   are grouped into it and suppressed.
"""

import time
import logging
from dataclasses import dataclass
from typing import Dict, List, Optional

from localization_engine import Incident

logger = logging.getLogger(__name__)


@dataclass
class TrackedIncident:
    incident: Incident
    status: str            # PENDING, OPEN, RESOLVED, GROUPED
    first_seen: float
    last_seen: float
    grouped_into: Optional[str] = None


class IncidentManager:
    def __init__(self, settling_window_seconds: float = 30.0):
        """
        Args:
            settling_window_seconds: How long a fault must persist before
                                     transitioning from PENDING to OPEN.
        """
        self.settling_window = settling_window_seconds
        
        # incident_key -> TrackedIncident
        self._tracked: Dict[str, TrackedIncident] = {}

    def update(self, current_incidents: List[Incident], current_time: float = None) -> None:
        """
        Syncs the manager with the instantaneous snapshot from FaultDetector.
        """
        if current_time is None:
            current_time = time.time()
            
        current_keys = {inc.incident_key for inc in current_incidents}
        
        # 1. Register or update current incidents
        for inc in current_incidents:
            if inc.incident_key not in self._tracked:
                self._tracked[inc.incident_key] = TrackedIncident(
                    incident=inc,
                    status="PENDING",
                    first_seen=current_time,
                    last_seen=current_time,
                )
            else:
                tracked = self._tracked[inc.incident_key]
                tracked.incident = inc # Update with latest affected counts/confidence
                tracked.last_seen = current_time

                # If this incident was previously resolved/dropped but fault reappeared,
                # reset it to PENDING so it can re-open after the settling window
                if tracked.status in ("RESOLVED", "DROPPED"):
                    tracked.status = "PENDING"
                    tracked.first_seen = current_time
                    logger.info("Incident %s re-appeared after resolution — resetting to PENDING.", inc.incident_key)
                
                # Check for maturity (PENDING -> OPEN)
                elif tracked.status == "PENDING" and (current_time - tracked.first_seen) >= self.settling_window:
                    tracked.status = "OPEN"
                    logger.info(
                        "Incident %s opened after %ds settling window.", 
                        inc.incident_key, 
                        self.settling_window
                    )

        # 2. Handle Grouping (Topological Upgrades)
        # Separate incidents by type for hierarchical checking
        active_feeders = {inc.incident_key: inc for inc in current_incidents if inc.incident_type == "FEEDER"}
        active_dts = {inc.incident_key: inc for inc in current_incidents if inc.incident_type == "DT"}
        
        for tracked in self._tracked.values():
            if tracked.status in ("RESOLVED", "GROUPED"):
                continue
                
            inc = tracked.incident
            
            # Is this incident subsumed by an active Feeder fault?
            feeder_key = f"FEEDER-{inc.feeder_id}"
            if inc.incident_type in ("SPAN", "DT") and feeder_key in active_feeders:
                tracked.status = "GROUPED"
                tracked.grouped_into = feeder_key
                logger.info("Incident %s grouped into %s", inc.incident_key, feeder_key)
                
                # Inherit start time so the parent feeder fault opens faster
                feeder_tracked = self._tracked[feeder_key]
                if tracked.first_seen < feeder_tracked.first_seen:
                    feeder_tracked.first_seen = tracked.first_seen
                continue
                
            # Is this incident subsumed by an active DT fault?
            if inc.dt_id:
                dt_key = f"DT-{inc.dt_id}"
                if inc.incident_type == "SPAN" and dt_key in active_dts:
                    tracked.status = "GROUPED"
                    tracked.grouped_into = dt_key
                    logger.info("Incident %s grouped into %s", inc.incident_key, dt_key)
                    
                    dt_tracked = self._tracked[dt_key]
                    if tracked.first_seen < dt_tracked.first_seen:
                        dt_tracked.first_seen = tracked.first_seen

        # 3. Resolve Missing Incidents
        # If a tracked incident is no longer in current_incidents, it has resolved 
        # (unless it was already resolved or grouped).
        for key, tracked in self._tracked.items():
            if tracked.status in ("RESOLVED", "GROUPED"):
                continue
                
            if key not in current_keys:
                if tracked.status == "OPEN":
                    tracked.status = "RESOLVED"
                    logger.info("Incident %s resolved.", key)
                elif tracked.status == "PENDING":
                    # It disappeared before the settling window expired.
                    # Just mark it dropped silently (noise).
                    tracked.status = "DROPPED"

    def get_open_tickets(self) -> List[dict]:
        """
        Returns tickets suitable for the dashboard.
        Only includes OPEN or RESOLVED tickets (hides PENDING and GROUPED).
        """
        tickets = []
        for key, tracked in self._tracked.items():
            if tracked.status in ("PENDING", "GROUPED", "DROPPED"):
                continue
                
            inc = tracked.incident
            
            # Standardize for the frontend
            tickets.append({
                "incident_id": inc.incident_key,
                "type": inc.incident_type,
                "target": inc.target_id,
                "status": "DETECTED" if tracked.status == "OPEN" else "CLOSED",
                "parent": inc.parent_node,
                "child": inc.child_node,
                "affected_poles": inc.affected_poles_count,
                "confidence": inc.confidence_score,
                "created_at": tracked.first_seen,
                "summary": inc.ai_summary,
            })
            
        # Sort by creation time (newest first)
        return sorted(tickets, key=lambda t: t["created_at"], reverse=True)
