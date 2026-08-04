"""
Propel Power Grid — FastAPI Application
========================================
Serves the telemetry ingestion endpoint, fault localization, ticket
management, and operator dashboard.

Architecture:
  POST /api/telemetry  →  TelemetryIngestBuffer (Tier 1, <1ms)
                              ↓  (every 2s)
                        TelemetryProcessor (Tier 2, batch dedup)
                              ↓  publish("device.state_changed")
                        EventBus → run_localization()
                              ↓
                        active_tickets dict
                              ↓
  GET /api/tickets     →  return active tickets
"""

from contextlib import asynccontextmanager
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse
from pydantic import BaseModel
import asyncio
import logging
import os
import sys
import subprocess
import time
from typing import List

from localization_engine import GridGraph, FaultDetector
from incident_manager import IncidentManager
from ticket_manager import TicketManager
from event_bus import EventBus
from telemetry_service import (
    TelemetryPayload,
    TelemetryIngestBuffer,
    TelemetryProcessor,
    DeviceStateTracker,
    TelemetryStore,
)

# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(name)s] %(levelname)s: %(message)s",
)
logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Core Services (module-level, wired on startup)
# ---------------------------------------------------------------------------

event_bus = EventBus()
ingest_buffer = TelemetryIngestBuffer()
device_tracker = DeviceStateTracker()
telemetry_store = TelemetryStore()
processor = TelemetryProcessor(
    buffer=ingest_buffer,
    tracker=device_tracker,
    store=telemetry_store,
    bus=event_bus,
)
incident_manager = IncidentManager(settling_window_seconds=5.0)
ticket_manager = TicketManager()

# --- Domain state ---
scheduled_outages: List[dict] = []
grid_graph: GridGraph = None  # type: ignore[assignment]
detector: FaultDetector = None  # type: ignore[assignment]

# --- Processor interval ---
PROCESS_INTERVAL_SECONDS = 2

# --- Data paths (absolute, relative to this file) ---
_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
POLES_CSV = os.path.join(_THIS_DIR, "data", "poles.csv")
DTS_CSV = os.path.join(_THIS_DIR, "data", "transformers.csv")


# ---------------------------------------------------------------------------
# Localization (subscriber to device.state_changed)
# ---------------------------------------------------------------------------

def run_localization(payload: dict) -> None:
    """
    Callback invoked by EventBus on every device state change or periodic loop.

    Scans the full device state table to classify live/dark poles,
    filters noise (dead sensors with live children), and creates or
    resolves tickets for detected span faults.
    """
    if detector is None:
        return

    dark_poles = set()
    live_poles = set()
    current_time = time.time()

    for dev_id, state in device_tracker.get_all_states().items():
        if state.energized:
            live_poles.add(state.pole_id)
        else:
            dark_poles.add(state.pole_id)

        # Firmware 1.2 silent deaths: missed 2 heartbeats (30 min)
        if current_time - state.last_heartbeat > 1800:
            dark_poles.add(state.pole_id)

    # Run robust localization engine
    incidents = detector.evaluate(live_poles, dark_poles)

    # Filter out scheduled outages before grouping
    filtered_incidents = [
        inc for inc in incidents
        if not any(so.get("target_id") == inc.parent_node for so in scheduled_outages)
    ]

    incident_manager.update(filtered_incidents)

    # Sync with ticket workflow
    open_incidents = incident_manager.get_open_tickets()
    ticket_manager.sync_with_incidents(open_incidents)


# ---------------------------------------------------------------------------
# Background Processor Task
# ---------------------------------------------------------------------------

async def telemetry_processor_loop() -> None:
    """
    Async background task that periodically drains the ingest buffer,
    runs Tier 2 batch processing, updates localization, and syncs tickets.
    """
    while True:
        await asyncio.sleep(PROCESS_INTERVAL_SECONDS)
        try:
            processor.process_batch()
            run_localization({})
        except Exception:
            logger.exception("Batch processor error — will retry next cycle")


# ---------------------------------------------------------------------------
# Lifespan (replaces deprecated @app.on_event)
# ---------------------------------------------------------------------------

@asynccontextmanager
async def lifespan(app: FastAPI):
    global grid_graph, detector

    # --- Startup ---
    logger.info("Loading topology from %s ...", POLES_CSV)
    grid_graph = GridGraph(POLES_CSV, DTS_CSV)
    detector = FaultDetector(grid_graph)
    logger.info("Topology loaded: %d nodes", len(grid_graph.graph.nodes))

    # Wire event bus: localization subscribes to state changes
    event_bus.subscribe("device.state_changed", run_localization)
    logger.info("Event bus wired: %d subscriptions", event_bus.subscriber_count)

    # Start background processor
    task = asyncio.create_task(telemetry_processor_loop())
    logger.info("Telemetry processor started (interval=%ds)", PROCESS_INTERVAL_SECONDS)

    yield  # Application runs here

    # --- Shutdown ---
    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        pass
    logger.info("Telemetry processor stopped.")


# ---------------------------------------------------------------------------
# Application Setup
# ---------------------------------------------------------------------------

app = FastAPI(
    title="Propel Power Grid",
    description="Electricity outage localization platform",
    version="2.0.0",
    lifespan=lifespan,
)

# Add CORS for Next.js frontend
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  # For dev, allow all
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# ---------------------------------------------------------------------------
# API Endpoints
# ---------------------------------------------------------------------------

@app.post("/api/telemetry", status_code=202)
async def ingest_telemetry(payload: TelemetryPayload) -> dict:
    """
    Tier 1: Fast-path telemetry ingestion.

    Validates the payload (Pydantic), checks buffer-level idempotency,
    and appends to the ingest buffer. Returns 202 Accepted immediately.
    Actual processing happens asynchronously in the background.
    """
    is_new = ingest_buffer.push(payload)
    return {
        "status": "accepted",
        "queued": is_new,
    }


@app.get("/api/tickets")
def get_tickets() -> list:
    """Return all active and resolved incident tickets."""
    return ticket_manager.get_all_tickets()


class AssignPayload(BaseModel):
    crew_id: str


@app.post("/api/tickets/{ticket_id}/acknowledge")
def acknowledge_ticket(ticket_id: str):
    try:
        ticket_manager.acknowledge(ticket_id)
        return {"status": "success"}
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/api/tickets/{ticket_id}/assign")
def assign_ticket(ticket_id: str, payload: AssignPayload):
    try:
        ticket_manager.assign(ticket_id, payload.crew_id)
        return {"status": "success"}
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


class ResolvePayload(BaseModel):
    force: bool = False


@app.post("/api/tickets/{ticket_id}/resolve")
def resolve_ticket(ticket_id: str, payload: ResolvePayload = ResolvePayload()):
    # Check if incident is still active in telemetry
    open_incidents = {inc["incident_id"] for inc in incident_manager.get_open_tickets()}
    is_active = ticket_id in open_incidents

    try:
        ticket_manager.resolve(ticket_id, is_active_in_telemetry=is_active, force=payload.force)
        return {"status": "success"}
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.get("/api/stats")
def get_stats() -> dict:
    """Observability endpoint: system statistics."""
    tickets = ticket_manager.get_all_tickets()
    return {
        "devices_tracked": device_tracker.device_count(),
        "telemetry_records": telemetry_store.total_records,
        "buffer_pending": ingest_buffer.size,
        "active_tickets": sum(1 for t in tickets if t["state"] not in ("VERIFIED", "CLOSED")),
        "closed_tickets": sum(1 for t in tickets if t["state"] in ("VERIFIED", "CLOSED")),
    }


@app.get("/api/topology")
def get_topology() -> dict:
    """Return the grid topology with GPS coordinates for the map."""
    if not grid_graph:
        return {"poles": [], "transformers": []}

    poles_list = []
    for p_id, data in grid_graph.poles.items():
        lat = data.get("lat")
        lon = data.get("lon") or data.get("lng")
        if lat is not None and lon is not None:
            try:
                poles_list.append({
                    "id": p_id,
                    "dt_id": data.get("dt_id"),
                    "parent": data.get("parent_pole_id"),
                    "lat": float(lat),
                    "lng": float(lon),
                })
            except (ValueError, TypeError):
                continue

    dts_list = []
    for d_id, data in grid_graph.dts.items():
        lat = data.get("lat")
        lon = data.get("lon") or data.get("lng")
        if lat is not None and lon is not None:
            try:
                dts_list.append({
                    "id": d_id,
                    "feeder_id": data.get("feeder_id"),
                    "lat": float(lat),
                    "lng": float(lon),
                })
            except (ValueError, TypeError):
                continue

    return {"poles": poles_list, "transformers": dts_list}


class SimulatorPayload(BaseModel):
    action: str


@app.post("/api/simulator")
def control_simulator(payload: SimulatorPayload):
    """Start the synthetic telemetry simulator."""
    if payload.action == "start":
        sim_script = os.path.join(_THIS_DIR, "simulator_inject.py")
        # Use the same Python executable that is running this server
        subprocess.Popen([sys.executable, sim_script])
        return {"status": "Simulator started"}
    else:
        return {"status": "Action not supported"}


@app.get("/health")
def health_check():
    """Health check endpoint."""
    return {
        "status": "ok",
        "topology_loaded": grid_graph is not None,
        "devices_tracked": device_tracker.device_count(),
    }


# ---------------------------------------------------------------------------
# Operator Dashboard (simple fallback HTML)
# ---------------------------------------------------------------------------

@app.get("/")
def dashboard() -> HTMLResponse:
    html_content = """
    <html>
        <head>
            <title>Operator Console</title>
            <style>
                body { font-family: -apple-system, system-ui, sans-serif; padding: 20px; background: #0f172a; color: #e2e8f0; }
                .ticket { background: #1e293b; padding: 15px; border-radius: 8px; margin-bottom: 10px; border-left: 5px solid #dc3545; box-shadow: 0 1px 3px rgba(0,0,0,0.3); }
                .ticket.DETECTED { border-left-color: #ff9800; }
                .ticket.ACKNOWLEDGED { border-left-color: #2196f3; }
                .ticket.CREW_ASSIGNED { border-left-color: #9c27b0; }
                .ticket.RESOLVED { border-left-color: #4caf50; }
                .ticket.VERIFIED { border-left-color: #009688; }
                .ticket.CLOSED { border-left-color: #9e9e9e; opacity: 0.7; }
                .ticket-actions { margin-top: 10px; }
                .ticket-actions button { margin-right: 5px; padding: 5px 10px; cursor: pointer; background: #3b82f6; color: white; border: none; border-radius: 4px; }
                h1 { color: #e2e8f0; }
                .summary { color: #94a3b8; font-style: italic; margin-top: 10px; }
                .info { color: #64748b; margin-bottom: 20px; }
            </style>
            <script>
                async function actionTicket(id, action) {
                    try {
                        let opts = { method: 'POST' };
                        if (action === 'assign') {
                            opts.headers = { 'Content-Type': 'application/json' };
                            opts.body = JSON.stringify({ crew_id: "Crew-Alpha" });
                        }
                        const res = await fetch(`/api/tickets/${id}/${action}`, opts);
                        if (!res.ok) {
                            const err = await res.json();
                            alert("Error: " + err.detail);
                        }
                        fetchTickets();
                    } catch(e) {
                        alert("Action failed: " + e);
                    }
                }

                async function fetchTickets() {
                    try {
                        const res = await fetch('/api/tickets');
                        const tickets = await res.json();
                        let html = '';
                        tickets.forEach(t => {
                            html += `<div class="ticket ${t.state}">
                                <h3>${t.type} Fault: ${t.target}</h3>
                                <p><strong>State:</strong> ${t.state} (Confidence: ${(t.confidence * 100).toFixed(0)}%)</p>
                                <p><strong>Affected Poles:</strong> ${t.affected_poles}</p>
                                ${t.crew_id ? `<p><strong>Crew:</strong> ${t.crew_id}</p>` : ''}
                                <div class="summary">${t.summary}</div>
                                <div class="ticket-actions">
                                    ${t.state === 'DETECTED' ? `<button onclick="actionTicket('${t.id}', 'acknowledge')">Acknowledge</button>` : ''}
                                    ${['DETECTED', 'ACKNOWLEDGED'].includes(t.state) ? `<button onclick="actionTicket('${t.id}', 'assign')">Assign Crew</button>` : ''}
                                    ${['DETECTED', 'ACKNOWLEDGED', 'CREW_ASSIGNED'].includes(t.state) ? `<button onclick="actionTicket('${t.id}', 'resolve')">Resolve</button>` : ''}
                                </div>
                            </div>`;
                        });
                        document.getElementById('tickets-container').innerHTML = html || '<p>No active incidents.</p>';
                    } catch(e) { console.error('Failed to fetch tickets', e); }
                }
                setInterval(fetchTickets, 2000);
                window.onload = fetchTickets;
            </script>
        </head>
        <body>
            <h1>⚡ Propel Power Grid — Operator Console</h1>
            <p class="info">Frontend available at <a href="http://localhost:3000" style="color:#3b82f6">http://localhost:3000</a></p>
            <div id="tickets-container">Loading...</div>
        </body>
    </html>
    """
    return HTMLResponse(content=html_content)
