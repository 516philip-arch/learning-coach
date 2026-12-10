"""AI 없이 돌리는 핵심 규칙 시험. 실행: python tests/test_core.py"""

import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from coach.env import cost_usd  # noqa: E402
from coach.judge import Decision  # noqa: E402
from coach.ledger import Ledger, load_json  # noqa: E402
from coach.pipeline import Coach  # noqa: E402
from coach.redact import redact  # noqa: E402
from coach.verify import quote_in_book  # noqa: E402

EX = ROOT / "examples"
BOOK = (EX / "textbook" / "C05_dns_poisoning.md").read_text(encoding="utf-8")


def test_redact():
    cases = {
        "OPENAI_API_KEY=abc123def456": "abc123def456",
        "LANGSMITH_API_KEY=plainvalue99": "plainvalue99",
        "GITHUB_TOKEN: ghp_ABCDEFGHIJ1234567890": "ghp_ABCDEFGHIJ",
        "키는 sk-ant-api03-ABCDEFGHIJKLMN 이에요": "sk-ant-api03",
        "password = hunter2!!": "hunter2",
        "AKIAABCDEFGHIJKLMNOP 를 썼다": "AKIAABCDEFGHIJKLMNOP",
        "연락은 learner@example.com 으로": "learner@example.com",
    }
    for text, secret in cases.items():
        clean, n = redact(text)
        assert secret not in clean and n >= 1, (text, clean)
    clean, n = redact("DNS 가짜 대답은 HTTPS 첫인사에서 들통난다")
    assert n == 0, clean


def test_quote():
    assert quote_in_book("가짜 대답은 HTTPS 첫인사에서 들통난다.", BOOK)
    assert quote_in_book("**대답마다** 도장(전자 서명)을 찍고", BOOK)  # 꾸밈 차이는 무시
    assert not quote_in_book("HTTPS", BOOK)  # 너무 짧음
    assert not quote_in_book("가짜 대답은 HTTPS 첫인사에서 완벽히 막힌다.", BOOK)  # 바꾼 문장
    assert not quote_in_book("이름 서버에게 대신 물어 답을 받아 옵니다. 가짜 대답을 끼워 넣는 법", BOOK)  # 줄을 넘음


def test_cost_cache():
    plain = cost_usd("claude-opus-5-5", {"input_tokens": 10_000, "output_tokens": 0})
    cached = cost_usd("claude-opus-5-5", {"input_tokens": 10_000, "output_tokens": 0,
                                          "input_token_details": {"cache_read": 9_000}})
    assert abs(plain - 0.04) < 1e-9 and cached < plain / 5, (plain, cached)
    assert cost_usd("claude-unknown", {"input_tokens": 1, "output_tokens": 1}) is None


def _coach(out_dir: Path, judge_fn=None) -> Coach:
    profile = load_json(EX / "profile.json")
    ledger = Ledger(load_json(EX / "ledger.json"))
    coach = Coach(profile, ledger, EX / "textbook", out_dir, lambda *a: ("approve", None), use_ai=False)
    return coach


def _event(name: str) -> dict:
    return load_json(EX / "scenario" / "events" / name)


def test_duplicate_any_event():
    with tempfile.TemporaryDirectory() as d:
        coach = _coach(Path(d))
        first = coach.handle(_event("E07_profile_update.json"))
        again = coach.handle(_event("E07_profile_update.json"))
        assert first["decision"] == "record_only" and "이미 처리한" in again["notes"][0]
        tick = _event("E04_scheduled_tick.json")
        coach.handle(tick)
        assert "이미 처리한" in coach.handle(tick)["notes"][0]


def test_rollback_on_failure():
    import coach.pipeline as pl

    with tempfile.TemporaryDirectory() as d:
        coach = _coach(Path(d))
        coach.use_ai = True
        original = pl.judge
        pl.judge = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("API 끊김"))
        try:
            before = json.dumps(coach.ledger.data, ensure_ascii=False)
            o = coach.handle(_event("E02_quiz_result.json"))
            assert o["decision"] == "error"
            assert json.dumps(coach.ledger.data, ensure_ascii=False) == before  # 이력이 쌓이지 않음
            assert not coach.ledger.is_processed("Q-1118")  # 다시 오면 다시 판단
        finally:
            pl.judge = original


def test_ai_silent_is_respected():
    import coach.pipeline as pl

    with tempfile.TemporaryDirectory() as d:
        coach = _coach(Path(d))
        coach.use_ai = True
        original = pl.judge
        pl.judge = lambda *a, **k: (Decision(action="silent", reason="지금은 쉬게 둠"), {"tokens_in": 0})
        try:
            o = coach.handle(_event("E01_study_start.json"))
            assert o["decision"] == "silent" and o["bundled"] == [] and coach.ledger.bundle_ids() == []
        finally:
            pl.judge = original


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    tests = [v for k, v in dict(globals()).items() if k.startswith("test_")]
    for t in tests:
        t()
        print("통과:", t.__name__)
    print(f"{len(tests)}개 모두 통과")
