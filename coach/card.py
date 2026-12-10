"""복습 카드: 바로 쓸 수 있는 결과 한 장 (마크다운)."""

from pathlib import PurePosixPath

from .judge import Decision


def render(decision: Decision, concept: dict, fmt: str, event: dict) -> str:
    lines = [
        f"# 오늘의 복습 — {concept['name']}",
        "",
        f"**왜 지금?** {decision.reason}",
        "",
        f"## 설명 다시 듣기 ({decision.style})",
        "",
        decision.explanation or "",
        "",
        f"> {decision.quote}",
        # AI가 파일 이름 앞에 폴더(/, textbook/)를 붙여 올 때가 있어 이름만 보여 줌
        f"> — 교재 `{PurePosixPath((decision.quote_file or concept['textbook']).replace(chr(92), '/')).name}`",
        "",
        f"## 문제 하나 ({fmt})",
        "",
        decision.question or "",
        "",
    ]
    if decision.choices:
        lines += [f"{i}. {c}" for i, c in enumerate(decision.choices, 1)] + [""]
    lines += [
        "<details><summary>정답 보기</summary>",
        "",
        decision.answer or "",
        "",
        "</details>",
        "",
        "## 다음에 할 것 (하나 고르기)",
        "",
        "- [ ] 그림으로 다시 설명해 줘",
        "- [ ] 다른 예로 다시",
        "- [ ] 이해했어, 넘어가기",
        "",
        f"<sub>사건 {event['event_id']} · {event['at']}</sub>",
        "",
    ]
    return "\n".join(lines)
