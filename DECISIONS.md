# Architecture Decision Records (ADRs)

This document tracks the significant architectural and engineering decisions made during the development of Propel.

## ADR 1: Separating Ingestion from Localization
**Context:** Telemetry events arrive in massive, unpredictable bursts (e.g., 5,000 poles reporting failure within a 3-second window when a substation trips).
**Decision:** We implemented a two-tier architecture. The REST API merely pushes to a `TelemetryIngestBuffer` (Tier 1). A background task (Tier 2) processes the buffer. The localization engine runs on a fixed 2-second interval snapshot, rather than re-evaluating the graph for every single packet.
**Consequences:** 
- *Pros:* Immune to API blocking; constant time localization regardless of telemetry volume.
- *Cons:* Up to 2-second latency between event arrival and fault detection.

## ADR 2: Deterministic Graph Traversal vs. AI Localization
**Context:** We needed to pinpoint the exact broken wire (span fault) based on partial telemetry.
**Decision:** We explicitly **rejected** using AI/LLMs for fault localization. We opted for a strict directed graph traversal algorithm using `networkx`.
**Consequences:**
- *Pros:* 100% mathematically deterministic. No hallucination risk. Millisecond execution time allows it to run on a fast loop.
- *Cons:* Requires complex manual handling for edge cases (dead sensors, missing topology, out-of-order packets).

## ADR 3: In-Memory Processing vs. Direct Database Writes
**Context:** We need to track the state of every device and ticket.
**Decision:** We hold the active state (`DeviceStateTracker`, `IncidentManager`, `TicketManager`) in Python memory, rather than writing to/reading from PostgreSQL on every event. Postgres is used strictly for asynchronous historical persistence.
**Consequences:**
- *Pros:* Eliminates database bottleneck during telemetry storms. Allows real-time geographic inference and ticket grouping.
- *Cons:* Current implementation is stateful and cannot be trivially horizontally scaled across multiple Python workers without introducing Redis as a centralized state store.

## ADR 4: The 30-Second Settling Window
**Context:** When a large asset fails, devices downstream lose power and report asynchronously based on network latency and battery backup.
**Decision:** Introduced a 30-second `PENDING` debouncing window in the `IncidentManager` before alerting operators.
**Consequences:**
- *Pros:* Prevents "Alert Storms" (generating 50 span tickets before realizing it's actually 1 feeder ticket).
- *Cons:* Operators experience a mandatory 30-second delay before seeing the fault on the dashboard.
