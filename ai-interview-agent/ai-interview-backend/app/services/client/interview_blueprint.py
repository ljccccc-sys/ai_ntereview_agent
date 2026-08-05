from collections import Counter
from dataclasses import dataclass

from app.utils.text_normalizer import normalize_text


CATEGORY_ALIASES = {
    "technical": "technical",
    "coding": "technical",
    "project": "project",
    "system_design": "system_design",
    "system-design": "system_design",
    "system design": "system_design",
    "behavioral": "behavioral",
    "behavioural": "behavioral",
    "self-intro": "behavioral",
    "self_intro": "behavioral",
}

CATEGORY_PRESETS = {
    1: ["technical"],
    2: ["technical", "technical"],
    3: ["behavioral", "project", "technical"],
    4: ["behavioral", "project", "technical", "technical"],
    5: ["behavioral", "project", "technical", "technical", "system_design"],
    6: ["behavioral", "project", "technical", "technical", "technical", "system_design"],
    7: ["behavioral", "project", "project", "technical", "technical", "technical", "system_design"],
    8: ["behavioral", "project", "project", "technical", "technical", "technical", "technical", "system_design"],
    9: ["behavioral", "project", "project", "technical", "technical", "technical", "technical", "system_design", "system_design"],
    10: ["behavioral", "behavioral", "project", "project", "technical", "technical", "technical", "technical", "system_design", "system_design"],
}


def normalize_category(category: str | None) -> str:
    value = (category or "").strip().lower().replace("/", "-")
    return CATEGORY_ALIASES.get(value, value.replace("-", "_"))


@dataclass(frozen=True)
class BlueprintSlot:
    category: str
    difficulty: str


class InterviewBlueprint:
    def __init__(self, slots: list[BlueprintSlot]):
        self.slots = slots

    @classmethod
    def build(cls, total_questions: int, difficulty: str) -> "InterviewBlueprint":
        if total_questions not in CATEGORY_PRESETS:
            raise ValueError("total_questions must be between 1 and 10")
        categories = CATEGORY_PRESETS[total_questions]
        if difficulty == "easy":
            difficulties = ["easy" if index < max(1, total_questions * 2 // 3) else "medium" for index in range(total_questions)]
        elif difficulty == "hard":
            difficulties = ["medium" if index == 0 else "hard" for index in range(total_questions)]
        else:
            difficulties = ["medium"] * total_questions
            difficulties[0] = "easy"
            if total_questions >= 5:
                difficulties[-2] = "hard"
        return cls([
            BlueprintSlot(category=category, difficulty=difficulties[index])
            for index, category in enumerate(categories)
        ])

    @property
    def category_counts(self) -> dict[str, int]:
        return dict(Counter(slot.category for slot in self.slots))

    def as_dict(self) -> dict:
        return {
            "slots": [
                {"category": slot.category, "difficulty": slot.difficulty}
                for slot in self.slots
            ],
            "category_counts": self.category_counts,
        }

    @staticmethod
    def _difficulty_order(preferred: str) -> list[str]:
        return {
            "easy": ["easy", "medium", "hard"],
            "medium": ["medium", "easy", "hard"],
            "hard": ["hard", "medium", "easy"],
        }.get(preferred, ["medium", "easy", "hard"])

    def select_candidates(self, candidates: list[dict]) -> list[dict]:
        """Fill slots deterministically; unfilled slots are left for AI fallback."""
        selected: list[dict] = []
        used_ids: set[int] = set()
        used_texts: set[str] = set()

        for slot in self.slots:
            chosen = None
            for difficulty in self._difficulty_order(slot.difficulty):
                for candidate in candidates:
                    candidate_id = int(candidate["id"])
                    normalized = normalize_text(candidate.get("question") or "")
                    if candidate_id in used_ids or not normalized or normalized in used_texts:
                        continue
                    if normalize_category(candidate.get("category")) != slot.category:
                        continue
                    if (candidate.get("difficulty") or difficulty) != difficulty:
                        continue
                    chosen = dict(candidate)
                    chosen["category"] = slot.category
                    chosen["blueprint_difficulty"] = slot.difficulty
                    break
                if chosen:
                    break
            if chosen:
                selected.append(chosen)
                used_ids.add(int(chosen["id"]))
                used_texts.add(normalize_text(chosen["question"]))
        return selected

    def validate_questions(self, questions) -> None:
        items = questions.questions if hasattr(questions, "questions") else questions
        counts = Counter(normalize_category(
            item.category if hasattr(item, "category") else item.get("category")
        ) for item in items)
        expected = self.category_counts
        if counts != Counter(expected):
            raise ValueError(f"question categories must match blueprint: expected {expected}, got {dict(counts)}")

    @staticmethod
    def normalize_questions(questions: list[dict]) -> list[dict]:
        result = []
        for index, question in enumerate(questions):
            item = dict(question)
            item["index"] = index
            item["category"] = normalize_category(item.get("category"))
            result.append(item)
        return result
