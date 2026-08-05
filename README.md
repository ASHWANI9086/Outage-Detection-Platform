
<img width="1919" height="1079" alt="Screenshot 2026-08-04 150324" src="https://github.com/user-attachments/assets/46369c34-8b80-4ed1-b9d3-2dec0cb55835" />


# Propel Power Grid Engine

Propel is a high-throughput, real-time power grid observability and fault localization engine. It ingests thousands of telemetry events per second from smart poles, deterministically locates broken wires and blown transformers, and coordinates repair crews via a modern Next.js operator console.

## Core Features

- **High-Throughput Ingestion**: Two-tier buffering system capable of absorbing bursty UDP telemetry storms without dropping packets or stalling the main event loop.
- **Deterministic Fault Localization**: Uses Geographic Minimum Spanning Trees (MST) to infer missing grid topology, and directed graph traversal to pinpoint exact fault boundaries (Feeder, DT, or Span).
- **Alert Storm Debouncing**: A stateful incident manager groups cascading telemetry failures and enforces settling windows to prevent ticket fragmentation.
- **AI-Enriched Dispatch**: Leverages LLMs asynchronously to translate raw engineering telemetry into actionable dispatch summaries for human crews.
- **Strict Ticket Workflow**: Enforces telemetry-backed state transitions. Crews cannot artificially close tickets if the physical grid remains de-energized.

## Getting Started

The entire platform is containerized and ready for local simulation.

### Prerequisites
- Docker Engine & Docker Compose

### Quick Start
1. Clone the repository.
2. Boot the stack:
   ```bash
   docker compose up -d --build
   ```
3. Access the Operator Console at `http://localhost:3000`.
4. Trigger a synthetic storm via the UI or by running:
   ```bash
   docker compose exec backend python simulator_inject.py
   ```

## Repository Structure

```text
├── backend/                  # FastAPI Core Engine
│   ├── telemetry_service.py  # Ingestion & buffering pipeline
│   ├── localization_engine.py# Graph-based fault inference
│   ├── incident_manager.py   # Debouncing & topology grouping
│   ├── ticket_manager.py     # Human-in-the-loop state machine
│   ├── ai_summarizer.py      # Async LLM dispatch translation
│   └── simulator_inject.py   # Synthetic network outage generator
├── frontend/                 # Next.js Operator Console
│   ├── components/           # React Leaflet map & slide-over details
│   └── app/                  # App Router & Layouts
├── db/                       # PostgreSQL configuration
│   └── schema.sql            # Core database schema (Poles, Devices, Incidents)
└── docker-compose.yml        # Infrastructure orchestration
```

## Documentation

For deep dives into the architecture, design trade-offs, and deployment strategies, please refer to:
- [ARCHITECTURE.md](ARCHITECTURE.md)
- [DECISIONS.md](DECISIONS.md)
- [AI-WORKFLOW.md](AI-WORKFLOW.md)
- [DEPLOYMENT.md](DEPLOYMENT.md)
