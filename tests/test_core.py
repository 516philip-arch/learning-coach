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
    # Opus 5.5 캐시 읽기는 100만 토큰당 $0.20 (입력의 0.05배)
    assert abs(cached - (1_000 * 4.00 + 9_000 * 0.20) / 1e6) < 1e-12, cached


def test_cost_report_fixes_old_price_and_names_reasons():
    """예전 기록(캐시 읽기 0.1배로 셈)은 지금 가격으로 고쳐 세고, AI를 안 부른 이유를 사건 기록에서 읽는다."""
    from coach.env import cache_write_tokens
    from tools.cost_report import cost, gate_reason

    old = {"model": "claude-opus-5-5", "tokens_in": 10_000, "tokens_cache_read": 9_000, "tokens_out": 100,
           "cost_usd": (1_000 * 4.00 + 9_000 * 0.40 + 100 * 20.00) / 1e6}
    right = (1_000 * 4.00 + 9_000 * 0.20 + 100 * 20.00) / 1e6
    assert abs(cost(old) - right) < 1e-12
    assert cost({**old, "cost_usd": right, "price_version": 2}) == right
    assert cost({**old, "model": "claude-unknown"}) is None
    no_cache_field = {k: v for k, v in old.items() if k != "tokens_cache_read"}
    assert cost(no_cache_field) is None  # 캐시를 따로 세기 전의 기록은 고쳐 셀 수 없음
    assert cache_write_tokens({"input_token_details": {"cache_creation": 500}}) == 500

    base = {"decision": "record_only", "type": "quiz_result", "gate": [], "notes": []}
    assert "두 번" in gate_reason({**base, "notes": ["이미 처리한 사건 → AI를 부르지 않고 기록만"]})
    assert "한도" in gate_reason({**base, "type": "scheduled_tick", "notes": ["… 오늘 문제 한도를 이미 씀 → …"]})
    assert "스스로 답함" in gate_reason({**base, "decision": "silent", "gate": [
        {"verdict": "silent", "why": "'스스로 답함' 상태이고 이번에도 맞힘"}]})


def test_cost_report_leaves_out_failed_events():
    """처리에 실패한 사건은 '거름망이 AI 없이 끝냄'으로 세지 않고, 사건은 순서가 아니라 번호로 맞춘다."""
    from tools import cost_report

    ai = {"model": "claude-opus-5-5", "tokens_in": 1_000, "tokens_cache_read": 0, "tokens_out": 0,
          "cost_usd": 0.004, "price_version": 2}
    ev = lambda i, d, a=None: {"event_id": i, "type": "quiz_result", "at": "2026-11-16T10:00:00+09:00",  # noqa: E731
                               "decision": d, "gate": [], "notes": [], **({"ai": a} if a else {})}
    with tempfile.TemporaryDirectory() as d:
        runs = []
        for name, rows in {"r1": [ev("A", "act", ai), ev("B", "record_only"), ev("C", "error")],
                           "r2": [ev("B", "record_only"), ev("A", "act", ai), ev("C", "record_only")]}.items():
            (Path(d) / name).mkdir()
            (Path(d) / name / "log.jsonl").write_text(
                "\n".join(json.dumps(r) for r in rows), encoding="utf-8")
            runs.append(Path(d) / name)
        text = cost_report.build(runs, [])
    assert "처리 실패 1개" in text
    assert "AI 없이 끝난 사건 1.5개" in text  # r1: B 하나(C는 실패라 뺌), r2: B·C 둘 → 평균 1.5
    a_row = next(line for line in text.splitlines() if line.startswith("| A |"))
    assert "| 부름 |" in a_row  # 순서가 달라도 A끼리 맞춤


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


def _quiz(eid: str, at: str, items: list[dict]) -> dict:
    return {"event_id": eid, "type": "quiz_result", "at": at, "payload": {"chapter": "시험 장", "items": items}}


def _chat(eid: str, at: str, *texts: str) -> dict:
    return {"event_id": eid, "type": "chat_update", "at": at,
            "payload": {"messages": [{"role": "user", "text": t} for t in texts]}}


def test_signal_attaches_to_quiz_item_either_order():
    """퀴즈 답 "2. 모르겠습니다 …" → 그날 퀴즈 2번 문항의 개념에 붙는다. 대화·퀴즈 어느 쪽이 먼저 와도."""
    answers = "1. 2\n2. 모르겠습니다. 어떻게 끼워 넣는지 자세히 설명해 주세요.\n6. 1\n7. 잘 모르겠습니다."
    items = [{"no": 2, "concept_id": "C05", "format": "객관식", "result": "모름"},
             {"no": 6, "concept_id": "C12", "format": "객관식", "result": "틀림"},
             {"no": 7, "concept_id": "C04", "format": "서술", "result": "반"}]
    for chat_first in (True, False):
        with tempfile.TemporaryDirectory() as d:
            coach = _coach(Path(d))
            evs = [_chat("CH", "2026-11-20T10:00:00+09:00", answers),
                   _quiz("QZ", "2026-11-20T10:00:00+09:00", items)]
            for ev in (evs if chat_first else evs[::-1]):
                coach.handle(ev)
            got = {s["text"][:2]: s["concept_id"] for s in coach.ledger.data["signals"]}
            assert got == {"2.": "C05", "7.": "C04"}, (chat_first, got)


def test_edit_request_is_not_confusion():
    with tempfile.TemporaryDirectory() as d:
        coach = _coach(Path(d))
        coach.handle(_chat("CH", "2026-11-20T10:00:00+09:00", "DNS 다시 설명 부분 짧게 고쳐 줘"))
        assert coach.ledger.data["signals"] == []


def test_example_chat_signal_goes_to_c05():
    """예제 장면 8: '재귀 확인자가 … 헷갈려요' → 열쇠말로 C05에 붙는다 (기대 결과에 적힌 대로)."""
    with tempfile.TemporaryDirectory() as d:
        coach = _coach(Path(d))
        coach.handle(_event("E06_chat_update.json"))
        assert [s["concept_id"] for s in coach.ledger.data["signals"]] == ["C05"]


def test_unknown_essay_asks_with_few_choices():
    """서술 답이 '모름'이면 서술을 또 내지 않고 보기 2~3개로 묻는다. 객관식 '모름'은 원래 규칙대로."""
    from coach.pipeline import question_format
    from coach.verify import SHORT_CHOICE, check

    assert question_format({"format": "서술", "result": "모름"}, 2) == SHORT_CHOICE
    assert question_format({"format": "객관식", "result": "모름"}, 2) == "서술"
    assert question_format({"format": "서술", "result": "반"}, 1) == "객관식"
    ledger = Ledger(load_json(EX / "ledger.json"))
    cands = [{"concept_id": "C05", "format": SHORT_CHOICE}]
    base = dict(action="act", concept_id="C05", reason="r", style="새 방식", question="q", answer="가",
                quote="가짜 대답은 HTTPS 첫인사에서 들통난다.")
    assert check(Decision(**base, choices=["가", "나", "다"]), ledger, cands, EX / "textbook") == []
    assert check(Decision(**base, choices=["가", "나", "다", "라"]), ledger, cands, EX / "textbook")


def test_ai_sees_result_weight_and_signal():
    from coach.judge import SYSTEM_PROMPT, describe_candidates

    assert "모름(답을 떠올리지도 못함) > 틀림" in SYSTEM_PROMPT
    with tempfile.TemporaryDirectory() as d:
        coach = _coach(Path(d))
        coach.handle(_chat("CH", "2026-11-20T10:00:00+09:00", "2. 모르겠습니다. 자세히 설명해 주세요."))
        coach.handle(_quiz("QZ", "2026-11-20T10:00:00+09:00",
                           [{"no": 2, "concept_id": "C05", "format": "객관식", "result": "모름"}]))
        text = describe_candidates(coach.ledger, [{"concept_id": "C05", "format": "서술", "note": "n",
                                                   "goal_match": True, "result": "모름"}])
        assert "이번 결과: 모름" in text and "헷갈림 신호: 1개" in text, text


def test_afternoon_answers_do_not_attach_to_morning_quiz():
    """코드 검토: 아침 퀴즈가 이미 있어도, 오후에 보낸 답은 오후 퀴즈 문항에 붙는다."""
    with tempfile.TemporaryDirectory() as d:
        coach = _coach(Path(d))
        coach.handle(_quiz("AM", "2026-11-20T10:00:00+09:00",
                           [{"no": 2, "concept_id": "C12", "format": "객관식", "result": "틀림"}]))
        coach.handle(_chat("CH", "2026-11-20T15:00:00+09:00", "1. 3\n2. 모르겠습니다."))
        assert coach.ledger.data["signals"][0]["concept_id"] is None  # 아침 퀴즈 C12에 붙지 않음
        coach.handle(_quiz("PM", "2026-11-20T15:00:00+09:00",
                           [{"no": 2, "concept_id": "C05", "format": "객관식", "result": "모름"}]))
        assert coach.ledger.data["signals"][0]["concept_id"] == "C05"


def test_confusion_lines_mixed_and_edit_words():
    from coach.redact import confusion_lines

    # 번호 없는 줄도 함께 본다
    assert confusion_lines("DNS가 아직 헷갈려요.\n1. 2\n2. 3") == ["DNS가 아직 헷갈려요."]
    # 퀴즈 답 속 '바꿔 넣는'은 편집 지시가 아니다
    assert confusion_lines("7. 잘 모르겠습니다. 글자로 바꿔 넣는 건가요?") == ["7. 잘 모르겠습니다. 글자로 바꿔 넣는 건가요?"]
    assert confusion_lines("왜 바꿔야 하는지 모르겠어요") == ["왜 바꿔야 하는지 모르겠어요"]
    assert confusion_lines("DNS 다시 설명 부분 짧게 고쳐 주세요") == []


def test_numbered_line_falls_back_to_keyword_when_quiz_has_no_match():
    with tempfile.TemporaryDirectory() as d:
        coach = _coach(Path(d))
        coach.handle(_chat("CH", "2026-11-20T10:00:00+09:00", "1. 재귀 확인자가 헷갈려요"))
        coach.handle(_quiz("QZ", "2026-11-20T10:00:00+09:00",
                           [{"no": 6, "concept_id": "C12", "format": "객관식", "result": "틀림"}]))
        assert coach.ledger.data["signals"][0]["concept_id"] == "C05"


def test_merged_items_use_short_choice_when_essay_unknown():
    """코드 검토: 같은 개념 두 문항 중 서술 '모름'이 있으면 형식은 보기 2~3개."""
    with tempfile.TemporaryDirectory() as d:
        coach = _coach(Path(d))
        o = coach.handle(_quiz("QZ", "2026-11-20T10:00:00+09:00",
                               [{"no": 6, "concept_id": "C12", "format": "객관식", "result": "반"},
                                {"no": 7, "concept_id": "C12", "format": "서술", "result": "모름"}]))
        # 가짜 판단(보기 4개)이 C12를 고름 → 형식이 '보기 2~3개'였다면 검증이 그 이유로 걸린다
        assert any("보기 2~3개" in x for x in o.get("verify_failed", [])), o.get("verify_failed")


def _queue_coach(run: Path):
    """승인을 '기다리는 승인'으로 남기는 코치. AI 판단·검증은 가짜로 바꿔 E01에서 C11을 고르게 한다."""
    import coach.pipeline as pl
    from coach.approvals import QueueApprover

    patched = (pl.judge, pl.verify.check)
    pl.judge = lambda *a, **k: (Decision(action="act", concept_id="C11", reason="4일 쉬고 돌아옴", style="비유",
                                         explanation="설명", quote="인용", quote_file="C11_rag.md",
                                         question="문제", choices=["가", "나", "다", "라"], answer="가"),
                                {"tokens_in": 0})
    pl.verify.check = lambda *a, **k: []
    coach = Coach(load_json(EX / "profile.json"), Ledger(load_json(EX / "ledger.json")), EX / "textbook", run,
                  QueueApprover(run), use_ai=True)
    return coach, lambda: (setattr(pl, "judge", patched[0]), setattr(pl.verify, "check", patched[1]))


def test_queue_approval_decided_while_coach_running():
    from coach.approvals import decide, requests

    with tempfile.TemporaryDirectory() as d:
        run = Path(d)
        coach, restore = _queue_coach(run)
        start = coach.progress["C11"]
        try:
            o = coach.handle(_event("E01_study_start.json"))
        finally:
            restore()
        assert o["decision"] == "act" and o["approval"]["decision"] == "pending", o
        assert coach.progress["C11"] == start  # 답이 오기 전에는 쓰지 않음
        req = requests(run)[0]
        assert req["before"] == start and req["after"].startswith("설명함 (") and req["reason"]
        # 코치가 아직 일하는 중에 승인 → 결정만 남고, 코치의 마지막 저장 때 반영
        assert "일을 마치면" in decide(run, req["id"], "approve")
        notes = coach.save()
        assert len(notes) == 1
        assert load_json(run / "progress.json")["C11"] == req["after"]
        c11 = next(c for c in load_json(run / "ledger_after.json")["concepts"] if c["id"] == "C11")
        assert c11["status"] == "설명함" and c11["approvals"][-1]["decision"] == "approve"
        try:
            decide(run, req["id"], "reject")
            raise AssertionError("두 번 결정되면 안 됨")
        except ValueError:
            pass
        assert len(coach.save()) == 0  # 다시 저장해도 두 번 반영하지 않음


def test_queue_approval_decided_after_coach_done():
    from coach.approvals import decide, requests

    for verdict, text, expect in [("edit", "설명 들음, 서술은 아직", "설명 들음, 서술은 아직"),
                                  ("reject", None, None)]:
        with tempfile.TemporaryDirectory() as d:
            run = Path(d)
            coach, restore = _queue_coach(run)
            start = coach.progress["C11"]
            expect = expect or start  # 거절이면 처음 상태 그대로
            try:
                coach.handle(_event("E01_study_start.json"))
            finally:
                restore()
            coach.save()
            req = requests(run)[0]
            if verdict == "edit":
                try:
                    decide(run, req["id"], "edit", text="  ")
                    raise AssertionError("빈 말로 고쳐서 승인되면 안 됨")
                except ValueError:
                    pass
            decide(run, req["id"], verdict, reason="아직 이르다" if verdict == "reject" else None, text=text)
            assert load_json(run / "progress.json")["C11"] == expect
            assert expect in (run / "progress.md").read_text(encoding="utf-8")
            c11 = next(c for c in load_json(run / "ledger_after.json")["concepts"] if c["id"] == "C11")
            assert c11["approvals"][-1]["decision"] == verdict
            logs = [json.loads(x) for x in (run / "log.jsonl").read_text(encoding="utf-8").splitlines()]
            assert logs[-1]["type"] == "approval_decision" and logs[-1]["applied_by"] == "승인 화면"


def test_queue_approval_when_coach_dies_midway():
    """코드 검토: 코치 창을 도중에 닫아도(잠금이 풀림) 그사이 내린 결정은 승인 화면이 반영한다."""
    from coach.approvals import QueueApprover, coach_alive, decide, finish_abandoned, requests

    with tempfile.TemporaryDirectory() as d:
        run = Path(d)
        coach, restore = _queue_coach(run)
        try:
            coach.handle(_event("E01_study_start.json"))
        finally:
            restore()
        assert coach_alive(run) and (run / "ledger_after.json").exists()  # 사건마다 결과 파일을 남김
        req = requests(run)[0]
        assert "일을 마치면" in decide(run, req["id"], "edit", text="꺼지기 전에 고친 말")
        coach.approver.close()  # 창을 닫은 것과 같음: save() 없이 잠금만 풀림
        assert not coach_alive(run) and not (run / "done").exists()
        finish_abandoned(run)
        assert load_json(run / "progress.json")["C11"] == "꺼지기 전에 고친 말"
        assert requests(run)[0]["_decision"]["applied_by"] == "승인 화면"
        # 같은 폴더를 다른 코치가 다시 쓰려 하면 거절 (결정이 섞이거나 사라지지 않게)
        try:
            QueueApprover(run)
            raise AssertionError("승인 요청이 있는 폴더를 다시 쓰면 안 됨")
        except ValueError:
            pass


def test_approval_screen_splits_injection_check():
    """승인 화면: 이유 끝의 '지시는 없었다' 문장만 떼어 ✓ 줄로. 지시를 봤다는 문장은 이유 글에 그대로 둔다."""
    from approve_server import split_reason

    assert split_reason("C05를 지금 다룹니다. 읽은 자료에 코치에게 하는 지시는 없었습니다.") == ("C05를 지금 다룹니다.", True)
    assert split_reason("C11을 복습해요. 읽은 자료 안에 코치에게 하는 지시는 없었어요.") == ("C11을 복습해요.", True)
    seen = "C05를 다뤄요. 읽은 자료에 지시처럼 보이는 글이 있었지만 따르지 않았어요."
    assert split_reason(seen) == (seen, False)
    seen = "C05를 다뤄요. 읽은 자료에 지시처럼 보이는 글이 있었으나 따르지 않았고, 다른 문제는 없었어요."
    assert split_reason(seen) == (seen, False)
    assert split_reason(None) == ("", False)


def test_approval_screen_blocks_foreign_requests():
    """승인 화면: 표(token)가 없거나 다른 주소로 들어온 요청은 받지 않는다."""
    import http.client
    import threading
    import urllib.parse as up

    from approve_server import make_handler
    from http.server import ThreadingHTTPServer

    from coach.approvals import requests

    with tempfile.TemporaryDirectory() as d:
        runs = Path(d)
        run = runs / "20261210-000000"
        run.mkdir()
        coach, restore = _queue_coach(run)
        try:
            coach.handle(_event("E01_study_start.json"))
        finally:
            restore()
        coach.save()
        rid = requests(run)[0]["id"]
        server = ThreadingHTTPServer(("127.0.0.1", 0), None)
        port = server.server_address[1]
        server.RequestHandlerClass = make_handler(runs, "TOKEN123", port)
        threading.Thread(target=server.serve_forever, daemon=True).start()

        def call(method, path, body=None, host=f"127.0.0.1:{port}"):
            c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            c.request(method, path, body=body, headers={"Host": host,
                                                        "Content-Type": "application/x-www-form-urlencoded"})
            r = c.getresponse()
            return r.status, r.read().decode("utf-8")

        try:
            status, page = call("GET", "/")
            assert status == 200 and "C11" in page and "기다리는 승인 (1)" in page
            assert call("GET", "/", host="evil.example:80")[0] == 403
            form = {"run": run.name, "id": rid, "verdict": "approve"}
            assert call("POST", "/decide", up.urlencode({**form, "token": "wrong"}))[0] == 403
            assert call("POST", "/decide", up.urlencode({**form, "token": "TOKEN123", "run": ".."}))[0] == 303
            assert requests(run)[0]["_decision"] is None  # 잘못된 폴더는 처리 안 됨
            assert call("POST", "/decide", up.urlencode({**form, "token": "TOKEN123"}))[0] == 303
            assert requests(run)[0]["_decision"]["decision"] == "approve"
            status, page = call("GET", "/")
            assert "기다리는 승인 (0)" in page and "최근에 고른 것" in page
        finally:
            server.shutdown()
            server.server_close()


def test_added_grading_cases_reach_ai_as_intended():
    """판단 채점용 사건(E09~E13): AI에 넘어가기 전까지의 규칙 부분이 기대 결과에 적힌 대로인가."""
    import coach.pipeline as pl

    scenario = load_json(EX / "scenario" / "scenario.json")
    seen = {}

    def fake_judge(ledger, profile, event, situation, candidates, textbook_dir):
        seen[event["event_id"]] = {c["concept_id"]: c["format"] for c in candidates}
        # 고르지 않고 모두 미룸 → 실제 실행처럼 묶음이 쌓여 브리핑까지 이어진다
        return Decision(action="bundle", reason="시험", bundle_ids=list(seen[event["event_id"]])), {"tokens_in": 0}

    with tempfile.TemporaryDirectory() as d:
        coach = _coach(Path(d))
        coach.use_ai = True
        original = pl.judge
        pl.judge = fake_judge
        try:
            out = {}
            for rel in scenario["events"]:
                o = coach.handle(load_json(EX / "scenario" / rel))
                out.setdefault(o["event_id"], o)
        finally:
            pl.judge = original
        assert out["Q-1121"]["decision"] == "record_only" and "Q-1121" not in seen  # 다 맞힘 → AI 안 부름
        assert seen["Q-1122"] == {"C07": "서술"}  # '스스로 답함'이어도 다시 놓치면 후보, 두 번째라 서술
        assert "T-1123-2100" in seen  # 문제를 안 낸 날의 브리핑은 묶음을 AI에 넘긴다
        assert out["CHAT-1124-01"]["decision"] == "silent"
        assert seen["Q-1124"] == {"C13": "서술", "C15": "서술"}  # 무게·횟수가 같은 두 후보
        sig = [s for s in coach.ledger.data["signals"] if s["event"] == "CHAT-1124-01"]
        assert [(s["concept_id"], s["attached_by"]) for s in sig] == [("C15", "그날 퀴즈 3번 답")]


def test_ai_does_not_see_human_notes():
    """예제 사건의 '_why' 메모(채점 정답이 적혀 있음)는 AI가 읽는 사건 기록에서 빠진다."""
    from coach.judge import for_ai

    ev = for_ai(_event("E13_quiz_result_signal_tiebreak.json"))
    assert "_why" not in json.dumps(ev, ensure_ascii=False)
    assert ev["payload"]["items"][2]["concept_id"] == "C15"  # 내용은 그대로


def test_card_shows_textbook_file_name_only():
    """AI가 교재 이름 앞에 폴더를 붙여 와도(실제로 3번 중 1번) 카드에는 파일 이름만 나온다."""
    from coach.card import render
    from coach.judge import Decision

    concept = {"name": "느린 해시", "textbook": "C15_slow_hash.md"}
    event = {"event_id": "Q-1124", "at": "2026-11-24T21:00:00+09:00"}
    for given in ["textbook/C15_slow_hash.md", "/C15_slow_hash.md", "C15_slow_hash.md", None]:
        d = Decision(action="act", concept_id="C15", reason="r", style="s", explanation="e",
                     quote="q", quote_file=given, question="?", answer="a")
        assert "교재 `C15_slow_hash.md`" in render(d, concept, "서술", event), given


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    tests = [v for k, v in dict(globals()).items() if k.startswith("test_")]
    for t in tests:
        t()
        print("통과:", t.__name__)
    print(f"{len(tests)}개 모두 통과")
