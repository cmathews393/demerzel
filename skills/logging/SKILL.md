---
name: logging
description: Logging standards — keep the project's existing logging library (or use the one the per-language skill specifies for new code), emit structured JSON, make log levels changeable on a live instance without a redeploy or code change, keep TRACE/DEBUG/INFO thorough and WARNING/ERROR/CRITICAL sparse, use traces rather than logs for start/end-of-operation bookkeeping, and pick levels by a strict rubric. Use whenever adding, changing, reviewing or configuring logging, log levels, loggers, log output or log statements, or when instrumenting code with logs, traces or telemetry.
---

# Logging

Logs say **what happened and why**. Traces show **where time went and how calls nest**. Metrics show **how much and how often**. Each does its own job and refers to the others; none stands in for another.

These rules sit on top of the per-language standards skill (e.g. `python-standards`). Follow both, and where that skill sets a logging style (such as how messages are built), follow it.

## 1. Library choice

1. **Existing project: keep the library already in use.** Before adding a log line, find out how the project logs: the library, how loggers are created (module-level, injected, context-bound), where configuration lives, the field naming conventions, and any existing context/correlation helpers. Match all of it. Don't add a second logging library, don't wrap the existing one in a new abstraction, and don't migrate unless the user asks.
2. **New project, or a project with no logging yet: use the library the per-language skill specifies** (e.g. `python-standards` → loguru).
3. **No per-language skill, or it says nothing about logging:** use the ecosystem's standard structured logger and tell the user which you picked: Rust → `tracing` + `tracing-subscriber`; Go → `log/slog`; TypeScript/Node → `pino`; JVM → SLF4J + Logback with a JSON encoder; .NET → `Microsoft.Extensions.Logging` (or Serilog if it's already present).

If the existing setup breaks a rule below (no runtime level control, DEBUG on by default, plain-text output in production), fix it **inside the existing library** and mention the change, or flag it if the fix is out of scope.

## 2. Configuration

### Levels must be changeable on a live instance

Turning logging up or down must not need a redeploy, a restart that counts as a redeploy (e.g. editing a Kubernetes Deployment's env), or a code change. An environment variable read once at startup **is not enough on its own**. Use it only to set the startup default.

Provide a runtime control that fits how the project is already run and configured, in this order of preference:

1. **The project's existing dynamic config source**: a config service, feature-flag system, or watched config file / ConfigMap that is reloaded without a restart. Add a log-level key to it.
2. **An authenticated admin endpoint or RPC** (e.g. `PUT /admin/log-level`) behind the project's existing auth, limited to an operator/admin role. Follow the `api` skill: no unauthenticated or "debug-only" bypass routes.
3. **A signal or file-watch reload** (e.g. `SIGHUP` rereads the level from a file) for daemons and CLIs with no HTTP surface.

The control should:

- Allow a **global level** plus **per-logger/module overrides** (e.g. `default=info, app.billing=debug`), so you can debug one component without flooding everything.
- Support an **optional expiry** for elevated levels (e.g. "debug for 15 minutes, then revert"), so a forgotten DEBUG setting doesn't run forever.
- **Log the change itself** at INFO: old level, new level, scope, who changed it, and when it expires.
- Apply to every output and every process/worker in the instance, not just the one that served the request.

See `references/runtime-levels.md` for library-specific ways to change levels at runtime.

### Defaults

- **Default level is INFO** (or the project's configured default if it's stricter). DEBUG and TRACE output must happen **only when configured** — never by default, never because of a missing config value, and never because a library's own default is DEBUG. Check this explicitly: many libraries default to DEBUG or to "everything" when unconfigured.
- Avoid paying for disabled levels: don't build expensive DEBUG/TRACE payloads unless that level is enabled (use the library's lazy evaluation or an `is_enabled` check).
- Set third-party/library loggers to WARNING by default so their DEBUG noise doesn't appear when you turn the app up. They should still be raisable per-logger through the same runtime control.

### Output format

- **Structured JSON, one object per line**, to stdout/stderr (or wherever the project already sends logs). Human-readable pretty output is acceptable only for local development, and only when selected by config.
- Every record includes: timestamp (UTC, ISO 8601), level, logger/module name, message, and — when a trace is active — `trace_id` and `span_id`, so logs can be joined to traces. Add service name, version and environment as static fields set once at configuration time.
- Put data in **fields, not just the message**: `{"msg": "Order created", "order_id": "o_123", "items": 3}`. The message is a short human-readable sentence; the fields are what people filter and aggregate on. Use consistent, project-wide field names (`user_id`, not `user_id` here and `uid` there).
- Bind request/job context once (request ID, tenant, user ID, job ID) with the library's context mechanism rather than repeating it on every call.

## 3. Logs, traces and telemetry

- **Mechanical bookkeeping belongs in spans, not log lines.** "Starting X", "Finished X", "Entering function", "Took 120 ms" are what a span records (start, end, duration, status, attributes). Wrap the operation in a span using the project's tracing setup (OpenTelemetry or the library's native spans) instead of writing paired start/end logs.
- **Logs record what happened inside the operation**: decisions, branches taken, outcomes, anomalies, and the data that explains them. Emit them inside the active span so they carry `trace_id`/`span_id`.
- **Counts and rates are metrics.** If someone will want a graph or an alert on "how many / how often / how long", emit a metric (counter, histogram), and log only the individual events that matter.
- If the project has no tracing yet, don't build a tracing stack unasked. Keep start/end logs to a minimum (DEBUG at most) and tell the user tracing would be the better tool.
- Record errors on the span too (set error status, record the exception) in addition to logging them at the place they're handled.

## 4. Choosing a level

Lower levels are **thorough**: someone debugging a live instance should be able to follow exactly what the code did. Higher levels are **sparse**: every WARNING and above should be worth a human's attention, and anything at ERROR or above may page someone.

| Level | Use for | Examples |
|---|---|---|
| **TRACE** | Finest detail: per-iteration and per-item values, raw payloads (redacted), low-level protocol steps. | Each row parsed; full request/response bodies with secrets removed. |
| **DEBUG** | Control flow and reasoning: which branch was taken and why, per-step details, inputs and outputs of significant steps, summaries of loops and batches. | "Cache miss for key, fetching from origin"; "Skipping 12 of 40 records: already processed"; "Selected strategy=incremental because last_sync < 24h". |
| **INFO** | Basic facts and state changes an operator would want in a normal day's log: resources created/deleted, lifecycle events, configuration in effect, summary stats. | "Scheduler started"; "Invoice created"; "Migration applied"; "Log level changed to debug for app.billing (expires 14:30Z)"; "Processed batch: 500 records, 3 skipped". |
| **WARNING** | Anomalous but **handled**: something unexpected happened, but the code recovered and the operation still did what it was meant to. | A retry after a transient failure; falling back to a secondary source; a deprecated config key in use; input that was corrected or clamped. |
| **ERROR** | **Unhandled behavior** (not "unhandled exceptions"): the code caught a failure but could not do what it was meant to do, so this request, job or item failed. **Log it where it is handled** (where the code decides what happens next), not where it is raised. | Retries exhausted, so the job is marked failed; a payment declined by the provider and the order can't proceed; a message moved to the dead-letter queue. |
| **CRITICAL** | Unhandled exceptions, system failures, unrecoverable issues: the process or a core subsystem can't continue or is about to stop. | An exception reaching the top-level handler; can't connect to the primary database at startup; data corruption detected; shutting down after a fatal fault. |

Rules that follow from this:

- **Log an error once.** Don't log and rethrow; each layer that rethrows adds a duplicate. Wrap or chain the exception to add context, and let the layer that actually handles it log it once, with the full chain and stack trace.
- **A WARNING that keeps happening isn't a warning.** If a "handled anomaly" happens on every request, it's either normal (move it to DEBUG/INFO) or a bug (fix it). Don't leave WARNING noise in place.
- **Retries:** each retry is a WARNING (attempt n of max, the reason, and the delay); exhausting retries and giving up is an ERROR at the place that gives up. Retrying successfully needs no extra line beyond DEBUG.
- **Expected outcomes are not errors.** Validation failures, 404s, auth denials and business-rule rejections that the code handles as designed go at DEBUG or INFO, not ERROR. (A spike in them is a metric/alert concern.)
- **CRITICAL comes from top-level handlers**: the process's unhandled-exception hook, the main loop, worker supervisors, startup checks. Install such a handler if the project has none, so unhandled exceptions are logged as CRITICAL in the structured format before the process exits.

## 5. Content and safety

- Never log secrets, credentials, tokens, session cookies, private keys, full card numbers or passwords, at **any** level, including TRACE. Redact at the source or with a project-wide redaction processor. Treat personal data according to the project's policy; when unsure, log an ID rather than the value.
- Include what someone needs to act: the identifiers involved, the relevant input (redacted), the decision or outcome, and for failures the exception with its stack trace (use the library's exception-logging call so the trace is structured, not pasted into the message).
- Don't log inside tight loops above DEBUG. Summarize at the end of the loop at INFO or DEBUG, and use TRACE for per-item detail.
- Keep messages stable and searchable: the same event always has the same message text, with variable parts in fields.

## 6. Verify

- Run the app (or tests) at the default level and confirm no DEBUG/TRACE output appears and the output is valid JSON.
- Raise the level at runtime through the control you added, without restarting, and confirm DEBUG output appears for the targeted scope only, then that it reverts (by request or by expiry).
- Trigger a handled failure and an unhandled one, and confirm they appear once each, at ERROR and CRITICAL respectively, with `trace_id` and the stack trace.
- Add tests for the level-control mechanism (and its authorization, if it's an endpoint), and for redaction of sensitive fields.

## Checklist before finishing

- [ ] I used the project's existing logging library and conventions (or the per-language skill's choice for new code).
- [ ] Output is structured JSON with timestamp, level, logger, message, context fields, and trace/span IDs when available.
- [ ] Levels can be changed on a running instance (globally and per-logger) without a redeploy or code change, and the control is authenticated if exposed over the network.
- [ ] DEBUG/TRACE are off by default and appear only when configured; noisy third-party loggers default to WARNING.
- [ ] Start/end/duration bookkeeping uses spans, not paired log lines; counts and rates use metrics.
- [ ] Each statement's level matches the rubric; errors are logged once, where handled.
- [ ] No secrets or sensitive data in any log level.
