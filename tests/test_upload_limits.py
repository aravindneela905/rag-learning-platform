import asyncio

import pytest

from app.core.upload_limits import PdfUploadBodyLimitMiddleware


@pytest.mark.parametrize("content_length", [None, b"1"])
def test_body_limit_rejects_oversized_stream_with_missing_or_inaccurate_length(content_length):
    sent = []
    messages = [
        {"type": "http.request", "body": b"12345678", "more_body": True},
        {"type": "http.request", "body": b"9012345", "more_body": False},
    ]

    async def downstream(scope, receive, send):
        while True:
            message = await receive()
            if not message.get("more_body"):
                break
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"ok"})

    middleware = PdfUploadBodyLimitMiddleware(downstream, max_file_bytes=10, overhead_bytes=2)

    async def receive():
        return messages.pop(0)

    async def send(message):
        sent.append(message)

    scope = {
        "type": "http",
        "method": "POST",
        "path": "/api/v1/courses/course-id/documents",
        "headers": [] if content_length is None else [(b"content-length", content_length)],
    }
    asyncio.run(middleware(scope, receive, send))

    assert sent[0]["status"] == 413


def test_declared_oversized_request_is_rejected_before_downstream_runs():
    called = False
    sent = []

    async def downstream(scope, receive, send):
        nonlocal called
        called = True

    middleware = PdfUploadBodyLimitMiddleware(downstream, max_file_bytes=10, overhead_bytes=2)

    async def receive():
        raise AssertionError("body should not be read")

    async def send(message):
        sent.append(message)

    scope = {
        "type": "http",
        "method": "POST",
        "path": "/api/v1/courses/course-id/documents",
        "headers": [(b"content-length", b"99")],
    }
    asyncio.run(middleware(scope, receive, send))

    assert sent[0]["status"] == 413
    assert not called
