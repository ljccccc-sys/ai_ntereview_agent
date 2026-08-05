from collections import defaultdict
from threading import Lock


class MetricsRegistry:
    def __init__(self):
        self._lock = Lock()
        self._counters = defaultdict(int)
        self._observations = defaultdict(lambda: {"count": 0, "total": 0.0, "max": 0.0})

    @staticmethod
    def _key(name: str, labels: dict | None) -> str:
        if not labels:
            return name
        suffix = ",".join(f"{key}={labels[key]}" for key in sorted(labels))
        return f"{name}{{{suffix}}}"

    def increment(self, name: str, value: int = 1, **labels) -> None:
        with self._lock:
            self._counters[self._key(name, labels)] += value

    def observe(self, name: str, value: float, **labels) -> None:
        with self._lock:
            metric = self._observations[self._key(name, labels)]
            metric["count"] += 1
            metric["total"] += float(value)
            metric["max"] = max(metric["max"], float(value))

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
            return {"counters": dict(self._counters), "observations": observations}


metrics = MetricsRegistry()
