# Setup: init order, service identity, spans and root spans

Patterns for SKILL.md §4–§7. Adapt names and layout to the project; keep the shape. The redacting exporter (`RedactingSpanExporter`) and propagation guard used below are defined in `sensitive-data.md` and `propagation.md`.

Package names and APIs move between SDK versions. Check the versions in the project's lockfile and the SDK's current docs before copying an import.

## Python: OpenTelemetry

### `telemetry.py`: imported first

```python
"""Telemetry bootstrap. Import and call setup_telemetry() before anything else in the entry point."""

import os
import uuid
from importlib.metadata import PackageNotFoundError, version
from typing import Final

from loguru import logger
from opentelemetry import propagate, trace
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor

from app.telemetry_guard import ContextAttributesProcessor, InternalOnlyPropagator
from app.telemetry_redaction import RedactingSpanExporter

SERVICE_NAME: Final = "orders-api"  # constant: same on every replica, region and deploy target
DIST_NAME: Final = "orders-api"  # the distribution name in pyproject.toml

_initialized = False


def _service_version() -> str:
    override = os.environ.get("SERVICE_VERSION")  # set by CI/CD, e.g. a release tag or git SHA
    if override:
        return override
    try:
        return version(DIST_NAME)
    except PackageNotFoundError:
        return "unknown"


def setup_telemetry() -> TracerProvider | None:
    global _initialized
    if _initialized:  # idempotent: a second init would double every span
        return None
    _initialized = True

    resource = Resource.create({
        "service.name": SERVICE_NAME,
        "service.version": _service_version(),
        "deployment.environment.name": os.environ.get("DEPLOY_ENV", "development"),
        "service.instance.id": os.environ.get("POD_NAME") or str(uuid.uuid4()),
    })
    provider = TracerProvider(resource=resource)  # registers an atexit shutdown by default
    try:
        # Endpoint, headers and TLS come from OTEL_EXPORTER_OTLP_* env vars, not app config.
        exporter = RedactingSpanExporter(OTLPSpanExporter())
        provider.add_span_processor(ContextAttributesProcessor())
        provider.add_span_processor(BatchSpanProcessor(exporter))
    except Exception as err:  # fail open: telemetry must never stop the app
        message = f"Telemetry exporter setup failed, continuing without export: {err}"
        logger.warning(message)
    trace.set_tracer_provider(provider)
    propagate.set_global_textmap(InternalOnlyPropagator(propagate.get_global_textmap()))
    _instrument_libraries()
    return provider


def _instrument_libraries() -> None:
    # Instrument before the app imports these libraries' symbols.
    from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor
    from opentelemetry.instrumentation.sqlalchemy import SQLAlchemyInstrumentor

    HTTPXClientInstrumentor().instrument()
    SQLAlchemyInstrumentor().instrument()
    # Framework instrumentation (e.g. FastAPIInstrumentor.instrument_app) runs where the app is built.
```

Don't combine this with `opentelemetry-instrument` on the same process: pick manual setup **or** the launcher. If the project already uses the launcher, configure it with `OTEL_*` env vars and add only the pieces it can't do (redaction, propagation guard) through its supported extension points (`OTEL_PYTHON_*` configurator/distro entry points).

### Entry point: telemetry first, startup in a span

```python
# main.py
from app.telemetry import setup_telemetry

setup_telemetry()  # before importing the framework, settings or DB modules

from opentelemetry import trace  # noqa: E402

from app.bootstrap import build_app  # noqa: E402

tracer = trace.get_tracer("app.startup")

with tracer.start_as_current_span("startup"):
    # Exceptions here are recorded on the span and set its status to ERROR automatically.
    app = build_app()  # loads settings, connects to the DB, runs checks
```

Pre-fork servers: call `setup_telemetry()` from gunicorn's `post_fork(server, worker)` hook (or the equivalent), not in the master.

### Enriching and stamping context

```python
# app/telemetry_guard.py (context-stamping part)
from contextvars import ContextVar
from typing import Final

from opentelemetry.context import Context
from opentelemetry.sdk.trace import Span, SpanProcessor

# Local, in-process request context. NOT baggage: this never goes over the wire.
_request_attrs: ContextVar[dict[str, str | int | bool]] = ContextVar("request_attrs", default={})

STAMPED_KEYS: Final = frozenset({"app.tenant.id", "enduser.id", "app.request.kind"})


def bind_request_attributes(**attrs: str | int | bool) -> None:
    """Call once per request/job after auth; every span started afterwards gets these attributes."""
    unknown = set(attrs) - STAMPED_KEYS
    if unknown:
        raise ValueError(f"Not allowed as stamped span attributes: {sorted(unknown)}")
    _request_attrs.set({**_request_attrs.get(), **attrs})


class ContextAttributesProcessor(SpanProcessor):
    def on_start(self, span: Span, parent_context: Context | None = None) -> None:
        attrs = _request_attrs.get()
        if attrs:
            span.set_attributes(attrs)
```

Spans that started before `bind_request_attributes` (the server span itself) don't get stamped. Set the same attributes on the current span when binding, e.g. `trace.get_current_span().set_attributes(attrs)` inside `bind_request_attributes`.

### Root spans for scheduled work

```python
from opentelemetry import trace
from opentelemetry.context import Context
from opentelemetry.trace import SpanKind

tracer = trace.get_tracer("app.jobs")


def run_sync_accounts(run_id: str) -> None:
    # Context() = empty parent: always a new root, never nested under the scheduler or an old request.
    with tracer.start_as_current_span("job sync_accounts", context=Context(), kind=SpanKind.INTERNAL) as span:
        span.set_attributes({"app.job.name": "sync_accounts", "app.job.run_id": run_id})
        result = sync_accounts()
        span.set_attributes({
            "app.job.accounts.processed": result.processed,
            "app.job.accounts.skipped": result.skipped,
            "app.job.accounts.failed": result.failed,
        })
```

The scheduler loop itself has no span; each tick gets its own root.

## Python: Sentry (when the user chose it)

```python
import sentry_sdk

sentry_sdk.init(
    dsn=os.environ.get("SENTRY_DSN"),  # unset → SDK disabled, app still runs
    release=f"{SERVICE_NAME}@{_service_version()}",
    environment=os.environ.get("DEPLOY_ENV", "development"),
    server_name=None,  # keep hostnames out unless policy allows
    send_default_pii=False,
    include_local_variables=False,  # default True: frame locals often hold tokens and PII
    max_request_body_size="never",
    trace_propagation_targets=INTERNAL_PROPAGATION_TARGETS,  # default is every URL; see propagation.md
    traces_sample_rate=float(os.environ.get("SENTRY_TRACES_SAMPLE_RATE", "0.1")),
    before_send=scrub_event,
    before_send_transaction=scrub_event,
    before_breadcrumb=scrub_breadcrumb,
)
```

Call it first, exactly like `setup_telemetry()`. Startup and job root spans use `sentry_sdk.start_transaction(op="job", name="sync_accounts")` (SDK 1.x) or `sentry_sdk.start_span(...)` as a root (SDK 2.x/3.x, depending on version); check the installed version. Enrich the current span with `sentry_sdk.get_current_span().set_data(...)` / tags, per the version's API. If OTel is also present, only one of them traces.

## TypeScript / Node: OpenTelemetry

### `instrumentation.ts`: loaded before the app

```ts
import { readFileSync } from "node:fs";
import { randomUUID } from "node:crypto";
import { NodeSDK } from "@opentelemetry/sdk-node";
import { getNodeAutoInstrumentations } from "@opentelemetry/auto-instrumentations-node";
import { OTLPTraceExporter } from "@opentelemetry/exporter-trace-otlp-http";
import { BatchSpanProcessor } from "@opentelemetry/sdk-trace-base";
import { W3CTraceContextPropagator } from "@opentelemetry/core";
import { resourceFromAttributes } from "@opentelemetry/resources";
import { ATTR_SERVICE_NAME, ATTR_SERVICE_VERSION } from "@opentelemetry/semantic-conventions";
import { RedactingSpanExporter } from "./telemetry/redaction";
import { ContextAttributesProcessor, InternalOnlyPropagator } from "./telemetry/guard";

const SERVICE_NAME = "orders-api"; // constant across replicas and targets

function serviceVersion(): string {
  if (process.env.SERVICE_VERSION) return process.env.SERVICE_VERSION;
  try {
    const pkg = JSON.parse(readFileSync(new URL("../package.json", import.meta.url), "utf8"));
    return String(pkg.version);
  } catch {
    return "unknown";
  }
}

const sdk = new NodeSDK({
  resource: resourceFromAttributes({
    [ATTR_SERVICE_NAME]: SERVICE_NAME,
    [ATTR_SERVICE_VERSION]: serviceVersion(),
    "deployment.environment.name": process.env.DEPLOY_ENV ?? "development",
    "service.instance.id": process.env.POD_NAME ?? randomUUID(),
  }),
  spanProcessors: [
    new ContextAttributesProcessor(),
    new BatchSpanProcessor(new RedactingSpanExporter(new OTLPTraceExporter())),
  ],
  textMapPropagator: new InternalOnlyPropagator(new W3CTraceContextPropagator()), // no baggage propagator unless needed
  instrumentations: [
    getNodeAutoInstrumentations({
      "@opentelemetry/instrumentation-fs": { enabled: false }, // noise
      "@opentelemetry/instrumentation-dns": { enabled: false },
      "@opentelemetry/instrumentation-pg": { enhancedDatabaseReporting: false }, // no query parameters
    }),
  ],
});

try {
  sdk.start();
} catch (err) {
  console.warn(JSON.stringify({ level: "warn", msg: "Telemetry start failed, continuing", error: String(err) }));
}

const shutdown = () => sdk.shutdown().catch(() => undefined);
process.once("SIGTERM", () => void shutdown().finally(() => process.exit(0)));
process.once("beforeExit", () => void shutdown());
```

Load it before any app module: `node --import ./dist/instrumentation.js dist/main.js` (or `--require` for CommonJS). ESM apps also need the instrumentation loader hook for auto-instrumentation to patch imports; follow the SDK's current ESM instructions. Don't also set `NODE_OPTIONS=--require @opentelemetry/auto-instrumentations-node/register`: that's a second SDK.

The top-level crash handler (`process.on("uncaughtException")`) logs at CRITICAL per the `logging` skill, then `await sdk.shutdown()` before exiting.

### Context stamping and root spans

```ts
import { context, createContextKey, ROOT_CONTEXT, trace, type Context, type Attributes } from "@opentelemetry/api";
import type { Span, SpanProcessor } from "@opentelemetry/sdk-trace-base";

const REQUEST_ATTRS = createContextKey("app.request_attrs"); // in-process only, never propagated
const STAMPED_KEYS = new Set(["app.tenant.id", "enduser.id", "app.request.kind"]);

export function withRequestAttributes<T>(attrs: Attributes, fn: () => T): T {
  for (const key of Object.keys(attrs)) {
    if (!STAMPED_KEYS.has(key)) throw new Error(`Not allowed as stamped span attribute: ${key}`);
  }
  trace.getActiveSpan()?.setAttributes(attrs); // the server span started before we knew these
  const merged = { ...(context.active().getValue(REQUEST_ATTRS) as Attributes | undefined), ...attrs };
  return context.with(context.active().setValue(REQUEST_ATTRS, merged), fn);
}

export class ContextAttributesProcessor implements SpanProcessor {
  onStart(span: Span, parentContext: Context): void {
    const attrs = parentContext.getValue(REQUEST_ATTRS) as Attributes | undefined;
    if (attrs) span.setAttributes(attrs);
  }
  onEnd(): void {}
  forceFlush(): Promise<void> { return Promise.resolve(); }
  shutdown(): Promise<void> { return Promise.resolve(); }
}

const tracer = trace.getTracer("app.jobs");

export async function runSyncAccounts(runId: string): Promise<void> {
  // ROOT_CONTEXT: a new trace per run, never parented by the scheduler or a stale request.
  await tracer.startActiveSpan("job sync_accounts", { root: true }, ROOT_CONTEXT, async (span) => {
    try {
      span.setAttributes({ "app.job.name": "sync_accounts", "app.job.run_id": runId });
      const result = await syncAccounts();
      span.setAttributes({ "app.job.accounts.processed": result.processed, "app.job.accounts.failed": result.failed });
    } catch (err) {
      span.recordException(err as Error); // redacted by the exporter wrapper
      span.setStatus({ code: 2 }); // SpanStatusCode.ERROR
      throw err;
    } finally {
      span.end();
    }
  });
}
```

### Sentry (Node, when chosen)

`Sentry.init` goes in its own `instrument.ts`, loaded with `--import` exactly as above, with `sendDefaultPii: false`, `includeLocalVariables: false`, `maxRequestBodySize: "none"` (where supported), an explicit `tracePropagationTargets` list (the server SDK otherwise propagates to every URL), `release`, `environment`, and `beforeSend`/`beforeSendTransaction`/`beforeBreadcrumb` scrubbers. Sentry's Node SDK (v8+) is built on OTel; don't also start a separate `NodeSDK` unless following Sentry's documented custom-OTel setup.

## Go: OpenTelemetry

```go
const serviceName = "orders-api" // constant across replicas and targets

var version = "dev" // overridden with -ldflags "-X main.version=$(git describe --tags)"

func setupTelemetry(ctx context.Context) (shutdown func(context.Context) error) {
	res, _ := resource.Merge(resource.Default(), resource.NewWithAttributes(semconv.SchemaURL,
		semconv.ServiceName(serviceName),
		semconv.ServiceVersion(serviceVersion()),
		attribute.String("deployment.environment.name", envOr("DEPLOY_ENV", "development")),
		semconv.ServiceInstanceID(envOr("POD_NAME", uuid.NewString())),
	))
	exp, err := otlptracehttp.New(ctx) // OTEL_EXPORTER_OTLP_* env vars
	if err != nil {
		slog.Warn("Telemetry exporter setup failed, continuing without export", "error", err)
		return func(context.Context) error { return nil }
	}
	tp := sdktrace.NewTracerProvider(
		sdktrace.WithResource(res),
		sdktrace.WithSpanProcessor(contextAttributesProcessor{}),
		sdktrace.WithBatcher(redactingExporter{next: exp}),
	)
	otel.SetTracerProvider(tp)
	otel.SetTextMapPropagator(internalOnlyPropagator{next: propagation.TraceContext{}})
	return tp.Shutdown
}

func serviceVersion() string {
	if v := os.Getenv("SERVICE_VERSION"); v != "" {
		return v
	}
	if version != "dev" {
		return version
	}
	if bi, ok := debug.ReadBuildInfo(); ok && bi.Main.Version != "" {
		return bi.Main.Version
	}
	return "unknown"
}

func main() {
	ctx := context.Background()
	shutdown := setupTelemetry(ctx) // first line of main
	defer func() { _ = shutdown(context.Background()) }()

	ctx, span := otel.Tracer("app.startup").Start(ctx, "startup")
	app, err := buildApp(ctx)
	if err != nil {
		span.RecordError(err)
		span.SetStatus(codes.Error, "startup failed")
		span.End()
		_ = shutdown(context.Background()) // os.Exit skips defers: flush explicitly
		slog.Error("Startup failed", "error", err)
		os.Exit(1)
	}
	span.End()
	app.Run()
}
```

Root spans for jobs: `tracer.Start(context.Background(), "job sync_accounts", trace.WithNewRoot())`. `log.Fatal` and `os.Exit` skip `defer`: flush before them.

## JVM and .NET

- **JVM**: the OpenTelemetry Java agent (`-javaagent:opentelemetry-javaagent.jar`) initializes before `main` by design. Configure with `OTEL_SERVICE_NAME` (one fixed value in the shared deployment config), `OTEL_RESOURCE_ATTRIBUTES=service.version=...,deployment.environment.name=...`, and `OTEL_INSTRUMENTATION_*` flags. Add redaction and the propagation guard as agent extensions (`otel.javaagent.extensions`). Don't also add the Spring Boot starter or a manual SDK.
- **.NET**: `builder.Services.AddOpenTelemetry().ConfigureResource(r => r.AddService(serviceName: "orders-api", serviceVersion: ...)).WithTracing(...)` as the first registration in `Program.cs`. Read the version from `Assembly.GetEntryAssembly()?.GetCustomAttribute<AssemblyInformationalVersionAttribute>()`. Redact in a custom `BaseProcessor<Activity>.OnEnd` (Activity tags are mutable there) and set `Sdk.SetDefaultTextMapPropagator` to the guard.

## Rust

`tracing` + `tracing-opentelemetry` + `opentelemetry-otlp`. Build the provider and subscriber as the first statements of `main` (before the async runtime does anything else), set `service.version` from `env!("CARGO_PKG_VERSION")` with an env override, use `#[instrument(skip_all, fields(...))]` on unit-of-work functions only (always `skip_all`, then list safe fields explicitly, so arguments are never recorded by default), and call the provider's `shutdown()` before exit.
