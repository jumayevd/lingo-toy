"""The Android app (Capacitor, origin https://localhost) may call the API; other sites may not."""

from fastapi.testclient import TestClient

from toy_server import main


def preflight(origin: str):
    return TestClient(main.app).options(
        "/api/live-token",
        headers={
            "Origin": origin,
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "content-type,x-access-code",
        },
    )


def test_app_origin_is_allowed():
    resp = preflight("https://localhost")
    assert resp.status_code == 200
    assert resp.headers["access-control-allow-origin"] == "https://localhost"
    assert "x-access-code" in resp.headers["access-control-allow-headers"].lower()


def test_other_origins_are_not_allowed():
    resp = preflight("https://evil.example")
    assert "access-control-allow-origin" not in resp.headers
