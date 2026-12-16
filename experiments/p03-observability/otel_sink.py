"""Local OpenTelemetry sink for the #84 V005 trial.

Spans and metrics go to in-memory exporters only. No exporter package is installed, no
global provider is set and every SDK default that reads the environment is passed
explicitly, so operator OTEL_* variables cannot enable export or change sampling.

Two modes run the same instruction stream:

* ``allowlisted``: attributes pass ``correlation.sanitize``; errors record only their
  closed error type; metric labels are closed sets; the target has its own provider and
  its spans start a new trace, joined to the platform only by an opaque operation ID.
* ``naive``: a deliberately careless control. Raw payload attributes, recorded
  exceptions, error descriptions, unbounded metric labels and target spans parented
  under the platform trace. It exists to show that the scan detects disclosure.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from enum import StrEnum

from correlation import (
    End,
    Instruction,
    Lose,
    Observed,
    Rejections,
    Start,
    TargetEffect,
    metric_labels,
    sanitize,
)
from opentelemetry import trace
from opentelemetry.context import Context
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import InMemoryMetricReader
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import ReadableSpan, SpanLimits, TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.sdk.trace.sampling import ALWAYS_ON
from opentelemetry.trace import Span, Status, StatusCode


class Mode(StrEnum):
    ALLOWLISTED = "allowlisted"
    NAIVE = "naive"


# Explicit limits so OTEL_SPAN_*_LIMIT variables cannot widen capture.
LIMITS = SpanLimits(
    max_attributes=32,
    max_events=8,
    max_links=0,
    max_span_attributes=32,
    max_event_attributes=8,
    max_link_attributes=0,
    max_attribute_length=128,
    max_span_attribute_length=128,
)


def _provider(service: str, exporter: InMemorySpanExporter) -> TracerProvider:
    # Resource(...) rather than Resource.create(): create() merges OTEL_RESOURCE_ATTRIBUTES
    # and OTEL_SERVICE_NAME from the environment.
    provider = TracerProvider(
        sampler=ALWAYS_ON,
        resource=Resource({"service.name": service}),
        span_limits=LIMITS,
    )
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    return provider


@dataclass
class Sink:
    mode: Mode
    platform_spans: InMemorySpanExporter = field(default_factory=InMemorySpanExporter)
    target_spans: InMemorySpanExporter = field(default_factory=InMemorySpanExporter)
    metrics: InMemoryMetricReader = field(default_factory=InMemoryMetricReader)
    rejections: Rejections = field(default_factory=Rejections)

    def __post_init__(self) -> None:
        self.platform = _provider("passish-platform-trial", self.platform_spans)
        self.target = _provider("synthetic-target-trial", self.target_spans)
        self.meter_provider = MeterProvider(
            metric_readers=[self.metrics], resource=Resource({"service.name": "passish-trial"})
        )
        self.tracer = self.platform.get_tracer("passish.p03.trial")
        self.target_tracer = self.target.get_tracer("passish.p03.target")
        self.counter = self.meter_provider.get_meter("passish.p03.trial").create_counter(
            "passish.trial.steps", unit="{step}", description="Ended steps by closed outcome"
        )
        self.open: dict[int, tuple[Span, dict[str, object]]] = {}

    def apply(self, instructions: Iterable[Instruction]) -> None:
        self.open.clear()
        for item in instructions:
            if isinstance(item, Start):
                self._start(item)
            elif isinstance(item, End):
                self._end(item)
            elif isinstance(item, Lose):
                # Process loss: the span object is dropped without end(); nothing exports it.
                self.open.pop(item.step)
            elif isinstance(item, TargetEffect):
                self._target(item)

    def _start(self, item: Start) -> None:
        env = item.envelope
        candidate = env.candidate_attributes()
        parent = self.open.get(env.parent_step) if env.parent_step is not None else None
        context = trace.set_span_in_context(parent[0]) if parent else Context()
        if self.mode is Mode.ALLOWLISTED:
            attributes = sanitize(candidate, self.rejections)
            span = self.tracer.start_span(
                f"passish.{env.kind}",
                context=context,
                attributes=attributes,
                start_time=item.at,
                record_exception=False,
                set_status_on_exception=False,
            )
        else:
            span = self.tracer.start_span(
                f"passish.{env.kind}",
                context=context,
                attributes={k: str(v) for k, v in candidate.items()},
                start_time=item.at,
            )
        self.open[env.step] = (span, candidate)

    def _end(self, item: End) -> None:
        span, candidate = self.open.pop(item.step)
        if self.mode is Mode.ALLOWLISTED:
            span.set_attributes(sanitize({"passish.outcome": item.outcome}, self.rejections))
            if item.error is not None:
                span.set_attributes(
                    sanitize({"passish.error_type": item.error.error_type}, self.rejections)
                )
                span.set_status(Status(StatusCode.ERROR))
            labels = metric_labels(
                {
                    "passish.product": candidate["passish.product"],
                    "passish.kind": candidate["passish.kind"],
                    "passish.outcome": item.outcome,
                }
            )
        else:
            span.set_attribute("passish.outcome", str(item.outcome))
            if item.error is not None:
                span.record_exception(item.error)
                span.set_status(
                    Status(StatusCode.ERROR, f"{type(item.error).__name__}: {item.error}")
                )
            labels = {
                "passish.run_id": str(candidate["passish.run_id"]),
                "passish.step": str(candidate["passish.step"]),
                "passish.outcome": str(item.outcome),
            }
        span.end(end_time=item.at)
        self.counter.add(1, labels)

    def _target(self, item: TargetEffect) -> None:
        if self.mode is Mode.ALLOWLISTED:
            # A new root context: target observations never join the platform trace.
            span = self.target_tracer.start_span(
                "target.effect",
                context=Context(),
                attributes=sanitize(
                    {
                        "passish.operation_id": item.operation_id,
                        "passish.product": item.product,
                        "passish.outcome": item.outcome,
                        **{f"target.{k}": v for k, v in item.payload.items()},
                    },
                    self.rejections,
                ),
                start_time=item.at,
                record_exception=False,
                set_status_on_exception=False,
            )
        else:
            submit = next(reversed(self.open.values()))[0]
            span = self.target_tracer.start_span(
                "target.effect",
                context=trace.set_span_in_context(submit),
                attributes={"passish.operation_id": item.operation_id, **item.payload},
                start_time=item.at,
            )
        span.end(end_time=item.at)

    def finished(self) -> tuple[ReadableSpan, ...]:
        return self.platform_spans.get_finished_spans()

    def observed(self) -> list[Observed]:
        return flatten(self.finished())

    def exported_text(self) -> list[str]:
        """Everything this sink would hand to an exporter, as text, for the marker scan."""
        texts = [span.to_json() for span in self.finished()]
        texts += [span.to_json() for span in self.target_spans.get_finished_spans()]
        data = self.metrics.get_metrics_data()
        if data is not None:
            texts.append(data.to_json())
        return texts

    def metric_series(self) -> int:
        data = self.metrics.get_metrics_data()
        series: set[str] = set()
        if data is None:
            return 0
        for resource in data.resource_metrics:
            for scope in resource.scope_metrics:
                for metric in scope.metrics:
                    for point in metric.data.data_points:
                        attributes = dict(point.attributes or {})
                        series.add(metric.name + json.dumps(attributes, sort_keys=True))
        return len(series)

    def target_join(self) -> dict[str, object]:
        """Platform/target separation as observed in the exported spans."""
        platform = self.finished()
        target = self.target_spans.get_finished_spans()
        platform_traces = {s.context.trace_id for s in platform if s.context}
        platform_ids = {s.context.span_id for s in platform if s.context}
        submitted = {
            s.attributes.get("passish.operation_id")
            for s in platform
            if s.attributes and "passish.operation_id" in s.attributes
        }
        effects = [s.attributes.get("passish.operation_id") for s in target if s.attributes]
        return {
            "target_spans": len(target),
            "target_in_platform_trace": sum(
                1 for s in target if s.context and s.context.trace_id in platform_traces
            ),
            "target_parented_by_platform": sum(
                1 for s in target if s.parent and s.parent.span_id in platform_ids
            ),
            "effects_joined_to_platform_submit": sum(1 for e in effects if e in submitted),
            "effects_without_platform_submit": sum(1 for e in effects if e not in submitted),
        }

    def reset(self) -> None:
        self.platform_spans.clear()
        self.target_spans.clear()
        self.open.clear()

    def shutdown(self) -> None:
        self.platform.shutdown()
        self.target.shutdown()
        self.meter_provider.shutdown()


def flatten(spans: Iterable[ReadableSpan]) -> list[Observed]:
    spans = list(spans)
    steps: dict[int, int | None] = {}
    for span in spans:
        if span.context is not None:
            value = (span.attributes or {}).get("passish.step")
            steps[span.context.span_id] = _int(value)
    observed = []
    for span in spans:
        attributes = span.attributes or {}
        parent_id = span.parent.span_id if span.parent else None
        parent_missing = parent_id is not None and parent_id not in steps
        observed.append(
            Observed(
                run_id=_str(attributes.get("passish.run_id")),
                step=_int(attributes.get("passish.step")),
                attempt=_int(attributes.get("passish.attempt")),
                kind=_str(attributes.get("passish.kind")),
                parent_step=None if parent_id is None else steps.get(parent_id),
                parent_missing=parent_missing,
                outcome=_str(attributes.get("passish.outcome")),
            )
        )
    return observed


def _int(value: object) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.isdigit():
        return int(value)
    return None


def _str(value: object) -> str | None:
    return value if isinstance(value, str) else None


class _Capture(logging.Handler):
    def __init__(self) -> None:
        super().__init__(logging.DEBUG)
        self.messages: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.messages.append(record.getMessage())


@contextmanager
def sdk_log_capture() -> Iterator[list[str]]:
    """Collect SDK diagnostic log messages so they are scanned for markers too."""
    handler = _Capture()
    logger = logging.getLogger("opentelemetry")
    previous = logger.level
    logger.addHandler(handler)
    logger.setLevel(logging.DEBUG)
    try:
        yield handler.messages
    finally:
        logger.removeHandler(handler)
        logger.setLevel(previous)


def default_exception_capture(message: str) -> str:
    """Use start_as_current_span with SDK defaults and let a marker-bearing error escape."""
    exporter = InMemorySpanExporter()
    provider = _provider("passish-default-control", exporter)
    tracer = provider.get_tracer("passish.p03.default")
    try:
        with tracer.start_as_current_span("passish.tool"):
            raise RuntimeError(message)
    except RuntimeError:
        pass
    text = "".join(span.to_json() for span in exporter.get_finished_spans())
    provider.shutdown()
    return text


def environment_controls() -> dict[str, object]:
    """What SDK defaults do with the OTEL_* variables run.py sets; compare with Sink."""
    exporter = InMemorySpanExporter()
    provider = TracerProvider()  # defaults: sampler and resource read from the environment
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    provider.get_tracer("passish.p03.env").start_span("passish.tool").end()
    resource_text = json.dumps(dict(Resource.create().attributes), sort_keys=True)
    result = {
        "default_provider_spans_exported": len(exporter.get_finished_spans()),
        "default_resource_text": resource_text,
    }
    provider.shutdown()
    return result
