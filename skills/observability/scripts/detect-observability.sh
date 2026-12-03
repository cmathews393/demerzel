#!/usr/bin/env bash
# Survey a repo for existing observability: SDKs, init sites, auto-instrumentation launchers,
# telemetry env vars, collector configs, propagation settings and sensitive-data capture flags.
# Usage: detect-observability.sh [repo-root]   (defaults to the current directory)
# Read-only. Output is a list of file:line hits per category; read them before deciding anything.
set -euo pipefail
root="${1:-.}"
cd "$root"

excludes=(--exclude-dir=.git --exclude-dir=node_modules --exclude-dir=.venv --exclude-dir=venv
          --exclude-dir=dist --exclude-dir=build --exclude-dir=target --exclude-dir=__pycache__
          --exclude-dir=vendor --exclude-dir=.next --exclude-dir=coverage --exclude-dir=.tox
          --exclude=package-lock.json --exclude=pnpm-lock.yaml --exclude=yarn.lock
          --exclude=uv.lock --exclude=poetry.lock --exclude=Cargo.lock --exclude=go.sum
          --exclude=detect-observability.sh)

section() {
  local title="$1" pattern="$2"
  echo "## ${title}"
  # -I skips binaries; cap per-section output so huge repos stay readable.
  grep -rInE "${excludes[@]}" -e "$pattern" . 2>/dev/null | cut -c1-240 | head -n 60 || true
  echo
}

manifests='(opentelemetry|@opentelemetry/|go\.opentelemetry\.io|sentry[-_]sdk|@sentry/|sentry-go|getsentry|ddtrace|dd-trace|datadog|newrelic|@honeycombio|honeycomb-beeline|elastic-apm|elasticapm|@elastic/apm|applicationinsights|azure-monitor-opentelemetry|aws-xray|logfire|lightstep|jaeger-client|zipkin|opentracing|tracing-opentelemetry|opentelemetry-otlp|micrometer-tracing|signoz|grafana-faro|@grafana/faro|posthog|bugsnag|rollbar|@highlight-run)'

echo "## Manifests mentioning observability packages"
find . \( -name .git -o -name node_modules -o -name .venv -o -name venv -o -name vendor -o -name target -o -name dist -o -name build \) -prune -o -type f \( \
    -name package.json -o -name pyproject.toml -o -name 'requirements*.txt' -o -name Pipfile -o -name setup.py \
    -o -name setup.cfg -o -name go.mod -o -name Cargo.toml -o -name pom.xml -o -name 'build.gradle*' \
    -o -name Gemfile -o -name composer.json -o -name '*.csproj' \
  \) -print0 | xargs -0 -r grep -HInE "$manifests" 2>/dev/null | cut -c1-240 || true
echo

section "SDK initialization / provider setup" \
  '(TracerProvider|NodeSDK|NodeTracerProvider|WebTracerProvider|sdktrace\.NewTracerProvider|set_tracer_provider|SetTracerProvider|configure_azure_monitor|sentry_sdk\.init|Sentry\.init|sentry\.Init|ddtrace\.patch|patch_all|tracer\.init\(|newrelic\.agent\.initialize|logfire\.configure|registerInstrumentations|getNodeAutoInstrumentations|auto_instrumentation|Instrumentor\(\)\.instrument|opentelemetry\.instrumentation)'

section "Auto-instrumentation launchers and preloads" \
  '(opentelemetry-instrument|ddtrace-run|newrelic-admin|-javaagent|NODE_OPTIONS|--require[ =][^ ]*(otel|opentelemetry|instrument|tracing|sentry|dd-trace)|--import[ =][^ ]*(otel|opentelemetry|instrument|tracing|sentry)|instrumentation\.(ts|js|mjs)|instrument\.(ts|js|mjs)|OTEL_PYTHON_|post_fork)'

section "Telemetry environment variables" \
  '\b(OTEL_[A-Z_]+|SENTRY_[A-Z_]+|DD_[A-Z_]+|NEW_RELIC_[A-Z_]+|HONEYCOMB_[A-Z_]+|ELASTIC_APM_[A-Z_]+|APPLICATIONINSIGHTS_[A-Z_]+|LOGFIRE_[A-Z_]+)\b'

echo "## Collector / agent config files"
grep -rlIE "${excludes[@]}" --include='*.yaml' --include='*.yml' -e '^(receivers|exporters|processors):' . 2>/dev/null | head -n 20 || true
find . \( -name .git -o -name node_modules \) -prune -o -type f \( -iname '*otel*collector*' -o -iname 'datadog.yaml' -o -iname 'newrelic.ini' -o -iname 'newrelic.js' -o -iname 'sentry.properties' -o -iname 'sentry.*.config.*' \) -print 2>/dev/null | head -n 20 || true
echo

section "Service identity (service.name / version / release)" \
  '(service\.name|SERVICE_NAME|ATTR_SERVICE_NAME|service\.version|SERVICE_VERSION|ATTR_SERVICE_VERSION|deployment\.environment|release[[:space:]]*[=:])'

section "Propagation configuration" \
  '(trace_propagation_targets|tracePropagationTargets|propagateTraceHeaderCorsUrls|allowedTracingUrls|set_global_textmap|setGlobalPropagator|textMapPropagator|SetTextMapPropagator|OTEL_PROPAGATORS|W3CBaggagePropagator|baggage\.set|propagation\.inject|propagate\.inject|traceparent|sentry-trace|x-datadog-|x-b3-|\bb3\b)'

section "Root spans / manual spans in custom logic" \
  '(start_as_current_span|start_span|startActiveSpan|startSpan|tracer\.Start\(|#\[instrument|@instrument|@trace|sentry_sdk\.start_transaction|sentry_sdk\.start_span|Sentry\.startSpan|tracer\.trace\()'

section "Sensitive-data capture flags (check every hit)" \
  '(send_default_pii|sendDefaultPii|include_local_variables|includeLocalVariables|max_request_body_size|maxRequestBodySize|before_send|beforeSend|CAPTURE_HEADERS|SANITIZE_FIELDS|headersToSpanAttributes|requestHook|responseHook|enhancedDatabaseReporting|captureBody|capture_body|DD_TRACE_HEADER_TAGS|DD_TRACE_CLIENT_IP|attributes\.include|record_exception|recordException|set_attribute\([^)]*(password|token|secret|email|authorization|cookie)|setAttribute\([^)]*(password|token|secret|email|authorization|cookie))'

section "Log/trace correlation" \
  '(trace_id|traceId|span_id|spanId|LoggingInstrumentor|otelTraceID|dd\.trace_id|OTEL_PYTHON_LOG_CORRELATION|instrumentation-pino|instrumentation-winston|tracing_opentelemetry)'
