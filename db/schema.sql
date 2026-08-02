-- Propel Power Grid Database Schema

CREATE TABLE feeders (
    feeder_id VARCHAR(50) PRIMARY KEY,
    name VARCHAR(100) NOT NULL,
    substation_id VARCHAR(50) NOT NULL,
    max_capacity_kva INTEGER,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE distribution_transformers (
    dt_id VARCHAR(50) PRIMARY KEY,
    feeder_id VARCHAR(50) REFERENCES feeders(feeder_id),
    name VARCHAR(100),
    lat DECIMAL(9,6),
    lng DECIMAL(9,6),
    has_topology BOOLEAN DEFAULT TRUE,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE poles (
    pole_id VARCHAR(50) PRIMARY KEY,
    dt_id VARCHAR(50) REFERENCES distribution_transformers(dt_id),
    parent_pole_id VARCHAR(50) REFERENCES poles(pole_id),
    lat DECIMAL(9,6),
    lng DECIMAL(9,6),
    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
);

-- Index for graph traversal
CREATE INDEX idx_poles_parent ON poles(parent_pole_id);
CREATE INDEX idx_poles_dt ON poles(dt_id);

CREATE TABLE devices (
    device_id VARCHAR(50) PRIMARY KEY,
    pole_id VARCHAR(50) REFERENCES poles(pole_id),
    mac_address VARCHAR(50) UNIQUE NOT NULL,
    firmware_version VARCHAR(20),
    installed_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
    is_active BOOLEAN DEFAULT TRUE
);

-- Note: Telemetry events are high volume. In production, this would be partitioned
-- by time, or stored in a time-series DB (like TimescaleDB).
CREATE TABLE telemetry_events (
    event_id BIGSERIAL PRIMARY KEY,
    device_id VARCHAR(50) REFERENCES devices(device_id),
    seq_num BIGINT NOT NULL,
    voltage DECIMAL(5,2),
    current DECIMAL(5,2),
    is_energized BOOLEAN NOT NULL,
    device_timestamp TIMESTAMP WITH TIME ZONE NOT NULL,
    ingested_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
);

-- Essential index for deduplication and time-series queries
CREATE INDEX idx_telemetry_device_seq ON telemetry_events(device_id, seq_num DESC);
CREATE INDEX idx_telemetry_time ON telemetry_events(device_timestamp DESC);

CREATE TABLE incidents (
    incident_id VARCHAR(100) PRIMARY KEY,
    incident_type VARCHAR(20) NOT NULL, -- FEEDER, DT, SPAN
    target_id VARCHAR(100) NOT NULL,
    feeder_id VARCHAR(50) REFERENCES feeders(feeder_id),
    dt_id VARCHAR(50) REFERENCES distribution_transformers(dt_id),
    parent_node VARCHAR(50),
    child_node VARCHAR(50),
    affected_poles_count INTEGER,
    confidence_score DECIMAL(3,2),
    first_seen TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
    last_seen TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
    status VARCHAR(20) DEFAULT 'PENDING' -- PENDING, OPEN, GROUPED, RESOLVED
);

CREATE TABLE tickets (
    ticket_id VARCHAR(100) PRIMARY KEY REFERENCES incidents(incident_id),
    state VARCHAR(20) DEFAULT 'DETECTED', -- DETECTED, ACKNOWLEDGED, CREW_ASSIGNED, RESOLVED, VERIFIED, CLOSED
    crew_id VARCHAR(50),
    ai_summary TEXT,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE ticket_history (
    history_id BIGSERIAL PRIMARY KEY,
    ticket_id VARCHAR(100) REFERENCES tickets(ticket_id),
    state VARCHAR(20) NOT NULL,
    actor VARCHAR(50) NOT NULL,
    message TEXT,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX idx_ticket_history ON ticket_history(ticket_id, created_at ASC);

CREATE TABLE scheduled_outages (
    outage_id BIGSERIAL PRIMARY KEY,
    target_id VARCHAR(100) NOT NULL,
    start_time TIMESTAMP WITH TIME ZONE NOT NULL,
    end_time TIMESTAMP WITH TIME ZONE NOT NULL,
    reason TEXT,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
);
