
## OpenTelemetry log export (opt-in)

Added when the project was scaffolded with OTLP log export. These are the standard OpenTelemetry
variable names, read by the SDK itself. Leave `OTEL_EXPORTER_OTLP_ENDPOINT` empty to opt out:
with no endpoint, `otel_logging.py` never imports `opentelemetry` and never sends a byte over
the network, and the local `logging.FileHandler` is unaffected. A failure to start the
exporter is logged as a warning and never stops the application.

**Versions.** `opentelemetry-api`, `-sdk` and `-exporter-otlp-proto-http` share one `1.x` line.
`opentelemetry-instrumentation-logging` provides the handler; it is still a beta `0.NNb` release and
must be the one built for that line (`1.46.2` goes with `0.67b2`). Move all four together.

The exporter does not follow redirects, so credential headers never reach a redirect target. It
counts a `3xx` answer as delivered and logs nothing: those records are lost. Point the endpoint at
its final URL.

| Variable | In .env.example | Read when | Required | Default | Example | Notes |
|---|---|---|---|---|---|---|
| `OTEL_EXPORTER_OTLP_ENDPOINT` | yes | log export is wanted | no | empty (opted out) | `https://otlp.example.com` | Collector or provider endpoint. |
| `OTEL_SERVICE_NAME` | yes | endpoint is set | no | `unknown_service` upstream | the project name | Name it after the project. |
| `OTEL_EXPORTER_OTLP_HEADERS` | yes | endpoint is set | no | empty | `authorization=Bearer <token>` | Comma-separated `key=value` pairs. Never commit a real value: this file ships as `.env.example` too. When set, the endpoint must be `https://` or loopback, because OTLP/HTTP sends headers in cleartext over `http://`; `otel_logging.py` refuses to start the exporter and warns instead of leaking the credential. |
| `OTEL_EXPORTER_OTLP_LOGS_ENDPOINT` | no | endpoint for logs differs | no | the generic endpoint | `https://logs.example.com` | Overrides the generic endpoint for logs, with the same precedence the SDK uses. |
| `OTEL_EXPORTER_OTLP_LOGS_HEADERS` | no | headers for logs differ | no | the generic headers | `authorization=Bearer <token>` | Overrides the generic headers for logs. |
