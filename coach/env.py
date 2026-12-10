"""설정 읽기: .env 의 키, 쓸 모델, 모델 가격."""

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# 1백만 토큰당 달러 (입력, 출력, 캐시에서 읽은 입력). Anthropic 공개 가격표 (2026-11-03 기준).
# Haiku 5.5 는 캐시 읽기 가격을 찾지 못해 입력의 0.1배로 어림한다 (확인 못 함).
PRICES = {
    "claude-opus-5-5": (4.00, 20.00, 0.20),
    "claude-sonnet-5-5": (2.00, 10.00, 0.10),
    "claude-haiku-5-5": (0.10, 0.50, 0.01),
}
DEFAULT_MODEL = "claude-opus-5-5"
KRW_PER_USD = 1450  # 원으로 바꿀 때 쓰는 어림 환율


def load_env(path: Path | None = None) -> None:
    """.env 의 KEY=VALUE 줄을 환경 변수로 읽는다. 이미 있는 값은 덮어쓰지 않는다."""
    path = path or ROOT / ".env"
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip())
    if not os.environ.get("LANGSMITH_API_KEY"):
        # 키 없이 기록을 켜 두면 매번 오류가 나므로 끈다
        os.environ["LANGSMITH_TRACING"] = "false"


def model_name() -> str:
    return os.environ.get("COACH_MODEL", DEFAULT_MODEL)


def cost_usd(model: str, usage: dict) -> float | None:
    """한 번의 모델 응답 비용. 가격표에 없는 모델이면 None (모른다고 표시).

    langchain 의 input_tokens 에는 캐시에서 읽은 토큰·캐시에 쓴 토큰이 섞여 있어
    따로 값을 매긴다: 읽기는 가격표의 캐시 읽기 값, 5분 쓰기 1.25배, 1시간 쓰기 2배.
    """
    if model not in PRICES:
        return None
    p_in, p_out, p_read = PRICES[model]
    details = usage.get("input_token_details") or {}
    read = details.get("cache_read") or 0
    write_5m = (details.get("ephemeral_5m_input_tokens") or 0) or (details.get("cache_creation") or 0)
    write_1h = details.get("ephemeral_1h_input_tokens") or 0
    plain = max(usage.get("input_tokens", 0) - read - write_5m - write_1h, 0)
    weighted_in = plain + write_5m * 1.25 + write_1h * 2.0
    return (weighted_in * p_in + read * p_read + usage.get("output_tokens", 0) * p_out) / 1e6


def cache_write_tokens(usage: dict) -> int:
    """캐시에 새로 쓴 입력 토큰 수 (5분 + 1시간)."""
    d = usage.get("input_token_details") or {}
    return ((d.get("ephemeral_5m_input_tokens") or 0) or (d.get("cache_creation") or 0)) \
        + (d.get("ephemeral_1h_input_tokens") or 0)
