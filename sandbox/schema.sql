-- ============================================================================
-- Tidal Job Scheduler Failure RCA Sandbox Schema (Phase 1)
-- ============================================================================

-- 1. Job Definitions (Hierarchical job groups and leaf jobs)
CREATE TABLE IF NOT EXISTS job_definitions (
    job_id                  VARCHAR(64) PRIMARY KEY,
    job_name                VARCHAR(255) NOT NULL,
    parent_group_id         VARCHAR(64) REFERENCES job_definitions(job_id) ON DELETE SET NULL,
    job_type                VARCHAR(32) NOT NULL CHECK (
                                job_type IN ('GROUP', 'SHELL', 'SQL', 'FILE_WATCHER', 'FTP')
                            ),
    command_or_script_path  TEXT,
    agent_host              VARCHAR(255),
    runtime_user            VARCHAR(128),
    expected_duration_sec   INTEGER CHECK (expected_duration_sec IS NULL OR expected_duration_sec >= 0),
    sla_window_end          TIME,
    owner_team              VARCHAR(128) NOT NULL
);

-- 2. Job Dependencies (Job, File, and Variable dependencies)
CREATE TABLE IF NOT EXISTS job_dependencies (
    dependency_id           SERIAL PRIMARY KEY,
    job_id                  VARCHAR(64) NOT NULL REFERENCES job_definitions(job_id) ON DELETE CASCADE,
    depends_on_job_id       VARCHAR(64) REFERENCES job_definitions(job_id) ON DELETE CASCADE,
    required_status         VARCHAR(64) NOT NULL,
    dependency_type         VARCHAR(32) NOT NULL CHECK (
                                dependency_type IN ('JOB', 'FILE', 'VARIABLE')
                            ),
    file_path_pattern       TEXT,
    CONSTRAINT chk_job_dep_target CHECK (
        dependency_type <> 'JOB' OR depends_on_job_id IS NOT NULL
    )
);

-- 3. Job Runs (Historical baselines + deterministic failure scenarios)
CREATE TABLE IF NOT EXISTS job_runs (
    run_id                  VARCHAR(64) PRIMARY KEY,
    job_id                  VARCHAR(64) NOT NULL REFERENCES job_definitions(job_id) ON DELETE CASCADE,
    status                  VARCHAR(48) NOT NULL CHECK (
                                status IN (
                                    'WAITING_ON_DEPENDENCIES',
                                    'ACTIVE',
                                    'COMPLETED_NORMALLY',
                                    'COMPLETED_ABNORMALLY',
                                    'TIMED_OUT',
                                    'EXTERNALLY_DEFINED',
                                    'CANCELLED'
                                )
                            ),
    exit_code               INTEGER,
    start_time              TIMESTAMPTZ,
    end_time                TIMESTAMPTZ,
    duration_sec            INTEGER CHECK (duration_sec IS NULL OR duration_sec >= 0),
    host_cpu_pct            NUMERIC(5, 2) CHECK (host_cpu_pct IS NULL OR (host_cpu_pct >= 0 AND host_cpu_pct <= 100)),
    host_mem_pct            NUMERIC(5, 2) CHECK (host_mem_pct IS NULL OR (host_mem_pct >= 0 AND host_mem_pct <= 100)),
    log_path                TEXT
);

-- 4. Event Alerts (Tidal event triggers raised on failures / SLA breaches)
CREATE TABLE IF NOT EXISTS event_alerts (
    alert_id                SERIAL PRIMARY KEY,
    run_id                  VARCHAR(64) NOT NULL REFERENCES job_runs(run_id) ON DELETE CASCADE,
    trigger_type            VARCHAR(48) NOT NULL CHECK (
                                trigger_type IN (
                                    'JOB_COMPLETED_ABNORMALLY',
                                    'JOB_RUNNING_LONGER_THAN_MAX',
                                    'JOB_MISSED_SLA',
                                    'AGENT_UNAVAILABLE'
                                )
                            ),
    severity                VARCHAR(4) NOT NULL CHECK (severity IN ('P1', 'P2', 'P3')),
    triggered_at            TIMESTAMPTZ NOT NULL,
    alert_payload           JSONB NOT NULL DEFAULT '{}'::jsonb
);

-- 5. Incident Runbooks (Known error signatures and remediation guidance)
CREATE TABLE IF NOT EXISTS incident_runbooks (
    runbook_id              VARCHAR(64) PRIMARY KEY,
    job_id_pattern          VARCHAR(128) NOT NULL,
    error_signature         TEXT NOT NULL,
    root_cause_summary      TEXT NOT NULL,
    remediation_steps       TEXT NOT NULL,
    last_verified_at        TIMESTAMPTZ NOT NULL
);

-- 6. Mock DB Locks (Point-in-time PostgreSQL lock snapshot for deadlock RCA)
CREATE TABLE IF NOT EXISTS mock_db_locks (
    lock_id                 SERIAL PRIMARY KEY,
    snapshot_time           TIMESTAMPTZ NOT NULL,
    blocked_pid             INTEGER NOT NULL,
    blocking_pid            INTEGER NOT NULL,
    table_name              VARCHAR(128) NOT NULL,
    blocked_query           TEXT NOT NULL,
    blocking_query          TEXT NOT NULL,
    wait_duration_sec       INTEGER NOT NULL CHECK (wait_duration_sec >= 0),
    error_code              VARCHAR(32)
);

-- Helpful indexes for DAG traversal and baseline analytics
CREATE INDEX IF NOT EXISTS idx_job_definitions_parent ON job_definitions(parent_group_id);
CREATE INDEX IF NOT EXISTS idx_job_dependencies_job ON job_dependencies(job_id);
CREATE INDEX IF NOT EXISTS idx_job_dependencies_depends_on ON job_dependencies(depends_on_job_id);
CREATE INDEX IF NOT EXISTS idx_job_runs_job_start ON job_runs(job_id, start_time DESC);
CREATE INDEX IF NOT EXISTS idx_job_runs_status ON job_runs(status);
CREATE INDEX IF NOT EXISTS idx_event_alerts_run ON event_alerts(run_id);
CREATE INDEX IF NOT EXISTS idx_mock_db_locks_table ON mock_db_locks(table_name);

-- ============================================================================
-- Read-Only Role Configuration: tidal_agent_ro
-- ============================================================================
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'tidal_agent_ro') THEN
        CREATE ROLE tidal_agent_ro WITH LOGIN PASSWORD 'tidal_ro_pass';
    ELSE
        ALTER ROLE tidal_agent_ro WITH LOGIN PASSWORD 'tidal_ro_pass';
    END IF;
END
$$;

REVOKE CREATE ON SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO tidal_agent_ro;

REVOKE ALL PRIVILEGES ON TABLE
    job_definitions,
    job_dependencies,
    job_runs,
    event_alerts,
    incident_runbooks,
    mock_db_locks
FROM tidal_agent_ro;

GRANT SELECT ON TABLE
    job_definitions,
    job_dependencies,
    job_runs,
    event_alerts,
    incident_runbooks,
    mock_db_locks
TO tidal_agent_ro;

ALTER ROLE tidal_agent_ro SET statement_timeout = '3000ms';
ALTER ROLE tidal_agent_ro SET default_transaction_read_only = on;
