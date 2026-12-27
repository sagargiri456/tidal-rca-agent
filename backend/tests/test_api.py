"""Fast API smoke tests for the Phase 4 FastAPI backend."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from backend.app.api import main as api_main


@pytest.fixture
def client() -> TestClient:
    # Disable real lifespan DB checkpointer initialization for fast isolated smoke tests
    api_main.app.state.graph = None
    return TestClient(api_main.app, raise_server_exceptions=False)


def test_health_shape(client: TestClient) -> None:
    resp = client.get("/health")
    assert resp.status_code == 200
    body = resp.json()
    assert set(("status", "db", "scenarios_count", "langfuse_enabled")).issubset(body.keys())
    assert isinstance(body["scenarios_count"], int)
    assert isinstance(body["langfuse_enabled"], bool)


@pytest.mark.parametrize(
    "bad_path",
    [
        "/api/logs/../../etc/passwd",
        "/api/logs/..%2F..%2Fetc%2Fpasswd",
        "/api/logs/..%5C..%5Cetc%5Cpasswd",
    ],
)
def test_logs_blocks_path_traversal(client: TestClient, bad_path: str) -> None:
    resp = client.get(bad_path)
    assert resp.status_code in (400, 403, 404)
    if resp.status_code == 200:
        pytest.fail("Path traversal must never return 200!")


def test_logs_redacts_run_001_jdbc_password(client: TestClient) -> None:
    log_path = Path("sandbox/sandbox_logs/run_001_calc_margins.log")
    if not log_path.exists():
        pytest.skip("sandbox_logs not generated yet.")
    resp = client.get("/api/logs/run_001_calc_margins.log")
    assert resp.status_code == 200
    body = resp.json()
    assert body["filename"] == "run_001_calc_margins.log"
    assert body["total_lines"] >= 40
    joined = "\n".join(item["text"] for item in body["lines"])
    assert "FakePiiTestPass#2026!" not in joined
    assert "[REDACTED_SECRET]" in joined


def test_evals_latest_missing_artifact(client: TestClient, tmp_path: Path) -> None:
    missing = tmp_path / "does_not_exist.json"
    with patch.object(api_main, "EVAL_RESULTS_PATH", missing):
        resp = client.get("/api/evals/latest")
    assert resp.status_code == 200
    assert resp.json() == {
        "available": False,
        "message": "Run evals/run_evals.py to generate metrics",
    }


def test_evals_latest_present_artifact(client: TestClient, tmp_path: Path) -> None:
    sample = tmp_path / "latest_eval.json"
    sample.write_text(json.dumps({"suite": "smoke", "metrics": {"category_accuracy": 1.0}}), encoding="utf-8")
    with patch.object(api_main, "EVAL_RESULTS_PATH", sample):
        resp = client.get("/api/evals/latest")
    assert resp.status_code == 200
    body = resp.json()
    assert body["available"] is True
    assert body["suite"] == "smoke"


def test_scenarios_and_dag_shapes(client: TestClient) -> None:
    h = client.get("/health").json()
    if h["db"] != "connected":
        pytest.skip("PostgreSQL sandbox not reachable for live API shape check.")

    s_resp = client.get("/api/scenarios")
    assert s_resp.status_code == 200
    scenarios = s_resp.json()
    assert isinstance(scenarios, list) and len(scenarios) >= 5
    first = scenarios[0]
    for key in ("run_id", "job_id", "job_name", "status", "category_hint"):
        assert key in first

    d_resp = client.get(f"/api/dag/{first['job_id']}")
    assert d_resp.status_code == 200
    dag = d_resp.json()
    assert "nodes" in dag and "edges" in dag
    assert len(dag["nodes"]) >= 1
    assert "position" in dag["nodes"][0] and "data" in dag["nodes"][0]
