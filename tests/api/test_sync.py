"""
CineMetrics — Test Suite for Weekly Data Synchronization Pipeline
Tests status inquiry, manual forced sync triggers, and OMDb integration.
"""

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

    # Trigger a fast sync on top 3 candidate movies with valid Bearer token
    resp = client.post("/api/v1/sync/trigger?force=true&max_titles=3", headers=auth_headers)
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] in ("SUCCESS", "ALREADY_RUNNING")
    if data["status"] == "SUCCESS":
        assert "summary" in data
        assert data["summary"]["movies_scanned"] >= 1

