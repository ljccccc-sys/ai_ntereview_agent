import re

import httpx
import pytest
from fastapi import FastAPI
from starlette.responses import StreamingResponse

from app.middleware.request_context import RequestContextMiddleware, get_request_id


def _create_test_app() -> FastAPI:
    app = FastAPI()
    app.add_middleware(RequestContextMiddleware)

    @app.get("/stream")
    async def stream():
        async def content():
            yield f"first:{get_request_id()}\n"
            yield f"second:{get_request_id()}\n"

        return StreamingResponse(content(), media_type="text/event-stream")

    return app


@pytest.mark.asyncio
async def test_request_id_is_available_for_entire_stream():
    app = _create_test_app()
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/stream", headers={"X-Request-ID": "stream-request-1"})

    assert response.status_code == 200
    assert response.headers["X-Request-ID"] == "stream-request-1"
    assert response.text == "first:stream-request-1\nsecond:stream-request-1\n"


@pytest.mark.asyncio
async def test_invalid_request_id_is_replaced():
    app = _create_test_app()
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/stream", headers={"X-Request-ID": "invalid value"})

    request_id = response.headers["X-Request-ID"]
    assert re.fullmatch(r"[0-9a-f]{32}", request_id)
    assert response.text == f"first:{request_id}\nsecond:{request_id}\n"
