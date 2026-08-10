from types import SimpleNamespace

import pytest

import app.services.common.circuit_breaker as circuit_module
from app.exceptions.http_exceptions import ExternalModelUnavailable


class FakeBreaker:
    def __init__(self):
        self.before_calls = 0
        self.successes = 0
        self.failures = 0

    async def before_call(self):
        self.before_calls += 1

    async def success(self):
        self.successes += 1

    async def failure(self):
        self.failures += 1


class TransientError(Exception):
    status_code = 503


@pytest.mark.asyncio
async def test_transient_model_error_retries_once_then_succeeds(monkeypatch):
    breaker = FakeBreaker()
    calls = 0
    monkeypatch.setitem(circuit_module._breakers, "retry-test", breaker)
    monkeypatch.setattr(circuit_module.settings, "MODEL_RETRY_MAX_ATTEMPTS", 2)
    monkeypatch.setattr(circuit_module.settings, "MODEL_RETRY_BASE_SECONDS", 0)
    monkeypatch.setattr(circuit_module.random, "uniform", lambda *_: 0)

    async def provider_call():
        nonlocal calls
        calls += 1
        if calls == 1:
            raise TransientError()
        return "ok"

    result = await circuit_module.call_external_async("retry-test", "chat", provider_call)

    assert result == "ok"
    assert calls == 2
    assert breaker.successes == 1
    assert breaker.failures == 0


@pytest.mark.asyncio
async def test_exhausted_transient_errors_open_the_breaker(monkeypatch):
    breaker = FakeBreaker()
    monkeypatch.setitem(circuit_module._breakers, "failure-test", breaker)
    monkeypatch.setattr(circuit_module.settings, "MODEL_RETRY_MAX_ATTEMPTS", 2)
    monkeypatch.setattr(circuit_module.settings, "MODEL_RETRY_BASE_SECONDS", 0)
    monkeypatch.setattr(circuit_module.random, "uniform", lambda *_: 0)

    async def provider_call():
        raise TransientError()

    with pytest.raises(ExternalModelUnavailable):
        await circuit_module.call_external_async("failure-test", "chat", provider_call)

    assert breaker.failures == 1
    assert breaker.successes == 0


@pytest.mark.asyncio
async def test_async_model_timeout_counts_as_transient_failure(monkeypatch):
    breaker = FakeBreaker()
    monkeypatch.setitem(circuit_module._breakers, "timeout-test", breaker)
    monkeypatch.setattr(circuit_module.settings, "MODEL_RETRY_MAX_ATTEMPTS", 1)
    monkeypatch.setattr(circuit_module.settings, "MODEL_REQUEST_TIMEOUT_SECONDS", 0.001)

    async def provider_call():
        await circuit_module.asyncio.sleep(0.1)

    with pytest.raises(ExternalModelUnavailable):
        await circuit_module.call_external_async("timeout-test", "chat", provider_call)

    assert breaker.failures == 1


@pytest.mark.asyncio
async def test_redis_failure_falls_back_to_isolated_local_breakers(monkeypatch):
    class BrokenRedis:
        async def eval(self, *_args, **_kwargs):
            raise ConnectionError("redis unavailable")

    monkeypatch.setattr(circuit_module.redis_client, "redis", BrokenRedis())
    monkeypatch.setattr(circuit_module.settings, "MODEL_CIRCUIT_FAILURE_THRESHOLD", 2)
    monkeypatch.setattr(circuit_module.settings, "MODEL_CIRCUIT_OPEN_SECONDS", 30)
    circuit_module._local_states.clear()

    deepseek = circuit_module.SharedCircuitBreaker("deepseek-local-test")
    dashscope = circuit_module.SharedCircuitBreaker("dashscope-local-test")
    await deepseek.failure()
    await deepseek.failure()

    with pytest.raises(ExternalModelUnavailable):
        await deepseek.before_call()
    await dashscope.before_call()
