from __future__ import annotations

import logging
import random
import re
import threading
from collections import deque
from collections.abc import Callable
from typing import Any, cast

import sentry_sdk

from . import _bugs, _context
from ._types import Data, Level, TelemetryConfig
from ._umami import UmamiTransport
from ._urls import scrub_breadcrumb, scrub_event

log = logging.getLogger("ambient_telemetry")

_MAX_PENDING = 50
_SENSITIVE = re.compile(
    r"pass(word)?|secret|token|authorization|api[-_]?key|cookie", re.IGNORECASE
)


def scrub(value: Any, depth: int = 0) -> Any:
    """Redact obviously sensitive keys (same rule as the TypeScript library)."""
    if depth > 5:
        return value
    if isinstance(value, dict):
        return {
            k: "[redacted]" if _SENSITIVE.search(str(k)) else scrub(v, depth + 1)
            for k, v in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [scrub(v, depth + 1) for v in value]
    return value


def normalize_error(err: object) -> BaseException:
    if isinstance(err, BaseException):
        return err
    if isinstance(err, str):
        return Exception(err)
    return Exception(f"Non-Error raised: {err!r}")


def _privacy_options(app_options: dict[str, Any]) -> dict[str, Any]:
    """Tells Sentry to collect no personal data by itself. sentry-sdk 3 replaced
    ``send_default_pii`` and ``include_local_variables`` with ``data_collection``, and
    refuses the old names.

    Local variables are off: in a web request they hold the raw headers, and so cookies and
    tokens. An app can turn them on in ``sentry_options``."""
    if "send_default_pii" in sentry_sdk.consts.DEFAULT_OPTIONS:  # sentry-sdk 2
        return {
            "send_default_pii": False,
            "include_local_variables": app_options.get("include_local_variables", False),
        }
    return {
        # Anything the app sets in `data_collection` replaces the same key here.
        "data_collection": {
            "user_info": False,
            "cookies": {"mode": "off"},
            "database_query_data": False,
            "gen_ai": {"inputs": False, "outputs": False},
            "mcp": {"inputs": False, "outputs": False},
            "graphql": {"variables": False},
            "queues": False,
            "stack_frame_variables": False,
            **app_options.get("data_collection", {}),
        }
    }


def _chain(
    ours: Callable[[Any, Any], Any], theirs: Callable[[Any, Any], Any] | None
) -> Callable[[Any, Any], Any]:
    """Run our URL scrubber first, then the app's own Sentry hook (if any)."""

    def hook(item: Any, hint: Any) -> Any:
        item = ours(item, hint)
        return theirs(item, hint) if theirs and item is not None else item

    return hook


def _tag_client_ip(event: Any, hint: Any) -> Any:
    ip = _context.current().ip
    tags = event.get("tags")
    if ip and tags is None:
        event["tags"] = {"client_ip": ip}
    elif ip and isinstance(tags, dict):
        tags.setdefault("client_ip", ip)
    return event


def _sample_errors(rate: float) -> Callable[[Any, Any], Any]:
    """The SDK's ``sample_rate`` would drop bug reports too, so sampling is done here."""

    def hook(event: Any, hint: Any) -> Any:
        if _bugs.is_bug_report(event) or random.random() < rate:
            return event
        return None

    return hook


class Telemetry:
    """The API contract shared with the TypeScript library:
    init, track, page, capture_error, report_bug, identify, flush. Nothing here raises."""

    def __init__(self) -> None:
        self._cfg: TelemetryConfig | None = None
        self._umami: UmamiTransport | None = None
        self._errors_ready = False
        self._pending: deque[Callable[[], None]] = deque(maxlen=_MAX_PENDING)
        self._lock = threading.Lock()

    # -- lifecycle ---------------------------------------------------------
    def init(self, config: TelemetryConfig) -> None:
        if not config.app or not config.environment:
            log.error("telemetry: `app` and `environment` are required")
            return
        if config.enabled:
            try:
                if config.glitchtip:
                    options = dict(config.sentry_options)
                    if config.sanitize_url:
                        options["before_send"] = _chain(
                            lambda e, h: scrub_event(e, config.sanitize_url),
                            options.get("before_send"),
                        )
                        options["before_breadcrumb"] = _chain(
                            lambda c, h: scrub_breadcrumb(c, config.sanitize_url),
                            options.get("before_breadcrumb"),
                        )
                    if config.capture_ip:
                        # One hook tags every error: capture_error() and the ones Sentry's
                        # integrations capture on their own (unhandled 5xx).
                        options["before_send"] = _chain(
                            _tag_client_ip, options.get("before_send")
                        )
                    if config.glitchtip.sample_rate < 1:
                        options["before_send"] = _chain(
                            _sample_errors(config.glitchtip.sample_rate),
                            options.get("before_send"),
                        )
                    # Older sentry-sdk 2 releases cut strings at 1024 characters.
                    if "send_default_pii" in sentry_sdk.consts.DEFAULT_OPTIONS:
                        options.setdefault("max_value_length", _bugs.MAX_DESCRIPTION)
                    options.update(_privacy_options(options))
                    sentry_sdk.init(
                        dsn=config.glitchtip.dsn,
                        environment=config.environment,
                        release=config.release,
                        traces_sample_rate=config.glitchtip.traces_sample_rate,
                        **options,
                    )
                    sentry_sdk.set_tag("app", config.app)
                    self._errors_ready = True
                if config.umami:
                    self._umami = UmamiTransport(
                        config.umami, sanitize_url=config.sanitize_url
                    )
            except Exception as exc:  # noqa: BLE001
                log.error("telemetry init failed: %s", exc)
        with self._lock:
            self._cfg = config
            queued = list(self._pending)
            self._pending.clear()
        for fn in queued:
            self._call(fn)

    # -- public API --------------------------------------------------------
    def track(
        self, name: str, data: Data | None = None, *, url: str | None = None
    ) -> None:
        def run() -> None:
            cfg, ctx = self._cfg, _context.current()
            assert cfg is not None
            payload: Data | None = scrub(data) if data else None
            ev: tuple[str, Data | None] | None = (name, payload)
            if cfg.before_track:
                ev = cfg.before_track(name, payload)
            if ev is None or self._umami is None:
                return
            merged: Data = {**(ev[1] or {})}
            ip = self._client_ip(ctx)
            if ip:
                merged.setdefault("client_ip", ip)
            if ctx.org_id:
                merged.setdefault("org_id", ctx.org_id)
            if ctx.session_id:
                merged.setdefault("session_id", ctx.session_id)
            self._umami.event(
                url=url or "/",
                name=ev[0],
                data=merged or None,
                distinct_id=ctx.distinct_id or ctx.user_id,
                ip=ip,
                user_agent=self._client_user_agent(ctx),
            )

        self._call(run)

    def page(self, url: str, title: str | None = None) -> None:
        def run() -> None:
            if self._umami:
                ctx = _context.current()
                self._umami.event(
                    url=url,
                    title=title,
                    distinct_id=ctx.distinct_id or ctx.user_id,
                    ip=self._client_ip(ctx),
                    user_agent=self._client_user_agent(ctx),
                )

        self._call(run)

    def capture_error(
        self,
        err: object,
        *,
        tags: dict[str, str] | None = None,
        extra: Data | None = None,
        level: Level | None = None,
    ) -> None:
        def run() -> None:
            cfg, ctx = self._cfg, _context.current()
            assert cfg is not None
            if not cfg.glitchtip:
                return
            initial: tuple[BaseException, Data] = (
                normalize_error(err),
                {
                    "tags": {"app": cfg.app, **(tags or {})},
                    "extra": scrub(extra) if extra else None,
                    "level": level,
                },
            )
            out: tuple[BaseException, Data] | None = initial
            if cfg.before_send:
                out = cfg.before_send(initial[0], initial[1])
            if out is None:
                return
            exc, meta = out
            with sentry_sdk.new_scope() as scope:
                self._apply_identity(scope, meta.get("tags") or {}, ctx)
                for k, v in (meta.get("extra") or {}).items():
                    scope.set_extra(k, v)
                if meta.get("level"):
                    scope.set_level(meta["level"])
                sentry_sdk.capture_exception(exc)

        self._call(run)

    def report_bug(
        self,
        description: str,
        *,
        title: str | None = None,
        name: str | None = None,
        email: str | None = None,
        tags: dict[str, str] | None = None,
        extra: Data | None = None,
    ) -> str | None:
        """File a bug report a user wrote, as its own GlitchTip issue.

        Returns the report's id (the GlitchTip event id), or None if nothing will be sent:
        an empty description, or telemetry or GlitchTip is off. An id means the report was
        queued, not that GlitchTip received it. ``name`` and ``email`` are for what the
        user typed in to be contacted; do not fill them in from the account. ``before_send``
        and ``sample_rate`` do not apply.
        """
        try:
            event = _bugs.build(description, title, name, email)
        except Exception as exc:  # noqa: BLE001
            log.warning("telemetry: invalid bug report: %s", exc)
            return None
        cfg = self._cfg
        if event is None or (
            cfg is not None and not (cfg.enabled and self._errors_ready)
        ):
            return None

        def run() -> None:
            cfg, ctx = self._cfg, _context.current()
            assert cfg is not None
            if not self._errors_ready:
                return
            with sentry_sdk.new_scope() as scope:
                own = {"app": cfg.app, **(tags or {}), _bugs.TAG: _bugs.VALUE}
                self._apply_identity(scope, own, ctx)
                if extra:
                    event["extra"] = {**scrub(extra), **event["extra"]}
                sentry_sdk.capture_event(cast("Any", event))

        self._call(run)
        return str(event["event_id"])

    def identify(self, user_id: str, traits: Data | None = None) -> None:
        def run() -> None:
            _context.bind(user_id=user_id)
            sentry_sdk.set_user({"id": user_id})
            if self._umami:
                self._umami.identify(
                    user_id,
                    scrub(traits) if traits else None,
                    ip=self._client_ip(_context.current()),
                    user_agent=self._client_user_agent(_context.current()),
                )

        self._call(run)

    def flush(self, timeout: float = 2.0) -> bool:
        ok = True
        try:
            sentry_sdk.flush(timeout=timeout)
        except Exception:  # noqa: BLE001
            ok = False
        if self._umami:
            ok = self._umami.flush(timeout) and ok
        return ok

    # -- internals ---------------------------------------------------------
    def _apply_identity(
        self, scope: Any, tags: dict[str, str], ctx: _context.Context
    ) -> None:
        for k, v in tags.items():
            scope.set_tag(k, v)
        if ctx.org_id:
            scope.set_tag("org_id", ctx.org_id)
        if ctx.session_id:
            scope.set_tag("session_id", ctx.session_id)
        if ctx.user_id:
            scope.set_user({"id": ctx.user_id})

    def _client_ip(self, ctx: _context.Context) -> str | None:
        return ctx.ip if self._cfg and self._cfg.capture_ip else None

    def _client_user_agent(self, ctx: _context.Context) -> str | None:
        """The browser's User-Agent, so Umami files the event under the same visitor as
        the browser's own events. Only with its IP (one without the other matches
        nothing), and only when browser-shaped: Umami silently drops bot-looking ones."""
        ua = ctx.user_agent
        if self._client_ip(ctx) and ua and ua.startswith("Mozilla/"):
            return ua
        return None

    def _call(self, fn: Callable[[], None]) -> None:
        with self._lock:
            if self._cfg is None:
                self._pending.append(fn)
                return
            cfg = self._cfg
        if not cfg.enabled:
            return
        try:
            fn()
        except Exception as exc:  # noqa: BLE001 - telemetry must never raise into the app
            if cfg.debug:
                log.debug("swallowed telemetry error: %s", exc)
