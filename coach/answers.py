"""카드 답: 학습자가 카드에 낸 답을 채점하고, 다음에 할 일을 정한다.

흐름
    1. 코치가 카드를 내면 questions/<카드>.json 에 문제·정답을 따로 남긴다 (정답은 답하기 전에 화면에 내보내지 않는다).
    2. 학습자가 답하면 card_answer 사건이, 「더 쉬운 말로 / 다른 예로 / 넘어가기」를 고르면 card_next 사건이 들어온다.
    3. 객관식과 '모르겠어요'는 코드가, 서술은 AI가 교재를 읽고 채점한다.
    4. 맞힘 → 며칠 뒤 설명 없이 다시 묻는다 (설명을 읽고 바로 맞힌 것은 아는 것과 다르다).
       그때도 맞히면 그제야 '스스로 답함'을 진행표에 적을지 묻는다.
       놓침 → 다음 공부 시작 때로. 학습자가 새 설명을 부탁하면 바로 새 카드.
"""

from datetime import date, timedelta
from pathlib import Path

from .ledger import MISS, RESOLVED, Ledger, load_json, save_json

QUESTION_DIR = "questions"
REVIEW, RECHECK = "복습", "다시 확인"
UNKNOWN = "모르겠어요"
NEXT = {"easier": "더 쉬운 말로 다시", "example": "다른 예로 다시", "skip": "넘어가기"}
RECHECK_DAYS = 3  # 맞힌 카드를 며칠 뒤 다시 물을지 (프로필 limits.recheck_after_days 로 바꿈)
FOLLOWUPS_PER_DAY = 3  # 부탁받아 하루에 더 만드는 카드 (비용이 끝없이 늘지 않게)


def question_path(run_dir: Path, card: str) -> Path:
    return run_dir / QUESTION_DIR / f"{card}.json"


def save_question(run_dir: Path, card: str, data: dict) -> None:
    path = question_path(run_dir, card)
    path.parent.mkdir(exist_ok=True)
    save_json(path, {"card": card, **data})


def load_question(run_dir: Path, card) -> dict | None:
    """카드 이름은 화면에서 들어오므로, 이 실행의 문제 파일 가운데 이름이 똑같은 것만 연다."""
    folder = run_dir / QUESTION_DIR
    if not isinstance(card, str) or not folder.is_dir() or card not in {p.stem for p in folder.glob("*.json")}:
        return None
    return load_json(question_path(run_dir, card))


def retired(ledger: Ledger, card: str) -> bool:
    return any(c.get("retired") and Path(c["file"]).stem == card for c in ledger.data["cards"])


def answer_of(ledger: Ledger, card: str) -> dict | None:
    return next((a for a in ledger.data["answers"] if a["card"] == card), None)


def grade_choice(question: dict, payload: dict) -> tuple[str, str] | None:
    """코드로 채점할 수 있는 답이면 (결과, 학습자가 낸 답). 서술 답이면 None."""
    if payload.get("unknown"):
        return "모름", UNKNOWN
    choices = question.get("choices") or []
    if not choices:
        if not str(payload.get("text") or "").strip():
            raise ValueError("답이 비어 있음")
        return None
    n = payload.get("choice")
    if not isinstance(n, int) or isinstance(n, bool) or not 1 <= n <= len(choices):
        raise ValueError(f"고른 보기를 읽을 수 없음: {n!r}")
    return ("맞음" if choices[n - 1] == question["answer"] else "틀림"), choices[n - 1]


def recheck_day(profile: dict, day: str) -> str:
    days = profile.get("limits", {}).get("recheck_after_days", RECHECK_DAYS)
    return (date.fromisoformat(day) + timedelta(days=days)).isoformat()


def due(ledger: Ledger, day: str) -> list[dict]:
    """다시 확인할 날이 된 개념. 오래 기다린 것부터. 이미 카드를 냈으면 답을 기다린다 (날마다 또 내지 않는다)."""
    ready = [c for c in ledger.data["concepts"]
             if c.get("recheck_on") and c["recheck_on"] <= day and not c.get("recheck_card")]
    return sorted(ready, key=lambda c: c["recheck_on"])


def record(ledger: Ledger, question: dict, day: str, result: str, said: str, checked: dict, profile: dict) -> str:
    """채점 결과를 장부에 적고, 다음에 무엇을 할지 한 줄로 돌려준다."""
    cid, card = question["concept_id"], question["card"]
    concept = ledger.concept(cid)
    ledger.data["answers"].append({"card": card, "concept_id": cid, "kind": question["kind"], "day": day,
                                   "said": said, "result": result, **checked})
    for e in concept["explanations"]:  # 이 설명이 통했는지 → 다음 설명 방식을 고르는 근거
        if e.get("card") == card:
            e["answer"] = result
    concept.pop("recheck_on", None)
    concept.pop("recheck_card", None)
    if result in MISS:
        concept.pop("confirmed_on", None)
        concept["mentions"] = 0  # 카드에서 놓친 것도 새 증거 → 설명 한도를 다시 센다
        if concept["status"] in RESOLVED:  # 해결된 개념으로 남으면 거름망이 막아 다시 나오지 않는다
            concept["status"] = "설명함"
            concept.pop("solved_on", None)
        ledger.add_to_bundle(cid, day, f"카드 문제에서 {result}")
        return "다음 공부 시작 때 다른 방식으로 다시 봄"
    ledger.remove_from_bundle(cid)
    if question["kind"] == RECHECK:
        concept["confirmed_on"] = day
        return "설명 없이 다시 맞힘 → '스스로 답함'으로 적을지 물음"
    if concept.get("confirmed_on") or concept.get("solved_on"):
        return "맞힘 → 이미 설명 없이 확인한 개념이라 더 묻지 않음"
    concept["recheck_on"] = recheck_day(profile, day)
    return f"맞힘 → {concept['recheck_on']}에 설명 없이 한 번 더 물음"


def choose_next(ledger: Ledger, card: str, want: str) -> None:
    """학습자가 카드 뒤에 고른 것을 남긴다 (설명 기록에도 남아 다음 설명 방식의 근거가 된다)."""
    ledger.data["card_next"][card] = want
    for c in ledger.data["concepts"]:
        for e in c["explanations"]:
            if e.get("card") == card:
                e["asked"] = NEXT[want]


def followups_today(ledger: Ledger, day: str) -> int:
    return ledger.data["daily"].get(day, {}).get("followups", 0)


def style_results(ledger: Ledger) -> str:
    """설명 방식마다 그 카드의 문제를 맞힌 횟수. 답한 카드가 없으면 빈 글."""
    score: dict[str, list[int]] = {}
    for c in ledger.data["concepts"]:
        for e in c["explanations"]:
            if e.get("answer"):
                row = score.setdefault(e["style"], [0, 0])
                row[0] += e["answer"] == "맞음"
                row[1] += 1
    return " · ".join(f"{style} {ok}/{n}" for style, (ok, n) in score.items())
