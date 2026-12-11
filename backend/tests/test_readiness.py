import httpx
import pytest

from app import main


@pytest.mark.asyncio
@pytest.mark.parametrize("failed", [None, "database", "broker"])
async def test_readiness_reports_only_dependency_status(monkeypatch, failed):
    async def database():
        if failed == "database":
            raise ConnectionError("private database details")

    def broker():
        if failed == "broker":
            raise ConnectionError("private broker details")

    monkeypatch.setattr(main, "check_database", database)
    monkeypatch.setattr(main, "check_broker", broker)
    transport = httpx.ASGITransport(app=main.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        ready = await client.get("/api/v1/ready")
        live = await client.get("/api/v1/health")

    assert live.status_code == 200
    assert ready.status_code == (503 if failed else 200)
    assert ready.json() == {
        "status": "unavailable" if failed else "ok",
        "dependencies": {name: "unavailable" if name == failed else "ok" for name in ("database", "broker")},
    }
