# Sensitive-data guardrails

Patterns for SKILL.md §9, one section per layer. Use all the layers the project's stack allows; each one catches what the others miss.

## Layer 1: don't capture

Audit every instrumentation's options. Settings to check (names vary by version; confirm against the installed one):

| Where | Set |
|---|---|
| OTel HTTP server/client (Python, Java) | `OTEL_INSTRUMENTATION_HTTP_CAPTURE_HEADERS_SERVER_REQUEST` / `_SERVER_RESPONSE` / `_CLIENT_REQUEST` / `_CLIENT_RESPONSE`: unset, or an explicit allowlist (`content-type,user-agent,x-request-id`). Never a regex like `.*`. Python also has `OTEL_INSTRUMENTATION_HTTP_CAPTURE_HEADERS_SANITIZE_FIELDS` as a backstop. |
| OTel Node HTTP | `headersToSpanAttributes`: allowlist only. `requestHook`/`responseHook`: never attach bodies, cookies or auth headers. |
| OTel DB instrumentations | Statements parameterized, parameters not captured (`enhancedDatabaseReporting: false` for Node `pg`; no `capture_parameters`-style options enabled in Python; Java `otel.instrumentation.common.db-statement-sanitizer.enabled=true`, the default). |
| URLs | Ensure `url.full`/`http.url`/`url.query` don't carry tokens. Recent OTel instrumentations redact some known query keys; add the rest in layer 3. |
| Sentry (all SDKs) | `send_default_pii`/`sendDefaultPii: false`; `include_local_variables`/`includeLocalVariables: false`; `max_request_body_size="never"` / `maxRequestBodySize: "none"`; `attach_stacktrace` left default; Session Replay (browser) with `maskAllText: true`, `blockAllMedia: true`; enable server-side **Data Scrubber** and **Scrub IP addresses** in project settings, plus advanced scrubbing rules for app-specific fields. |
| Datadog | Leave `DD_TRACE_HEADER_TAGS` empty or allowlisted; `DD_TRACE_CLIENT_IP_ENABLED=false` unless policy allows; query-string obfuscation on (`DD_TRACE_OBFUSCATION_QUERY_STRING_REGEXP` default or stricter). |
| New Relic | `attributes.exclude` for `request.headers.*`, `request.parameters.*`; high-security mode if the account supports it. |
| Logs bridged to telemetry | The same redaction as the logging pipeline (see the `logging` skill §5). |
| `#[instrument]` (Rust), `@trace`-style decorators | Always `skip_all` / no argument capture; list safe fields explicitly. |

## Layer 2: don't add

Attributes go through a helper that rejects unknown keys and non-scalar values, so nobody attaches a whole object:

```python
from collections.abc import Mapping
from typing import Final

from opentelemetry import trace

AttrValue = str | int | float | bool

ALLOWED_ATTRIBUTE_KEYS: Final = frozenset({
    "app.tenant.id", "enduser.id", "app.order.id", "app.order.item_count",
    "app.pricing.strategy", "app.cache.hit", "app.retry.count",
    # extend deliberately; reviewers check additions against the data policy
})


def annotate(attrs: Mapping[str, AttrValue], span: trace.Span | None = None) -> None:
    """The only way app code sets span attributes."""
    unknown = set(attrs) - ALLOWED_ATTRIBUTE_KEYS
    if unknown:
        raise ValueError(f"Span attribute keys not in ALLOWED_ATTRIBUTE_KEYS: {sorted(unknown)}")
    (span or trace.get_current_span()).set_attributes(dict(attrs))
```

Optionally add a lint rule or CI grep that flags direct `set_attribute(`/`setAttribute(` calls outside the telemetry module. If a strict allowlist is too much for the project, keep the helper and make it enforce scalar values plus the key denylist from layer 3, and say so to the user.

## Layer 3: redact in-process before export

Rules shared by all languages. Keep them in one module, and use them in the exporter wrapper, the Sentry hooks, and the log redaction processor.

- **Denied keys** (case-insensitive substring match on the attribute key): `password`, `passwd`, `secret`, `token`, `api_key`/`apikey`/`api-key`, `authorization`, `cookie`, `set-cookie`, `session`, `jwt`, `bearer`, `private_key`, `credential`, `signature`, `card`, `cvv`, `ssn`, `iban`, `email`, `phone`, plus any project-specific fields from the data policy. Replace the value with `"[REDACTED]"` (keep the key so people can see something was removed).
- **Safe-key exceptions**: an explicit set of keys that match a denied substring but are safe, e.g. `gen_ai.usage.input_tokens`, `app.session.count`. Exact matches only.
- **Value patterns** (masked wherever they appear, including inside longer strings and exception messages): JWTs, `Bearer`/`Basic` credentials, cloud and SaaS keys, private-key blocks, emails, card numbers (Luhn-checked), credentials in URLs, and sensitive query parameters.

### Python

```python
# app/telemetry_redaction.py
import re
from collections.abc import Mapping, Sequence
from typing import Final

from opentelemetry.sdk.trace import Event, ReadableSpan
from opentelemetry.sdk.trace.export import SpanExporter, SpanExportResult
from opentelemetry.util.types import AttributeValue

REDACTED: Final = "[REDACTED]"

DENIED_KEY: Final = re.compile(
    r"(?i)(pass(word|wd)?|secret|token|api[-_.]?key|authorization|cookie|session|jwt|bearer"
    r"|private[-_.]?key|credential|signature|card|cvv|ssn|iban|email|phone)"
)
SAFE_KEYS: Final = frozenset({"gen_ai.usage.input_tokens", "gen_ai.usage.output_tokens"})

VALUE_PATTERNS: Final = [
    (re.compile(r"eyJ[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]*"), REDACTED),  # JWT
    (re.compile(r"(?i)\b(bearer|basic)\s+[A-Za-z0-9._~+/=-]{8,}"), r"\1 " + REDACTED),
    (re.compile(r"\b(AKIA|ASIA)[0-9A-Z]{16}\b"), REDACTED),  # AWS access key ID
    (re.compile(r"\b(gh[pousr]_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{22,})\b"), REDACTED),
    (re.compile(r"\bxox[abposr]-[A-Za-z0-9-]{10,}"), REDACTED),  # Slack
    (re.compile(r"\b[rs]k_(live|test)_[A-Za-z0-9]{16,}"), REDACTED),  # Stripe
    (re.compile(r"\bsk-[A-Za-z0-9_-]{20,}"), REDACTED),  # sk- style API keys
    (re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b"), REDACTED),  # Google API key
    (re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?(-----END [A-Z ]*PRIVATE KEY-----|$)"), REDACTED),
    (re.compile(r"(?i)(://)[^/\s:@]+:[^/\s@]+@"), r"\1" + REDACTED + "@"),  # user:pass@host
    (re.compile(
        r"(?i)([?&;](access_token|refresh_token|id_token|token|code|key|api_key|apikey|sig|signature"
        r"|password|secret|x-amz-signature|x-amz-credential|x-amz-security-token|x-goog-signature)=)[^&#\s]+"
    ), r"\1" + REDACTED),
    (re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"), REDACTED),  # email
]
CARD_CANDIDATE: Final = re.compile(r"\b(?:\d[ -]?){13,19}\b")


def _luhn_ok(digits: str) -> bool:
    total = 0
    for i, ch in enumerate(reversed(digits)):
        d = int(ch)
        if i % 2:
            d = d * 2 - 9 if d > 4 else d * 2
        total += d
    return total % 10 == 0


def redact_text(text: str) -> str:
    for pattern, replacement in VALUE_PATTERNS:
        text = pattern.sub(replacement, text)

    def _card(m: re.Match[str]) -> str:
        digits = re.sub(r"\D", "", m.group(0))
        return REDACTED if 13 <= len(digits) <= 19 and _luhn_ok(digits) else m.group(0)

    return CARD_CANDIDATE.sub(_card, text)


def redact_value(key: str, value: AttributeValue) -> AttributeValue:
    if key not in SAFE_KEYS and DENIED_KEY.search(key):
        return REDACTED
    if isinstance(value, str):
        return redact_text(value)
    if isinstance(value, Sequence):
        return [redact_text(v) if isinstance(v, str) else v for v in value]
    return value


def redact_attributes(attrs: Mapping[str, AttributeValue] | None) -> dict[str, AttributeValue]:
    return {k: redact_value(k, v) for k, v in (attrs or {}).items()}


class RedactingSpanExporter(SpanExporter):
    """Wraps the real exporter; every span is redacted before it leaves the process."""

    def __init__(self, inner: SpanExporter) -> None:
        self._inner = inner

    def export(self, spans: Sequence[ReadableSpan]) -> SpanExportResult:
        return self._inner.export([self._redact(s) for s in spans])

    def shutdown(self) -> None:
        self._inner.shutdown()

    def force_flush(self, timeout_millis: int = 30000) -> bool:
        return self._inner.force_flush(timeout_millis)

    @staticmethod
    def _redact(span: ReadableSpan) -> ReadableSpan:
        events = [Event(e.name, redact_attributes(e.attributes), e.timestamp) for e in span.events]
        return ReadableSpan(
            name=redact_text(span.name),
            context=span.context,
            parent=span.parent,
            resource=span.resource,
            attributes=redact_attributes(span.attributes),
            events=events,
            links=span.links,
            kind=span.kind,
            status=span.status,  # status.description can hold an exception message
            start_time=span.start_time,
            end_time=span.end_time,
            instrumentation_scope=span.instrumentation_scope,
        )
```

Also redact `span.status.description` (rebuild the `Status` with `redact_text(description)`) if the project sets status descriptions from exception messages. Check the `ReadableSpan` constructor against the installed SDK version.

### TypeScript

```ts
import type { Attributes, AttributeValue } from "@opentelemetry/api";
import type { ExportResult } from "@opentelemetry/core";
import type { ReadableSpan, SpanExporter } from "@opentelemetry/sdk-trace-base";
import { redactText, DENIED_KEY, SAFE_KEYS, REDACTED } from "./redaction-rules"; // same rules as Python

function redactValue(key: string, value: AttributeValue | undefined): AttributeValue | undefined {
  if (!SAFE_KEYS.has(key) && DENIED_KEY.test(key)) return REDACTED;
  if (typeof value === "string") return redactText(value);
  if (Array.isArray(value)) return value.map((v) => (typeof v === "string" ? redactText(v) : v)) as AttributeValue;
  return value;
}

function redactAttributes(attrs: Attributes = {}): Attributes {
  return Object.fromEntries(Object.entries(attrs).map(([k, v]) => [k, redactValue(k, v)]));
}

export class RedactingSpanExporter implements SpanExporter {
  constructor(private readonly inner: SpanExporter) {}

  export(spans: ReadableSpan[], done: (result: ExportResult) => void): void {
    const redacted = spans.map((span) => {
      const attributes = redactAttributes(span.attributes);
      const events = span.events.map((e) => ({ ...e, attributes: redactAttributes(e.attributes) }));
      const status = span.status.message ? { ...span.status, message: redactText(span.status.message) } : span.status;
      // Proxy keeps methods like spanContext() working while overriding the sensitive fields.
      return new Proxy(span, {
        get(target, prop, receiver) {
          if (prop === "attributes") return attributes;
          if (prop === "events") return events;
          if (prop === "status") return status;
          if (prop === "name") return redactText(target.name);
          return Reflect.get(target, prop, receiver);
        },
      });
    });
    this.inner.export(redacted, done);
  }

  shutdown(): Promise<void> {
    return this.inner.shutdown();
  }

  forceFlush(): Promise<void> {
    return this.inner.forceFlush?.() ?? Promise.resolve();
  }
}
```

### Go

`sdktrace.ReadOnlySpan` has an unexported method, so embed it and override the accessors:

```go
type redactedSpan struct {
	sdktrace.ReadOnlySpan
	attrs  []attribute.KeyValue
	events []sdktrace.Event
}

func (s redactedSpan) Attributes() []attribute.KeyValue { return s.attrs }
func (s redactedSpan) Events() []sdktrace.Event          { return s.events }

type redactingExporter struct{ next sdktrace.SpanExporter }

func (e redactingExporter) ExportSpans(ctx context.Context, spans []sdktrace.ReadOnlySpan) error {
	out := make([]sdktrace.ReadOnlySpan, len(spans))
	for i, s := range spans {
		events := make([]sdktrace.Event, len(s.Events()))
		for j, ev := range s.Events() {
			ev.Attributes = redactAttrs(ev.Attributes)
			events[j] = ev
		}
		out[i] = redactedSpan{ReadOnlySpan: s, attrs: redactAttrs(s.Attributes()), events: events}
	}
	return e.next.ExportSpans(ctx, out)
}

func (e redactingExporter) Shutdown(ctx context.Context) error { return e.next.Shutdown(ctx) }
```

### Sentry hooks

```python
from collections.abc import Mapping
from typing import Final

ALLOWED_REQUEST_HEADERS: Final = frozenset({"content-type", "user-agent", "x-request-id"})


def _scrub(obj: object, key: str = "") -> object:
    if isinstance(obj, Mapping):
        return {k: _scrub(v, str(k)) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_scrub(v, key) for v in obj]
    if isinstance(obj, str):
        return redact_value(key, obj)
    return obj


def scrub_event(event: dict[str, object], hint: dict[str, object]) -> dict[str, object] | None:
    request = event.get("request")
    if isinstance(request, dict):
        request.pop("cookies", None)
        request.pop("data", None)
        headers = request.get("headers")
        if isinstance(headers, dict):
            request["headers"] = {k: v for k, v in headers.items() if k.lower() in ALLOWED_REQUEST_HEADERS}
    user = event.get("user")
    if isinstance(user, dict):
        event["user"] = {"id": user["id"]} if "id" in user else {}
    scrubbed = _scrub(event)
    return scrubbed if isinstance(scrubbed, dict) else None


def scrub_breadcrumb(crumb: dict[str, object], hint: dict[str, object]) -> dict[str, object] | None:
    scrubbed = _scrub(crumb)
    return scrubbed if isinstance(scrubbed, dict) else None
```

Use the same hook for `before_send` and `before_send_transaction`. The JS equivalents are `beforeSend`, `beforeSendTransaction`, `beforeSendSpan` and `beforeBreadcrumb`.

## Layer 4: redact again at the collector or backend

When telemetry goes through an OpenTelemetry Collector, add processors at the start of every pipeline (traces and logs):

```yaml
processors:
  # Drops or masks attributes by key and value. Requires the contrib distribution.
  redaction:
    allow_all_keys: true
    blocked_key_patterns:
      - "(?i).*(password|passwd|secret|token|api[-_.]?key|authorization|cookie|session|jwt|private[-_.]?key|credential|card|cvv|ssn|email|phone).*"
    blocked_values:
      - "eyJ[A-Za-z0-9_-]{5,}\\.[A-Za-z0-9_-]{5,}\\.[A-Za-z0-9_-]*"   # JWT
      - "(?i)bearer\\s+[A-Za-z0-9._~+/=-]{8,}"
      - "\\b(AKIA|ASIA)[0-9A-Z]{16}\\b"
      - "[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\\.[A-Za-z]{2,}"
    summary: info

  transform/redact_urls:
    error_mode: ignore
    trace_statements:
      - context: span
        statements:
          # $$ escapes $ in collector config.
          - replace_pattern(attributes["url.full"], "(?i)([?&](token|access_token|code|key|api_key|sig|signature|password|secret)=)[^&#]+", "$$1REDACTED")
          - replace_pattern(attributes["url.query"], "(?i)((^|&)(token|access_token|code|key|api_key|sig|signature|password|secret)=)[^&#]+", "$$1REDACTED")
          - delete_matching_keys(attributes, "(?i)^http\\.(request|response)\\.header\\.(authorization|cookie|set-cookie|x-api-key)$")
      - context: spanevent
        statements:
          - replace_pattern(attributes["exception.message"], "[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\\.[A-Za-z]{2,}", "[REDACTED]")

service:
  pipelines:
    traces:
      receivers: [otlp]
      processors: [redaction, transform/redact_urls, batch]
      exporters: [otlphttp]
```

Processor option names change between Collector releases; check the deployed version's docs. If the collector is owned by another team, hand them this config rather than editing it unasked. For vendor backends, turn on their server-side scrubbing as well (Sentry Data Scrubber + advanced rules, Datadog Sensitive Data Scanner, ...).

## Layer 5: canary test

Factor the provider construction so tests use the **real** pipeline (processors, redacting exporter wrapper) with an in-memory exporter at the end:

```python
# telemetry.py
def build_provider(exporter: SpanExporter, resource: Resource) -> TracerProvider:
    provider = TracerProvider(resource=resource)
    provider.add_span_processor(ContextAttributesProcessor())
    provider.add_span_processor(SimpleSpanProcessor(RedactingSpanExporter(exporter)))  # Batch in prod
    return provider
```

```python
# tests/test_telemetry_redaction.py
CANARIES: Final = {
    "token": "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiJjYW5hcnkifQ.c2lnbmF0dXJlLWNhbmFyeQ",
    "api_key": "sk_live_CANARY0123456789abcdef",
    "email": "canary.user@example.invalid",
    "card": "4111 1111 1111 1111",
    "password": "canary-P@ssw0rd-913",
}


def test_no_sensitive_data_leaves_the_app(client: TestClient, exporter: InMemorySpanExporter) -> None:
    client.post(
        "/orders?access_token=" + CANARIES["token"],
        headers={"Authorization": f"Bearer {CANARIES['token']}", "X-Api-Key": CANARIES["api_key"],
                 "Cookie": f"session={CANARIES['token']}"},
        json={"email": CANARIES["email"], "card_number": CANARIES["card"], "password": CANARIES["password"]},
    )
    client.post("/orders", json={"email": "not-an-email " + CANARIES["email"]})  # force a validation error path
    run_sync_accounts(run_id="canary")  # a background job path too

    exported = "\n".join(span.to_json() for span in exporter.get_finished_spans())
    assert exported, "no spans exported; the test isn't exercising the pipeline"
    for name, canary in CANARIES.items():
        assert canary not in exported, f"{name} canary leaked into telemetry"
        assert canary.replace(" ", "") not in exported
```

Extend it with the app's own sensitive fields, with an exception path that includes a canary in the message, and with exported logs if logs go through telemetry. For Sentry, run the same requests with a transport that captures envelopes in memory and assert on their serialized contents.
