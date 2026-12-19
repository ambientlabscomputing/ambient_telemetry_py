# ambient_telemetry_py

Python port of [`ambient_telemetry_ts`](https://github.com/ambientlabscomputing/ambient_telemetry_ts). Sends product events to our self-hosted Umami and errors to GlitchTip (Sentry protocol), using the same API contract.

```
track() -> Umami          capture_error(), report_bug() -> sentry-sdk -> GlitchTip
```

## Install

Internal, GitHub-only, not on PyPI:

```bash
uv add "ambient-telemetry @ git+https://github.com/ambientlabscomputing/ambient_telemetry_py@v0.5.0"
```

## Usage

```python
import ambient_telemetry as at

at.init(
    at.TelemetryConfig(
        app="siterf-api",
        environment="production",
        release="1.4.0",
        glitchtip=at.GlitchTipConfig(dsn="https://<key>@glitchtip.example.com/1"),
        umami=at.UmamiConfig(
            host="https://umami.example.com",
            website_id="<uuid>",
            hostname="api.example.com",
        ),
    )
)

at.bind(user_id=str(user.id), org_id=str(org.id))  # once auth has resolved the caller
at.track("project_created", {"floorplans": 2}, url="/projects")
at.capture_error(exc, tags={"area": "billing"})
```

## Bug reports

For a "report a bug" form. Call it from the endpoint the form posts to:

```python
report_id = at.report_bug(
    body.description,  # required
    title=body.title,  # default: first line of the description
    email=body.email,  # only what the user typed in to be contacted
    extra={"page": body.page},
)
if report_id is None:
    raise HTTPException(503, "Bug reports are not available")
```

- The return value is the report's id, which you can show the user as a reference. It is `None` if the description is empty, or telemetry or GlitchTip is off. An id means the report was queued, not that GlitchTip received it.
- Identity from `bind` goes with it. `before_send` and `sample_rate` do not apply.
- The description is cut at 10,000 characters.
- **In GlitchTip** each report is its own issue titled `Bug report: …`, at level `info`. Find them all with `report_type:bug_report`; the full text is `description` in the event's additional data. To be notified, set an alert on the project.
- **Privacy:** the description and contact fields are sent as written. Say so next to your form, and only pass an email or name the user typed for this.
- Text only: there are no screenshots or attachments, because GlitchTip does not store them.

## Config reference

| Field | Meaning |
|-------|---------|
| `app` (required) | e.g. `myproduct-api`. Becomes the GlitchTip `app` tag. |
| `environment` (required) | e.g. `production`. |
| `release` | Version or git tag. |
| `umami` | `UmamiConfig(host, website_id, hostname)`. `hostname` is the API's real public hostname; Umami needs one to attribute events. Omit to disable events. |
| `glitchtip` | `GlitchTipConfig(dsn, sample_rate, traces_sample_rate)`. The DSN key has **no dashes**. Omit to disable errors. |
| `enabled` | Kill switch; `False` makes every call a no-op. Keep dev/test silent. |
| `sanitize_url` | Scrubs URLs, see below. |
| `capture_ip` | Default `False`. Record the end user's public IP, see below. |
| `before_track`, `before_send` | Inspect or drop events / errors (return `None` to drop). |
| `sentry_options` | Extra kwargs for `sentry_sdk.init` (integrations etc). |

## FastAPI

```python
import ambient_telemetry as at
from ambient_telemetry.starlette import TelemetryMiddleware

at.init(...)                              # once at startup, only in production
app.add_middleware(TelemetryMiddleware)   # reads X-Ambient-Session, binds the client IP

async def current_user(...):              # an *async* dependency
    user = ...
    at.bind(user_id=str(user.id), org_id=str(user.org_id))
    return user
```

Add `X-Ambient-Session` to your CORS `allow_headers`, or browsers will block every request that carries it. Sentry's FastAPI/Starlette integrations turn on automatically and capture unhandled 5xx errors.

## Sessions and identity

- `bind(user_id=, org_id=, session_id=)` stores identity in a `contextvar` for the current request/task. Every `track` and `capture_error` after it carries it: the user id becomes Umami's distinct id (the same `identify` id the browser library uses) and Sentry's `user.id`; org and session ids go on as event data / tags.
- `ambient_telemetry.starlette.TelemetryMiddleware` reads the browser's `X-Ambient-Session` header, so a backend error shares a `session_id` with the frontend events that led to it.
- In FastAPI, bind from an **async** dependency (a sync dependency runs in a copied context and the binding is lost).
- Send internal ids only, never emails or names.

## Contract (same as the TS library)

`init`, `track`, `page`, `capture_error`, `report_bug`, `identify`, `flush`. Nothing raises; calls before `init` are buffered (max 50) and replayed; `enabled=False` is a full no-op; keys like `password` and `token` are redacted; Umami requests send a browser-shaped `User-Agent` (Umami silently drops bot-looking ones with HTTP 200).

## Knowing who the user is (`capture_ip`)

From a server, Umami sees your API's IP and GlitchTip overwrites `user.ip_address` with the IP of whoever sent the event. So without help, every backend event and error looks like it came from your own server. Turn on `capture_ip` to record the **end user's** public IP instead:

```python
at.init(at.TelemetryConfig(..., capture_ip=True))
app.add_middleware(TelemetryMiddleware)  # peer address
app.add_middleware(
    TelemetryMiddleware, ip_header="cf-connecting-ip"
)  # or a header your proxy sets
```

What it does (nothing at all while `capture_ip` is `False`):

- **Umami**: sends the IP with `track` / `page` / `identify`, so country/region/city and the anonymous visitor hash describe the user, not your server. Umami never stores raw IPs, so the address is also added to event data as `client_ip`, which is what you filter on.
- **GlitchTip**: every error gets a `client_ip` tag (search `client_ip:1.2.3.4`), including unhandled 5xx captured by Sentry's own integrations. A tag is used because GlitchTip rewrites `user.ip_address` itself.
- Only **public** addresses are recorded. Private, loopback, link-local, CGNAT and malformed values (a load balancer's address, `localhost` in dev) are ignored, so you never log your proxy as the user.

Where the IP comes from decides whether you can trust it:

- Default: the ASGI peer address (`scope["client"]`). Behind a proxy run uvicorn with `--proxy-headers --forwarded-allow-ips=<proxy ip>` so it is rewritten from `X-Forwarded-For` safely.
- `ip_header=`: only for a header **your own proxy sets or overwrites** (`cf-connecting-ip`, `x-real-ip`, `fly-client-ip`). Never a header the client can send straight through, or anyone can choose the IP you record. The first entry of a comma list is used.
- No middleware? `at.bind(ip=request_ip)` does the same per request or task.

An IP is personal data. It is opt-in per app for that reason: enable it only where you have a reason to and say so in your privacy policy. GlitchTip's project-level "scrub IP addresses" setting only anonymizes `user.ip_address`; it does not touch the `client_ip` tag. If you scrub IPs on purpose, leave `capture_ip` off.

## Keeping URLs safe (`sanitize_url`)

Umami events carry a URL, and Sentry attaches request URLs to errors. If yours hold ids, names or one-time tokens, pass `sanitize_url` to `TelemetryConfig`. It is applied to the Umami `url` (`track(url=...)`, `page`, `identify`) and to the Sentry event's `request.url`, `Referer` header, stored query string, and breadcrumb `url` / `from` / `to` (plus `http.query` and `http.fragment`, which sentry-sdk stores separately). If it raises, the URL becomes `/`. Your own `sentry_options` `before_send` / `before_breadcrumb` still run, after the scrubber.

```python
import re

at.TelemetryConfig(
    ...,
    sanitize_url=lambda u: re.sub(r"/projects/[^/]+", "/projects/:id", u.split("?")[0]),
)
```

## Gotchas

- Error reports carry no local variables: in a web request they hold cookies and tokens. Turn them
  on only for code that handles no secrets.
- Umami answers `{"beep":"boop"}` with HTTP 200 and drops anything that looks like a bot. The default User-Agent is browser-shaped for that reason: do not override it.
- Umami events sent from a server have no visitor IP or browser of their own (unless `capture_ip` is on); they join the browser's session through the shared user id.

## Releasing

Tags are the release. Bump `version` in `pyproject.toml`, update `CHANGELOG.md`, run the checks below, commit, then `git tag vX.Y.Z && git push origin main vX.Y.Z`. Consumers pin the tag.

## Development

```bash
uv sync && uv run pytest && uv run ruff check . && uv run mypy src
```
