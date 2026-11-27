from __future__ import annotations

from httpx import AsyncClient

from nexo.bootstrap.observability import _scrub_event


async def test_health_and_metrics_expose_request_metrics(client: AsyncClient) -> None:
    live = await client.get("/health/live")
    assert live.status_code == 200
    ready = await client.get("/health/ready")
    assert ready.status_code == 200
    metrics = await client.get("/metrics")
    assert metrics.status_code == 200
    assert "nexo_http_requests_total" in metrics.text
    assert "nexo_http_request_duration_seconds" in metrics.text


def test_sentry_scrub_removes_secrets() -> None:
    event = {
        "request": {
            "data": {"password": "secret"},
            "cookies": {"session": "x"},
            "headers": {
                "Authorization": "Bearer x",
                "X-Request-ID": "abc",
                "User-Agent": "test",
            },
        },
        "extra": {"api_key": "x", "tenant": "acme"},
        "breadcrumbs": {"values": [{"data": {"token": "x", "ok": 1}}]},
    }
    scrubbed = _scrub_event(event, {})
    assert scrubbed is not None
    assert "data" not in scrubbed["request"]
    assert "cookies" not in scrubbed["request"]
    assert "Authorization" not in scrubbed["request"]["headers"]
    assert "api_key" not in scrubbed["extra"]
    assert scrubbed["extra"]["tenant"] == "acme"
    assert "token" not in scrubbed["breadcrumbs"]["values"][0]["data"]
