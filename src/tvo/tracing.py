"""OpenTelemetry setup with two exporters.

  1. OTLP/HTTP -> a self-hosted Arize Phoenix instance, for interactive inspection
     while developing. Phoenix is optional; if it is not up, tracing still works.
  2. A file exporter -> `artifacts/otel_spans.jsonl`. This is the committed,
     auditable record. Everything the site and the scorers read is derived from it,
     so a reader can re-derive every published number from raw spans.

Span attributes follow OpenInference semantic conventions (the same conventions
Phoenix, Langfuse and friends index on), so these traces are not a bespoke log
format -- they are standard agent traces that happen to be written to disk.
"""

from __future__ import annotations

import json
import os
import threading
from pathlib import Path
from typing import Any, Sequence

from opentelemetry import trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import ReadableSpan, TracerProvider
from opentelemetry.sdk.trace.export import (
    BatchSpanProcessor,
    SimpleSpanProcessor,
    SpanExporter,
    SpanExportResult,
)

ROOT = Path(__file__).resolve().parents[2]
SPANS_PATH = ROOT / "artifacts" / "otel_spans.jsonl"

# OpenInference attribute keys used here.
SPAN_KIND = "openinference.span.kind"
INPUT_VALUE = "input.value"
OUTPUT_VALUE = "output.value"
LLM_MODEL = "llm.model_name"
LLM_PROVIDER = "llm.provider"
TOKENS_IN = "llm.token_count.prompt"
TOKENS_OUT = "llm.token_count.completion"
TOKENS_TOTAL = "llm.token_count.total"
TOOL_NAME = "tool.name"
TOOL_PARAMS = "tool.parameters"
METADATA = "metadata"


class JSONLFileSpanExporter(SpanExporter):
    """Writes each finished span as one JSON object per line."""

    def __init__(self, path: Path = SPANS_PATH):
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()

    def export(self, spans: Sequence[ReadableSpan]) -> SpanExportResult:
        with self._lock, self.path.open("a") as fh:
            for s in spans:
                ctx = s.get_span_context()
                fh.write(json.dumps({
                    "name": s.name,
                    "trace_id": format(ctx.trace_id, "032x"),
                    "span_id": format(ctx.span_id, "016x"),
                    "parent_span_id": format(s.parent.span_id, "016x") if s.parent else None,
                    "start_time_unix_nano": s.start_time,
                    "end_time_unix_nano": s.end_time,
                    "duration_ms": round((s.end_time - s.start_time) / 1e6, 3),
                    "status": s.status.status_code.name,
                    "attributes": {k: v for k, v in (s.attributes or {}).items()},
                    "events": [{"name": e.name, "attributes": dict(e.attributes or {})}
                               for e in s.events],
                }, default=str) + "\n")
        return SpanExportResult.SUCCESS

    def force_flush(self, timeout_millis: int = 30_000) -> bool:
        return True


_provider: TracerProvider | None = None


def init_tracing(service_name: str = "trajectory-vs-outcome-agent",
                 phoenix_endpoint: str | None = None) -> TracerProvider:
    """Idempotently install the global tracer provider."""
    global _provider
    if _provider is not None:
        return _provider

    provider = TracerProvider(resource=Resource.create({
        "service.name": service_name,
        "openinference.project.name": "trajectory-vs-outcome",
    }))
    # File exporter is Simple (synchronous) so nothing is lost if the process exits.
    provider.add_span_processor(SimpleSpanProcessor(JSONLFileSpanExporter()))

    endpoint = phoenix_endpoint or os.environ.get(
        "PHOENIX_COLLECTOR_ENDPOINT", "http://localhost:6006/v1/traces")
    # The sandbox routes outbound HTTPS through a proxy; keep localhost off it.
    for var in ("NO_PROXY", "no_proxy"):
        cur = os.environ.get(var, "")
        if "localhost" not in cur:
            os.environ[var] = (cur + "," if cur else "") + "localhost,127.0.0.1"
    try:
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
        provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(endpoint=endpoint)))
    except Exception as e:  # noqa: BLE001
        print(f"[tracing] Phoenix OTLP exporter unavailable ({e}); file export only")

    trace.set_tracer_provider(provider)
    _provider = provider
    return provider


def tracer(name: str = "tvo"):
    return trace.get_tracer(name)


def set_json(span, key: str, value: Any) -> None:
    """Attach a JSON-serialisable value as a string attribute."""
    span.set_attribute(key, json.dumps(value, default=str))


def shutdown() -> None:
    if _provider is not None:
        _provider.shutdown()
