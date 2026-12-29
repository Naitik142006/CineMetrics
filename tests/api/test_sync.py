"""
CineMetrics — Test Suite for Daily Data Synchronization Pipeline
Uses mocked sync execution so CI/tests run deterministically offline without live API calls.
"""

from unittest.mock import patch


def test_sync_status(client):
    resp = client.get("/api/v1/sync/status")
    assert resp.status_code == 200
    data = resp.json()
    assert "last_sync_timestamp" in data
    assert "next_scheduled_sync" in data
    assert "sync_interval_days" in data
    assert data["sync_interval_days"] == 1
    assert "status" in data


def test_sync_trigger(client, auth_headers):
    # Verify unauthenticated trigger is rejected
    unauth_resp = client.post("/api/v1/sync/trigger?force=true&max_titles=1")
    assert unauth_resp.status_code == 401

    mocked_result = {
        "status": "SUCCESS",
        "summary": {
            "movies_scanned": 3,
            "movies_updated": 1,
            "posters_updated": 1,
            "trailers_updated": 0,
            "dates_updated": 0,
            "actuals_synced": 0,
            "forecasts_recalibrated": 1,
        },
    }
    with patch("backend.app.services.weekly_sync_service.weekly_sync_service.run_sync", return_value=mocked_result):
        resp = client.post("/api/v1/sync/trigger?force=true&max_titles=3", headers=auth_headers)
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "SUCCESS"
    assert data["summary"]["movies_scanned"] == 3
