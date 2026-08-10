import asyncio
import inspect
import random
import sys
import threading
import time
from dataclasses import dataclass
from typing import Callable, TypeVar

import redis as redis_sync

from app.core.config import settings
from app.exceptions.http_exceptions import ExternalModelUnavailable
from app.services.common.metrics import metrics
from app.core.observability import traced_span
from app.services.common.redis import redis_client


T = TypeVar("T")


@dataclass
class _LocalState:
    failures: int = 0
    opened_at: float = 0.0
    half_open_probe: bool = False


_local_states: dict[str, _LocalState] = {}
_local_lock = threading.Lock()


def is_transient_model_error(exc: Exception) -> bool:
    transient_names = {
        "APITimeoutError",
        "APIConnectionError",
        "RateLimitError",
        "InternalServerError",
        "ConnectTimeout",
        "ReadTimeout",
        "ClientConnectionError",
    }
    if isinstance(exc, (TimeoutError, ConnectionError, OSError, asyncio.TimeoutError)):
        return True
    if exc.__class__.__name__ in transient_names:
        return True
    status_code = getattr(exc, "status_code", None)
    if status_code is None:
        response = getattr(exc, "response", None)
        status_code = getattr(response, "status_code", None)
    return status_code == 429 or (isinstance(status_code, int) and status_code >= 500)


class SharedCircuitBreaker:
    _BEFORE_CALL_SCRIPT = """
local state = redis.call('HGET', KEYS[1], 'state') or 'closed'
if state == 'open' then
  local opened_at = tonumber(redis.call('HGET', KEYS[1], 'opened_at') or '0')
  if tonumber(ARGV[1]) - opened_at < tonumber(ARGV[2]) then
    return 0
  end
  local acquired = redis.call('SET', KEYS[2], '1', 'NX', 'EX', ARGV[3])
  if not acquired then return 0 end
  redis.call('HSET', KEYS[1], 'state', 'half_open')
  return 1
end
if state == 'half_open' then
  local acquired = redis.call('SET', KEYS[2], '1', 'NX', 'EX', ARGV[3])
  if not acquired then return 0 end
end
return 1
"""
    _FAILURE_SCRIPT = """
local failures = redis.call('HINCRBY', KEYS[1], 'failures', 1)
local state = redis.call('HGET', KEYS[1], 'state') or 'closed'
local opened = 0
if state == 'half_open' or failures >= tonumber(ARGV[1]) then
  redis.call('HSET', KEYS[1], 'state', 'open', 'opened_at', ARGV[2])
  opened = 1
end
redis.call('DEL', KEYS[2])
return opened
"""

    def __init__(self, provider: str):
        self.provider = provider
        self.key = f"model:circuit:{provider}"
        self.probe_key = f"{self.key}:probe"
        redis_kwargs = {
            "host": settings.REDIS_HOST,
            "port": settings.REDIS_PORT,
            "decode_responses": True,
            "socket_timeout": 1,
            "socket_connect_timeout": 1,
        }
        if settings.REDIS_PASSWORD:
            redis_kwargs["password"] = settings.REDIS_PASSWORD
        self.sync_redis = redis_sync.Redis(**redis_kwargs)

    def _local_before_call(self) -> None:
        now = time.time()
        with _local_lock:
            state = _local_states.setdefault(self.provider, _LocalState())
            if not state.opened_at:
                return
            if now - state.opened_at < settings.MODEL_CIRCUIT_OPEN_SECONDS:
                raise ExternalModelUnavailable(self.provider)
            if state.half_open_probe:
                raise ExternalModelUnavailable(self.provider)
            state.half_open_probe = True

    def _local_success(self) -> None:
        with _local_lock:
            _local_states[self.provider] = _LocalState()
        metrics.set_gauge("model_circuit_open", 0, provider=self.provider)

    def _local_failure(self) -> None:
        with _local_lock:
            state = _local_states.setdefault(self.provider, _LocalState())
            state.failures += 1
            state.half_open_probe = False
            if state.failures >= settings.MODEL_CIRCUIT_FAILURE_THRESHOLD:
                state.opened_at = time.time()
        metrics.set_gauge("model_circuit_open", 1 if state.opened_at else 0, provider=self.provider)

    async def before_call(self) -> None:
        try:
            allowed = await redis_client.redis.eval(
                self._BEFORE_CALL_SCRIPT,
                2,
                self.key,
                self.probe_key,
                time.time(),
                settings.MODEL_CIRCUIT_OPEN_SECONDS,
                settings.MODEL_CIRCUIT_HALF_OPEN_PROBE_SECONDS,
            )
            if not allowed:
                metrics.increment("model_circuit_rejections_total", provider=self.provider)
                raise ExternalModelUnavailable(self.provider)
        except ExternalModelUnavailable:
            raise
        except Exception:
            metrics.increment("model_circuit_store_errors_total", provider=self.provider)
            self._local_before_call()

    async def success(self) -> None:
        try:
            pipe = redis_client.redis.pipeline(transaction=True)
            pipe.hset(self.key, mapping={"state": "closed", "failures": 0, "opened_at": 0})
            pipe.delete(self.probe_key)
            await pipe.execute()
            metrics.set_gauge("model_circuit_open", 0, provider=self.provider)
        except Exception:
            metrics.increment("model_circuit_store_errors_total", provider=self.provider)
            self._local_success()

    async def failure(self) -> None:
        try:
            opened = await redis_client.redis.eval(
                self._FAILURE_SCRIPT,
                2,
                self.key,
                self.probe_key,
                settings.MODEL_CIRCUIT_FAILURE_THRESHOLD,
                time.time(),
            )
            if opened:
                metrics.set_gauge("model_circuit_open", 1, provider=self.provider)
        except Exception:
            metrics.increment("model_circuit_store_errors_total", provider=self.provider)
            self._local_failure()

    def before_call_sync(self) -> None:
        try:
            allowed = self.sync_redis.eval(
                self._BEFORE_CALL_SCRIPT,
                2,
                self.key,
                self.probe_key,
                time.time(),
                settings.MODEL_CIRCUIT_OPEN_SECONDS,
                settings.MODEL_CIRCUIT_HALF_OPEN_PROBE_SECONDS,
            )
            if not allowed:
                metrics.increment("model_circuit_rejections_total", provider=self.provider)
                raise ExternalModelUnavailable(self.provider)
        except ExternalModelUnavailable:
            raise
        except Exception:
            metrics.increment("model_circuit_store_errors_total", provider=self.provider)
            self._local_before_call()

    def success_sync(self) -> None:
        try:
            pipe = self.sync_redis.pipeline(transaction=True)
            pipe.hset(self.key, mapping={"state": "closed", "failures": 0, "opened_at": 0})
            pipe.delete(self.probe_key)
            pipe.execute()
            metrics.set_gauge("model_circuit_open", 0, provider=self.provider)
        except Exception:
            metrics.increment("model_circuit_store_errors_total", provider=self.provider)
            self._local_success()

    def failure_sync(self) -> None:
        try:
            opened = self.sync_redis.eval(
                self._FAILURE_SCRIPT,
                2,
                self.key,
                self.probe_key,
                settings.MODEL_CIRCUIT_FAILURE_THRESHOLD,
                time.time(),
            )
            if opened:
                metrics.set_gauge("model_circuit_open", 1, provider=self.provider)
        except Exception:
            metrics.increment("model_circuit_store_errors_total", provider=self.provider)
            self._local_failure()


_breakers: dict[str, SharedCircuitBreaker] = {}


def get_circuit_breaker(provider: str) -> SharedCircuitBreaker:
    if provider not in _breakers:
        _breakers[provider] = SharedCircuitBreaker(provider)
    return _breakers[provider]


async def call_external_async(provider: str, operation: str, func: Callable[[], T]) -> T:
    breaker = get_circuit_breaker(provider)
    await breaker.before_call()
    started = time.perf_counter()
    tracer = None
    try:
        tracer = traced_span("external_model.request", provider=provider, operation=operation)
        tracer.__enter__()
        for attempt in range(settings.MODEL_RETRY_MAX_ATTEMPTS):
            try:
                value = func()
                result = (
                    await asyncio.wait_for(value, timeout=settings.MODEL_REQUEST_TIMEOUT_SECONDS)
                    if inspect.isawaitable(value)
                    else value
                )
                await breaker.success()
                metrics.increment("model_requests_total", provider=provider, operation=operation, outcome="success")
                return result
            except Exception as exc:
                if not is_transient_model_error(exc):
                    await breaker.success()
                    metrics.increment("model_requests_total", provider=provider, operation=operation, outcome="error")
                    raise
                if attempt + 1 >= settings.MODEL_RETRY_MAX_ATTEMPTS:
                    await breaker.failure()
                    metrics.increment("model_requests_total", provider=provider, operation=operation, outcome="transient_error")
                    raise ExternalModelUnavailable(provider) from exc
                metrics.increment("model_request_retries_total", provider=provider, operation=operation)
                delay = settings.MODEL_RETRY_BASE_SECONDS * (2 ** attempt) + random.uniform(0, 0.25)
                await asyncio.sleep(delay)
        raise RuntimeError("unreachable")
    finally:
        if tracer is not None:
            tracer.__exit__(*sys.exc_info())
        metrics.observe(
            "model_request_duration_ms",
            (time.perf_counter() - started) * 1000,
            provider=provider,
            operation=operation,
        )


def call_external_sync(provider: str, operation: str, func: Callable[[], T]) -> T:
    breaker = get_circuit_breaker(provider)
    breaker.before_call_sync()
    started = time.perf_counter()
    tracer = traced_span("external_model.request", provider=provider, operation=operation)
    tracer.__enter__()
    try:
        for attempt in range(settings.MODEL_RETRY_MAX_ATTEMPTS):
            try:
                result = func()
                breaker.success_sync()
                metrics.increment("model_requests_total", provider=provider, operation=operation, outcome="success")
                return result
            except Exception as exc:
                if not is_transient_model_error(exc):
                    breaker.success_sync()
                    metrics.increment("model_requests_total", provider=provider, operation=operation, outcome="error")
                    raise
                if attempt + 1 >= settings.MODEL_RETRY_MAX_ATTEMPTS:
                    breaker.failure_sync()
                    metrics.increment("model_requests_total", provider=provider, operation=operation, outcome="transient_error")
                    raise ExternalModelUnavailable(provider) from exc
                metrics.increment("model_request_retries_total", provider=provider, operation=operation)
                delay = settings.MODEL_RETRY_BASE_SECONDS * (2 ** attempt) + random.uniform(0, 0.25)
                time.sleep(delay)
        raise RuntimeError("unreachable")
    finally:
        tracer.__exit__(*sys.exc_info())
        metrics.observe(
            "model_request_duration_ms",
            (time.perf_counter() - started) * 1000,
            provider=provider,
            operation=operation,
        )
