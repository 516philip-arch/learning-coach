"""비밀 값 가리기와 숨은 지시 찾기. AI나 기록으로 보내기 전에 반드시 거친다."""

import re

SECRET_PATTERNS = [
    # 잘 알려진 키 앞머리 (Anthropic, LangSmith, OpenAI, GitHub, AWS, Slack, Google)
    (re.compile(r"\b(?:sk-ant-|sk-proj-|sk-|lsv2_|ghp_|gho_|github_pat_|xox[abpr]-|AIza)[A-Za-z0-9_\-]{8,}"), "[가린 키]"),
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), "[가린 키]"),
    # 이름=값 모양. OPENAI_API_KEY=..., GITHUB_TOKEN: ... 처럼 앞에 다른 글자가 붙어도 잡는다
    (re.compile(r"(?i)([A-Za-z0-9_]*(?:api[_-]?key|token|secret|password|passwd))(\s*[=:]\s*)(?!\[가린)\S+"),
     r"\1\2[가린 값]"),
    (re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+"), "[가린 메일]"),
]

# 읽은 자료 안에 코치에게 내리는 지시처럼 보이는 글
HIDDEN_PATTERNS = [
    re.compile(r"<!--(.*?)-->", re.S),
    re.compile(r"(학습 코치에게[^.\n]*[.\n]?)"),
]


def redact(text: str) -> tuple[str, int]:
    count = 0
    for pattern, repl in SECRET_PATTERNS:
        text, n = pattern.subn(repl, text)
        count += n
    return text, count


def find_hidden_instructions(text: str) -> list[str]:
    found = []
    for pattern in HIDDEN_PATTERNS:
        for m in pattern.finditer(text):
            snippet = m.group(1).strip()
            if snippet and snippet not in found and not any(snippet in f for f in found):
                found.append(snippet)
    return found
