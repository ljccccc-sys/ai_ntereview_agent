import argparse
import asyncio
import json
import locale
import subprocess
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Awaitable, Callable

from app.evaluation.answer_scoring_benchmark import (
    aggregate_benchmark_results,
    benchmark_markdown,
    load_benchmark_dataset,
)
from app.evaluation.answer_scoring import (
    PROMPT_VERSION,
    RUBRIC_VERSION,
    build_evaluation_messages,
    finalize_evaluation,
)


ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DATASET = ROOT / "evaluations" / "answer_scoring_real_cases.json"
DEFAULT_RESULTS_DIR = ROOT / "evaluations" / "results"


def parse_args():
    parser = argparse.ArgumentParser(description="Evaluate first-pass answer scoring with real model calls")
    parser.add_argument("--dataset", default=str(DEFAULT_DATASET))
    parser.add_argument("--repeats", type=int, default=5)
    parser.add_argument("--concurrency", type=int, default=2)
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--output")
    parser.add_argument("--validate-dataset", action="store_true")
    parser.add_argument("--enforce", action="store_true")
    parser.add_argument("--transport", choices=["sdk", "curl"], default="sdk")
    parser.add_argument("--env-file", default=".env")
    parser.add_argument("--curl-path", default=r"C:\Windows\System32\curl.exe")
    return parser.parse_args()


Evaluator = Callable[[dict], Awaitable[dict]]


def _extract_json(text: str):
    text = (text or "").strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass
    if "```" in text:
        for block in text.split("```"):
            candidate = block.removeprefix("json").strip()
            try:
                return json.loads(candidate)
            except json.JSONDecodeError:
                continue
    decoder = json.JSONDecoder()
    starts = [position for position in (text.find("{"), text.find("[")) if position >= 0]
    for start in sorted(starts):
        try:
            value, _ = decoder.raw_decode(text[start:])
            return value
        except json.JSONDecodeError:
            continue
    raise ValueError(f"cannot extract JSON from model output: {text[:300]}")


def _validate_draft(payload: dict) -> dict:
    if not isinstance(payload, dict):
        raise ValueError("evaluation draft must be an object")
    allowed = {
        "dimensions",
        "feedback",
        "covered_key_points",
        "missing_key_points",
        "evidence",
        "confidence",
        "follow_up",
    }
    extra = set(payload) - allowed
    if extra:
        raise ValueError(f"unexpected evaluation fields: {sorted(extra)}")
    dimensions = payload.get("dimensions")
    if not isinstance(dimensions, dict) or set(dimensions) != {
        "correctness",
        "completeness",
        "relevance",
        "clarity",
    }:
        raise ValueError("evaluation dimensions are incomplete")
    for name, value in dimensions.items():
        if not isinstance(value, (int, float)) or isinstance(value, bool) or not 0 <= value <= 10:
            raise ValueError(f"invalid dimension {name}: {value}")
    if not isinstance(payload.get("feedback"), str) or not payload["feedback"].strip():
        raise ValueError("evaluation feedback is required")
    for name in ("covered_key_points", "missing_key_points", "evidence"):
        value = payload.get(name, [])
        if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
            raise ValueError(f"{name} must be a string list")
        payload[name] = value
    confidence = payload.get("confidence", 0.5)
    if not isinstance(confidence, (int, float)) or isinstance(confidence, bool) or not 0 <= confidence <= 1:
        raise ValueError("confidence must be between 0 and 1")
    follow_up = payload.get("follow_up", False)
    if not isinstance(follow_up, bool):
        raise ValueError("follow_up must be boolean")
    payload["confidence"] = confidence
    payload["follow_up"] = follow_up
    return payload


def _load_env_file(path: str | Path) -> dict[str, str]:
    values = {}
    for raw_line in Path(path).read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        name, value = line.split("=", 1)
        values[name.strip()] = value.strip().strip('"').strip("'")
    return values


def _curl_escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"')


def _decode_output(value: bytes, encoding: str) -> str:
    try:
        return value.decode(encoding)
    except UnicodeDecodeError:
        return value.decode(encoding, errors="replace")


def _curl_chat(
    *,
    curl_path: str,
    base_url: str,
    api_key: str,
    model: str,
    messages: list[dict],
) -> str:
    request = {
        "model": model,
        "messages": messages,
        "temperature": 0.0,
        "max_tokens": 2000,
    }
    with tempfile.TemporaryDirectory(prefix="answer-scoring-") as temp_dir:
        request_path = Path(temp_dir) / "request.json"
        request_path.write_text(json.dumps(request, ensure_ascii=False), encoding="utf-8")
        endpoint = base_url.rstrip("/") + "/chat/completions"
        config = "\n".join([
            f'url = "{_curl_escape(endpoint)}"',
            'request = "POST"',
            f'header = "Authorization: Bearer {_curl_escape(api_key)}"',
            'header = "Content-Type: application/json"',
            f'data-binary = "@{_curl_escape(str(request_path))}"',
            'silent',
            'show-error',
            'fail-with-body',
        ])
        completed = subprocess.run(
            [curl_path, "--config", "-"],
            input=config.encode("utf-8"),
            capture_output=True,
            timeout=90,
            check=False,
        )
    stdout = _decode_output(completed.stdout, "utf-8")
    stderr = _decode_output(completed.stderr, locale.getpreferredencoding(False))
    if completed.returncode:
        raise RuntimeError(f"curl API request failed ({completed.returncode}): {stderr[:300]}")
    response = json.loads(stdout)
    try:
        return response["choices"][0]["message"]["content"].strip()
    except (KeyError, IndexError, TypeError, AttributeError) as exc:
        error = response.get("error") if isinstance(response, dict) else None
        raise ValueError(f"unexpected API response: {str(error or response)[:300]}") from exc


def _curl_evaluator(args) -> tuple[Evaluator, str]:
    env = _load_env_file(args.env_file)
    api_key = env.get("DEEPSEEK_API_KEY", "")
    base_url = env.get("DEEPSEEK_BASE_URL", "https://api.deepseek.com")
    model = env.get("DEEPSEEK_MODEL", "deepseek-chat")
    if not api_key or api_key.startswith("your-"):
        raise ValueError("DEEPSEEK_API_KEY is not configured")
    if not Path(args.curl_path).is_file():
        raise ValueError(f"curl executable not found: {args.curl_path}")

    async def evaluate(case: dict) -> dict:
        messages = build_evaluation_messages(
            question=case["question"],
            answer=case["answer"],
            reference_answer=case["reference_answer"],
            key_points=case["key_points"],
            category=case["category"],
        )
        last_error = None
        for attempt in range(2):
            raw = await asyncio.to_thread(
                _curl_chat,
                curl_path=args.curl_path,
                base_url=base_url,
                api_key=api_key,
                model=model,
                messages=messages,
            )
            try:
                return finalize_evaluation(_validate_draft(_extract_json(raw)))
            except (ValueError, TypeError) as exc:
                last_error = exc
                if attempt == 0:
                    messages.extend([
                        {"role": "assistant", "content": raw},
                        {
                            "role": "user",
                            "content": f"上一次输出未通过校验：{str(exc)[:800]}。请只返回修复后的 JSON，不要解释。",
                        },
                    ])
        raise ValueError(f"AI structured output validation failed: {last_error}")

    return evaluate, model


def _sdk_evaluator() -> tuple[Evaluator, str]:
    from app.core.config import settings
    from app.services.client.ai_service import AIService

    async def evaluate(case: dict) -> dict:
        return await AIService.evaluate_answer(
            question=case["question"],
            answer=case["answer"],
            resume_context={},
            chat_history=[],
            reference_answer=case["reference_answer"],
            key_points=case["key_points"],
            category=case["category"],
        )

    return evaluate, settings.DEEPSEEK_MODEL


async def _evaluate_once(
    case: dict,
    run_index: int,
    semaphore: asyncio.Semaphore,
    evaluator: Evaluator,
) -> dict:
    started = time.perf_counter()
    async with semaphore:
        try:
            result = await evaluator(case)
            return {
                "run_index": run_index,
                "latency_ms": round((time.perf_counter() - started) * 1000, 1),
                "score": result["score"],
                "dimensions": result["dimensions"],
                "confidence": result["confidence"],
                "feedback": result["feedback"],
                "covered_key_points": result["covered_key_points"],
                "missing_key_points": result["missing_key_points"],
                "evidence": result["evidence"],
            }
        except Exception as exc:
            return {
                "run_index": run_index,
                "latency_ms": round((time.perf_counter() - started) * 1000, 1),
                "error": f"{type(exc).__name__}: {str(exc)[:500]}",
            }


async def run_benchmark(
    dataset: dict,
    repeats: int,
    concurrency: int,
    evaluator: Evaluator,
) -> dict:
    if repeats < 1:
        raise ValueError("repeats must be at least 1")
    if not 1 <= concurrency <= 10:
        raise ValueError("concurrency must be between 1 and 10")
    semaphore = asyncio.Semaphore(concurrency)
    task_specs = [
        (case["id"], _evaluate_once(case, run_index, semaphore, evaluator))
        for case in dataset["cases"]
        for run_index in range(1, repeats + 1)
    ]
    completed = await asyncio.gather(*(task for _, task in task_specs))
    raw_results: dict[str, list[dict]] = {case["id"]: [] for case in dataset["cases"]}
    for (case_id, _), result in zip(task_specs, completed):
        raw_results[case_id].append(result)
    report = aggregate_benchmark_results(dataset, raw_results)
    report.update({
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "rubric_version": RUBRIC_VERSION,
        "prompt_version": PROMPT_VERSION,
        "repeats": repeats,
        "concurrency": concurrency,
    })
    return report


def _output_path(args) -> Path:
    if args.output:
        return Path(args.output)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    return DEFAULT_RESULTS_DIR / f"answer_scoring_real_{stamp}.json"


def main():
    args = parse_args()
    dataset = load_benchmark_dataset(args.dataset)
    if args.limit > 0:
        dataset = {**dataset, "cases": dataset["cases"][:args.limit]}
    if args.validate_dataset:
        print(f"dataset={dataset['version']} cases={len(dataset['cases'])}")
        return

    evaluator, model = _curl_evaluator(args) if args.transport == "curl" else _sdk_evaluator()
    report = asyncio.run(run_benchmark(dataset, args.repeats, args.concurrency, evaluator))
    report["model"] = model
    report["transport"] = args.transport
    markdown = benchmark_markdown(report)
    print(markdown)
    output = _output_path(args)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    output.with_suffix(".md").write_text(markdown, encoding="utf-8")
    print(f"JSON: {output}")
    print(f"Markdown: {output.with_suffix('.md')}")
    if args.enforce and not report["passed"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
