"""A bug report a user sends on purpose.

It goes to GlitchTip as an ordinary message event with its own fingerprint, so every report
is one issue. (GlitchTip files Sentry's "user feedback" items as attachments to an existing
issue, so a report sent that way would not appear in the issue list.)
"""

from __future__ import annotations

from typing import Any
from uuid import uuid4

TAG = "report_type"
VALUE = "bug_report"
MAX_DESCRIPTION = 10_000
_MAX_TITLE = 100


def build(
    description: str, title: str | None, name: str | None, email: str | None
) -> dict[str, Any] | None:
    """The event without its scope data, or None if there is nothing to report."""
    text = description.strip()[:MAX_DESCRIPTION]
    if not text:
        return None
    lines = (title or "").strip().splitlines() or text.splitlines()
    event_id = uuid4().hex
    details = {"description": text}
    if name:
        details["reporter_name"] = name
    if email:
        details["reporter_email"] = email
    return {
        "event_id": event_id,
        "message": f"Bug report: {lines[0][:_MAX_TITLE]}",
        "level": "info",
        "fingerprint": ["bug-report", event_id],
        "extra": details,
    }


def is_bug_report(event: Any) -> bool:
    tags = event.get("tags")
    return isinstance(tags, dict) and tags.get(TAG) == VALUE
