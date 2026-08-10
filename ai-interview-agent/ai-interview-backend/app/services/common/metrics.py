from collections import defaultdict
from threading import Lock

try:
    from opentelemetry import metrics as otel_metrics
except ImportError:  # Optional during lightweight local/test installs.
    otel_metrics = None


class MetricsRegistry:
    def __init__(self):
        self._lock = Lock()
        self._counters = defaultdict(int)
        self._observations = defaultdict(lambda: {"count": 0, "total": 0.0, "max": 0.0})
        self._gauges = {}
        self._otel_counters = {}
        self._otel_histograms = {}
        self._otel_gauges = {}

    @staticmethod
    def _key(name: str, labels: dict | None) -> str:
        if not labels:
            return name
        suffix = ",".join(f"{key}={labels[key]}" for key in sorted(labels))
        return f"{name}{{{suffix}}}"

    def increment(self, name: str, value: int = 1, **labels) -> None:
        with self._lock:
            self._counters[self._key(name, labels)] += value
            if otel_metrics is not None:
                counter = self._otel_counters.get(name)
                if counter is None:
                    counter = otel_metrics.get_meter("ai_interview.metrics").create_counter(name)
                    self._otel_counters[name] = counter
                counter.add(value, attributes=labels)

    def observe(self, name: str, value: float, **labels) -> None:
        with self._lock:
            metric = self._observations[self._key(name, labels)]
            metric["count"] += 1
            metric["total"] += float(value)
            metric["max"] = max(metric["max"], float(value))
            if otel_metrics is not None:
                histogram = self._otel_histograms.get(name)
                if histogram is None:
                    histogram = otel_metrics.get_meter("ai_interview.metrics").create_histogram(name)
                    self._otel_histograms[name] = histogram
                histogram.record(float(value), attributes=labels)

    def set_gauge(self, name: str, value: float, **labels) -> None:
        key = self._key(name, labels)
        with self._lock:
            previous = self._gauges.get(key, 0.0)
            self._gauges[key] = float(value)
            if otel_metrics is not None:
                gauge = self._otel_gauges.get(name)
                if gauge is None:
                    gauge = otel_metrics.get_meter("ai_interview.metrics").create_up_down_counter(name)
                    self._otel_gauges[name] = gauge
                gauge.add(float(value) - previous, attributes=labels)

    def snapshot(self) -> dict:
        with self._lock:
            observations = {
                key: {
                    "count": value["count"],
                    "average": round(value["total"] / value["count"], 3) if value["count"] else 0,
                    "max": round(value["max"], 3),
                }
                for key, value in self._observations.items()
            }
            return {
                "counters": dict(self._counters),
                "observations": observations,
                "gauges": dict(self._gauges),
            }


metrics = MetricsRegistry()
