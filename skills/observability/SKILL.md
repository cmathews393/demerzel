---
name: observability
description: Observability standards — detect and keep the project's existing tracing/telemetry SDK (recommend OpenTelemetry for new setups, accept Sentry, Datadog etc. if the user prefers), initialize telemetry before anything else, identify the service once with a stable service.name and release, use one span per unit of work enriched with rich attributes (enrich auto-instrumented spans instead of adding new ones), create root spans for scheduled/background work, run exactly one SDK, forward trace headers and baggage only to internal services, continue inbound traces only from trusted sources, and put layered guardrails in place so tokens, secrets and PII never leave the app. Use whenever adding, changing, reviewing or configuring tracing, spans, telemetry, OpenTelemetry/OTel, Sentry, Datadog, APM, instrumentation, trace propagation, or observability of any kind.
---

# Observability

**Traces say what happened. Logs say "look at this".** A trace is the record of a request or job: what ran, in what order, with what inputs and outcome, and how long it took. A log line points a human at something notable inside that record, a decision, an anomaly or a failure, and carries the `trace_id` so they can open the full story. Metrics count things. None stands in for another.

These rules sit on top of the `logging` skill (levels, structured output, runtime level control) and the per-language standards skill (e.g. `python-standards`). Follow all of them. Follow the `mode` skill for who makes decisions.

## 1. Survey what exists first

Run `scripts/detect-observability.sh [repo-root]` (relative to this skill's directory). It lists observability SDKs in manifests, init call sites, auto-instrumentation launchers (Dockerfiles, Procfiles, `NODE_OPTIONS`, `-javaagent`, `opentelemetry-instrument`, `ddtrace-run`), telemetry env vars, collector configs, propagation settings, and flags that capture sensitive data. Then read the hits. Find out:

- **Which SDK(s)** are in use, and for what: tracing, errors, logs, metrics. Sentry used only for errors is different from Sentry used for tracing.
- **Where and when it initializes** relative to the app's entry point, and whether more than one thing initializes a tracer (see §5).
- **What is auto-instrumented** and how (code, agent, launcher, env).
- **Where telemetry goes**: exporter endpoints, collector, vendor.
- **Existing helpers**: span/attribute helpers, context-binding, log correlation, redaction hooks. Reuse them.
- **Existing leaks**: header/body capture, `send_default_pii`, local-variable capture, query strings in URLs, propagation to everything (§8, §9). Fix these even if the task didn't ask; they're the highest-value change you'll make.

## 2. Choosing an SDK

1. **An SDK is already in use: keep it.** Respect the project's choice. Don't add a second SDK, don't wrap it in a new abstraction, and don't migrate unless the user asks. If it lacks a guardrail below, add the guardrail inside that SDK.
2. **No tracing yet: recommend it, don't require it.** Explain briefly what tracing would give them (one record per request/job, with context, that logs link into) and offer to set it up. If they decline, follow the `logging` skill alone and carry on.
3. **When setting up tracing, recommend pure OpenTelemetry**: the OTel SDK, OTel auto-instrumentation, and OTLP export (ideally through an OpenTelemetry Collector). It is vendor-neutral, so the backend can change without re-instrumenting.
4. **If the user wants a specific vendor SDK (Sentry, Datadog, Honeycomb, New Relic, ...), concede and do it well.** Mention the lock-in trade-off once, then implement their choice with every rule in this skill. Where the vendor offers an OTel-based mode or accepts OTLP, mention it as an option, not a condition.

Use `AskUserQuestion` for the choice when it's genuinely open, with OpenTelemetry first and marked recommended.

## 3. Ask about boundaries before wiring propagation

Trace context (`traceparent`, `tracestate`), baggage and vendor headers (`sentry-trace`, `x-datadog-*`, `b3`, `uber-trace-id`) reveal internal IDs, sampling decisions and whatever is in baggage. They must stay inside our system. You cannot infer the boundary reliably from code, so **ask the user**:

- **Which services/hosts are ours** and may receive trace headers? (Domains, internal DNS suffixes, service names, CIDRs.)
- **Which inbound sources share our traces**? Typically: our own frontend(s) and our own services. Not: public API clients, webhooks from third parties, partner integrations.
- **Data policy**: what counts as sensitive here beyond the obvious (tokens, credentials, PII)? Is end-user ID allowed in telemetry, and in what form? Any regulatory constraints (GDPR, HIPAA, PCI)?

Until the user answers, **default to deny**: propagate to nothing outbound, and start a new trace for every inbound request. Record the answers in code as a single allowlist constant/config that both the propagation guard and its tests read. See `references/propagation.md`.

## 4. Initialize first, identify the service once

### Instrumentation is the first thing up

In 99% of apps, telemetry initializes **before anything else**: before config loading, framework construction, DB connections, or importing the modules auto-instrumentation needs to patch. Startup failures are some of the hardest to debug, and without telemetry up first there's no context for them.

- Read telemetry config from standard env vars (`OTEL_*`, `SENTRY_*`, ...) so it doesn't depend on the app's own config system, which hasn't loaded yet.
- Wrap startup (config, migrations, connections, warm-up) in a **`startup` root span**, so a failed boot shows up as a trace with the exception recorded.
- Telemetry must **fail open**: an unreachable collector or bad exporter config logs a WARNING and the app keeps running. Telemetry never crashes the app.
- **Flush on shutdown**: call the provider's shutdown/flush on SIGTERM and normal exit, and in the top-level crash handler before exiting, so the spans that explain the crash are actually sent.
- Pre-fork servers (gunicorn, uWSGI, Node cluster, Celery prefork): initialize **in each worker after fork**. Exporter threads don't survive `fork()`.
- The 1% exception: environments that control process start themselves (some serverless runtimes, plugins inside a host app). Use the platform's documented hook, as early as it allows.

### Service identity

Set the resource once, at init, and never per span:

| Attribute | Rule |
|---|---|
| `service.name` | **A constant.** Identical across every replica, region, host and deploy target. Never derived from hostname, pod name, container ID, environment or git branch. `orders-api`, not `orders-api-prod` or `orders-api-7f9c`. |
| `service.version` | The release. Source it from the package metadata (`pyproject.toml` via `importlib.metadata`, `package.json`, `Cargo.toml`, Go build info, JAR manifest), overridable by an env var set in CI/CD (e.g. `SERVICE_VERSION`, `RELEASE`, a git SHA). For Sentry, `release` = `<service.name>@<version>`. |
| `deployment.environment.name` | `production`, `staging`, ... from env. (Older backends use `deployment.environment`; match what the backend expects.) |
| `service.instance.id` | Unique per replica (pod name or a UUID at startup). This is where per-instance variation belongs. |
| `service.namespace` | Optional: groups related services. Also stable. |

Logs use the same identity (the `logging` skill's static service/version/environment fields). See `references/setup.md` for per-language init code.

## 5. Exactly one active SDK

One tracer provider, set globally once. Duplicate initialization produces duplicate spans, broken parent/child links and double billing. Check for and remove:

- Manual SDK init **and** an agent/launcher (`opentelemetry-instrument`, `ddtrace-run`, `-javaagent`, `NODE_OPTIONS=--require ...`) for the same process.
- Two vendors both tracing (e.g. Sentry tracing and OTel tracing). If both must stay, pick one as the tracer: use the vendor's OTel bridge, or disable the other's tracing and keep it for errors only.
- The same library instrumented twice (an auto-instrumentation plus a framework plugin or middleware that also creates server spans).
- Init that runs more than once (module imported from two entry points, re-init in tests or hot reload). Guard it to be idempotent.

Verify after the change: one request produces exactly one server span, with no duplicated child spans (§11).

## 6. Spans: one per unit of work, rich with attributes

A **unit of work** is something with its own meaning, duration and outcome: an inbound request, a job run, a consumed message, a scheduled tick, a CLI command, an outbound call to another system. It is **not** a function, a class method, or a step of an algorithm.

- **One span per unit of work.** Don't create spans per function. Don't wrap helpers in spans "for visibility"; put what you want to see on the existing span as attributes.
- **The span carries the full context of the request or job.** Prefer one wide span with many attributes over many narrow spans. Attributes are what people filter, group and compare on; they're the point of tracing.
- **Name spans with low cardinality**: `POST /orders/{order_id}`, `job sync_accounts`, `process invoice.created`. IDs and values go in attributes, never the name.
- **Use semantic-convention names** where they exist (`http.*`, `db.*`, `messaging.*`, `enduser.id`, `error.type`). Namespace your own as `app.<domain>.<field>` (`app.order.id`, `app.tenant.id`, `app.cache.hit`, `app.retry.count`).
- **Record errors on the span** where they're handled: set error status and record the exception (sanitized, §9). Log them once per the `logging` skill.

### Attributes worth adding

Anything that would help answer "why did *this* request behave differently?": tenant/org ID, pseudonymous user ID, plan/tier, feature flags evaluated, the resource IDs acted on, input sizes and counts, branch or strategy chosen, cache hit/miss, retry count, items processed/skipped/failed, idempotency/dedup outcome, upstream versions, and the result status. Prefer IDs and enums over free text. Never values from §9's list.

### Parents, children and inheritance

- **Attributes are not inherited.** A child span does not get its parent's attributes. Children share only the trace ID and parent link.
- So put request-scoped context (tenant, user, request kind) on the **root/server span**, the span people query first.
- When a child span also needs that context to be useful on its own (e.g. it's what gets sampled, or what fires alerts), copy the key identifiers to it. Do this with a **span processor that stamps a small set of local, request-scoped attributes onto every span at start** from an in-process context variable, not by hand in every call site. Do **not** use baggage for this: baggage propagates over the wire (§8).
- Child spans for genuinely separate units of work (an outbound call, a sub-job) are fine. For per-item work in large batches, don't create a span per item; record counts and failures as attributes on the batch span, and log or add span events only for the notable items.
- For work triggered by another trace but not part of it (a message fanned out, a batch combining many requests), start a new span and **link** it to the originating span context instead of parenting it.

## 7. Auto-instrumentation, enrichment, and your own logic

### Auto-instrument where possible, but don't rely on it

Enable auto-instrumentation for frameworks, HTTP clients/servers, databases, caches and queues. It gives you correct span structure, timings and semantic attributes for free. But it knows nothing about your domain: an auto-instrumented `POST /orders` span doesn't say which tenant, how many items, or which pricing path ran. Auto-instrumentation alone is not observability.

- **Enrich, don't duplicate.** When something is already auto-instrumented, get the current span and add attributes to it. Never wrap an auto-instrumented operation in another span of your own.
- Disable auto-instrumentations that only add noise (filesystem, DNS, every middleware layer) and those that would duplicate a span you already have.
- Configure each instrumentation for safety (§9): no bodies, header allowlists only, sanitized statements and URLs.

```python
# Good: enrich the server span the framework already created
span = trace.get_current_span()
span.set_attributes({
    "app.tenant.id": tenant.id,
    "app.order.item_count": len(order.items),
    "app.pricing.strategy": strategy.name,
})
```

### Instrument your own logic

Custom business logic, background work, and calls to systems with no instrumentation get nothing for free. Here attributes matter even more: everything about the work's context has to be added by you.

- Create a span for each **unit of work** in your own logic that isn't already covered: a job run, a message handled by custom consumer code, a call to an uninstrumented SDK or protocol, a meaningful sub-operation with its own outcome (e.g. "reconcile account" inside a nightly job).
- Still **not per function**. If a span would just mirror the call graph, it should be attributes on the enclosing span.
- Put the business context on it: what was being done, to what, for whom, which path was taken, and the outcome.

### Work outside a request needs a root span

Schedulers, cron jobs, queue consumers, startup tasks, CLI commands and long-running loops have no inbound request to hang off. **Create an explicit root span per run/tick/message**:

- Start each run as a new root (explicitly with an empty parent context), so it doesn't accidentally nest under a span that lives as long as the scheduler, or under whatever request was active when a task was enqueued.
- **One root span per iteration**, never one span for the whole life of a loop or worker. A span that never ends is never exported.
- For message consumers: continue the producer's trace (or link to it) only if the producer is one of ours (§8). Otherwise start a fresh root and record the message ID as an attribute.

## 8. Propagation boundaries

### Outbound: only to our services

Inject trace headers and baggage **only** into requests to hosts on the internal allowlist from §3. Everything else, third-party APIs, webhooks we send, payment providers, LLM APIs, analytics, gets no trace context.

Most auto-instrumentation injects into **every** outbound request by default, and Sentry's server SDKs propagate to all URLs unless told otherwise. So:

- Install a **deny-by-default propagation guard**: inject only when the destination is on the allowlist. Prefer the SDK's native allowlist where one exists (Sentry `trace_propagation_targets`/`tracePropagationTargets`, OTel browser `propagateTraceHeaderCorsUrls`, Datadog RUM `allowedTracingUrls`). Otherwise wrap the global propagator so it injects nothing unless an internal-destination flag is set in context, or use a separate HTTP client for external calls configured with an empty propagator.
- Where infrastructure allows, also strip trace headers and baggage at the egress proxy/gateway/mesh for external destinations. Defence in depth.
- **Baggage follows the same boundary**, and must never carry sensitive data at all: it's sent in plain headers to every downstream service.
- **Test it**: an outbound request to an external host has no `traceparent`, `tracestate`, `baggage` or vendor trace headers; one to an internal host does.

### Inbound: continue only shared traces

Continue an inbound trace only when the caller actually shares our traces: our frontend calling our backend, or one of our services calling another. For everything else (public API clients, third-party webhooks), ignore incoming trace headers and start a new root; if useful, record the foreign trace ID as an attribute or link, not as the parent.

- Never trust inbound **baggage** from outside our services (including from browsers): drop it at the edge. Never use baggage or trace state for authorization or business decisions.
- Our frontend runs on users' devices, so its headers are user-controllable. Continue its `traceparent`, but don't let an inbound sampled flag force 100% sampling on public routes if cost or abuse matters.
- Implement by stripping trace headers from untrusted sources before the tracing middleware sees them (at the ingress, or in a middleware outside the instrumentation), and for frontend tracing, allow `traceparent`/`tracestate` in CORS only for our frontend origins.

See `references/propagation.md` for implementations.

## 9. Sensitive data never leaves the app

Telemetry is a data export to a third party or a widely accessible system. Treat every attribute, event, log, exception message and header as potentially leaving the building. Put **every guardrail you can** in place, in layers, because any single layer will eventually miss something.

**Never send**: passwords, tokens (session, bearer, refresh, API keys, JWTs, OAuth codes), cookies, `Authorization`/`Cookie`/`Set-Cookie` headers, private keys, signing secrets, signed URLs, connection strings with credentials, card numbers/CVV, bank details, government IDs, and PII (email, phone, name, address, date of birth, IP address where policy treats it as PII, free text written by users). Use opaque internal IDs instead. If a stable user key is needed and the internal ID is itself sensitive, use a keyed HMAC, never a plain hash (plain hashes of emails or phone numbers are trivially reversible).

### The layers

1. **Don't capture**: configure the SDK and every instrumentation to collect the minimum. No request/response bodies. Headers by **allowlist** only. SQL with parameters not captured. URL query strings sanitized. Vendor PII switches off (`send_default_pii=False`, `include_local_variables=False`, client-IP collection off, ...).
2. **Don't add**: set attributes through a small helper that only accepts known keys (or a typed attribute builder), so a developer can't casually attach a whole object, request, or user record. Never `set_attribute("user", str(user))` or dump dicts/models into attributes.
3. **Redact in-process before export**: a redacting exporter wrapper (or the vendor's `before_send`/`before_send_transaction`/`before_breadcrumb` hooks) that removes attributes whose **keys** match a denylist and masks **values** matching secret/PII patterns, in span attributes, span events (including `exception.message` and `exception.stacktrace`) and log records.
4. **Redact again at the collector or backend**: the Collector's `redaction`/`transform`/`attributes` processors, or the vendor's server-side scrubbing (enable Sentry's data scrubbing and advanced rules, Datadog sensitive-data scanner, ...). This catches services and versions that missed layer 3.
5. **Prove it with a canary test**: run representative requests and jobs carrying planted secrets (a fake bearer token, a fake email, a fake card number, a password field) through the app with an in-memory exporter, and assert none of the canaries appear anywhere in exported spans, events or logs. It runs in CI so regressions fail the build.

Also:

- **Exception messages and stack traces leak data** (`ValueError: invalid email jane@x.com`, failing SQL with values). Redaction must cover exception events and error-tracking payloads, not just attributes.
- **Exporter credentials** (`OTEL_EXPORTER_OTLP_HEADERS`, Sentry DSN, vendor API keys) come from the secret store, and are never logged, e.g. when printing effective config at startup.
- Export only to the configured backend/collector, over TLS.
- Error messages stay out of span **names** and metric labels too.

Concrete config and code for each layer is in `references/sensitive-data.md`.

## 10. Logs and traces together

- Every log line emitted inside a span carries `trace_id` and `span_id` (set up correlation in the logging library, per the `logging` skill). Bridge logs to OTel/your vendor when the project's backend supports it.
- **Traces carry the record; logs flag what deserves attention.** Context and outcomes go on spans as attributes. Log when something should catch a human's eye: an unusual decision, a handled anomaly (WARNING), a failure (ERROR). Don't log "started"/"finished"/timings; the span has them.
- Don't copy span attributes into every log line. Bind the few correlation fields (request ID, tenant) once; the trace has the rest.
- Use span events sparingly, for timestamped points inside a span that don't warrant a log line (e.g. "lock acquired", "retry 2 scheduled").
- The same redaction applies to logs exported via telemetry pipelines.

## 11. Verify

- **Startup**: start the app with a console or in-memory exporter. Telemetry initializes first, a `startup` span appears, and forcing a startup failure (bad DB URL) produces a span with the exception and the spans are flushed before exit.
- **Identity**: the resource shows the constant `service.name`, the correct `service.version`, environment and a per-instance ID.
- **One SDK**: one request yields exactly one server span; no duplicated children; no second provider or agent.
- **Shape**: one span per unit of work, rich attributes on the root span, child spans only for genuine units of work, auto-instrumented spans enriched rather than wrapped.
- **Background work**: each scheduled run/message produces its own root span that ends.
- **Propagation**: tests assert no trace headers or baggage go to an external host, and do go to an internal one; inbound headers from untrusted sources don't become the parent.
- **Sensitive data**: the canary test passes; instrumentation config has no body capture, header capture is allowlisted, and vendor PII flags are off.
- **Logs**: log lines inside a request carry the same `trace_id` as its spans.
- Run the project's linters, type checker and tests.

## Checklist before finishing

- [ ] I ran the detection script and kept the project's existing SDK (or recommended OTel / implemented the user's chosen SDK for a new setup). Tracing was recommended, not forced.
- [ ] Telemetry initializes before anything else, wraps startup in a span, fails open, and flushes on shutdown and crash.
- [ ] `service.name` is a stable constant; `service.version`/release comes from package metadata with an env override; environment and instance ID are set on the resource.
- [ ] Exactly one SDK/tracer provider is active; no duplicate spans.
- [ ] One span per unit of work, low-cardinality names, rich attributes; auto-instrumented spans are enriched, not wrapped; custom logic has its own spans with business context.
- [ ] Scheduled/background work starts an explicit root span per run.
- [ ] The user confirmed the internal boundaries; trace headers and baggage go only to internal hosts (deny by default); inbound traces are continued only from trusted sources; inbound baggage from outside is dropped.
- [ ] Sensitive data guardrails are in place at every layer (don't capture, don't add, redact in-process, redact at collector/backend) and a canary test proves nothing leaks.
- [ ] Logs carry trace/span IDs and flag what matters; traces carry the record.

When reporting back, state: the SDK in use and why, the service identity, the propagation boundaries and how they're enforced, each sensitive-data layer added, and any existing leaks or duplicates you found and fixed (or flagged), with `path:line`.
