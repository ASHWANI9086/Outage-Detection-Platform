# Architecture Overview

The Propel Power Grid Engine is designed around a decoupled, event-driven architecture to ensure high availability during catastrophic grid failures (telemetry storms).

## System Context Diagram

```mermaid
graph TD
    subgraph "Grid Devices"
        Poles[Smart Poles] -->|UDP Telemetry| API[FastAPI Ingestion]
    end

    subgraph "Backend Engine"
        API --> Buffer[Tier 1: Ring Buffer]
        Buffer --> Processor[Tier 2: Async Processor]
        Processor --> DB[(PostgreSQL)]
        Processor --> EB[Event Bus]
        
        EB --> |device.state_changed| LocEngine[Localization Engine]
        LocEngine --> IM[Incident Manager]
        IM --> TM[Ticket Manager]
        TM --> AI[AI Summarizer]
    end

    subgraph "Frontend Console"
        Next[Next.js App] <-->|REST API| TM
        Next <-->|REST API| LocEngine
    end

    subgraph "External"
        AI -.-> |Async| OpenAI[OpenAI API]
    end
```

## Core Pipelines

### 1. Telemetry Ingestion (Tier 1 & Tier 2)
To handle bursty telemetry:
- **Tier 1 (Buffer):** API endpoints strictly push payloads to an in-memory queue and immediately return HTTP 202 Accepted. No synchronous processing occurs here.
- **Tier 2 (Processor):** A background worker drains the queue, deduplicates using sequence numbers, handles out-of-order delayed packets, updates the `DeviceStateTracker`, and publishes state changes to the `EventBus`.

### 2. Fault Localization Engine
Grid localization is a complex graph traversal problem, exacerbated by missing data (60% of Distribution Transformers lack explicit wiring topology).

**Algorithm:**
1. **Topology Inference (Geographic MST):** For DTs missing explicit wiring, we project the poles geographically and construct a Minimum Spanning Tree (MST). This guarantees a connected, radial acyclic graph (tree) that approximates physical wire routing.
2. **Dead Sensor Filtering:** If a node reports "dark" but has downstream children reporting "live", it is physically impossible for the upstream wire to be broken. The node is flagged as a "dead sensor" (noise) and ignored.
3. **Hierarchical Suppression:** Evaluates faults Top-Down:
   - **Feeder Faults:** If all devices on a feeder are dark.
   - **DT Faults:** If all devices on a DT are dark (suppresses span faults).
   - **Span Faults:** Finds the exact edge boundary between the highest known-live ancestor and the lowest known-dark child. Handles missing telemetry by skipping unmonitored poles.

### 3. Incident Grouping & Debouncing
Telemetric failures are asynchronous. A feeder failing will cause 1,000 poles to report dark over a 15-second window.
- **Settling Window:** Raw faults are held in `PENDING` for 30 seconds.
- **Topology Upgrades:** If a DT fault emerges at second 15, all `PENDING` span faults belonging to that DT are merged (`GROUPED`) into the DT fault, inheriting the original T=0 timestamp.

### 4. Ticket Workflow State Machine
Provides strict enforcement of telemetry physics against human error.
- **States:** `DETECTED` → `ACKNOWLEDGED` → `CREW_ASSIGNED` → `RESOLVED` → `VERIFIED` → `CLOSED`
- **Enforcement:** If a crew calls `POST /resolve`, but the localization engine still sees dark poles, the API rejects the request. The ticket only closes when the engine auto-transitions it to `VERIFIED`.

## Known Limitations
1. **In-Memory Constraints:** The current engine state (`DeviceStateTracker`, `TicketManager`) is held in-memory for millisecond latency. While robust for a single worker, scaling horizontally requires migrating this state to Redis (Pub/Sub and Hash Maps).
2. **Missing Phase Data:** The algorithm currently assumes a single-phase radial topology. Real grids often feature three-phase lines where faults can drop 1 or 2 phases while the 3rd remains live.
3. **Geographic MST Inaccuracy:** The MST inference minimizes wire distance, but real physical wires must route around roads/obstacles. Inferred spans carry a lower `confidence_score` (0.6) to alert crews to potential routing discrepancies.
