"""Convert a linked PDF table of contents into question-bank import JSON."""

from __future__ import annotations

import argparse
import json
import logging
import re
import unicodedata
import warnings
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pdfplumber
from pypdf import PdfReader


logging.getLogger("pdfminer").setLevel(logging.ERROR)


ALLOWED_CATEGORIES = {"technical", "behavioral", "system_design", "project"}
ALLOWED_DIFFICULTIES = {"easy", "medium", "hard"}

RADICAL_TRANSLATION = str.maketrans({
    "⻓": "长",
    "⻚": "页",
    "⻅": "见",
    "⻢": "马",
    "⻉": "贝",
    "⻔": "门",
    "⻛": "风",
    "⻆": "角",
    "⺟": "母",
    "⻋": "车",
    "⻄": "西",
    "⻣": "骨",
    "⻰": "龙",
    "⻜": "飞",
})

TITLE_FIXES = {
    "/doc-266262708": "多线程交替打印0-100",
    "/doc-266262778": "Redis 6.0 为什么引入多线程",
    "/doc-266262539": "1 亿个数据取出最大前 100 个",
    "/doc-266262583": "喊数抢30的必胜策略",
    "/doc-268091316": "[你和公司] 平时如何使用 AI",
    "/doc-266262463": "AI 项目介绍",
}

SKIP_TITLES = {
    "文档说明",
    "面试&校招/实习&简历经验",
    "算法短时间突击攻略",
    "刷题策略/建议 & 面试流程",
    "分类练习",
    "高频合集",
    "秋招笔试题参考",
    "问题自查表:模拟面试问题",
    "PDF获取下载",
    "算法笔记推荐",
    "AI 项目介绍",
    "知识库入口",
}

BACKEND_SHARED_POSITIONS = [
    "python_backend",
    "fullstack",
    "ai_application",
]
GENERAL_POSITIONS = [
    "python_backend",
    "vue_frontend",
    "fullstack",
    "ai_application",
]

SPLIT_PLANS = {
    "请说明 Java 集合体系及常用实现。": [
        (None, "Java 集合体系如何分类，ArrayList 与 CopyOnWriteArrayList 的原理是什么？"),
        ("HashMap", "请说明 HashMap 的数据结构、put 流程和扩容机制。"),
        ("ConcurrentHashMap的实现原理", "ConcurrentHashMap 在 JDK 7 和 JDK 8 中分别如何保证线程安全？"),
    ],
    "请说明 JUC 中的 线程池。": [
        ("使用线程池的好处", "使用 Java 线程池有哪些好处？"),
        ("线程池的七个参数", "Java 线程池的七个核心参数分别是什么？"),
        ("线程池提交任务的流程", "Java 线程池提交和处理任务的流程是什么？"),
        ("一、运行时状态指标", "监控线程池时应关注哪些运行时状态指标？"),
        ("二、任务处理效率指标", "如何通过任务处理效率指标评估线程池？"),
        ("三、资源占用指标", "监控线程池时应关注哪些资源占用指标？"),
    ],
    "请说明 JUC 中的 JMM。": [
        ("背景知识", "MESI 缓存一致性协议与 JMM 有什么关系？"),
        ("定义", "什么是 Java 内存模型 JMM？"),
        ("核心概念", "JMM 中的主内存和工作内存如何协作？"),
        ("原子性", "JMM 如何保证原子性？"),
        ("可见性", "JMM 中的可见性问题是什么，如何解决？"),
        ("有序性", "JMM 中的有序性和指令重排如何影响并发安全？"),
    ],
    "请说明 MySQL 中的 SQL 优化最佳实践。": [
        ("慢SQL定位与分析与优化", "如何定位、分析和优化慢 SQL？"),
        ("索引优化", "MySQL 索引优化有哪些最佳实践？"),
        ("SQL 语句优化", "SQL 语句层面有哪些常用优化方法？"),
        ("表结构优化", "MySQL 表结构设计如何优化？"),
        ("业务优化", "如何通过业务设计优化数据库访问？"),
        ("架构优化", "数据库架构层面有哪些优化手段？"),
    ],
    "请说明 Redis 高可用。": [
        ("Redis 主从(非重点)", "Redis 主从架构如何工作，适用什么场景？"),
        ("Redis 哨兵(非重点)", "Redis Sentinel 如何实现监控和自动故障转移？"),
        ("Redis Cluster (重点)", "Redis Cluster 的分片、故障恢复和请求路由机制是什么？"),
        ("Codis Proxy", "Codis Proxy 在 Redis 集群中承担什么职责？"),
        ("Codis Dashboard", "Codis Dashboard 如何管理 Redis 集群？"),
    ],
    "请说明 Kafka 核心概念。": [
        ("体系结构", "Kafka 的体系结构由哪些核心组件组成？"),
        ("Broker", "Kafka Broker 的作用和特点是什么？"),
        ("Zookeeper", "ZooKeeper 在 Kafka 中承担什么职责？"),
        ("Topic", "Kafka Topic 的含义和作用是什么？"),
        ("Partition", "Kafka Partition 的存储、副本和分区机制是什么？"),
        ("Offset", "Kafka Offset 如何标识和管理消息消费位置？"),
    ],
    "请说明 计算机网络 中的 Http & Https。": [
        ("Http1.0 与 Http1.1 比较", "HTTP/1.0 与 HTTP/1.1 有哪些核心区别？"),
        ("Http1.1 与 Http2.0 比较", "HTTP/1.1 与 HTTP/2.0 有哪些核心区别？"),
        ("Http2.0 与 Http 3.0 比较", "HTTP/2.0 与 HTTP/3.0 有哪些核心区别？"),
        ("Quic 协议", "QUIC 协议的核心特性是什么？"),
        ("Https", "HTTPS 的加密和握手过程是什么？"),
    ],
    "请说明 系统设计场景 中的 Redis缓存与MySQL数据一致性。": [
        (None, "更新 MySQL 后同步删除 Redis 缓存如何保证最终一致性？"),
        ("消息队列重试", "如何通过消息队列重试删除失败的 Redis 缓存？"),
        ("订阅BinLog + 消息队列重试", "如何通过订阅 BinLog 和消息队列保证缓存一致性？"),
        ("延迟双删", "Redis 延迟双删策略的原理和风险是什么？"),
        ("总结", "Redis 与 MySQL 数据一致性方案应如何选型？"),
    ],
}


@dataclass
class Section:
    destination: str
    title: str
    start_page: int
    end_page: int = 0
    answer: str = ""
    headings: list[str] | None = None


def normalize_text(value: str) -> str:
    value = unicodedata.normalize("NFKC", value or "")
    value = value.translate(RADICAL_TRANSLATION).replace("\x00", "")
    value = re.sub(r"\bAl\b", "AI", value)
    value = value.replace("l/O", "I/O").replace("//O", "I/O")
    value = value.replace("&&", "与")
    value = re.sub(r"[ \t]+", " ", value)
    return value.strip()


def compact(value: str) -> str:
    return re.sub(r"\s+", "", normalize_text(value))


def extract_sections(pdf_path: Path, toc_pages: int) -> list[Section]:
    reader = PdfReader(str(pdf_path))
    destinations = {
        name: reader.get_destination_page_number(destination) + 1
        for name, destination in reader.named_destinations.items()
    }
    sections: list[Section] = []

    with warnings.catch_warnings():
        warnings.filterwarnings("ignore", message="Could not get FontBBox.*")
        with pdfplumber.open(str(pdf_path)) as pdf:
            for toc_page_number in range(1, min(toc_pages, len(pdf.pages)) + 1):
                pypdf_page = reader.pages[toc_page_number - 1]
                plumber_page = pdf.pages[toc_page_number - 1]
                for annotation_ref in pypdf_page.get("/Annots") or []:
                    annotation = annotation_ref.get_object()
                    destination = str(annotation.get("/Dest") or "")
                    if destination not in destinations or "/Rect" not in annotation:
                        continue
                    x0, y0, x1, y1 = [float(value) for value in annotation["/Rect"]]
                    bbox = (x0, float(plumber_page.height) - y1, x1, float(plumber_page.height) - y0)
                    title = plumber_page.crop(bbox).extract_text(x_tolerance=2, y_tolerance=2) or ""
                    title = TITLE_FIXES.get(destination, normalize_text(title))
                    sections.append(Section(destination, title, destinations[destination]))

            if not sections:
                raise ValueError("未从 PDF 目录页识别到内部链接")

            for index, section in enumerate(sections):
                section.end_page = (
                    sections[index + 1].start_page - 1
                    if index + 1 < len(sections)
                    else len(pdf.pages)
                )
                answer_parts: list[str] = []
                heading_candidates: list[str] = []

                for page_number in range(section.start_page, section.end_page + 1):
                    page = pdf.pages[page_number - 1]
                    page_text = normalize_text(page.extract_text(x_tolerance=2, y_tolerance=3) or "")
                    lines = [
                        line.strip()
                        for line in page_text.splitlines()
                        if line.strip() and line.strip() != str(page_number)
                    ]
                    if page_number == section.start_page:
                        title_key = compact(section.title)
                        for line_index, line in enumerate(lines[:8]):
                            line_key = compact(line)
                            if line_key and (
                                line_key.startswith(title_key)
                                or title_key.startswith(line_key)
                            ):
                                lines.pop(line_index)
                                break
                    answer_parts.append("\n".join(lines))

                    try:
                        text_lines = page.extract_text_lines(
                            x_tolerance=2,
                            y_tolerance=3,
                            return_chars=True,
                        )
                    except AttributeError:
                        text_lines = []
                    for text_line in text_lines:
                        chars = text_line.get("chars") or []
                        if not chars or max(float(char.get("size", 0)) for char in chars) < 14:
                            continue
                        candidate = normalize_text(text_line.get("text") or "")
                        candidate = re.sub(r"^\d+[.、]\s*", "", candidate).strip("：: ")
                        if (
                            2 <= len(candidate) <= 36
                            and compact(candidate) != compact(section.title)
                            and not candidate.isdigit()
                            and not re.search(r"[,，。！？?;；]", candidate)
                        ):
                            heading_candidates.append(candidate)

                section.answer = "\n".join(part for part in answer_parts if part).strip()
                section.headings = unique(heading_candidates)[:6]

    return sections


def unique(values: list[str]) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for value in values:
        key = compact(value)
        if key and key not in seen:
            seen.add(key)
            result.append(value)
    return result


def topic_for_page(page: int) -> str:
    ranges = [
        (12, 39, "JavaSE"),
        (40, 77, "JUC"),
        (78, 106, "JVM"),
        (107, 144, "MySQL"),
        (145, 179, "Redis"),
        (180, 199, "Kafka"),
        (200, 223, "Spring"),
        (224, 250, "计算机网络"),
        (251, 263, "操作系统"),
        (264, 277, "分布式与故障排查"),
        (278, 309, "系统设计场景"),
        (310, 316, "数据结构与算法"),
        (317, 328, "设计模式"),
        (329, 339, "分库分表"),
        (340, 377, "算法与智力题"),
        (378, 411, "AI 与大模型"),
    ]
    for start, end, topic in ranges:
        if start <= page <= end:
            return topic
    return "其他"


def metadata_for(section: Section) -> dict[str, Any]:
    page = section.start_page
    topic = topic_for_page(page)

    if 264 <= page <= 309 or 329 <= page <= 339:
        category = "system_design"
    elif section.title.startswith("[你和公司]"):
        category = "project"
    else:
        category = "technical"

    extension_ranges = (
        (26, 39),
        (73, 77),
        (98, 106),
        (132, 144),
        (170, 179),
        (195, 199),
        (214, 223),
        (244, 250),
        (261, 263),
    )
    easy_terms = {
        "反射", "线程", "数据类型", "HTTP 状态码", "Linux 常用命令",
        "Spring 常见注解", "Spring Bean 的作用域", "Agent 概念",
    }
    hard_terms = (
        "调优", "高可用", "一致性", "分布式", "排查", "如何设计",
        "秒杀", "分库分表", "底层", "原理与实践优化",
    )
    if section.title in easy_terms:
        difficulty = "easy"
    elif any(start <= page <= end for start, end in extension_ranges):
        difficulty = "hard"
    elif category == "system_design" or any(term in section.title for term in hard_terms):
        difficulty = "hard"
    else:
        difficulty = "medium"

    java_specific = page <= 106 or 200 <= page <= 223
    ai_shared = 378 <= page <= 411
    general = 310 <= page <= 377
    if java_specific:
        scope, domain_tag, compatible = "position_specific", "backend", []
    elif ai_shared:
        scope, domain_tag, compatible = "domain_shared", "ai", ["ai_application"]
    elif general:
        scope, domain_tag, compatible = "general", "general", GENERAL_POSITIONS
    else:
        scope, domain_tag, compatible = "domain_shared", "backend", BACKEND_SHARED_POSITIONS

    applicable_positions = [{"position_tag": "java_backend", "applicability": "primary"}]
    applicable_positions.extend(
        {"position_tag": position, "applicability": "compatible"}
        for position in compatible
        if position != "java_backend"
    )
    return {
        "topic": topic,
        "category": category,
        "difficulty": difficulty,
        "scope": scope,
        "domain_tag": domain_tag,
        "applicable_positions": applicable_positions,
    }


def build_question(title: str, topic: str) -> str:
    overrides = {
        "集合": "请说明 Java 集合体系及常用实现。",
        "线程": "请说明 Java 线程的状态、创建方式和应用场景。",
        "事务": "请解释 MySQL 事务及其 ACID 特性。",
        "数据类型": "请介绍 Redis 的常用数据类型及使用场景。",
        "持久化": "请说明 Redis 的持久化机制。",
        "消息不丢失": "Kafka 如何保证消息不丢失？",
        "消息不重复消费": "Kafka 如何避免消息重复消费？",
        "消息顺序消费": "Kafka 如何保证消息顺序消费？",
        "消息堆积": "Kafka 消息堆积如何排查和处理？",
        "内存管理": "请说明操作系统的内存管理机制。",
        "概念": "请介绍分库分表的核心概念。",
    }
    if title in overrides:
        return overrides[title]

    question_markers = (
        "为什么", "如何", "怎么", "什么", "是否", "吗", "区别", "原理",
        "流程", "机制", "问题", "策略", "排查思路", "必胜策略",
    )
    if any(marker in title for marker in question_markers):
        return title.rstrip("。？?") + "？"

    qualified = title
    if topic not in {"数据结构与算法", "设计模式", "算法与智力题"}:
        topic_keyword = topic.split("与", 1)[0].strip()
        if topic_keyword and topic_keyword.lower() not in title.lower():
            qualified = f"{topic} 中的 {title}"
    return f"请说明 {qualified}。"


def build_key_points(section: Section) -> list[str]:
    points = unique(section.headings or [])
    return points[:6] or [section.title]


def build_tags(section: Section, topic: str) -> list[str]:
    candidates = [topic, "Java后端"]
    keywords = [
        "Java", "JUC", "JVM", "MySQL", "Redis", "Kafka", "Spring", "HTTP", "HTTPS", "TCP",
        "Linux", "CAP", "BASE", "RPC", "QPS", "SQL", "IO", "AI", "Agent", "MCP", "RAG",
        "算法", "设计模式", "分库分表", "并发", "缓存", "事务",
    ]
    searchable = f"{section.title} {section.answer[:800]}".lower()
    for keyword in keywords:
        if keyword.isascii():
            if re.search(
                rf"(?<![A-Za-z0-9]){re.escape(keyword.lower())}(?![A-Za-z0-9])",
                searchable,
            ):
                candidates.append(keyword)
        elif keyword.lower() in searchable:
            candidates.append(keyword)
    return unique(candidates)[:8]


def build_items(sections: list[Section]) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for section in sections:
        if section.title in SKIP_TITLES or len(section.answer) < 100:
            continue
        metadata = metadata_for(section)
        items.append({
            "category": metadata["category"],
            "position_tag": "java_backend",
            "difficulty": metadata["difficulty"],
            "question": build_question(section.title, metadata["topic"]),
            "reference_answer": section.answer,
            "key_points": build_key_points(section),
            "tags": build_tags(section, metadata["topic"]),
            "source": "imported",
            "scope": metadata["scope"],
            "primary_position_tag": "java_backend",
            "domain_tag": metadata["domain_tag"],
            "review_status": "pending",
            "applicable_positions": metadata["applicable_positions"],
        })
    return items


def split_compound_items(items: list[dict[str, Any]], target_count: int | None) -> list[dict[str, Any]]:
    if target_count is None or target_count == len(items):
        return items
    if target_count != 200:
        raise ValueError("当前拆题规则仅支持生成 200 题")

    expanded: list[dict[str, Any]] = []
    split_count = 0
    for item in items:
        plan = SPLIT_PLANS.get(item["question"])
        if not plan:
            expanded.append(item)
            continue

        lines = item["reference_answer"].splitlines()
        positions: list[int] = []
        cursor = 0
        for heading, _question in plan:
            if heading is None:
                positions.append(0)
                continue
            heading_key = compact(heading)
            found = next(
                (
                    index
                    for index in range(cursor, len(lines))
                    if compact(lines[index]) == heading_key
                ),
                None,
            )
            if found is None:
                raise ValueError(f"拆题标题未找到: {item['question']} / {heading}")
            positions.append(found)
            cursor = found + 1

        for index, ((heading, question), start) in enumerate(zip(plan, positions)):
            end = positions[index + 1] if index + 1 < len(positions) else len(lines)
            answer = "\n".join(lines[start:end]).strip()
            if len(answer) < 80:
                raise ValueError(f"拆题后答案过短: {question} ({len(answer)})")
            child = dict(item)
            child["question"] = question
            child["reference_answer"] = answer
            child["key_points"] = [heading] if heading else item["key_points"][:3]
            child["tags"] = unique([
                *item["tags"],
                *([heading] if heading and len(heading) <= 24 else []),
            ])[:8]
            expanded.append(child)
        split_count += 1

    if len(expanded) != target_count:
        raise ValueError(
            f"拆题后数量不符合目标: {len(expanded)} != {target_count}; "
            f"已拆分复合题 {split_count} 道"
        )
    return expanded


def validate(items: list[dict[str, Any]]) -> None:
    if not 1 <= len(items) <= 500:
        raise ValueError(f"题目数量不在 1..500 范围内: {len(items)}")
    questions: set[str] = set()
    for index, item in enumerate(items):
        if item["category"] not in ALLOWED_CATEGORIES:
            raise ValueError(f"第 {index} 题 category 不合法")
        if item["difficulty"] not in ALLOWED_DIFFICULTIES:
            raise ValueError(f"第 {index} 题 difficulty 不合法")
        question = item["question"].strip()
        if not question or question in questions:
            raise ValueError(f"第 {index} 题为空或重复: {question}")
        questions.add(question)
        serialized = json.dumps(item, ensure_ascii=False)
        if "\x00" in serialized or re.search(r"[\u2e80-\u2fff]", serialized):
            raise ValueError(f"第 {index} 题仍包含 PDF 异常字形: {question}")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("input_pdf", type=Path)
    parser.add_argument("output_json", type=Path)
    parser.add_argument("--toc-pages", type=int, default=7)
    parser.add_argument("--target-count", type=int)
    args = parser.parse_args()

    sections = extract_sections(args.input_pdf, args.toc_pages)
    items = split_compound_items(build_items(sections), args.target_count)
    validate(items)
    args.output_json.parent.mkdir(parents=True, exist_ok=True)
    args.output_json.write_text(
        json.dumps(items, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    counts: dict[str, int] = {}
    for item in items:
        key = f"{item['category']}/{item['difficulty']}"
        counts[key] = counts.get(key, 0) + 1
    print(json.dumps({
        "sections_found": len(sections),
        "items_written": len(items),
        "output": str(args.output_json),
        "counts": counts,
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
