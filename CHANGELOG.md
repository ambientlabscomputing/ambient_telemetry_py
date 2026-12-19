# Changelog

## 0.5.0

- `report_bug(description, title=, name=, email=, tags=, extra=)`: file a bug report a user wrote. Each
  one is its own GlitchTip issue, tagged `report_type:bug_report`, and is never sampled out.
- `sample_rate` is now applied in a `before_send` hook, so that bug reports are exempt from it.

## 0.4.2

- Changed: error reports no longer carry local variables. In a web request, they held the raw
  headers, and so cookies and tokens. To get them back, pass
  `sentry_options={"data_collection": {"stack_frame_variables": True}}` on `sentry-sdk` 3, or
  `{"include_local_variables": True}` on 2.
- Check the events that your GlitchTip projects already hold, and delete those with secrets.

## 0.4.1

- Fixed: with `sentry-sdk` 3, `init` failed with "Unknown option 'send_default_pii'" and only
  logged it, so no error was ever sent. The library now works with `sentry-sdk` 2 and 3, and on 3
  it sets `data_collection` so that Sentry collects no user data, cookies, or query data itself.
- `sentry-sdk` 3 also removed `include_local_variables`. An app that passes it in
  `sentry_options` must use `data_collection={"stack_frame_variables": False}` on 3.

## 0.4.0

- With `capture_ip` on, server events carry the caller's browser User-Agent as well as its IP,
  so Umami files them under the same visitor as the browser's own events.
- `bind(distinct_id=...)` sets the Umami distinct id independently of `user_id`.
- Fixed: the Umami `cache` token is no longer reused. One token was shared by every user's
  events in a process.

## 0.3.0
- `capture_ip` (off by default): record the end user's public IP so events and errors can be filtered by it. Until now every server-side event and error carried the API server's own IP (Umami reads it from the connection; GlitchTip overwrites `user.ip_address` with the sender's IP).
- `bind(ip=)` / `bound(ip=)`, and `TelemetryMiddleware` binds it per request from the ASGI peer address (what uvicorn's `--proxy-headers` produces), or from a trusted proxy header via `TelemetryMiddleware(app, ip_header="cf-connecting-ip")`. Only public addresses are kept; private, loopback, CGNAT and junk values are ignored.
- With `capture_ip`: Umami events/pageviews/identify carry the IP (geo and session attribution now describe the user) plus a `client_ip` event property; every GlitchTip error, including unhandled 5xx captured by the Sentry integrations, gets a `client_ip` tag.

## 0.2.0
- `sanitize_url`: scrub URLs sent to Umami and attached to Sentry events (request url, Referer, query string, breadcrumbs incl. `http.query`/`http.fragment`). Same semantics as the TypeScript library's `sanitizeUrl`; fails closed to `/`.

## 0.1.2
- Docs only: config reference, FastAPI recipe, gotchas and known gaps (no `sanitize_url` yet), release steps.

## 0.1.1
- Browser-shaped default User-Agent so Umami doesn't drop server events.

## 0.1.0
- First release: `init`, `track`, `page`, `capture_error`, `identify`, `flush`, `bind`/`bound`, Starlette middleware.
