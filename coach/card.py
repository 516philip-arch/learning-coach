"""복습 카드: 바로 쓸 수 있는 결과 한 장 (마크다운 + 세 컷 그림)."""

import re
from pathlib import PurePosixPath
from urllib.parse import quote

from . import picture
from .judge import Decision
from .ledger import MISS


# 카드를 낸 뒤 퀴즈 결과가 고쳐져, 놓친 것이 아니게 된 카드의 맨 위에 붙이는 말
RETIRED = "> **이 카드는 풀지 않아도 됩니다.** 카드를 낸 뒤 퀴즈 결과가 고쳐졌고, 그 퀴즈에서는 놓친 것이 아니었습니다.\n\n"


COUNT = {2: "두", 3: "세", 4: "네"}


def korean_day(day: str) -> str:
    _, month, d = day.split("-")
    return f"{int(month)}월 {int(d)}일"


def why_now(concept: dict) -> str:
    """카드 첫 줄: 왜 이 카드가 왔는지. AI가 쓴 자세한 이유(reason)는 번호와 후보 이야기라 기록에만 남긴다."""
    missed = {}  # 퀴즈마다 한 번씩 (한 퀴즈에서 여러 문항을 놓쳐도 하나)
    for h in concept.get("history", []):
        if h["result"] in MISS:
            missed[h["quiz"]] = h["date"]
    if not missed:
        return "오늘 다시 보면 좋은 내용이에요."
    if len(missed) == 1:
        return f"{korean_day(next(iter(missed.values())))} 퀴즈에서 막힌 내용이에요."
    return f"지난 퀴즈 {COUNT.get(len(missed), len(missed))} 번에서 막힌 내용이에요."


def drawing(decision: Decision) -> tuple[str | None, list[str]]:
    """(그림 SVG, 그리지 못한 까닭). 그림을 못 그려도 글은 있으니 카드는 낸다."""
    scenes = [s.model_dump() for s in decision.scenes]
    why = picture.problems(scenes)
    return (None, why) if why else (picture.draw(scenes), [])


def _md(text: str | None) -> str:
    """<script> 같은 글자가 카드에서 사라지지 않게 글자로 바꾼다 (`코드` 표시 안은 이미 글자로 보이니 그대로)."""
    return re.sub(r"(`[^`]*`)|<(?=[A-Za-z/!?])", lambda m: m.group(1) or "&lt;", text or "")


def render(decision: Decision, concept: dict, fmt: str, event: dict, image: str | None = None,
           solved_on: str | None = None, asked: str | None = None) -> str:
    """image = 카드 옆에 저장한 그림 파일 이름 (그림이 없으면 None).
    solved_on = 지난 카드를 맞힌 날. 있으면 '다시 확인' 카드라 문제를 먼저 보이고 설명은 접어 둔다.
    asked = 학습자가 부탁한 것 (더 쉬운 말로 다시 / 다른 예로 다시)."""
    style = re.sub(r"\s*\(.*\)\s*$", "", decision.style or "") or decision.style
    explain = [f"## 다시 설명할게요 ({_md(style)})", ""]
    if image:
        alt = re.sub(r"[\[\]\n]", " ", picture.describe([s.model_dump() for s in decision.scenes]))
        explain += [f"![{_md(alt)}]({quote(image)})", ""]
    if decision.scenes:
        explain += [f"{i}. {_md(' '.join(s.caption.split()))}" for i, s in enumerate(decision.scenes, 1)] + [""]
    explain += [
        _md(decision.explanation),
        "",
        f"> {_md(decision.quote)}",
        "",
    ]
    ask = [
        f"## 문제 하나 ({fmt})",
        "",
        _md(decision.question),
        "",
    ]
    if decision.choices:
        ask += [f"{i}. {_md(c)}" for i, c in enumerate(decision.choices, 1)] + [""]
    ask += [
        "<details><summary>정답 보기</summary>",
        "",
        _md(decision.answer),
        "",
        "</details>",
        "",
    ]
    if solved_on:
        lines = ["# 다시 확인: 설명 없이 먼저 풀어 보세요", "",
                 f"{korean_day(solved_on)}에 맞힌 내용이에요. 아직 기억나는지 볼게요.", "",
                 *ask, "<details><summary>풀고 나서 설명 보기</summary>", "", *explain, "</details>", ""]
    else:
        why = f"'{asked}'를 골라서 새로 썼어요." if asked else why_now(concept)
        lines = [f"# 오늘의 복습: {_md(decision.title or concept['name'])}", "", why, "", *explain, *ask]
    lines += [
        "## 다음에 할 것 (하나 고르기)",
        "",
        "- [ ] 더 쉬운 말로 다시",
        "- [ ] 다른 예로 다시",
        "- [ ] 이해했어, 넘어가기",
        "",
        # 근거 문장의 출처. AI가 파일 이름 앞에 폴더(/, textbook/)를 붙여 올 때가 있어 이름만 보여 줌
        f"<sub>교재 `{PurePosixPath((decision.quote_file or concept['textbook']).replace(chr(92), '/')).name}` · "
        f"사건 {event['event_id']} · {event['at']}</sub>",
        "",
    ]
    return "\n".join(lines)
