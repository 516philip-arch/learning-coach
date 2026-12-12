"""복습 카드: 바로 쓸 수 있는 결과 한 장 (마크다운)."""

from pathlib import PurePosixPath

from .judge import Decision


# 카드를 낸 뒤 퀴즈 결과가 고쳐져, 놓친 것이 아니게 된 카드의 맨 위에 붙이는 말
RETIRED = "> **이 카드는 풀지 않아도 됩니다.** 카드를 낸 뒤 퀴즈 결과가 고쳐졌고, 그 퀴즈에서는 놓친 것이 아니었습니다.\n\n"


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
