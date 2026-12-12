"""화면에서 들어온 카드 답·고른 것을 사건으로 바꿔 코치에게 넘긴다. 끝난 실행을 이어서 하고 다시 저장한다."""

import json
import os
from datetime import datetime
from pathlib import Path

from . import answers, approvals
from .env import ROOT
from .ledger import Ledger, load_json
from .pipeline import START_FILE, Coach


def private_words() -> list[str]:
    path = ROOT / "local_config.json"
    return load_json(path).get("private_words", []) if path.exists() else []


def latest_run(runs_dir: Path) -> Path | None:
    """카드가 있는 가장 최근 실행."""
    runs = [p for p in runs_dir.glob("*") if (p / START_FILE).exists() and any((p / answers.QUESTION_DIR).glob("*.json"))]
    return max(runs, key=lambda p: (p / START_FILE).stat().st_mtime, default=None)


def cards(run_dir: Path) -> list[dict]:
    """이 실행의 카드와 지금 상태, 새로 나온 것부터. 풀지 않아도 되는 카드는 뺀다."""
    ledger = Ledger(load_json(run_dir / "ledger_after.json"))
    sent = {e["card"] for c in ledger.data["concepts"] for e in c["explanations"] if e.get("card")}
    out = []
    for path in (run_dir / answers.QUESTION_DIR).glob("*.json"):
        try:
            q = load_json(path)
        except (json.JSONDecodeError, OSError):
            continue
        # 장부에 없는 문제는 코치가 아직 쓰는 중이거나 실패해서 거두는 중인 카드
        if q["card"] in sent and not answers.retired(ledger, q["card"]):
            concept = ledger.concept(q["concept_id"])
            out.append({**q, "_made": path.stat().st_mtime, "_answer": answers.answer_of(ledger, q["card"]),
                        "_next": ledger.data["card_next"].get(q["card"]), "_recheck_on": concept.get("recheck_on")})
    return sorted(out, key=lambda q: q["_made"], reverse=True)


def needs_ai(run_dir: Path, kind: str, card: str, payload: dict) -> bool:
    if kind == "card_next":
        return payload.get("want") != "skip"
    question = answers.load_question(run_dir, card)
    return bool(question) and not question["choices"] and not payload.get("unknown")


def send(run_dir: Path, kind: str, card: str, payload: dict, use_ai: bool = True, now: datetime | None = None) -> dict:
    """card_answer / card_next 사건 하나를 코치에게 넘긴다. 실패하면 ValueError (장부는 그대로)."""
    if answers.load_question(run_dir, card) is None:
        raise ValueError("없는 카드예요")
    if use_ai and needs_ai(run_dir, kind, card, payload) and not os.environ.get("ANTHROPIC_API_KEY"):
        raise ValueError("AI 키(.env 의 ANTHROPIC_API_KEY)가 없어 코치가 글을 읽고 쓸 수 없어요")
    now = now or datetime.now().astimezone()
    event = {"event_id": f"{'ANS' if kind == 'card_answer' else 'NEXT'}-{now:%Y%m%d-%H%M%S-%f}", "type": kind,
             "at": now.isoformat(timespec="seconds"), "payload": {"card": card, **payload}}
    if approvals.coach_alive(run_dir):
        raise ValueError("코치가 지금 다른 일을 하는 중이에요. 잠시 뒤에 다시 눌러 주세요")
    approver = approvals.QueueApprover(run_dir, resume=True)  # 이어서 하는 동안 '일하는 중' 잠금을 쥔다
    try:
        coach = Coach.resume(run_dir, approver, use_ai, private_words())
        out = coach.handle(event)
        coach.save()
    finally:
        approver.close()
    if out["decision"] == "error":
        raise ValueError(f"코치가 처리하지 못했어요. 답은 남지 않았으니 다시 눌러 주세요 ({out['error'][:120]})")
    return out
