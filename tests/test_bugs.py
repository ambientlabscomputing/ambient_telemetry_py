"""Bug reports, through a real Sentry client."""

from collections.abc import Iterator
from typing import Any

import pytest
import sentry_sdk
from test_ip import Capture

import ambient_telemetry as at


@pytest.fixture
def events() -> Iterator[list[dict[str, Any]]]:
    yield []
    sentry_sdk.get_client().close()


def config(events: list[dict[str, Any]], **kwargs: Any) -> at.TelemetryConfig:
    glitchtip = at.GlitchTipConfig(
        dsn="https://k@g.test/1", sample_rate=kwargs.pop("sample_rate", 1.0)
    )
    return at.TelemetryConfig(
        app="demo",
        environment="test",
        glitchtip=glitchtip,
        sentry_options={"transport": Capture(events)},
        **kwargs,
    )


def start(events: list[dict[str, Any]], **kwargs: Any) -> at.Telemetry:
    t = at.Telemetry()
    t.init(config(events, **kwargs))
    return t


def test_a_report_is_sent_whole_with_identity(events: list[dict[str, Any]]) -> None:
    t = start(events)
    description = "Export is blank\n" + "x" * 5000
    with at.bound(user_id="u-1", org_id="o-1"):
        report_id = t.report_bug(
            description,
            name="Sam",
            email="sam@example.com",
            tags={"area": "export", "report_type": "other"},
            extra={"token": "abc", "page": "/p", "description": "not mine"},
        )
    [event] = events
    assert event["event_id"] == report_id
    assert event["message"] == "Bug report: Export is blank"
    assert event["level"] == "info"
    assert event["extra"]["description"] == description
    assert event["extra"]["reporter_name"] == "Sam"
    assert event["extra"]["reporter_email"] == "sam@example.com"
    # sentry-sdk 2 filters it once more, as "[Filtered]".
    assert event["extra"]["token"] != "abc"
    assert event["extra"]["page"] == "/p"
    assert event["tags"]["report_type"] == "bug_report"
    assert event["tags"]["app"] == "demo"
    assert event["tags"]["area"] == "export"
    assert event["tags"]["org_id"] == "o-1"
    assert event["user"] == {"id": "u-1"}


def test_identical_reports_stay_separate_issues(events: list[dict[str, Any]]) -> None:
    t = start(events)
    t.report_bug("same", title="A title")
    t.report_bug("same", title="A title")
    assert [e["message"] for e in events] == ["Bug report: A title"] * 2
    assert events[0]["fingerprint"] != events[1]["fingerprint"]


def test_sampling_and_before_send_do_not_drop_reports(
    events: list[dict[str, Any]],
) -> None:
    t = start(events, sample_rate=0.0, before_send=lambda err, meta: None)
    t.capture_error(RuntimeError("sampled out"))
    sentry_sdk.capture_message("sampled out too")
    t.report_bug("still here")
    assert [e["message"] for e in events] == ["Bug report: still here"]


def test_nothing_is_sent_when_empty_or_off(events: list[dict[str, Any]]) -> None:
    assert start(events).report_bug("  \n ") is None
    assert start(events, enabled=False).report_bug("hi") is None
    t = at.Telemetry()
    t.init(at.TelemetryConfig(app="demo", environment="test"))
    assert t.report_bug("hi") is None
    assert t.report_bug(None) is None  # type: ignore[arg-type]
    assert events == []


def test_a_report_made_before_init_is_replayed(events: list[dict[str, Any]]) -> None:
    t = at.Telemetry()
    report_id = t.report_bug("early")
    t.init(config(events))
    assert [e["event_id"] for e in events] == [report_id]
