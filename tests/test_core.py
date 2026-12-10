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


def test_real_world_redaction():
    """실제 대화 기록에서 찾은 것: 폴더 경로 속 사용자 이름, 회사 폴더 이름."""
    clean, n = redact(r'cd "C:\Users\홍길동\OneDrive\바탕 화면\가나회사_폴더"', ["가나회사"])
    assert "홍길동" not in clean and "가나회사" not in clean and n == 2, clean
    assert redact("/Users/kim/project")[0] == "/Users/[가린 이름]/project"


def test_confusion_signal_real_wording():
    """실제 기록에는 '헷갈려요' 대신 '모르겠습니다 … 자세히 설명해 주세요'가 나왔다."""
    with tempfile.TemporaryDirectory() as d:
        coach = _coach(Path(d))
        ev = {"event_id": "CHAT-T", "type": "chat_update", "at": "2026-11-20T10:00:00+09:00",
              "payload": {"messages": [
                  {"role": "user", "text": "2. 모르겠습니다. 어떻게 끼워 넣는지 자세히 설명해 주세요."},
                  {"role": "user", "text": "다 고쳤어요."}]}}
        o = coach.handle(ev)
        assert len(coach.ledger.data["signals"]) == 1, o
        assert any("신호 1개" in n for n in o["notes"]), o["notes"]


def test_same_concept_twice_in_one_quiz():
    """실제 퀴즈: 한 퀴즈에서 같은 개념을 두 문항 놓침 → 후보는 하나, 묶음에도 한 번만."""
    with tempfile.TemporaryDirectory() as d:
        coach = _coach(Path(d))
        ev = _event("E02_quiz_result.json")
        ev["event_id"] = "Q-T"
        ev["payload"]["items"].append({"no": 8, "concept_id": "C12", "format": "서술", "result": "반"})
        o = coach.handle(ev)  # AI 없이: 첫 후보를 고르고(검증에서 걸려 침묵) 나머지는 묶음
        ids = [g["concept"] for g in o["gate"] if g["verdict"] == "candidate"]
        assert ids.count("C12") == 2  # 거름망 기록은 문항마다 남는다
        assert o["bundled"].count("C12") <= 1 and len(o["bundled"]) == len(set(o["bundled"])), o["bundled"]
        c12 = coach.ledger.concept("C12")
        # 한 퀴즈에서 두 문항 놓쳐도 '놓친 퀴즈'는 하나, 리셋 전 횟수도 덮어쓰지 않는다
        assert coach.ledger.miss_count(c12) == len({h["quiz"] for h in c12["history"] if h["result"] in ("반", "틀림", "모름")})
        assert sum(1 for h in c12["history"] if h["quiz"] == "Q-T") == 2
        before = load_json(EX / "ledger.json")
        old = next(c for c in before["concepts"] if c["id"] == "C12")
        if any(h["result"] in ("반", "틀림", "모름") for h in old["history"]):
            assert c12["mentions_before_reset"] == old["mentions"], c12


def test_private_words_everywhere():
    """개인 정보 단어는 대소문자와 상관없이, 대화가 아닌 사건에서도 가린다."""
    assert "Haneul" not in redact("Haneul 마트", ["haneul"])[0]
    with tempfile.TemporaryDirectory() as d:
        coach = _coach(Path(d))
        coach.private_words = ["가나회사"]
        ev = _event("E02_quiz_result.json")
        ev["event_id"] = "Q-P"
        ev["payload"]["items"][1]["note"] = "가나회사 폴더에서 푼 문제"
        coach.handle(ev)
        log = (Path(d) / "log.jsonl").read_text(encoding="utf-8")
        assert "가나회사" not in json.dumps(coach.ledger.data, ensure_ascii=False) and "가나회사" not in log


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    tests = [v for k, v in dict(globals()).items() if k.startswith("test_")]
    for t in tests:
        t()
        print("통과:", t.__name__)
    print(f"{len(tests)}개 모두 통과")
