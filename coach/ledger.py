"""장부: 코치가 기억하는 것 (개념별 이력 · 설명 기록 · 상태 · 알림 횟수 · 처리한 사건 · 미뤄 둔 묶음)."""

import copy
import json
import os
import re
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

MISS = {"반", "틀림", "모름"}
# 결과의 무게: 모름(답을 떠올리지 못함) > 틀림(잘못 알고 있음) > 반(일부만 앎) — 학습자 기록에서 '모름'이 가장 약한 상태
MISS_WEIGHT = {"모름": 3, "틀림": 2, "반": 1}
RESOLVED = {"스스로 답함", "끝"}


def load_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def save_json(path: Path, data: dict) -> None:
    write_atomic(path, json.dumps(data, ensure_ascii=False, indent=2).encode("utf-8"))


def write_atomic(path: Path, data: bytes) -> None:
    """임시 파일에 다 쓴 뒤 한 번에 바꿔 끼운다 (읽는 쪽이 반쯤 쓴 파일을 보지 않게)."""
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    tmp.write_bytes(data)
    for i in range(50):  # 윈도에서는 다른 쪽이 잠깐 열어 두면 바꿔 끼우기가 실패할 수 있다
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            if i == 49:
                tmp.unlink(missing_ok=True)
                raise
            time.sleep(0.02)


def event_day(event: dict) -> str:
    return datetime.fromisoformat(event["at"]).date().isoformat()


def moment(text: str) -> datetime:
    """시각 글을 서로 비교할 수 있는 시각으로. 시간대가 안 적혀 있으면 한국 시각으로 본다."""
    t = datetime.fromisoformat(text)
    return t if t.tzinfo else t.replace(tzinfo=timezone(timedelta(hours=9)))


def is_later(a: dict, b: dict) -> bool:
    """이력 a가 b보다 나중인가. 시각이 둘 다 있으면 시각으로, 없으면 날짜로 본다 (같은 날이면 아니라고 봄)."""
    if a.get("quiz_at") and b.get("quiz_at"):
        return moment(a["quiz_at"]) > moment(b["quiz_at"])
    return a["date"] > b["date"]


class Ledger:
    def __init__(self, data: dict):
        self.data = copy.deepcopy(data)
        self.data.setdefault("processed_events", [])
        self.data.setdefault("daily", {})
        self.data.setdefault("bundle", [])
        self.data.setdefault("other_items", [])
        self.data.setdefault("signals", [])
        self.data.setdefault("quizzes", {})  # 퀴즈마다 지금 쓰는 판과 지금까지 본 판 (quiz_log.py)
        self.data.setdefault("quiz_alias", {})  # 정정·중복으로 온 사건 번호 → 원래 퀴즈 번호
        self.data.setdefault("corrected", [])  # 정정되어 이력에서 뺀, 고치기 전 값
        self.data.setdefault("answers", [])  # 카드에 낸 답과 채점 (answers.py)
        self.data.setdefault("card_next", {})  # 카드 뒤에 고른 것: 더 쉬운 말로 / 다른 예로 / 넘어가기
        self.data.setdefault("cards", [])  # 퀴즈 때문에 나간 카드와 그 근거 퀴즈 (정정이 오면 거두려고)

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

    def last_miss(self, cid: str) -> tuple[int, str]:
        """마지막으로 놓친 결과의 (무게, 날짜). 놓친 적이 없으면 가장 가볍게."""
        misses = [h for h in self.concept(cid)["history"] if h["result"] in MISS]
        return (MISS_WEIGHT[misses[-1]["result"]], misses[-1]["date"]) if misses else (0, "")

    # ---- 쓰기 ----
    def mark_processed(self, event_id: str) -> None:
        if event_id not in self.data["processed_events"]:
            self.data["processed_events"].append(event_id)

    def add_quiz_item(self, event: dict, item: dict, quiz: str | None = None, when: dict | None = None,
                      reset: bool = True) -> dict | None:
        """퀴즈 문항 하나를 이력에 날짜 순서대로 더한다. 장부에 없는 개념이면 따로 적어 둔다.
        정정이면 quiz(원래 퀴즈 번호)·when(원래 푼 날짜와 시각)을 받아 그 자리에 넣는다."""
        quiz = quiz or event["event_id"]
        when = when or {"date": event_day(event), "quiz_at": event["at"]}
        cid = item.get("concept_id")
        concept = self.concept(cid) if cid else None
        if concept is None:
            self.data["other_items"].append({
                "date": when["date"], "quiz": quiz, "no": item.get("no"),
                "concept_name": item.get("concept_name"), "format": item["format"], "result": item["result"],
            })
            return None
        entry = {"date": when["date"], "quiz": quiz, "quiz_at": when["quiz_at"], "no": item.get("no"),
                 "format": item["format"], "result": item["result"]}
        newer = [h for h in concept["history"] if is_later(h, entry)]
        if item.get("note"):
            entry["note"] = item["note"]
        same_quiz_miss = any(h["quiz"] == quiz and h["result"] in MISS for h in concept["history"])
        if item["result"] in MISS and same_quiz_miss:
            entry["note"] = (entry.get("note", "") + " · 같은 퀴즈에서 또 놓침").lstrip(" ·")
        elif item["result"] in MISS and self.miss_count(concept) >= 1:
            entry["note"] = (entry.get("note", "") + " · 다시 놓침").lstrip(" ·")
            if reset and not newer:  # 새로 놓쳤다는 증거가 생겼으니 알림 횟수를 다시 센다 (늦게 온 옛 결과는 아님)
                concept["mentions_before_reset"] = concept["mentions"]
                concept["mentions_reset_by"] = quiz
                concept["mentions"] = 0
        if item["result"] in MISS and not newer:  # 또 놓침 → 카드를 맞혀서 잡아 둔 다시 확인은 없던 일로
            for key in ("recheck_on", "recheck_card", "confirmed_on", "solved_on"):
                concept.pop(key, None)
        concept["history"].insert(len(concept["history"]) - len(newer), entry)
        return concept

    def has_newer_result(self, cid: str, quiz: str) -> bool:
        """이 퀴즈보다 나중에 본 퀴즈에서 이 개념의 결과가 이미 있는가."""
        history = self.concept(cid)["history"]
        mine = [h for h in history if h["quiz"] == quiz]
        return bool(mine) and any(h["quiz"] != quiz and is_later(h, mine[0]) for h in history)

    def count_question(self, day: str) -> None:
        self.data["daily"].setdefault(day, {}).setdefault("questions", 0)
        self.data["daily"][day]["questions"] += 1

    def record_explanation(self, cid: str, day: str, style: str, about: str | None = None,
                           card: str | None = None, asked: bool = False) -> None:
        """about = 그날 카드가 다룬 이야기. 빠진 고리가 둘일 때 다음 카드가 남은 쪽을 고르게 한다.
        card = 그 카드 이름 (답이 돌아오면 이 설명이 통했는지 적는다). asked = 학습자가 부탁한 설명."""
        c = self.concept(cid)
        c["explanations"].append({"date": day, "style": style, "by": "코치", **({"about": about} if about else {}),
                                  **({"card": card} if card else {})})
        if not asked:  # 한도는 코치가 먼저 말을 거는 횟수다. 부탁받은 설명은 세지 않는다
            c["mentions"] += 1

    def add_to_bundle(self, cid: str, day: str, reason: str, quiz: str | None = None) -> None:
        if cid not in self.bundle_ids():
            self.data["bundle"].append({"concept_id": cid, "since": day, "reason": reason,
                                        **({"quiz": quiz} if quiz else {})})

    def remove_from_bundle(self, cid: str) -> None:
        self.data["bundle"] = [b for b in self.data["bundle"] if b["concept_id"] != cid]

    def record_approval(self, cid: str, day: str, action: str, decision: str, reason: str | None) -> None:
        c = self.concept(cid)
        c.setdefault("approvals", []).append(
            {"date": day, "action": action, "decision": decision, "reason": reason}
        )

    def add_signal(self, day: str, event_id: str, text: str, concept_id: str | None, at: str | None = None) -> None:
        self.data["signals"].append({"date": day, "at": at, "event": event_id, "text": text, "concept_id": concept_id})

    def signals_for(self, cid: str) -> list[dict]:
        return [s for s in self.data["signals"] if s.get("concept_id") == cid]

    def _keyword_concept(self, text: str) -> str | None:
        hits = [c for c in self.data["concepts"] if any(k.lower() in text.lower() for k in c.get("keywords", []))]
        return hits[0]["id"] if len(hits) == 1 else None

    def _answered_quiz(self, day: str, signal_at: str | None) -> str | None:
        """번호 붙은 답이 속한 퀴즈: 그날, 답을 보낸 시각과 같거나 뒤에 기록된 퀴즈 중 가장 이른 것.
        (아침 퀴즈가 이미 있어도, 오후에 보낸 답을 아침 퀴즈 문항에 붙이지 않으려고)"""
        quizzes = {h["quiz"]: h["quiz_at"] for c in self.data["concepts"] for h in c["history"]
                   if h["date"] == day and h.get("quiz_at")}
        if signal_at:
            t = moment(signal_at)
            quizzes = {q: qa for q, qa in quizzes.items() if moment(qa) >= t}
        return min(quizzes, key=lambda q: moment(quizzes[q])) if quizzes else None

    def attach_signals(self, day: str, from_quiz: str | None = None) -> list[tuple[str, str]]:
        """그날 아직 개념이 안 붙은 '헷갈림' 신호를 개념에 붙인다. 붙인 (개념, 방법) 목록을 돌려준다.

        1) 퀴즈 답처럼 "2. 모르겠습니다"로 시작하면 → 그 답이 속한 퀴즈의 2번 문항 개념
        2) 번호가 없거나, 번호가 있는데 방금 들어온 퀴즈(from_quiz)에도 맞는 문항이 없으면
           → 개념의 열쇠말(keywords)이 하나만 맞을 때 그 개념 (여럿이 맞으면 붙이지 않음)
        번호 붙은 글은 퀴즈가 아직 안 왔을 수 있어 열쇠말로 서둘러 붙이지 않는다.
        """
        attached = []
        for s in self.data["signals"]:
            if s.get("concept_id") or s["date"] != day:
                continue
            cid, how = None, None
            m = re.match(r"\s*(\d+)\s*[.)]", s["text"])
            if m:
                no, quiz = int(m.group(1)), self._answered_quiz(day, s.get("at"))
                if quiz:
                    hits = [c for c in self.data["concepts"]
                            if any(h["quiz"] == quiz and h.get("no") == no for h in c["history"])]
                    if len(hits) == 1:
                        cid, how = hits[0]["id"], f"그날 퀴즈 {no}번 답"
            if cid is None and (not m or from_quiz):
                cid = self._keyword_concept(s["text"])
                how = "열쇠말" if cid else None
            if cid:
                s["concept_id"], s["attached_by"] = cid, how
                attached.append((cid, how))
        return attached

def days_off(last_study: str, today: str) -> int:
    """마지막 공부 다음 날부터 오늘 전날까지 쉰 날 수."""
    return max((date.fromisoformat(today) - date.fromisoformat(last_study)).days - 1, 0)
