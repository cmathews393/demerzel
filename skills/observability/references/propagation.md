# Propagation boundaries

Patterns for SKILL.md §8. The allowlist comes from the user (SKILL.md §3). Keep it in **one** place, read by the guard and its tests:

```python
# app/telemetry_boundaries.py
from typing import Final

# Confirmed with the user on <date>. Exact hosts or suffixes starting with ".".
INTERNAL_HOSTS: Final = frozenset({"billing.internal.example.com", ".svc.cluster.local"})
TRUSTED_INBOUND_ORIGINS: Final = frozenset({"https://app.example.com"})


def is_internal_host(host: str) -> bool:
    host = host.lower().rstrip(".")
    return any(host == h or (h.startswith(".") and host.endswith(h)) for h in INTERNAL_HOSTS)
```

Match on parsed hostnames, never on substrings of the URL (`https://evil.com/?billing.internal.example.com` must not match).

## Outbound: deny by default

### Option A: the SDK's own allowlist (use it when it exists)

| SDK | Setting | Default (why you must set it) |
|---|---|---|
| Sentry Python | `trace_propagation_targets=[r"^https://billing\.internal\.example\.com/"]` | `[".*"]`: every URL |
| Sentry Node / server JS | `tracePropagationTargets: [/^https:\/\/billing\.internal\.example\.com\//]` | Every outgoing request when unset |
| Sentry browser | `tracePropagationTargets: [/^https:\/\/api\.example\.com\//]` | Same origin only; add API origins explicitly |
| OTel browser fetch/XHR | `propagateTraceHeaderCorsUrls: [/^https:\/\/api\.example\.com\//]` | Same origin only |
| Datadog RUM | `allowedTracingUrls: [...]` | None |

Anchor every regex (`^...` and a trailing `/`), or `https://api.example.com.evil.net` matches. An empty list means "propagate nowhere".

### Option B: a guarding propagator (OTel server-side)

Wrap the global propagator so `inject` does nothing unless the caller has marked the current context as an internal call. Fails closed: any new HTTP client, thread or task that doesn't opt in sends no headers.

**Python**

```python
# app/telemetry_guard.py (propagation part)
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from urllib.parse import urlsplit

from opentelemetry.context import Context
from opentelemetry.propagators.textmap import (
    CarrierT, Getter, Setter, TextMapPropagator, default_getter, default_setter,
)

from app.telemetry_boundaries import is_internal_host

_propagation_allowed: ContextVar[bool] = ContextVar("trace_propagation_allowed", default=False)


class InternalOnlyPropagator(TextMapPropagator):
    def __init__(self, inner: TextMapPropagator) -> None:
        self._inner = inner

    def extract(self, carrier: CarrierT, context: Context | None = None,
                getter: Getter[CarrierT] = default_getter) -> Context:
        return self._inner.extract(carrier, context, getter)

    def inject(self, carrier: CarrierT, context: Context | None = None,
               setter: Setter[CarrierT] = default_setter) -> None:
        if _propagation_allowed.get():
            self._inner.inject(carrier, context, setter)

    @property
    def fields(self) -> set[str]:
        return self._inner.fields


@contextmanager
def propagate_to(url: str) -> Iterator[None]:
    """Allow trace propagation for calls made inside this block, only if url's host is internal."""
    token = _propagation_allowed.set(is_internal_host(urlsplit(url).hostname or ""))
    try:
        yield
    finally:
        _propagation_allowed.reset(token)
```

Use it inside internal service clients, e.g. `with propagate_to(self.base_url): resp = await self.http.post(...)`. External clients never call it.

**TypeScript**

```ts
import { createContextKey, context, type Context, type TextMapGetter, type TextMapPropagator, type TextMapSetter } from "@opentelemetry/api";
import { isInternalHost } from "./boundaries";

const PROPAGATION_ALLOWED = createContextKey("app.propagation_allowed");

export class InternalOnlyPropagator implements TextMapPropagator {
  constructor(private readonly inner: TextMapPropagator) {}
  inject(ctx: Context, carrier: unknown, setter: TextMapSetter): void {
    if (ctx.getValue(PROPAGATION_ALLOWED) === true) this.inner.inject(ctx, carrier, setter);
  }
  extract(ctx: Context, carrier: unknown, getter: TextMapGetter): Context {
    return this.inner.extract(ctx, carrier, getter);
  }
  fields(): string[] {
    return this.inner.fields();
  }
}

export function propagateTo<T>(url: string | URL, fn: () => T): T {
  const allowed = isInternalHost(new URL(url).hostname);
  return context.with(context.active().setValue(PROPAGATION_ALLOWED, allowed), fn);
}
```

**Go**: the transport knows the URL, so guard there. Give external calls their own client whose transport still creates client spans but injects nothing:

```go
internalClient := &http.Client{Transport: otelhttp.NewTransport(http.DefaultTransport)}
externalClient := &http.Client{Transport: otelhttp.NewTransport(http.DefaultTransport,
	otelhttp.WithPropagators(propagation.NewCompositeTextMapPropagator()), // empty: inject nothing
)}
```

And set the global propagator to a guard whose `Inject` checks `isInternalHost` from a value placed on the request context by the internal client, so any other `otelhttp` transport defaults to no propagation.

### Option C: strip at the edge (in addition)

Configure the egress proxy, NAT gateway proxy or service mesh to remove `traceparent`, `tracestate`, `baggage`, `sentry-trace`, `x-datadog-*`, `b3`, `x-b3-*`, `uber-trace-id`, `x-amzn-trace-id` and `x-cloud-trace-context` from requests to anything outside the internal network. Mention this to the user if their infrastructure has such a layer; don't change infrastructure unasked.

### Baggage

Don't register a baggage propagator unless the project needs baggage across services. If it does: same allowlist, never sensitive values, and keep entries small. Prefer the in-process context-stamping processor (`setup.md`) for "attach tenant ID to every span" needs.

## Inbound: continue only shared traces

Server instrumentation extracts trace context from **every** request. Restrict it before the instrumentation sees the headers.

- **At the ingress/gateway** (best, if it exists): strip trace and baggage headers on routes or sources that aren't trusted (public API, webhooks). Keep `traceparent`/`tracestate` from the frontend's routes; drop `baggage` from all external traffic.
- **In the app**: a middleware placed **outside** the tracing middleware that deletes the headers for untrusted requests.

```python
# ASGI: wrap so this runs before OpenTelemetryMiddleware extracts context
TRACE_HEADERS = {b"traceparent", b"tracestate", b"baggage", b"sentry-trace"}


class DropUntrustedTraceContext:
    def __init__(self, app: ASGIApp, trusted_path_prefixes: tuple[str, ...]) -> None:
        self.app = app
        self.trusted = trusted_path_prefixes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http":
            trusted = scope["path"].startswith(self.trusted)
            scope = dict(scope)
            scope["headers"] = [
                (k, v) for k, v in scope["headers"]
                if k not in TRACE_HEADERS or (trusted and k != b"baggage")
            ]
        await self.app(scope, receive, send)


app = DropUntrustedTraceContext(OpenTelemetryMiddleware(fastapi_app), trusted_path_prefixes=("/app-api/",))
```

Decide "trusted" by **route or network path** (frontend-only API prefix, internal listener/port, mTLS identity), not by a header the caller sets. `Origin` and `Referer` are only hints from browsers and are trivially forged by other clients.

- **Frontend → backend**: allow `traceparent` and `tracestate` in the backend's CORS `Access-Control-Allow-Headers` for our frontend origins only. Never add `baggage`.
- **Sampling**: `ParentBased` samplers obey the inbound sampled flag. For public frontend routes where cost or abuse matters, use a sampler that makes its own decision for remote parents (e.g. `ParentBased(root=TraceIdRatioBased(r), remote_parent_sampled=TraceIdRatioBased(r))`).
- **Untrusted callers**: if correlating with their trace ID is useful, record it as an attribute (`app.upstream.trace_id`) or a span link, not as the parent.

## Tests

Every project that propagates gets tests like these, reading the same allowlist:

```python
def test_no_trace_headers_to_external_hosts(httpx_mock: HTTPXMock, tracer: Tracer) -> None:
    httpx_mock.add_response(url="https://api.stripe.com/v1/charges")
    with tracer.start_as_current_span("request"):
        external_client.post("https://api.stripe.com/v1/charges")
    sent = httpx_mock.get_request()
    for header in ("traceparent", "tracestate", "baggage", "sentry-trace"):
        assert header not in sent.headers


def test_trace_headers_to_internal_hosts(httpx_mock: HTTPXMock, tracer: Tracer) -> None:
    httpx_mock.add_response(url="https://billing.internal.example.com/invoices")
    with tracer.start_as_current_span("request"):
        billing_client.create_invoice(...)
    assert "traceparent" in httpx_mock.get_request().headers


def test_untrusted_inbound_trace_is_not_continued(client: TestClient, exporter: InMemorySpanExporter) -> None:
    foreign = "00-0af7651916cd43dd8448eb211c80319c-b7ad6b7169203331-01"
    client.post("/webhooks/stripe", headers={"traceparent": foreign}, content=signed_payload())
    server_span = exporter.get_finished_spans()[-1]
    assert format(server_span.context.trace_id, "032x") != "0af7651916cd43dd8448eb211c80319c"
```
