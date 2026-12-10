"""장부: 코치가 기억하는 것 (개념별 이력 · 설명 기록 · 상태 · 알림 횟수 · 처리한 사건 · 미뤄 둔 묶음)."""

import copy
import json
from datetime import date, datetime
from pathlib import Path

MISS = {"반", "틀림", "모름"}
RESOLVED = {"스스로 답함", "끝"}


def load_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def save_json(path: Path, data: dict) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def event_day(event: dict) -> str:
    return datetime.fromisoformat(event["at"]).date().isoformat()


class Ledger:
    def __init__(self, data: dict):
        self.data = copy.deepcopy(data)
        self.data.setdefault("processed_events", [])
        self.data.setdefault("daily", {})
        self.data.setdefault("bundle", [])
        self.data.setdefault("other_items", [])
        self.data.setdefault("signals", [])

    # ---- 읽기 ----
    def concept(self, cid: str) -> dict | None:
        return next((c for c in self.data["concepts"] if c["id"] == cid), None)

    def is_processed(self, event_id: str) -> bool:
        return event_id in self.data["processed_events"]

    def questions_today(self, day: str) -> int:
        return self.data["daily"].get(day, {}).get("questions", 0)

    def bundle_ids(self) -> list[str]:
        return [b["concept_id"] for b in self.data["bundle"]]

    def open_concepts(self) -> list[dict]:
        """아직 해결되지 않은 개념 (모름·설명함)."""
        return [c for c in self.data["concepts"] if c["status"] not in RESOLVED]

    @staticmethod
    def miss_count(concept: dict) -> int:
        """놓친 퀴즈 수. 한 퀴즈에서 여러 문항을 놓쳐도 한 번으로 센다."""
        return len({h["quiz"] for h in concept["history"] if h["result"] in MISS})

    # ---- 쓰기 ----
    def mark_processed(self, event_id: str) -> None:
        if event_id not in self.data["processed_events"]:
            self.data["processed_events"].append(event_id)

    def add_quiz_item(self, event: dict, item: dict) -> dict | None:
        """퀴즈 문항 하나를 이력에 더한다. 장부에 없는 개념이면 따로 적어 둔다."""
        day = event_day(event)
        cid = item.get("concept_id")
        concept = self.concept(cid) if cid else None
        if concept is None:
            self.data["other_items"].append({
                "date": day, "quiz": event["event_id"],
                "concept_name": item.get("concept_name"), "format": item["format"], "result": item["result"],
            })
            return None
        entry = {"date": day, "quiz": event["event_id"], "format": item["format"], "result": item["result"]}
        if item.get("note"):
            entry["note"] = item["note"]
        same_quiz_miss = any(h["quiz"] == event["event_id"] and h["result"] in MISS for h in concept["history"])
        if item["result"] in MISS and same_quiz_miss:
            entry["note"] = (entry.get("note", "") + " · 같은 퀴즈에서 또 놓침").lstrip(" ·")
        elif item["result"] in MISS and self.miss_count(concept) >= 1:
            entry["note"] = (entry.get("note", "") + " · 다시 놓침").lstrip(" ·")
            # 새로 놓쳤다는 증거가 생겼으니 알림 횟수를 다시 센다
            concept["mentions_before_reset"] = concept["mentions"]
            concept["mentions"] = 0
        concept["history"].append(entry)
        return concept

    def count_question(self, day: str) -> None:
        self.data["daily"].setdefault(day, {}).setdefault("questions", 0)
        self.data["daily"][day]["questions"] += 1

    def record_explanation(self, cid: str, day: str, style: str) -> None:
        c = self.concept(cid)
        c["explanations"].append({"date": day, "style": style, "by": "코치"})
        c["mentions"] += 1

    def add_to_bundle(self, cid: str, day: str, reason: str) -> None:
        if cid not in self.bundle_ids():
            self.data["bundle"].append({"concept_id": cid, "since": day, "reason": reason})

    def remove_from_bundle(self, cid: str) -> None:
        self.data["bundle"] = [b for b in self.data["bundle"] if b["concept_id"] != cid]

    def record_approval(self, cid: str, day: str, action: str, decision: str, reason: str | None) -> None:
        c = self.concept(cid)
        c.setdefault("approvals", []).append(
            {"date": day, "action": action, "decision": decision, "reason": reason}
        )

    def add_signal(self, day: str, event_id: str, text: str, concept_id: str | None) -> None:
        self.data["signals"].append({"date": day, "event": event_id, "text": text, "concept_id": concept_id})


def days_off(last_study: str, today: str) -> int:
    """마지막 공부 다음 날부터 오늘 전날까지 쉰 날 수."""
    return max((date.fromisoformat(today) - date.fromisoformat(last_study)).days - 1, 0)
