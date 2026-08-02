# Production Deployment Guide

This document outlines how to deploy the **Propel Power Grid Engine** stack to a production environment.

## Hosting Recommendations

Given the requirements for high-throughput UDP telemetry ingestion and low-latency API access, we recommend a managed cloud environment with strong networking capabilities.

### 1. AWS (Recommended)
- **Backend (FastAPI):** ECS Fargate (or EKS for massive scale). Fargate provides auto-scaling based on CPU/Memory, which is ideal for spiky telemetry storms.
- **Frontend (Next.js):** Vercel or AWS Amplify for zero-config global CDN edge caching and SSR optimization.
- **Database (PostgreSQL):** Amazon RDS for PostgreSQL. Provides automated backups, Multi-AZ failover, and scaling.
- **Message Broker (Redis):** Amazon ElastiCache for Redis. Crucial for scaling the `EventBus` pub/sub across multiple backend workers.

### 2. DigitalOcean (Cost-Effective Alternative)
- **Backend & Frontend:** DigitalOcean App Platform. Easy to deploy multi-container apps directly from GitHub.
- **Database:** Managed PostgreSQL Database cluster.
- **Redis:** Managed Redis cluster.

---

## Local Production Simulation

To test the production multi-stage builds locally, you can use the provided `docker-compose.yml`.

### Prerequisites
- Docker Engine & Docker Compose installed.

### Steps
1. Navigate to the root directory containing `docker-compose.yml`.
2. Run the stack in detached mode:
   ```bash
   docker compose up -d --build
   ```
3. Docker Compose will:
   - Pull the PostgreSQL and Redis Alpine images.
   - Initialize the `propel_grid` database using `db/schema.sql`.
   - Build the `db-seeder` container to automatically inject `data/poles.csv` and `data/transformers.csv` into Postgres.
   - Build and start the `backend` container (FastAPI) on port `8000`.
   - Build the `frontend` container (Next.js standalone) and start it on port `3000`.
4. Access the Operator Dashboard at `http://localhost:3000`.

### Health Checks
The `docker-compose.yml` is configured with strict dependency conditions (`service_healthy`). The backend and frontend will not accept traffic until PostgreSQL is initialized and Redis is pingable.

---

## Scaling Considerations
As telemetry volume grows (e.g., millions of events per second):
1. **Load Balancing:** Deploy a Network Load Balancer (NLB) in front of the FastAPI instances to distribute UDP/TCP traffic.
2. **Distributed Pub/Sub:** The current `EventBus` in `main.py` is in-process. You must swap it out for a Redis Pub/Sub implementation using the provided Redis container, allowing multiple FastAPI instances to synchronize ticket states.
3. **Database Partitioning:** The `telemetry_events` table in PostgreSQL will grow rapidly. Consider converting it to a hypertable using the **TimescaleDB** extension for automatic time-based partitioning and data retention policies.
