"""Keep one real worker per slot even when a request task goes away."""

import asyncio
import threading
from typing import Any

import httpx
import pytest
from starlette.concurrency import run_in_threadpool
from starlette.responses import JSONResponse

from datumguard import api
from datumguard.operations import OperationalControls, OperationalMiddleware


def test_packaged_server_uses_one_process(monkeypatch: pytest.MonkeyPatch) -> None:
    options: dict[str, Any] = {}
    monkeypatch.setenv("WEB_CONCURRENCY", "3")
    monkeypatch.setattr(api.uvicorn, "run", lambda app, **kw: options.update(kw))
    api.main()
    assert options["workers"] == 1


@pytest.mark.parametrize("fail", [False, True])
def test_active_cancel_waits_for_sync_work(monkeypatch: pytest.MonkeyPatch, fail: bool) -> None:
    monkeypatch.setenv("DATUMGUARD_HEAVY_CONCURRENCY", "1")
    controls = OperationalControls()
    gate = controls.gate
    entered = threading.Event()
    release = threading.Event()
    events: list[str] = []

    def compute() -> None:
        entered.set()
        assert release.wait(5)
        events.append("stopped")
        if fail:
            raise ValueError("synthetic failure")

    async def handler(scope: Any, receive: Any, send: Any) -> None:
        await receive()
        if not entered.is_set():
            await run_in_threadpool(compute)
        else:
            events.append("next")
        await JSONResponse({"ok": True})(scope, receive, send)

    async def exercise() -> None:
        app = OperationalMiddleware(handler, controls=controls)
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as c:
            path = "/api/v1/artifacts/compare"
            first = asyncio.create_task(c.post(path, content=b"first"))
            try:
                assert await asyncio.to_thread(entered.wait, 3)
                first.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await first
                assert gate.snapshot().active == 1
                second = asyncio.create_task(c.post(path, content=b"second"))
                await asyncio.sleep(0)
                assert gate.snapshot().waiting == 1
            finally:
                release.set()
            assert (await asyncio.wait_for(second, 3)).status_code == 200
            assert events == ["stopped", "next"]
            assert not app._draining
            assert gate.snapshot().active == gate.snapshot().waiting == 0

    asyncio.run(exercise())


@pytest.mark.parametrize("prefix", [b"", b"abc", b"x" * 100])
def test_cancel_during_upload_releases_slot(monkeypatch: pytest.MonkeyPatch, prefix: bytes) -> None:
    monkeypatch.setenv("DATUMGUARD_HEAVY_CONCURRENCY", "1")
    controls = OperationalControls()

    async def exercise() -> None:
        waiting = asyncio.Event()
        closed = asyncio.Event()

        async def handler(scope: Any, receive: Any, send: Any) -> None:
            while (await receive()).get("more_body"):
                pass

        async def receive() -> dict[str, Any]:
            nonlocal prefix
            if prefix:
                data, prefix = prefix, b""
                return {"type": "http.request", "body": data, "more_body": True}
            waiting.set()
            try:
                await asyncio.Event().wait()
            finally:
                closed.set()
            raise AssertionError

        async def send(message: Any) -> None:
            raise AssertionError("response attempted after cancellation")

        app = OperationalMiddleware(handler, controls=controls)
        scope = {
            "type": "http",
            "method": "POST",
            "path": "/api/v1/artifacts/compare",
            "headers": [(b"content-length", b"100")],
        }
        request = asyncio.create_task(app(scope, receive, send))
        await asyncio.wait_for(waiting.wait(), 2)
        request.cancel()
        with pytest.raises(asyncio.CancelledError):
            await request
        await asyncio.wait_for(closed.wait(), 2)
        await asyncio.sleep(0)
        assert controls.gate.snapshot().active == 0
        assert not app._draining

    asyncio.run(exercise())
