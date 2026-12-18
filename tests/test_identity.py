from __future__ import annotations

import json

import ambient_telemetry as at
from ambient_telemetry._client import Telemetry

BROWSER = "Mozilla/5.0 (Macintosh) Safari/605.1.15"


def _sent(capture_ip: bool, **bound: str) -> dict:
    telemetry = Telemetry()
    telemetry.init(
        at.TelemetryConfig(
            app="a",
            environment="test",
            capture_ip=capture_ip,
            umami=at.UmamiConfig(host="https://u.example", website_id="w", hostname="h"),
        )
    )
    assert telemetry._umami is not None
    bodies: list[bytes] = []
    telemetry._umami._send = bodies.append  # type: ignore[method-assign]
    with at.bound(**bound):
        telemetry.track("e")
    telemetry._umami.flush()
    return json.loads(bodies[0])["payload"]


def test_browser_identity_is_forwarded() -> None:
    payload = _sent(True, ip="8.8.8.8", user_agent=BROWSER, user_id="u", distinct_id="j")
    assert (payload["ip"], payload["userAgent"], payload["id"]) == ("8.8.8.8", BROWSER, "j")


def test_distinct_id_falls_back_to_the_user() -> None:
    assert _sent(True, user_id="u")["id"] == "u"


def test_user_agent_is_withheld_without_ip_capture() -> None:
    assert "userAgent" not in _sent(False, ip="8.8.8.8", user_agent=BROWSER)


def test_non_browser_user_agent_is_not_forwarded() -> None:
    assert "userAgent" not in _sent(True, ip="8.8.8.8", user_agent="curl/8.0")
