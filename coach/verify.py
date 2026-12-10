"""검증: AI 판단을 코드로 다시 확인한다. 하나라도 어긋나면 카드를 내지 않는다."""

import re
from pathlib import Path

from .judge import Decision
from .ledger import Ledger


SHORT_CHOICE = "객관식(보기 2~3개)"  # 서술 답이 '모르겠다'였을 때의 형식
MIN_QUOTE_CHARS = 15  # 단어 하나("HTTPS")만 옮겨 적고 근거라 하는 것을 막는다


def _plain(text: str) -> str:
    """마크다운 꾸밈(**, `, >)과 공백 차이를 없애 글자만 비교한다."""
    text = re.sub(r"[*`>]", "", text)
    return re.sub(r"\s+", " ", text).strip()


def _book_lines(book: str) -> list[str]:
    """교재를 줄(문단·목록 한 줄) 단위로 나눈다. 제목 줄은 뺀다. 근거는 한 줄 안에 있어야 한다."""
    lines = []
    for raw in book.splitlines():
        line = re.sub(r"^\s*(?:[-*]|\d+\.)\s+", "", raw)  # 목록 기호
        line = _plain(line)
        if line and not raw.lstrip().startswith("#"):
            lines.append(line)
    return lines


def quote_in_book(quote: str, book: str) -> bool:
    """근거가 충분히 길고, 교재의 한 줄 안에 글자 그대로 있는가."""
    q = _plain(quote).strip("\"'“”‘’ ")
    return len(q) >= MIN_QUOTE_CHARS and any(q in line for line in _book_lines(book))


def check(decision: Decision, ledger: Ledger, candidates: list[dict], textbook_dir: Path) -> list[str]:
    """문제 목록을 돌려준다. 빈 목록이면 통과."""
    if decision.action != "act":
        return []
    problems = []
    cand = next((c for c in candidates if c["concept_id"] == decision.concept_id), None)
    if cand is None:
        return [f"후보에 없는 개념을 고름: {decision.concept_id}"]
    concept = ledger.concept(decision.concept_id)

    # 1. 근거 문장이 교재에 그대로 있는가
    if not concept["textbook"]:
        problems.append("이 개념은 교재 파일이 없어 근거를 확인할 수 없음")
    elif not decision.quote:
        problems.append("근거 문장이 비어 있음")
    else:
        book = (textbook_dir / Path(concept["textbook"]).name).read_text(encoding="utf-8")
        if not quote_in_book(decision.quote, book):
            problems.append(f"근거 문장이 교재 한 줄 안에 그대로 없거나 너무 짧음: {decision.quote!r}")

    # 2. 설명 방식이 지난번과 다른가
    past = {e["style"] for e in concept["explanations"]}
    if not decision.style:
        problems.append("설명 방식이 비어 있음")
    elif decision.style in past:
        problems.append(f"지난번과 같은 설명 방식: {decision.style}")

    # 3. 문제 형식이 정한 대로인가
    if not decision.question:
        problems.append("문제가 비어 있음")
    if cand["format"] == "객관식" and len(decision.choices) < 3:
        problems.append(f"객관식인데 보기가 {len(decision.choices)}개")
    if cand["format"] == SHORT_CHOICE and not 2 <= len(decision.choices) <= 3:
        problems.append(f"보기 2~3개로 묻기로 했는데 보기가 {len(decision.choices)}개")
    if cand["format"] == "서술" and decision.choices:
        problems.append("서술 문제인데 보기가 있음")
    return problems
