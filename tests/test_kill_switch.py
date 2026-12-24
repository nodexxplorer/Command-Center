from fastapi.testclient import TestClient


def test_internal_api_requires_token(client: TestClient) -> None:
    response = client.get("/api/v1/system/status")
    assert response.status_code == 401


def test_internal_api_toggle_kill_switch(client: TestClient) -> None:
    headers = {"Authorization": "Bearer test-internal-token"}
    res = client.post(
        "/api/v1/system/kill-switch",
        json={"enabled": True, "reason": "testing"},
        headers=headers,
    )
    assert res.status_code == 200
    assert res.json()["kill_switch_enabled"] is True

    status_res = client.get("/api/v1/system/status", headers=headers)
    assert status_res.status_code == 200
    assert status_res.json()["kill_switch_enabled"] is True
    assert status_res.json()["pause_reason"] == "testing"
