"""Errors reach a real Sentry client, on sentry-sdk 2 and 3, without personal data."""

import json
from collections.abc import Iterator
from typing import Any

import pytest
import sentry_sdk
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.routing import Route
from starlette.testclient import TestClient
from test_ip import Capture

import ambient_telemetry as at


@pytest.fixture
def events() -> Iterator[list[dict[str, Any]]]:
    yield []
    sentry_sdk.get_client().close()


def start(events: list[dict[str, Any]]) -> at.Telemetry:
    t = at.Telemetry()
    # The default integrations stay on, as in an application.
    t.init(
        at.TelemetryConfig(
            app="demo",
            environment="test",
            glitchtip=at.GlitchTipConfig(dsn="https://k@g.test/1"),
            sentry_options={"transport": Capture(events)},
        )
    )
    return t


def test_an_error_is_sent_with_the_internal_user_id_only(
    events: list[dict[str, Any]],
) -> None:
    t = start(events)
    with at.bound(user_id="u-1"):
        t.capture_error(RuntimeError("boom"))
    assert events[0]["exception"]["values"][0]["value"] == "boom"
    assert events[0]["user"] == {"id": "u-1"}


def test_an_unhandled_request_error_carries_no_cookie_or_address(
    events: list[dict[str, Any]],
) -> None:
    start(events)

    async def fail(request: Request) -> None:
        raise RuntimeError("unhandled")

    app = Starlette(routes=[Route("/", fail)])
    client = TestClient(app, raise_server_exceptions=False)
    client.cookies.set("session", "cookie-value-1")
    client.get("/", headers={"Authorization": "Bearer token-value-1"})

    assert events, "no error was sent"
    # Local variables in a stack trace can still hold the raw headers. An app that must not
    # send them turns local variables off.
    sent = json.dumps(events[0]["request"])
    assert "cookie-value-1" not in sent
    assert "token-value-1" not in sent
    assert "user" not in events[0] or "ip_address" not in events[0]["user"]
