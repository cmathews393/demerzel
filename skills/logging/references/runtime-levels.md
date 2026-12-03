# Changing log levels at runtime

These are library-level ways to change levels on a running process. Connect them to whatever the project uses to trigger changes (a dynamic config watcher, an authenticated admin endpoint, or a signal handler; see SKILL.md §2). Store the current state (global default, per-logger overrides, expiry) in one place, and route every change through one function that applies it, logs it at INFO, and schedules the revert if there's an expiry.

## Python: loguru (default for new Python code)

A loguru handler's `level` is fixed when you call `add()`. To make it changeable, add the sink at the lowest level and filter with a mutable callable:

```python
import sys
from collections.abc import Mapping
from typing import TYPE_CHECKING

from loguru import logger

if TYPE_CHECKING:
    from loguru import Record


class LevelFilter:
    """Mutable, per-module minimum level for loguru sinks."""

    def __init__(self, default: str, overrides: Mapping[str, str] | None = None) -> None:
        self.set(default, overrides)

    def set(self, default: str, overrides: Mapping[str, str] | None = None) -> None:
        # Build the new state, then swap it in with one assignment so readers never see a half-update.
        resolved = {name: logger.level(lvl).no for name, lvl in (overrides or {}).items()}
        self._state = (logger.level(default).no, resolved)

    def __call__(self, record: "Record") -> bool:
        default_no, overrides = self._state
        name = record["name"] or ""
        # Longest matching module prefix wins: "app.billing.invoices" matches "app.billing".
        threshold = default_no
        best = -1
        for prefix, no in overrides.items():
            if (name == prefix or name.startswith(f"{prefix}.")) and len(prefix) > best:
                threshold, best = no, len(prefix)
        return record["level"].no >= threshold


level_filter = LevelFilter(default=settings.log_level)  # startup default from config, normally "INFO"

logger.remove()  # drop loguru's default stderr sink, which logs DEBUG
logger.add(sys.stdout, level="TRACE", filter=level_filter, serialize=True)

# Later, from the runtime control:
level_filter.set("INFO", {"app.billing": "DEBUG"})
```

Notes:

- `logger.remove()` is required: loguru's default sink logs at DEBUG.
- `serialize=True` emits JSON with the record nested under `record`. If the project wants a flatter schema, use a custom sink function that builds the dict and writes `json.dumps(...)`.
- Add trace correlation with `logger.configure(patcher=...)`. The patcher reads the current OpenTelemetry span and sets `record["extra"]["trace_id"] = f"{ctx.trace_id:032x}"` and `span_id` = `f"{ctx.span_id:016x}"` when `ctx.is_valid`.
- Bind context with `logger.bind(order_id=order_id)` or `with logger.contextualize(request_id=rid):`, and keep building the message as an f-string variable per `python-standards`.
- Third-party libraries log through stdlib `logging`. Route them into loguru with the standard `InterceptHandler` pattern from the loguru docs, and set `logging.getLogger("noisy_lib").setLevel(logging.WARNING)` by default. The runtime control can raise these the same way.
- Use `logger.opt(lazy=True).debug("...{}", lambda: expensive())` only where the project's style allows it. Otherwise, guard expensive payloads with a check against the filter's current threshold.

## Python: stdlib `logging` (existing projects only)

`logging.getLogger(name).setLevel(level)` takes effect immediately, and child loggers inherit it unless they have their own level. Keep handlers at `NOTSET`/`DEBUG` and control verbosity through logger levels. Use `python-json-logger` or `structlog` (whichever the project already has) for JSON output. Don't use `logging.config.listen()`: it accepts config over an unauthenticated socket.

## Rust: `tracing` + `tracing-subscriber`

```rust
use tracing_subscriber::{fmt, prelude::*, reload, EnvFilter};

let initial = EnvFilter::try_from_default_env().unwrap_or_else(|_| EnvFilter::new("info"));
let (filter, reload_handle) = reload::Layer::new(initial);
tracing_subscriber::registry()
    .with(filter)
    .with(fmt::layer().json()) // requires the "json" feature
    .init();

// Later, from the runtime control:
reload_handle.reload(EnvFilter::try_new("info,my_crate::billing=debug")?)?;
```

`EnvFilter` directives handle per-module overrides natively. Keep the `reload::Handle` in app state so the admin endpoint or config watcher can reach it. Add `tracing-opentelemetry` to export spans and correlate logs.

## Go: `log/slog`

```go
var level = new(slog.LevelVar) // zero value is Info

h := slog.NewJSONHandler(os.Stdout, &slog.HandlerOptions{Level: level})
slog.SetDefault(slog.New(h))

// Later:
level.Set(slog.LevelDebug)
```

`slog` has no TRACE or CRITICAL. Define `const LevelTrace = slog.Level(-8)` and `LevelCritical = slog.Level(12)`, and map their names in `HandlerOptions.ReplaceAttr`. For per-component overrides, give each component its own `*slog.LevelVar` and handler (or a small wrapping handler that looks up a level by a `component` attribute), and keep them in a registry the runtime control can update.

## TypeScript / Node: `pino`

```ts
import pino from "pino";

const root = pino({ level: process.env.LOG_LEVEL ?? "info" });
const loggers = new Map<string, pino.Logger>([["billing", root.child({ component: "billing" })]]);

// Later:
root.level = "debug";
loggers.get("billing")!.level = "debug";
```

A child logger copies its parent's level when it's created and doesn't follow later changes to the parent, so keep a registry of named children and update them explicitly. pino's `fatal` is the CRITICAL level. Use `pino-pretty` only in local development.

## JVM: SLF4J + Logback

- Programmatic: `((ch.qos.logback.classic.Logger) LoggerFactory.getLogger("com.acme.billing")).setLevel(Level.DEBUG)`.
- File watch: `<configuration scan="true" scanPeriod="30 seconds">` reloads `logback.xml` when it changes (e.g. a mounted ConfigMap).
- Spring Boot: `POST /actuator/loggers/{name}` with `{"configuredLevel": "DEBUG"}`. Expose it only behind the project's auth.
- JSON output: `logstash-logback-encoder`.

## .NET

- `Microsoft.Extensions.Logging` reloads the `Logging` section when configuration is loaded with `reloadOnChange: true` (files) or from a provider that supports change tokens (Azure App Configuration, etc.).
- Serilog: share a `LoggingLevelSwitch` (and per-source switches via `MinimumLevel.Override`) and set `.MinimumLevel` at runtime.
- JSON output: `AddJsonConsole()`, or Serilog's `CompactJsonFormatter`.
