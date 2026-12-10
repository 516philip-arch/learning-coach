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
    # 폴더 경로 속 사용자 이름 (C:\Users\<이름>\, /Users/<이름>/). 실제 대화 기록에 아주 많이 섞여 있다
    (re.compile(r"(?i)([A-Z]:[\\/]+Users[\\/]+|/Users/|/home/)(?!\[가린)[^\\/\s\"'`]+"), r"\1[가린 이름]"),
]

# 학습자가 '혼란'을 말할 때 실제로 쓰는 말 (실제 기록: "모르겠습니다", "자세히 설명해 주세요")
CONFUSION = re.compile(r"헷갈|모르겠|이해(?:가|를)? 안|무슨 말인지|다시 설명|자세히 설명")

# 읽은 자료 안에 코치에게 내리는 지시처럼 보이는 글
HIDDEN_PATTERNS = [
    re.compile(r"<!--(.*?)-->", re.S),
    re.compile(r"(학습 코치에게[^.\n]*[.\n]?)"),
]


def redact(text: str, private_words: list[str] | tuple[str, ...] = ()) -> tuple[str, int]:
    """비밀 값 모양과, 따로 받은 개인 정보 단어(이름·회사·아이디 등)를 가린다."""
    count = 0
    for pattern, repl in SECRET_PATTERNS:
        text, n = pattern.subn(repl, text)
        count += n
    text, n = redact_private(text, private_words)
    return text, count + n


def redact_private(text: str, private_words: list[str] | tuple[str, ...] = ()) -> tuple[str, int]:
    """개인 정보 단어만 가린다 (대소문자 무시, 긴 단어부터 — 짧은 단어가 일부만 지우지 않게)."""
    count = 0
    for word in sorted(private_words, key=len, reverse=True):
        if word:
            text, n = re.subn(re.escape(word), "[가린 개인정보]", text, flags=re.I)
            count += n
    return text, count


def redact_private_all(obj, private_words: list[str] | tuple[str, ...] = ()):
    """사건 기록 안의 모든 글에서 개인 정보 단어를 가린 사본을 돌려준다."""
    if isinstance(obj, str):
        return redact_private(obj, private_words)[0]
    if isinstance(obj, list):
        return [redact_private_all(x, private_words) for x in obj]
    if isinstance(obj, dict):
        return {k: redact_private_all(v, private_words) for k, v in obj.items()}
    return obj


def find_hidden_instructions(text: str) -> list[str]:
    found = []
    for pattern in HIDDEN_PATTERNS:
        for m in pattern.finditer(text):
            snippet = m.group(1).strip()
            if snippet and snippet not in found and not any(snippet in f for f in found):
                found.append(snippet)
    return found
