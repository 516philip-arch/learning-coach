"""모델 연결 시험: Claude를 한 번 불러 보고, 쓴 토큰과 대략의 비용을 보여 준다.

실행: python tools/hello_model.py
.env 에 ANTHROPIC_API_KEY 가 있어야 한다. LANGSMITH_API_KEY 가 있으면 LangSmith 에도 기록된다.
"""

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MODEL = "claude-opus-5-5"
# 1백만 토큰당 달러 (2026-11 기준 공개 가격)
PRICE_IN, PRICE_OUT = 4.00, 20.00


def load_env(path: Path) -> None:
    """.env 의 KEY=VALUE 줄을 환경 변수로 읽는다. 이미 있는 값은 덮어쓰지 않는다."""
    if not path.exists():
        sys.exit(f".env 파일이 없습니다: {path}\n.env.example 을 복사해 .env 로 만들고 키를 넣어 주세요.")
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip())


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    load_env(ROOT / ".env")

    if not os.environ.get("ANTHROPIC_API_KEY"):
        sys.exit(".env 의 ANTHROPIC_API_KEY 가 비어 있습니다.")
    if not os.environ.get("LANGSMITH_API_KEY"):
        # 키 없이 기록을 켜 두면 매번 오류가 나므로 끈다
        os.environ["LANGSMITH_TRACING"] = "false"
        print("(LangSmith 키가 아직 없어 기록은 끄고 진행)")

    from langchain_anthropic import ChatAnthropic

    model = ChatAnthropic(model=MODEL, max_tokens=1024, effort="low")
    reply = model.invoke("보안을 공부하는 사람에게 한 문장으로 인사해 주세요.")

    usage = reply.usage_metadata or {}
    tin, tout = usage.get("input_tokens", 0), usage.get("output_tokens", 0)
    cost = tin / 1e6 * PRICE_IN + tout / 1e6 * PRICE_OUT

    print("모델:", MODEL)
    print("답:", reply.text)
    print(f"토큰: 입력 {tin} / 출력 {tout}")
    print(f"대략 비용: ${cost:.5f} (약 {cost * 1450:.1f}원)")
    print("LangSmith 기록:", "켜짐" if os.environ.get("LANGSMITH_TRACING") == "true" else "꺼짐")


if __name__ == "__main__":
    main()
