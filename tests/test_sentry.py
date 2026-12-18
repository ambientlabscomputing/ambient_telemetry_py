"""Errors reach a real Sentry client, on sentry-sdk 2 and 3, without personal data."""

import json
from collections.abc import Iterator
from typing import Any
from uuid import uuid4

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


def start(events: list[dict[str, Any]], **options: Any) -> at.Telemetry:
    t = at.Telemetry()
    # The default integrations stay on, as in an application.
    t.init(
        at.TelemetryConfig(
            app="demo",
            environment="test",
            glitchtip=at.GlitchTipConfig(dsn="https://k@g.test/1"),
            sentry_options={"transport": Capture(events), **options},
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
    # Made at run time: a literal would be in the source lines of the report.
    cookie, token = uuid4().hex, uuid4().hex
    client.cookies.set("session", cookie)
    client.get("/", headers={"Authorization": f"Bearer {token}"})

    assert events, "no error was sent"
    # The whole event: local variables would hold the raw headers.
    sent = json.dumps(events)
    assert cookie not in sent
    assert token not in sent
    assert "user" not in events[0] or "ip_address" not in events[0]["user"]


def test_an_app_can_turn_local_variables_on(events: list[dict[str, Any]]) -> None:
    if "include_local_variables" in sentry_sdk.consts.DEFAULT_OPTIONS:
        t = start(events, include_local_variables=True)
    else:
        t = start(events, data_collection={"stack_frame_variables": True})
    try:
        number = 42
        raise ValueError(number)
    except ValueError as error:
        t.capture_error(error)
    assert events[0]["exception"]["values"][0]["stacktrace"]["frames"][-1]["vars"]
