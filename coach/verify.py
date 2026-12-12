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


# 문장이 끝나는 자리: 마침표·물음표·느낌표 + 닫는 따옴표·괄호 + 각주 표시([^3])
_END = re.compile(r"[.!?][\"'”’)\]]*(?:\s*\[\^?\w+\])*\s*$")


def whole_sentence(quote: str, book: str) -> bool:
    """근거가 문장 처음에서 시작해 문장 끝에서 끝나는가 (뒤를 잘라 '않습니다'가 빠지면 뜻이 뒤집힌다)."""
    q = _plain(quote).strip("\"'“”‘’ ")
    for line in _book_lines(book):
        at = line.find(q)
        while q and at >= 0:
            before, after = line[:at].strip(" \"'“‘("), line[at + len(q):].strip("\"'”’) ")
            if (not before or _END.search(before)) and (not after or _END.search(q) or after[0] in ".!?"):
                return True
            at = line.find(q, at + 1)
    return False


# 설명 방식 이름에서 뜻을 바꾸지 않는 말. "정의 설명(다시)"은 "정의 설명"과 같은 방식이다
_STYLE_FILLER = re.compile(r"다시|한\s*번\s*더|새로운|새로|또\s*다른")


def style_key(style: str) -> str:
    """설명 방식의 이름만 남긴다: 괄호 속 풀이·꾸미는 말·띄어쓰기를 뺀다."""
    bare = re.sub(r"\([^()]*\)|（[^（）]*）", "", style)
    return re.sub(r"[\W_]+", "", _STYLE_FILLER.sub("", bare)) or re.sub(r"[\W_]+", "", style)


def _bare_choice(text: str) -> str:
    """보기 앞의 번호(1. / 2) / ③)와 끝 마침표를 뺀 글. 소수(1.5초)의 앞자리나 코드 기호(>, *)는 떼지 않는다."""
    text = re.sub(r"\*\*(.+?)\*\*|`([^`]+)`", lambda m: m.group(1) or m.group(2), text)  # 짝이 맞는 꾸밈만
    text = re.sub(r"\s+", " ", text).strip()
    bare = re.sub(r"^(?:\d+\s*(?:\.(?!\d)|\))|[①-⑨])\s*", "", text).rstrip(".")
    return bare or text  # 번호나 점뿐인 보기("3.")는 그것이 곧 보기 글


def matching_choice(answer: str, choices: list[str]) -> str | None:
    """정답이 가리키는 보기를 찾는다. 보기 글 그대로이거나 '2번'처럼 번호여도 된다."""
    for c in choices:
        if _bare_choice(answer) == _bare_choice(c):
            return c
    m = re.fullmatch(r"\s*(\d+)\s*번?\s*", answer)
    if m and 1 <= int(m.group(1)) <= len(choices):
        return choices[int(m.group(1)) - 1]
    return None


def tidy(decision: Decision, concept: dict) -> None:
    """검증을 통과한 카드의 출처와 정답을 코드가 확인한 값으로 맞춘다 (AI가 파일 이름을 잘못 적어도 카드는 맞게)."""
    if concept["textbook"]:
        decision.quote_file = Path(concept["textbook"]).name
    if decision.choices and decision.answer:
        decision.answer = matching_choice(decision.answer, decision.choices) or decision.answer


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
        elif "[가린" in decision.quote:  # 비밀 값 모양을 가린 자리가 든 문장은 카드에 그대로 보여 줄 수 없다
            problems.append(f"근거 문장에 가린 곳이 있음: {decision.quote!r}")
        elif not whole_sentence(decision.quote, book):
            problems.append(f"근거가 문장 중간에서 잘림: {decision.quote!r}")

    # 2. 설명 방식이 지난번과 다른가
    past = {style_key(e["style"]) for e in concept["explanations"]}
    if not (decision.style or "").strip():
        problems.append("설명 방식이 비어 있음")
    elif style_key(decision.style) in past:
        problems.append(f"지난번과 같은 설명 방식: {decision.style}")

    # 3. 카드에 빈 곳이 없고, 문제 형식이 정한 대로인가
    for value, name in [(decision.explanation, "설명"), (decision.question, "문제"), (decision.answer, "정답")]:
        if not (value or "").strip():
            problems.append(f"{name}이 비어 있음" if name != "문제" else "문제가 비어 있음")
    if len(decision.scenes) < 2 or any(not s.caption.strip() for s in decision.scenes):
        problems.append("컷이 모자라거나 컷 아래 글이 비어 있음")  # 그림은 못 그려도 글만으로 이야기가 이어져야 한다
    if decision.choices:
        if any(not _bare_choice(c) for c in decision.choices):
            problems.append("빈 보기가 있음")
        if len({_bare_choice(c) for c in decision.choices}) < len(decision.choices):
            problems.append("같은 보기가 두 번 나옴")
        if (decision.answer or "").strip() and matching_choice(decision.answer, decision.choices) is None:
            problems.append(f"정답이 보기에 없음: {decision.answer!r}")
    if cand["format"] == "객관식" and len(decision.choices) < 3:
        problems.append(f"객관식인데 보기가 {len(decision.choices)}개")
    if cand["format"] == SHORT_CHOICE and not 2 <= len(decision.choices) <= 3:
        problems.append(f"보기 2~3개로 묻기로 했는데 보기가 {len(decision.choices)}개")
    if cand["format"] == "서술" and decision.choices:
        problems.append("서술 문제인데 보기가 있음")
    return problems
