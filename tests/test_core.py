"""AI 없이 돌리는 핵심 규칙 시험. 실행: python tests/test_core.py"""

import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from coach.approvals import QueueApprover, coach_alive  # noqa: E402
from coach.env import cost_usd  # noqa: E402
from coach.judge import Decision  # noqa: E402
from coach.ledger import Ledger, load_json  # noqa: E402
from coach.pipeline import Coach  # noqa: E402
from coach.redact import redact  # noqa: E402
from coach.verify import SHORT_CHOICE, quote_in_book  # noqa: E402

EX = ROOT / "examples"
BOOK = (EX / "textbook" / "C05_dns_poisoning.md").read_text(encoding="utf-8")


def _scenes(says="별마트는 어디 있어요?", n=3):
    who = {"icon": "browser", "name": "크롬"}, {"icon": "hacker_server", "name": "해커 컴퓨터"}
    return [dict(left=who[0], right=who[1], says=says, reply="보여 주지 못해요", blocked=True, caption=f"{i}번 글이에요.")
            for i in range(1, n + 1)]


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
    base = dict(action="act", concept_id="C05", reason="r", style="새 방식", explanation="설명", scenes=_scenes(), question="q",
                answer="가", quote="가짜 대답은 HTTPS 첫인사에서 들통난다.")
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
                                         explanation="설명", scenes=_scenes(), quote="인용", quote_file="C11_rag.md",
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


def _judged_coach(out_dir: Path, seen: list | None = None, approver=None, **change):
    """AI 대신, 첫 후보로 올바른 카드를 만드는 가짜 판단을 쓰는 코치. change 로 카드의 일부를 망가뜨릴 수 있다."""
    import coach.pipeline as pl
    from coach.verify import _book_lines

    def fake(ledger, profile, event, situation, candidates, textbook_dir):
        if seen is not None:
            seen.append((event["event_id"], [c["concept_id"] for c in candidates]))
        first = candidates[0]
        book = textbook_dir / Path(ledger.concept(first["concept_id"])["textbook"]).name
        quote = next(x for x in _book_lines(book.read_text(encoding="utf-8")) if len(x) >= 15 and x.endswith("."))
        n = {"서술": 0, "객관식": 4}.get(first["format"], 3)
        card = dict(action="act", concept_id=first["concept_id"], reason="이유", style="시험 방식", explanation="설명", scenes=_scenes(),
                    quote=quote, quote_file=book.name, question="문제", choices=["가", "나", "다", "라"][:n], answer="가",
                    bundle_ids=[c["concept_id"] for c in candidates[1:]])
        return Decision(**{**card, **change}), {"tokens_in": 0}

    original, pl.judge = pl.judge, fake
    coach = Coach(load_json(EX / "profile.json"), Ledger(load_json(EX / "ledger.json")), EX / "textbook", out_dir,
                  approver or (lambda *a: ("pending", None)), use_ai=True)
    return coach, lambda: setattr(pl, "judge", original)


def _one(eid: str, at: str, result, cid="C05", corrects=None, **item) -> dict:
    ev = _quiz(eid, at, [{"no": 1, "concept_id": cid, "format": "객관식", "result": result, **item}])
    if corrects:
        ev["payload"]["corrects"] = corrects
    return ev


def _results(coach, cid="C05") -> list[tuple]:
    return [(h["quiz"], h["result"]) for h in coach.ledger.concept(cid)["history"]]


AT = "2026-11-25T10:00:00+09:00"
LATER = "2026-11-25T11:00:00+09:00"


def test_correction_replaces_old_result():
    """정정(같은 번호로 다시 보냄 / 새 번호 + corrects): 이력에는 고친 값만 남고, 카드를 새로 내지 않는다."""
    for fixed in (_one("F1", AT, "맞음"), _one("F2", LATER, "맞음", corrects="F1")):
        with tempfile.TemporaryDirectory() as d:
            seen = []
            coach, restore = _judged_coach(Path(d), seen)
            try:
                mentions = coach.ledger.concept("C05")["mentions"]
                assert coach.handle(_one("F1", AT, "반"))["decision"] == "act"
                o = coach.handle(fixed)
                assert o["decision"] == "record_only" and len(seen) == 1, o
                assert _results(coach) == [("Q-1104", "반"), ("F1", "맞음")]
                old = coach.ledger.data["corrected"]
                assert [(x["quiz"], x["result"], x["corrected_by"]) for x in old] == [("F1", "반", fixed["event_id"])]
                assert coach.ledger.concept("C05")["mentions"] == mentions + 1  # 다시 세기는 취소, 준 설명 1번은 셈
                assert (Path(d) / "cards" / "F1_C05.md").read_text(encoding="utf-8").startswith("> **이 카드는 풀지")
                # 고치기 전 결과가 한 번 더 와도 되돌아가지 않는다
                again = coach.handle(_one("F1", AT, "반"))
                assert again["decision"] == "record_only" and _results(coach)[-1] == ("F1", "맞음"), again
            finally:
                restore()


def test_old_double_save_after_correction_is_ignored():
    """새 번호로 고친 뒤에, 고치기 전 결과가 더 늦은 시각으로 두 번 저장돼 와도 정정이 풀리지 않는다."""
    with tempfile.TemporaryDirectory() as d:
        coach, restore = _judged_coach(Path(d))
        try:
            coach.handle(_one("F1", AT, "반"))
            coach.handle(_one("F2", LATER, "맞음", corrects="F1"))
            coach.handle(_one("F1", "2026-11-25T11:02:00+09:00", "반"))
            assert _results(coach)[-1] == ("F1", "맞음")
            coach.handle(_one("F3", "2026-11-25T12:00:00+09:00", "틀림", corrects="F2"))  # 정정을 다시 정정
            assert _results(coach) == [("Q-1104", "반"), ("F1", "틀림")]
        finally:
            restore()


def test_correction_to_miss_steps_in():
    """맞음 → 틀림으로 고쳐지면 새로 놓친 것이니 끼어든다. 고치지 않은 문항은 다시 묻지 않는다."""
    with tempfile.TemporaryDirectory() as d:
        seen = []
        coach, restore = _judged_coach(Path(d), seen)
        try:
            items = [{"no": 1, "concept_id": "C05", "format": "객관식", "result": "맞음"},
                     {"no": 2, "concept_id": "C12", "format": "객관식", "result": "맞음"}]
            assert coach.handle(_quiz("F1", AT, items))["decision"] == "record_only"
            fixed = json.loads(json.dumps(items))
            fixed[0]["result"] = "틀림"
            o = coach.handle(_quiz("F1", LATER, fixed))
            assert o["decision"] == "act" and o["concept"] == "C05" and o["format"] == "서술", o
            assert seen == [("F1", ["C05"])] and len(_results(coach, "C12")) == 2
        finally:
            restore()


def test_correction_moves_item_to_other_concept():
    """문항의 개념이 바뀌면 예전 개념의 이력·묶음에서 빠지고, 그 문항에 붙은 '헷갈림' 신호도 옮겨 간다."""
    with tempfile.TemporaryDirectory() as d:
        coach, restore = _judged_coach(Path(d))
        try:
            coach.handle(_chat("CH", AT, "7. 잘 모르겠습니다."))
            first = [{"no": 1, "concept_id": "C05", "format": "객관식", "result": "모름"},
                     {"no": 7, "concept_id": "C12", "format": "객관식", "result": "반"}]
            assert coach.handle(_quiz("F1", AT, first))["bundled"] == ["C12"]
            fixed = [first[0], {**first[1], "concept_id": "C04"}]
            coach.handle(_quiz("F1", LATER, fixed))
            assert "F1" not in [q for q, _ in _results(coach, "C12")] and _results(coach, "C04")[-1] == ("F1", "반")
            assert coach.ledger.bundle_ids() == ["C04"]
            assert [s["concept_id"] for s in coach.ledger.data["signals"]] == ["C04"]
        finally:
            restore()


def test_correction_withdraws_waiting_approval():
    """정정으로 근거가 사라지면 답을 기다리던 승인 요청을 거둔다. 이미 내린 결정은 그대로 둔다."""
    from coach.approvals import QueueApprover, decide, requests

    for decided in (False, True):
        with tempfile.TemporaryDirectory() as d:
            coach, restore = _judged_coach(Path(d), approver=QueueApprover(Path(d)))
            try:
                before = coach.progress["C05"]
                coach.handle(_one("F1", AT, "반"))
                if decided:
                    decide(Path(d), requests(Path(d))[0]["id"], "approve")
                coach.handle(_one("F2", LATER, "맞음", corrects="F1"))
                assert len(requests(Path(d))) == (1 if decided else 0)
                assert (coach.progress["C05"] == before) == (not decided)
            finally:
                restore()
                coach.approver.close()


def test_correction_arrives_before_original():
    with tempfile.TemporaryDirectory() as d:
        coach, restore = _judged_coach(Path(d))
        try:
            coach.handle(_one("F2", LATER, "맞음", corrects="F1"))
            for at in (AT, "2026-11-25T11:30:00+09:00"):
                o = coach.handle(_one("F1", at, "반"))
                assert o["decision"] == "record_only", o
            assert _results(coach) == [("Q-1104", "반"), ("F1", "맞음")]
        finally:
            restore()


def test_same_quiz_with_new_number_counts_once():
    """번호만 다르고 같은 때 온 같은 결과는 중복. 다음 날 같은 퀴즈를 또 틀린 것은 새 결과."""
    with tempfile.TemporaryDirectory() as d:
        coach, restore = _judged_coach(Path(d))
        try:
            coach.handle(_one("D1", AT, "모름"))
            assert coach.handle(_one("D2", "2026-11-25T10:02:00+09:00", "모름"))["decision"] == "record_only"
            assert coach.ledger.miss_count(coach.ledger.concept("C05")) == 2 and coach.ledger.bundle_ids() == []
            coach.handle(_one("D3", "2026-11-26T10:00:00+09:00", "모름"))
            assert coach.ledger.miss_count(coach.ledger.concept("C05")) == 3
        finally:
            restore()


def test_late_old_result_does_not_interrupt():
    """늦게 온 지난 결과: 더 나중 결과가 있는 개념은 이력만, 없는 개념은 다음 공부 시작 때로."""
    with tempfile.TemporaryDirectory() as d:
        seen = []
        coach, restore = _judged_coach(Path(d), seen)
        try:
            coach.handle(_one("NEW", "2026-11-26T10:00:00+09:00", "맞음"))
            mentions = coach.ledger.concept("C05")["mentions"]
            o = coach.handle(_one("OLD", AT, "반"))
            assert o["decision"] == "record_only" and _results(coach) == [("Q-1104", "반"), ("OLD", "반"), ("NEW", "맞음")]
            assert coach.ledger.concept("C05")["mentions"] == mentions
            o = coach.handle(_one("OLD2", "2026-11-25T12:00:00+09:00", "반", cid="C12"))
            assert o["decision"] == "bundle" and coach.ledger.bundle_ids() == ["C12"] and seen == [], o
        finally:
            restore()


def test_broken_events_are_held():
    """모양이 깨진 사건은 멈추지 않고 보류한다. 결과를 못 읽는 문항은 그 문항만 보류하고, 고쳐 보내면 이어서 처리한다."""
    with tempfile.TemporaryDirectory() as d:
        coach, restore = _judged_coach(Path(d))
        try:
            before = json.dumps(coach.ledger.data, ensure_ascii=False)
            no_at, no_id = _one("B1", AT, "반"), _one("B2", AT, "반")
            del no_at["at"], no_id["event_id"]
            for bad in (no_at, no_id, _quiz("B3", AT, None), _quiz("B4", AT, []), _one("B5", "어제 저녁", "반"), None):
                o = coach.handle(bad)
                assert o["decision"] == "error" and o["error"] and "보류" in o["notes"][0], o
            assert json.dumps(coach.ledger.data, ensure_ascii=False) == before
            assert coach.handle(_one("B4", AT, "반"))["decision"] == "act"  # 고쳐서 같은 번호로 다시 보냄

            items = [{"no": 1, "concept_id": "C12", "format": "객관식", "result": ""},
                     {"no": 2, "concept_id": "C04", "format": "객관식", "result": "맞음"}]
            o = coach.handle(_quiz("B6", "2026-11-26T10:00:00+09:00", items))
            assert [g["verdict"] for g in o["gate"]] == ["held", "record_only"] and len(_results(coach, "C12")) == 1, o
            o = coach.handle(_quiz("B6", "2026-11-26T10:05:00+09:00", [{**items[0], "result": "모름"}, items[1]]))
            assert o["decision"] == "act" and o["concept"] == "C12" and len(_results(coach, "C04")) == 2, o
        finally:
            restore()


def test_correction_rolls_back_on_failure():
    import coach.pipeline as pl

    with tempfile.TemporaryDirectory() as d:
        coach, restore = _judged_coach(Path(d))
        try:
            coach.handle(_one("F1", AT, "맞음"))
            before, ok = json.dumps(coach.ledger.data, ensure_ascii=False), pl.judge
            pl.judge = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("API 끊김"))
            assert coach.handle(_one("F2", LATER, "반", corrects="F1"))["decision"] == "error"
            assert json.dumps(coach.ledger.data, ensure_ascii=False) == before
            pl.judge = ok
            assert coach.handle(_one("F2", LATER, "반", corrects="F1"))["decision"] == "act"
        finally:
            restore()


def test_verify_blocks_incomplete_cards():
    from coach.verify import check

    ledger = Ledger(load_json(EX / "ledger.json"))
    good = dict(action="act", concept_id="C05", reason="r", style="장면 따라가기 (지난 두 번은 정의 설명)", explanation="설명", scenes=_scenes(),
                quote="가짜 대답은 HTTPS 첫인사에서 들통난다.", question="q", answer="나", choices=["가", "나", "다", "라"])

    def bad(fmt="객관식", **kw):
        return check(Decision(**{**good, **kw}), ledger, [{"concept_id": "C05", "format": fmt}], EX / "textbook")

    assert bad() == [] and bad(answer="2. 나") == [] and bad(answer="2번") == []
    assert bad("서술", choices=[], answer="모범 답") == []
    for kw in ({"explanation": " "}, {"scenes": []}, {"scenes": [{**s, "caption": " "} for s in _scenes()]}, {"answer": ""}, {"question": ""}, {"answer": "마"}, {"answer": "5번"},
               {"choices": ["가", "나", "나", "라"]}, {"choices": ["가", "나", "", "라"]},
               {"style": "정의 설명(다시 풀어 쓴 정의)"}, {"style": "다시 정의 설명"}, {"style": "정의설명"},
               {"quote": "해커 서버는 byeolmart.com 이름의 진짜 인증서를 받을 수 없어서"},
               {"quote": "DNSSEC의 도장은 사이트가 아니라 DNS 대답마다"}):
        assert bad(**kw), kw
    # 한 줄에 문장이 여럿이면 그중 온전한 문장 하나는 괜찮다
    assert bad(quote="도장 검사가 없더라도 마지막 그물이 있습니다.") == []


def test_whole_sentence_with_footnotes():
    """실제 책 원고처럼 문장 뒤에 각주 표시가 붙어 있어도 온전한 문장으로 본다."""
    from coach.verify import whole_sentence

    book = '이름을 먼저 묻습니다.[^3] 답이 "가짜"일 수도 있습니다.[^4] 그래서 도장을 봅니다.'
    for q in ("이름을 먼저 묻습니다.", '답이 "가짜"일 수도 있습니다.', "답이 \"가짜\"일 수도 있습니다.[^4]", "그래서 도장을 봅니다"):
        assert whole_sentence(q, book), q
    assert not whole_sentence('답이 "가짜"일 수도', book) and not whole_sentence("도장을 봅니다.", book)


def test_card_source_comes_from_checked_file():
    """AI가 출처 파일 이름을 틀리게 적어도 카드에는 코드가 실제로 확인한 교재 이름이 나온다."""
    with tempfile.TemporaryDirectory() as d:
        coach, restore = _judged_coach(Path(d), quote_file="C11_rag.md", answer="1번")
        try:
            o = coach.handle(_one("F1", AT, "모름", format="서술"))  # 보기 3개짜리 문제
            text = (Path(d) / o["card"]).read_text(encoding="utf-8")
            assert "교재 `C05_dns_poisoning.md`" in text and "C11_rag" not in text
            assert "정답 보기</summary>\n\n가\n" in text  # 번호로 온 정답은 보기 글로 보여 준다
        finally:
            restore()


def test_rejected_card_keeps_concept_for_next_study():
    """카드가 검사에 걸려도 놓친 개념을 잊지 않고, 다음 공부 시작 때 다시 후보로 올린다."""
    with tempfile.TemporaryDirectory() as d:
        seen = []
        coach, restore = _judged_coach(Path(d), seen, explanation="")
        try:
            o = coach.handle(_one("F1", AT, "반"))
            assert o["decision"] == "bundle" and o["verify_failed"] and not list((Path(d) / "cards").iterdir())
            coach.profile["goal"]["current"] = "웹·인터넷 기초"
            coach.handle({"event_id": "S", "type": "study_start", "at": "2026-11-26T09:00:00+09:00", "payload": {}})
            assert seen[-1] == ("S", ["C05"])
        finally:
            restore()


DAY2 = "2026-11-26T09:00:00+09:00"


def _start(eid: str, at: str) -> dict:
    return {"event_id": eid, "type": "study_start", "at": at, "payload": {}}


def test_concept_without_textbook_does_not_block_reviews():
    """교재가 없는 개념은 카드를 낼 수 없으니, 검사에 걸린 뒤 묶음에 남아 다른 복습을 막으면 안 된다."""
    from coach.verify import check

    for first in (True, False):  # 퀴즈에서 바로 걸림 / 문제 한도 때문에 이미 묶음에 있던 것이 공부 시작 때 걸림
        with tempfile.TemporaryDirectory() as d:
            seen = []
            coach, restore = _judged_coach(Path(d), seen)
            try:
                import coach.pipeline as pl
                good = pl.judge

                def fake(ledger, profile, event, situation, candidates, book_dir):
                    if ledger.concept(candidates[0]["concept_id"])["textbook"]:
                        return good(ledger, profile, event, situation, candidates, book_dir)
                    seen.append((event["event_id"], [c["concept_id"] for c in candidates]))
                    return Decision(action="act", concept_id=candidates[0]["concept_id"], reason="r", style="새 방식",
                                    explanation="설명", scenes=_scenes(), quote="교재에 없는 문장을 지어냈습니다.", question="q",
                                    choices=["가", "나", "다", "라"], answer="가"), {"tokens_in": 0}

                pl.judge = fake
                if first:
                    o = coach.handle(_quiz("F1", AT, [
                        {"no": 1, "concept_id": "C06", "format": "객관식", "result": "틀림"},
                        {"no": 2, "concept_id": "C05", "format": "객관식", "result": "틀림"}]))
                    assert o["verify_failed"] and coach.ledger.bundle_ids() == ["C05"], o
                else:
                    coach.ledger.add_to_bundle("C06", "2026-11-25", "오늘 문제 한도를 이미 씀")
                    assert coach.handle(_start("S1", DAY2))["verify_failed"]
                    assert coach.ledger.bundle_ids() == []
            finally:
                restore()


def test_failed_correction_keeps_earlier_card_and_approval():
    """같은 번호로 온 정정을 처리하다 실패해도, 전에 나간 카드와 기다리던 승인 요청은 그대로다."""
    import coach.pipeline as pl
    from coach.approvals import QueueApprover, requests

    with tempfile.TemporaryDirectory() as d:
        coach, restore = _judged_coach(Path(d), approver=QueueApprover(Path(d)))
        try:
            coach.profile["limits"]["questions_per_day"] = 5
            coach.handle(_one("F1", AT, "반"))
            snap = lambda: {p.name: p.read_text(encoding="utf-8")  # noqa: E731
                            for k in ("cards", "approvals") for p in (Path(d) / k).iterdir()}
            before = snap()
            assert len(before) == 3  # 카드 글 · 그림 · 승인 요청
            fixed = _quiz("F1", LATER, [{"no": 1, "concept_id": "C05", "format": "객관식", "result": "반"},
                                        {"no": 2, "concept_id": "C12", "format": "객관식", "result": "틀림"}])
            ok, pl.judge = pl.judge, lambda *a, **k: (_ for _ in ()).throw(RuntimeError("API 끊김"))
            assert coach.handle(fixed)["decision"] == "error"
            assert snap() == before
            pl.judge = ok
            # 승인 단계에서 실패하면 이번에 새로 만든 카드만 지운다
            approver, coach.approver = coach.approver, lambda *a: (_ for _ in ()).throw(RuntimeError("화면 꺼짐"))
            assert coach.handle(fixed)["decision"] == "error" and snap() == before
            coach.approver = approver
            assert coach.handle(fixed)["concept"] == "C12" and len(requests(Path(d))) == 2
        finally:
            restore()
            coach.approver.close()


def test_partial_correction_before_original_keeps_other_items():
    """일부 문항만 고친 결과가 먼저 와도, 뒤늦게 온 원래 결과의 나머지 문항은 채운다."""
    for number in (True, False):
        with tempfile.TemporaryDirectory() as d:
            coach, restore = _judged_coach(Path(d))
            try:
                items = [{"no": 1, "concept_id": "C05", "format": "객관식", "result": "틀림"},
                         {"no": 2, "concept_id": "C12", "format": "객관식", "result": "반"}]
                if not number:
                    items = [{**i, "no": 0} for i in items]
                fixed = _quiz("F2", LATER, [{**items[0], "result": "맞음"}])
                fixed["payload"]["corrects"] = "F1"
                coach.handle(fixed)
                o = coach.handle(_quiz("F1", AT, items))
                assert o["decision"] == "act" and o["concept"] == "C12", o
                assert _results(coach)[-1] == ("F1", "맞음") and _results(coach, "C12")[-1] == ("F1", "반")
                n = len(_results(coach, "C12"))
                assert coach.handle(_quiz("F1", AT, items))["decision"] == "record_only"  # 한 번 더 와도 그대로
                assert len(_results(coach, "C12")) == n and _results(coach)[-1] == ("F1", "맞음")
            finally:
                restore()


def test_second_correction_asks_again():
    """승인 뒤 맞음으로, 다시 틀림으로 고쳐지면: 예전 답과 겹치지 않는 새 승인 요청과 새 카드가 나온다."""
    from coach.approvals import QueueApprover, decide, requests

    with tempfile.TemporaryDirectory() as d:
        coach, restore = _judged_coach(Path(d), approver=QueueApprover(Path(d)))
        try:
            coach.profile["limits"]["questions_per_day"] = 5
            first = coach.handle(_one("F1", AT, "반"))
            decide(Path(d), requests(Path(d))[0]["id"], "approve")
            coach.handle(_one("F1", LATER, "맞음"))
            import coach.pipeline as pl
            good = pl.judge

            def other_style(*a):
                dec, info = good(*a)
                dec.style = "또 하나의 길"
                return dec, info

            pl.judge = other_style
            again = coach.handle(_one("F1", "2026-11-25T12:00:00+09:00", "틀림"))
            assert again["decision"] == "act" and again["card"] != first["card"], again
            waiting = [r for r in requests(Path(d)) if r["_decision"] is None]
            assert len(waiting) == 1 and len(requests(Path(d))) == 2
            decide(Path(d), waiting[0]["id"], "reject", "이미 앎")
        finally:
            restore()
            coach.approver.close()


def test_choices_with_decimals_and_symbols():
    """소수·부호·코드 기호가 든 보기를 같은 보기나 빈 보기로 오해하지 않는다."""
    from coach.verify import check, matching_choice

    ledger = Ledger(load_json(EX / "ledger.json"))
    base = dict(action="act", concept_id="C05", reason="r", style="새 방식", explanation="설명", scenes=_scenes(), question="q",
                quote="가짜 대답은 HTTPS 첫인사에서 들통난다.")
    cands = [{"concept_id": "C05", "format": "객관식"}]
    for choices in (["1.5초", "2.5초", "3.5초", "4.5초"], [">", "<", ">=", "*"], ["`>`", "`<`", "`*`", "`**`"],
                    ["1", "2", "3", "4"], ["1.", "2.", "3.", "4."], ["1. 1.5초", "2. 2.5초", "3. 3.5초"]):
        for answer in choices:
            assert check(Decision(**base, choices=choices, answer=answer), ledger, cands, EX / "textbook") == [], choices
            assert matching_choice(answer, choices) == answer
    assert matching_choice("가", ["1) **가**", "2) 나"]) == "1) **가**"
    for choices in (["1. 가", "2. 가", "3. 나"], ["**가**", "가", "나"], ["1) 3개", "2) 3개", "3) 4개"], ["가", " ", "나"]):
        assert check(Decision(**base, choices=choices, answer=choices[2]), ledger, cands, EX / "textbook"), choices


def test_correction_without_item_numbers():
    """문항 번호가 없는 퀴즈에서 같은 개념이 두 번 나와도 두 결과가 뒤섞이지 않는다."""
    def quiz(at, *results):
        return _quiz("F1", at, [{"no": 0, "concept_id": "C05", "format": "객관식", "result": r} for r in results])

    for new in (("맞음", "맞음"), ("맞음", "모름"), ("반", "틀림")):
        with tempfile.TemporaryDirectory() as d:
            coach, restore = _judged_coach(Path(d))
            try:
                coach.handle(quiz(AT, "반", "맞음"))
                coach.handle(quiz(LATER, *new))
                assert sorted(r for q, r in _results(coach) if q == "F1") == sorted(new), _results(coach)
            finally:
                restore()
    with tempfile.TemporaryDirectory() as d:  # 하나만 고쳐 보내면 어느 문항인지 알 수 없다 → 짐작하지 않고 알린다
        coach, restore = _judged_coach(Path(d))
        try:
            coach.handle(quiz(AT, "반", "맞음"))
            o = coach.handle(quiz(LATER, "맞음"))
            assert sorted(r for q, r in _results(coach) if q == "F1") == ["맞음", "반"], o
            assert any("어느 문항" in n for n in o["notes"]), o
        finally:
            restore()


def test_correction_retires_card_sent_at_next_study():
    """미뤘다가 다음 공부 시작 때 나간 카드도, 그 근거였던 퀴즈가 고쳐지면 거둔다. 다른 근거가 남아 있으면 둔다."""
    from coach.approvals import QueueApprover, requests

    for other_miss in (False, True):
        with tempfile.TemporaryDirectory() as d:
            coach, restore = _judged_coach(Path(d), approver=QueueApprover(Path(d)))
            try:
                coach.profile["limits"]["questions_per_day"] = 0
                coach.profile["goal"]["current"] = "웹·인터넷 기초"
                coach.handle(_one("F1", AT, "반"))
                if other_miss:
                    coach.handle(_one("F2", "2026-11-25T15:00:00+09:00", "틀림"))
                coach.profile["limits"]["questions_per_day"] = 1
                o = coach.handle(_start("S", DAY2))
                assert o["decision"] == "act" and o["concept"] == "C05", o
                fix = coach.handle(_one("F3", "2026-11-26T10:00:00+09:00", "맞음", corrects="F1"))
                card = (Path(d) / o["card"]).read_text(encoding="utf-8")
                assert card.startswith("> **이 카드는 풀지") != other_miss, fix
                assert len(requests(Path(d))) == (1 if other_miss else 0)
                if other_miss:  # 남은 근거까지 고쳐지면 그때 거둔다
                    coach.handle(_one("F4", "2026-11-26T11:00:00+09:00", "맞음", corrects="F2"))
                    assert (Path(d) / o["card"]).read_text(encoding="utf-8").startswith("> **이 카드는 풀지")
                    assert requests(Path(d)) == []
            finally:
                restore()
                coach.approver.close()


def test_retired_words_and_cost_reasons():
    """거둔 카드의 말은 '그 퀴즈'만 말하고, 비용 리포트는 정정·지난 판·늦은 결과를 제 이유로 적는다."""
    from coach.card import RETIRED
    from tools.cost_report import gate_reason

    assert "그 퀴즈에서는" in RETIRED
    with tempfile.TemporaryDirectory() as d:
        coach, restore = _judged_coach(Path(d))
        try:
            coach.handle(_one("N", "2026-11-27T10:00:00+09:00", "맞음"))
            coach.handle(_one("F1", AT, "맞음", cid="C04"))
            for ev, word in [(_one("F2", "2026-11-25T10:01:00+09:00", "맞음", cid="C04"), "번호만 다른"),
                             (_one("F3", "2026-11-25T13:00:00+09:00", "맞음", cid="C05", corrects="F1"), "정정"),
                             (_one("F4", LATER, "맞음", cid="C05", corrects="F1"), "더 나중에 고친"),
                             (_one("F5", "2026-11-25T14:00:00+09:00", "맞음", cid="C05", corrects="F1"), "정정"),
                             (_one("L1", AT, "반"), "늦게"), (_one("L2", AT, "반", cid="C12"), "늦게")]:
                o = coach.handle(ev)
                assert "ai" not in o and word in gate_reason(o), (ev["event_id"], gate_reason(o), o)
        finally:
            restore()


def test_card_picture_is_drawn_by_code():
    """컷 내용만 받아 코드가 그린다. 넘치거나 모르는 그림이면 그리지 않고 까닭을 말한다. 글은 그림 코드로 새지 않는다."""
    import typing
    import xml.dom.minidom

    from coach import picture
    from coach.judge import Actor

    assert set(typing.get_args(Actor.model_fields["icon"].annotation)) == set(picture.ICONS)
    for icon in picture.ICONS:
        xml.dom.minidom.parseString(picture.draw([{**s, "left": {"icon": icon, "name": "이름"}} for s in _scenes()]))
    svg = picture.draw(_scenes(says="<script>&"))
    x_mark = "m0-12l-12 12"  # 빨간 X는 막혔을 때만: 나쁜 일이 이루어진 것에 붙으면 거꾸로 읽힌다
    assert x_mark in svg and x_mark not in picture.draw([{**s, "blocked": False} for s in _scenes()])
    assert "<script>" not in svg and "&lt;script&gt;&amp;" in svg
    xml.dom.minidom.parseString(svg)
    assert picture.problems(_scenes(says="가" * 40)) and picture.problems(_scenes(n=1)) and picture.problems(_scenes(n=5))
    assert picture.problems([{**s, "note": "함께 못 씀"} for s in _scenes()])
    assert picture.problems([{**s, "left": {"icon": "dragon", "name": "용"}} for s in _scenes()])


def test_only_hacker_side_speaks_in_red():
    """빨강은 해커 쪽이 한 말에만. 해커를 막은 쪽의 말은 검정이다 (2026-12-12 사용자가 찾은 오류)."""
    import re

    from coach import picture

    def colors(left, right, **more):
        svg = picture.draw([dict(left=left, right=right, says="문 열어 주세요", caption="글", **more)] * 2)
        return {re.sub("[“”]", "", text): color for color, text in re.findall(r'fill="(#\w+)">([^<]+)</text>', svg)}

    hacker, shop = {"icon": "hacker", "name": "해커"}, {"icon": "server", "name": "쇼핑 사이트"}
    fake = {"icon": "server", "name": "가짜 사이트"}  # AI가 보통 서버로 적어 와도 해커 쪽이다
    for blocked in (True, False):
        got = colors(hacker, shop, reply="못 들어와요", blocked=blocked)
        assert got["문 열어 주세요"] == picture.BAD and got["못 들어와요"] == picture.INK
        got = colors(shop, fake, reply="못 들어와요", blocked=blocked)
        assert got["문 열어 주세요"] == picture.INK and got["못 들어와요"] == picture.BAD
    assert colors(hacker, shop, note="거짓말!")["거짓말!"] == picture.BAD
    assert colors(shop, hacker, note="덧붙임")["덧붙임"] == picture.INK
    for icon, name in (("browser", "가짜 사이트"), ("document", "해커 후기")):  # 실제로 AI가 이렇게 적어 온 적이 있다
        assert colors({"icon": icon, "name": name}, shop)["문 열어 주세요"] == picture.BAD
    assert "hacker_server" == picture._looks({"icon": "browser", "name": "가짜 사이트"})["icon"]
    assert colors({"icon": "browser_warn", "name": "가짜 사이트 경고"}, shop)["문 열어 주세요"] == picture.INK


def test_blocked_without_reply_still_shows_x():
    """대답 없이 막힌 컷에도 X가 있다. 없으면 공격이 성공한 것처럼 읽힌다."""
    from coach import picture

    for more in ({"note": "잠겨 있어요"}, {}):
        cuts = [{**s, "reply": None, **more} for s in _scenes()]
        assert picture.draw(cuts).count("m0-12l-12 12") == len(cuts)
        assert "m0-12l-12 12" not in picture.draw([{**s, "blocked": False} for s in cuts])


def test_card_text_keeps_tags_and_links():
    """카드 글의 <script>가 화면에서 사라지지 않고, 파일 이름에 빈칸이 있어도 그림이 걸린다."""
    from coach.card import render
    from coach.judge import Decision

    tag = "<script>를 글자로"
    d = Decision(action="act", concept_id="C04", reason="r", style="(비유)", title=tag, explanation=tag, question=tag, quote=tag,
                 choices=[tag, "'<' 기호", "`<b>` 표시"], answer=tag, scenes=[{**s, "caption": tag} for s in _scenes(says=tag)])
    md = render(d, {"name": "XSS", "textbook": "C04_xss.md"}, "객관식", {"event_id": "Q 1", "at": AT}, "Q 1_C04.svg")
    assert "<script>" not in md and "&lt;script>를 글자로" in md
    assert "'<' 기호" in md and "`<b>` 표시" in md and "](Q%201_C04.svg)" in md and "## 다시 설명할게요 ((비유))" in md


def test_card_has_one_story_and_no_inside_words():
    """카드에는 그림 · 컷마다 붙은 글 · 쉬운 '왜 지금'만 나온다. 개념 번호가 든 판단 이유는 기록에만 남는다."""
    with tempfile.TemporaryDirectory() as d:
        coach, restore = _judged_coach(Path(d), scenes=_scenes(), title="어디서 들통날까", reason="C05는 세 후보 중 가장 약함",
                                       style="장면 따라가기 (지난번은 정의)")
        try:
            o = coach.handle(_one("F1", AT, "모름"))
        finally:
            restore()
        md = (Path(d) / "cards" / "F1_C05.md").read_text(encoding="utf-8")
        assert (Path(d) / "cards" / "F1_C05.svg").read_text(encoding="utf-8").startswith("<svg")
        assert "](F1_C05.svg)" in md and "1. 1번 글이에요." in md and "# 오늘의 복습: 어디서 들통날까" in md
        assert "지난 퀴즈 두 번에서 막힌 내용이에요." in md and "(장면 따라가기)" in md
        assert "C05는" not in md and "C05는" in o["ai_decision"]["reason"]
        assert coach.ledger.concept("C05")["explanations"][-1]["about"] == "어디서 들통날까"


def test_card_goes_out_even_without_picture():
    """그림을 그릴 수 없어도 글이 있으니 카드는 낸다. 까닭은 기록에 남는다."""
    with tempfile.TemporaryDirectory() as d:
        coach, restore = _judged_coach(Path(d), scenes=_scenes(says="가" * 40))
        try:
            o = coach.handle(_one("F1", AT, "모름"))
        finally:
            restore()
        assert o["decision"] == "act" and [p.suffix for p in (Path(d) / "cards").iterdir()] == [".md"]
        assert any("그림을 그리지 못해" in n for n in o["notes"])
        assert "1. 1번 글이에요." in (Path(d) / "cards" / "F1_C05.md").read_text(encoding="utf-8")


def test_failed_event_leaves_no_picture():
    """카드를 낸 뒤 처리에 실패하면 글과 그림을 함께 거둔다."""
    with tempfile.TemporaryDirectory() as d:
        def broken(*a):
            raise RuntimeError("승인 화면 끊김")
        coach, restore = _judged_coach(Path(d), approver=broken, scenes=_scenes())
        try:
            assert coach.handle(_one("F1", AT, "모름"))["decision"] == "error"
        finally:
            restore()
        assert not list((Path(d) / "cards").iterdir())


def test_approval_page_shows_picture():
    """승인함에도 같은 그림과 글이 나오고, 글 속 기호는 화면 코드로 바뀌지 않는다."""
    from approve_server import render_explanation

    page = render_explanation({"scenes": _scenes(says="<b>안녕"), "explanation": "끝 <i>말"})
    assert "<svg" in page and "<li>1번 글이에요.</li>" in page and "<b>안녕" not in page and "<i>말" not in page
    assert render_explanation({"explanation": "옛 카드"}) == "<p>옛 카드</p>"  # 그림이 없던 때의 승인 요청


# ---------------------------------------------------------------- 카드 답 돌려받기
def _study_coach(out: Path, approver=None):
    """카드마다 설명 방식이 달라지는 가짜 판단. AI에게 간 상황 글을 asked 에 모은다."""
    import coach.pipeline as pl

    coach, restore = _judged_coach(out, approver=approver)
    plain, asked = pl.judge, []

    def fake(ledger, profile, event, situation, candidates, book_dir):
        decision, info = plain(ledger, profile, event, situation, candidates, book_dir)
        asked.append(situation)
        decision.style, decision.question = f"방식 {len(asked)}", f"문제 {len(asked)}"
        return decision, info

    pl.judge = fake
    return coach, restore, asked


def _card(kind: str, eid: str, at: str, card: str, **payload) -> dict:
    return {"event_id": eid, "type": kind, "at": at, "payload": {"card": card, **payload}}


DAY1, DAY4 = "2026-11-24T14:00:00+09:00", "2026-11-27T14:00:00+09:00"


def test_card_answer_loop_until_solved():
    """모름 → 더 쉬운 말로 → 맞힘 → 사흘 뒤 설명 없이 → 맞힘 → 승인받아 '스스로 답함'."""
    with tempfile.TemporaryDirectory() as d:
        out, asks = Path(d), []
        coach, restore, situations = _study_coach(out, lambda eid, action, cid, ctx: (asks.append(action), ("approve", None))[1])
        c = coach.ledger.concept("C05")
        try:
            assert coach.handle(_one("Q1", DAY1, "모름"))["format"] == "서술"
            assert c["mentions"] == 1
            o = coach.handle(_card("card_answer", "A1", DAY1, "Q1_C05", unknown=True))
            assert o["result"] == "모름" and "ai" not in o and coach.ledger.bundle_ids() == ["C05"]
            o = coach.handle(_card("card_next", "N1", DAY1, "Q1_C05", want="easier"))  # 하루 한도를 이미 썼어도 부탁이면 낸다
            assert o["decision"] == "act" and o["format"] == SHORT_CHOICE and coach.ledger.bundle_ids() == []
            assert "더 쉬운 말로" in situations[-1] and "모르겠어요" in situations[-1]
            assert c["mentions"] == 0 and coach.ledger.questions_today("2026-11-24") == 1  # 카드에서 놓쳐 다시 0부터, 부탁받은 것은 세지 않음
            assert [e.get("answer") for e in c["explanations"][-2:]] == ["모름", None]
            o = coach.handle(_card("card_answer", "A2", DAY1, "N1_C05", choice=1))
            assert o["result"] == "맞음" and c["recheck_on"] == "2026-11-27" and c["status"] == "설명함"
            assert asks == ["진행표에 '설명함' 쓰기"]  # 읽고 바로 맞힌 것으로는 '스스로 답함'을 묻지 않는다
            early = coach.handle({"event_id": "S0", "type": "study_start", "at": "2026-11-26T14:00:00+09:00", "payload": {}})
            assert early.get("concept") != "C05"
            o = coach.handle({"event_id": "S1", "type": "study_start", "at": DAY4, "payload": {}})
            assert o["decision"] == "act" and o["concept"] == "C05" and "approval" not in o
            md = (out / "cards" / "S1_C05.md").read_text(encoding="utf-8")
            assert md.index("## 문제 하나") < md.index("풀고 나서 설명 보기") < md.index("## 다시 설명할게요")
            o = coach.handle(_card("card_answer", "A3", DAY4, "S1_C05", choice=1))
        finally:
            restore()
        assert asks[-1] == "진행표에 '스스로 답함' 쓰기" and c["status"] == "스스로 답함"
        assert coach.progress["C05"] == "스스로 답함 (2026-11-27, 코치)" and "recheck_on" not in c


def test_recheck_missed_or_refused_comes_back():
    """다시 확인에서 놓치거나 승인을 거절하면 '스스로 답함'으로 적지 않고 다시 복습 후보가 된다."""
    for pick, verdict in ((2, "approve"), (1, "reject")):
        with tempfile.TemporaryDirectory() as d:
            coach, restore, _ = _study_coach(Path(d), lambda *a: (verdict, "아직 자신이 없어요"))
            c = coach.ledger.concept("C11")
            try:
                coach.handle(_one("Q1", DAY1, "반", cid="C11"))
                coach.ledger.data["bundle"] = []
                coach.handle(_card("card_next", "N1", DAY1, "Q1_C11", want="example"))
                coach.handle(_card("card_answer", "A1", DAY1, "N1_C11", choice=1))
                coach.handle({"event_id": "S1", "type": "study_start", "at": DAY4, "payload": {}})
                coach.handle(_card("card_answer", "A2", DAY4, "S1_C11", choice=pick))
            finally:
                restore()
            assert c["status"] == "설명함" and not {"recheck_on", "confirmed_on"} & set(c)
            assert ("C11" in coach.ledger.bundle_ids()) == (pick == 2)


def test_quiz_miss_cancels_recheck():
    """카드를 맞혔어도 그 뒤 퀴즈에서 또 놓치면 다시 확인이 아니라 놓친 것으로 다룬다."""
    with tempfile.TemporaryDirectory() as d:
        coach, restore, _ = _study_coach(Path(d))
        try:
            coach.handle(_one("Q1", DAY1, "모름"))
            coach.handle(_card("card_next", "N1", DAY1, "Q1_C05", want="easier"))
            coach.handle(_card("card_answer", "A1", DAY1, "N1_C05", choice=1))
            o = coach.handle(_one("Q2", "2026-11-25T14:00:00+09:00", "틀림"))
        finally:
            restore()
        assert o["decision"] == "act" and "recheck_on" not in coach.ledger.concept("C05")


def test_card_answer_is_taken_once_and_only_for_real_cards():
    with tempfile.TemporaryDirectory() as d:
        coach, restore, _ = _study_coach(Path(d))
        try:
            coach.handle(_one("Q1", DAY1, "모름"))
            coach.handle(_card("card_next", "N1", DAY1, "Q1_C05", want="easier"))
            for n, want in (("X1", {"choice": 9}), ("X2", {"choice": True}), ("X3", {})):  # 없는 보기 → 장부 그대로
                assert coach.handle(_card("card_answer", n, DAY1, "N1_C05", **want))["decision"] == "error"
            assert coach.ledger.data["answers"] == []
            coach.handle(_card("card_answer", "A1", DAY1, "N1_C05", choice=2))
            coach.handle(_card("card_answer", "A2", DAY1, "N1_C05", choice=1))  # 정답을 보고 다시 낸 답
            assert [a["result"] for a in coach.ledger.data["answers"]] == ["틀림"]
            for bad in ("없는_카드", "../coach", "", None):
                assert any("없는 카드" in x for x in coach.handle(_card("card_answer", f"B{bad}", DAY1, bad, choice=1))["notes"])
            assert coach.handle(_card("card_next", "N2", DAY1, "Q1_C05", want="example"))["decision"] == "record_only"  # 두 번 누름
        finally:
            restore()


def test_followups_have_a_daily_cap():
    """부탁받은 카드도 하루 3장까지. 넘으면 버리지 않고 다음 공부 시작 때로."""
    with tempfile.TemporaryDirectory() as d:
        coach, restore, situations = _study_coach(Path(d))
        try:
            coach.handle(_one("Q1", DAY1, "모름"))
            card = "Q1_C05"
            for n in range(1, 5):
                o = coach.handle(_card("card_next", f"N{n}", DAY1, card, want="example"))
                card = f"N{n}_C05"
        finally:
            restore()
        assert o["decision"] == "bundle" and o["bundled"] == ["C05"] and len(situations) == 4


def test_essay_answer_is_graded_with_book_evidence():
    """서술 답은 AI가 채점하되, 근거가 교재에 없으면 한 번 더 채점하고 그래도 없으면 적지 않는다. 비밀 값은 가린다."""
    import coach.pipeline as pl
    from coach.judge import Grade

    good = "가짜 대답은 HTTPS 첫인사에서 들통난다."
    for quotes, want in (([good], "반"), (["지어낸 근거 문장입니다 정말로요.", good], "반"), (["지어낸 근거 문장입니다 정말로요."] * 2, None)):
        with tempfile.TemporaryDirectory() as d:
            coach, restore, _ = _study_coach(Path(d))
            left, said_to_ai, original = list(quotes), [], pl.grade_essay

            def fake(ledger, event, question, said, book_dir):
                said_to_ai.append(said + json.dumps(event, ensure_ascii=False))
                return (Grade(result="반", good="첫 고리는 맞아요.", missing="마지막 고리가 빠졌어요.", quote=left.pop(0)),
                        {"tokens_in": 10, "tokens_out": 1, "cost_usd": 0.01})

            pl.grade_essay = fake
            try:
                coach.handle(_one("Q1", DAY1, "틀림"))
                o = coach.handle(_card("card_answer", "A1", DAY1, "Q1_C05", text="도장을 봐요 password=hunter2secret"))
            finally:
                pl.grade_essay = original
                restore()
            assert o.get("result") == want and (o["decision"] == "error") == (want is None)
            assert len(coach.ledger.data["answers"]) == (want is not None) and not left
            assert "hunter2secret" not in json.dumps([said_to_ai, coach.ledger.data], ensure_ascii=False)
            if want:
                assert o["ai"]["cost_usd"] == 0.01 * len(quotes)


def test_ai_hears_which_styles_worked():
    from coach.answers import style_results

    with tempfile.TemporaryDirectory() as d:
        coach, restore, _ = _study_coach(Path(d))
        try:
            coach.handle(_one("Q1", DAY1, "모름"))
            assert style_results(coach.ledger) == ""  # 답한 카드가 없으면 AI에게 보내는 글도 예전과 같다
            coach.handle(_card("card_answer", "A1", DAY1, "Q1_C05", unknown=True))
            coach.handle(_card("card_next", "N1", DAY1, "Q1_C05", want="easier"))
            coach.handle(_card("card_answer", "A2", DAY1, "N1_C05", choice=1))
        finally:
            restore()
        assert style_results(coach.ledger) == "방식 1 0/1 · 방식 2 1/1"


def test_answer_on_screen():
    """화면에서 답하기: 정답은 답하기 전에 화면에 없고, 끝난 실행을 이어서 장부에 남는다."""
    import threading
    import urllib.error
    import urllib.parse
    import urllib.request
    from http.server import ThreadingHTTPServer

    from approve_server import make_handler

    with tempfile.TemporaryDirectory() as d:
        run = Path(d) / "runs" / "r1"
        run.mkdir(parents=True)
        coach, restore, _ = _study_coach(run, QueueApprover(run))
        try:
            coach.handle(_one("Q1", DAY1, "모름"))
            coach.handle(_card("card_next", "N1", DAY1, "Q1_C05", want="easier"))
        finally:
            restore()
        coach.save()
        server = ThreadingHTTPServer(("127.0.0.1", 0), None)
        port = server.server_address[1]
        server.RequestHandlerClass = make_handler(run.parent, "tok", port)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{port}"
        get = lambda path="/": urllib.request.urlopen(base + path).read().decode()  # noqa: E731

        def post(path, **form):
            return urllib.request.urlopen(base + path, urllib.parse.urlencode(
                {"token": "tok", "run": "r1", "card": "N1_C05", **form}).encode()).read().decode()

        try:
            page = get()
            assert "문제 2" in page and "정답" not in page and 'name="choice"' in page
            try:
                post("/answer", token="x", choice=1)
                raise AssertionError("표가 틀린 요청을 받음")
            except urllib.error.HTTPError as e:
                assert e.code == 403
            assert "처리하지 못했어요" in post("/answer", card="../../x", choice=1)
            page = post("/answer", choice=2)
            assert "아쉽게 틀렸어요" in page and "정답" in page and "더 쉬운 말로 다시" in page
            page = post("/next", want="skip")
            assert "다음 공부를 시작할 때" in page
        finally:
            server.shutdown()
            server.server_close()
        after = load_json(run / "ledger_after.json")
        assert [a["result"] for a in after["answers"]] == ["틀림"] and after["card_next"]["N1_C05"] == "skip"
        assert (run / "done").exists() and not coach_alive(run)


def test_essay_on_screen_keeps_the_draft_when_grading_fails():
    """서술 답은 뒤에서 채점한다. 실패하면 까닭과 함께 써 둔 글이 칸에 그대로 남고, 다시 내면 채점된다."""
    import os
    import threading
    import time
    import urllib.parse
    import urllib.request
    from http.server import ThreadingHTTPServer

    import coach.pipeline as pl
    from approve_server import make_handler
    from coach.judge import Grade

    with tempfile.TemporaryDirectory() as d:
        run = Path(d) / "runs" / "r1"
        run.mkdir(parents=True)
        coach, restore, _ = _study_coach(run, QueueApprover(run))
        try:
            coach.handle(_one("Q1", DAY1, "모름"))
        finally:
            restore()
        coach.save()
        replies = [ValueError("AI가 대답하지 않음"),
                   (Grade(result="반", good="첫 고리는 맞아요.", missing="끝 고리가 빠졌어요.",
                          quote="가짜 대답은 HTTPS 첫인사에서 들통난다."), {"cost_usd": 0.01})]

        def fake(*a):
            time.sleep(0.2)
            r = replies.pop(0)
            if isinstance(r, Exception):
                raise r
            return r

        original, pl.grade_essay = pl.grade_essay, fake
        key = os.environ.get("ANTHROPIC_API_KEY")
        os.environ["ANTHROPIC_API_KEY"] = "test"
        server = ThreadingHTTPServer(("127.0.0.1", 0), None)
        port = server.server_address[1]
        server.RequestHandlerClass = make_handler(run.parent, "tok", port)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{port}"
        get = lambda path="/": urllib.request.urlopen(base + path).read().decode()  # noqa: E731

        def answer() -> str:
            page = urllib.request.urlopen(base + "/answer", urllib.parse.urlencode(
                {"token": "tok", "run": "r1", "card": "Q1_C05", "text": "도장을 <확인>해요"}).encode()).read().decode()
            assert "쓰는 중이에요" in page and "<textarea name" not in page
            for _ in range(100):
                now = json.loads(get("/count"))
                if not now["busy"]:
                    return get(now["to"].split("#")[0])
                time.sleep(0.05)
            raise AssertionError("채점이 끝나지 않음")

        try:
            page = answer()
            assert "AI가 대답하지 않음" in page and "도장을 &lt;확인&gt;해요</textarea>" in page
            page = answer()
            assert "반은 맞았어요" in page and "끝 고리가 빠졌어요." in page and "</textarea>" not in page
        finally:
            server.shutdown()
            server.server_close()
            pl.grade_essay = original
            os.environ.pop("ANTHROPIC_API_KEY")
            if key is not None:
                os.environ["ANTHROPIC_API_KEY"] = key
        assert [a["result"] for a in load_json(run / "ledger_after.json")["answers"]] == ["반"]


def _solve_until_recheck(coach, cid="C05"):
    """놓침 → 새 카드 → 맞힘 → 사흘 뒤 다시 확인 카드(S1)까지."""
    coach.handle(_one("Q1", DAY1, "모름", cid=cid))
    coach.ledger.data["bundle"] = []
    coach.handle(_card("card_next", "N1", DAY1, f"Q1_{cid}", want="easier"))
    coach.handle(_card("card_answer", "A1", DAY1, f"N1_{cid}", choice=1))
    return coach.handle({"event_id": "S1", "type": "study_start", "at": DAY4, "payload": {}})


def test_unanswered_recheck_card_is_not_sent_again():
    with tempfile.TemporaryDirectory() as d:
        coach, restore, _ = _study_coach(Path(d))
        try:
            assert _solve_until_recheck(coach)["concept"] == "C05"
            o = coach.handle({"event_id": "S2", "type": "study_start", "at": "2026-11-28T14:00:00+09:00", "payload": {}})
            assert o["decision"] == "act" and o["concept"] != "C05", o  # 다른 복습을 막지도 않는다
            o = coach.handle(_card("card_answer", "A2", "2026-11-28T15:00:00+09:00", "S1_C05", choice=1))
        finally:
            restore()
        assert o["approval"]["action"] == "진행표에 '스스로 답함' 쓰기"


def test_late_approvals_do_not_undo_newer_facts():
    """다시 놓친 뒤의 '스스로 답함' 승인, '스스로 답함' 뒤에 온 옛 '설명함' 승인은 쓰지 않는다."""
    from coach.approvals import decide, requests

    for missed_again in (True, False):
        with tempfile.TemporaryDirectory() as d:
            run = Path(d)
            coach, restore, _ = _study_coach(run, QueueApprover(run))
            try:
                _solve_until_recheck(coach)
                coach.handle(_card("card_answer", "A2", DAY4, "S1_C05", choice=1))
                if missed_again:
                    coach.handle(_one("Q2", "2026-11-28T14:00:00+09:00", "틀림"))
            finally:
                restore()
            coach.save()
            ids = {r["action"]: r["id"] for r in requests(run) if r["concept_id"] == "C05" and r["event_id"] in ("Q1", "A2")}
            note = decide(run, ids["진행표에 '스스로 답함' 쓰기"], "approve")
            decide(run, ids["진행표에 '설명함' 쓰기"], "approve")
            status = Ledger(load_json(run / "ledger_after.json")).concept("C05")["status"]
            shown = load_json(run / "progress.json")["C05"]
            if missed_again:
                assert "다시 놓쳐" in note and status != "스스로 답함" and not shown.startswith("스스로 답함")
            else:
                assert status == "스스로 답함" and shown == "스스로 답함 (2026-11-27, 코치)", shown


def test_once_solved_concept_is_reviewed_after_its_card():
    """'스스로 답함'이던 개념을 다시 놓쳐 받은 카드: 맞히면 다시 확인, 틀리면 다음 공부 때 정말 다시 나온다."""
    with tempfile.TemporaryDirectory() as d:
        coach, restore, _ = _study_coach(Path(d))
        assert coach.ledger.concept("C07")["status"] == "스스로 답함"
        try:
            assert _solve_until_recheck(coach, "C07")["concept"] == "C07"
        finally:
            restore()
    with tempfile.TemporaryDirectory() as d:
        coach, restore, _ = _study_coach(Path(d))
        coach.ledger.concept("C07")["mentions"] = 3  # 설명 한도를 채웠어도 카드에서 또 놓친 것은 새 증거
        try:
            coach.handle(_one("Q1", DAY1, "모름", cid="C07"))
            coach.handle(_card("card_answer", "A1", DAY1, "Q1_C07", unknown=True))
            o = coach.handle({"event_id": "S1", "type": "study_start", "at": DAY4, "payload": {}})
        finally:
            restore()
        assert o["decision"] == "act" and o["concept"] == "C07", o


def test_old_card_does_not_reopen_a_confirmed_concept():
    with tempfile.TemporaryDirectory() as d:
        coach, restore, _ = _study_coach(Path(d), lambda *a: ("approve", None))
        try:
            _solve_until_recheck(coach)
            coach.handle(_card("card_answer", "A2", DAY4, "S1_C05", choice=1))
            coach.handle(_card("card_answer", "A3", DAY4, "Q1_C05", unknown=False, text="") | {"event_id": "A3"})
            import coach.pipeline as pl
            from coach.judge import Grade
            original, pl.grade_essay = pl.grade_essay, lambda *a: (
                Grade(result="맞음", good="", missing="", quote="가짜 대답은 HTTPS 첫인사에서 들통난다."), {"cost_usd": 0})
            try:
                assert coach.handle(_card("card_answer", "A4", DAY4, "Q1_C05", text="증명서를 못 내요"))["result"] == "맞음"
            finally:
                pl.grade_essay = original
        finally:
            restore()
        c = coach.ledger.concept("C05")
        assert c["status"] == "스스로 답함" and "recheck_on" not in c


def test_asked_card_the_ai_declines_is_kept_for_later():
    import coach.pipeline as pl

    with tempfile.TemporaryDirectory() as d:
        coach, restore, _ = _study_coach(Path(d))
        try:
            coach.handle(_one("Q1", DAY1, "모름"))
            pl.judge = lambda *a: (Decision(action="silent", reason="쓰지 않음", bundle_ids=[]), {"tokens_in": 0})
            o = coach.handle(_card("card_next", "N1", DAY1, "Q1_C05", want="easier"))
        finally:
            restore()
        assert o["decision"] == "bundle" and o["bundled"] == ["C05"] and not o.get("capped")


def test_recheck_works_when_the_old_card_file_is_gone():
    """장부만 새 실행 폴더로 이어 써도 다시 확인이 나온다."""
    with tempfile.TemporaryDirectory() as d:
        coach, restore, _ = _study_coach(Path(d))
        try:
            coach.handle(_one("Q1", DAY1, "모름"))
            coach.handle(_card("card_next", "N1", DAY1, "Q1_C05", want="easier"))
            coach.handle(_card("card_answer", "A1", DAY1, "N1_C05", choice=1))
            for p in (Path(d) / "questions").glob("*.json"):
                p.unlink()
            o = coach.handle({"event_id": "S1", "type": "study_start", "at": DAY4, "payload": {}})
        finally:
            restore()
        assert o["decision"] == "act" and o["concept"] == "C05", o


# ---------------------------------------------------------------- 공부 시작 (study.py · 실제 진행표)
TABLE = """# 진행표

## 아직 모르는 것

놓친 것을 적는다.

| 날짜 | 칸 | 내용 | 상태 |
|---|---|---|---|
| 2026-11-21 | 2-2 | 도장은 DNS 대답마다 찍힌다 (퀴즈 5번, 반만 맞음: "서버에") | 설명함 (2026-11-21, 채점 때) · 다시 설명함 (2026-11-22, 2-3 칸) |
| 2026-11-24 | 2-6 | 후기란 글은 글자로 바꿔 넣는다 (퀴즈 8번 서술, 답하지 못함) | 설명함 (2026-11-24, 채점 때) |
| 2026-11-25 | 3-1 | 지시와 자료를 나누는 장치가 없다 (퀴즈 1번, ③을 고름) | 스스로 답함 (2026-11-26, 퀴즈 2번) |
| 2026-12-05 | 4-5 ① | 가짜 답은 첫인사에서 들통난다 (퀴즈 2번, 답하지 못함) | 설명함 (2026-12-05, 채점 때) |

## 다른 부분

| 2026-12-05 | 이 줄은 | 표가 아니다 (퀴즈 9번, 반만 맞음) | - |
"""
NEW_ROW = "| 2026-12-13 | 4-6 | 후기란 글을 글자로 바꾸는 것은 서버 몫이다 (퀴즈 3번, ①을 고름) | 설명함 (2026-12-13, 채점 때) |\r\n"
BOOKS = {"02 인젝션.md": "C04_xss.md", "11 웹페이지.md": "C04_xss.md", "12 DNS.md": "C05_dns_poisoning.md"}


def _my_study(d: Path):
    """가짜 공부 폴더(진행표 + 책)와, AI 대신 정해 둔 대로 묶는 Mine. (source, 진행표 경로, 묶어 달라고 온 글들)"""
    from coach.grouping import Group, Groups
    from study import Mine

    real = d / "real"
    (real / "book").mkdir(parents=True)
    for name, example in BOOKS.items():
        (real / "book" / name).write_bytes((EX / "textbook" / example).read_bytes())
    table = real / "progress.md"
    table.write_bytes(TABLE.replace("\n", "\r\n").encode("utf-8"))
    asked = []

    def ask(contents, concepts, chapters):
        asked.append(contents)
        have = {c["name"]: c["id"] for c in concepts}
        groups = {}
        for n, text in enumerate(contents, 1):
            name, chapter = (("가짜 DNS 답", "12 DNS.md") if "도장" in text or "첫인사" in text else
                             ("글자로 바꿔 넣기", "11 웹페이지.md") if "후기란" in text else ("지시와 자료", "02 인젝션.md"))
            groups.setdefault(name, Group(existing_id=have.get(name), name=name, missing_link="고리", chapter=chapter, rows=[])).rows.append(n)
        return Groups(groups=list(groups.values())), {"tokens_in": 1, "tokens_out": 1, "cost_usd": 0.0}

    config = {"real_study_dir": str(real), "private_words": ["홍길동"],
              "study": {"progress_table": "progress.md", "chapters_dir": "book", "goal": "웹·인터넷 기초",
                        "goals": [[0, "AI 보안"], [11, "웹·인터넷 기초"]]}}
    return Mine(config, d / "home", ask), table, asked


def _fake_judge(calls: list):
    """후보 가운데 첫째로 카드를 내는 가짜 판단. 되돌리는 함수를 돌려준다."""
    import coach.pipeline as pl

    original = pl.judge

    def fake(ledger, profile, event, situation, candidates, book_dir):
        calls.append([c["concept_id"] for c in candidates])
        c = ledger.concept(candidates[0]["concept_id"])
        book = (book_dir / Path(c["textbook"]).name).read_text(encoding="utf-8")
        quote = next(ln for ln in book.splitlines() if len(ln) > 30 and ln.endswith(".") and not ln.startswith("#"))
        decision = Decision(action="act", concept_id=c["id"], reason="까닭", style=f"방식 {len(calls)}", title="카드 제목",
                            scenes=_scenes(), explanation="설명", quote=quote, question="비밀 문제", answer="비밀 정답",
                            choices=["비밀 정답", "나", "다", "라"], bundle_ids=[x["concept_id"] for x in candidates[1:]])
        return decision, {"tokens_in": 1, "tokens_out": 1, "cost_usd": 0.0}

    pl.judge = fake
    return lambda: setattr(pl, "judge", original)


def _at(day: int, hour: int = 14):
    from datetime import datetime, timedelta, timezone
    return datetime(2026, 12, day, hour, tzinfo=timezone(timedelta(hours=9)))


def test_table_becomes_ledger():
    """실제 진행표의 줄이 날짜 순서로 이력이 되고, 표 밖의 줄은 읽지 않는다."""
    from study import start

    with tempfile.TemporaryDirectory() as d:
        source, table, asked = _my_study(Path(d))
        calls = []
        restore = _fake_judge(calls)
        try:
            result = start(source, source.home, _at(12))
        finally:
            restore()
        ledger = Ledger(load_json(source.home / "run" / "ledger_after.json"))
        by_name = {c["name"]: c for c in ledger.data["concepts"]}
        dns, xss, done = by_name["가짜 DNS 답"], by_name["글자로 바꿔 넣기"], by_name["지시와 자료"]
        assert [(h["date"], h["result"]) for h in dns["history"]] == [("2026-11-21", "반"), ("2026-12-05", "모름")]
        assert dns["goal_tags"] == ["웹·인터넷 기초"] and done["goal_tags"] == ["AI 보안"]
        assert done["status"] == "스스로 답함" and done["id"] not in calls[0]
        assert xss["history"][0]["format"] == "서술" and len(asked[0]) == 4
        assert calls == [[dns["id"], xss["id"]]], "무거운 결과·최근 것이 먼저"
        assert dns["mentions"] == 2, "다시 놓친 12/5부터 다시 세고, 코치 카드가 한 번 더함"
        assert result["ok"] and result["card"] and "카드 제목" in result["say"][0]
        assert "비밀" not in " ".join(result["say"]), "문제와 정답은 대화에 내보내지 않는다"
        assert table.read_bytes() == TABLE.replace("\n", "\r\n").encode("utf-8"), "승인 전에는 진행표를 안 고친다"


def test_second_start_does_not_pay_again():
    """안 푼 카드가 있으면 그 카드를, 오늘 카드를 이미 풀었으면 냈다고만 알린다. 둘 다 AI를 부르지 않는다."""
    from coach import desk
    from study import start

    with tempfile.TemporaryDirectory() as d:
        source, table, asked = _my_study(Path(d))
        calls = []
        restore = _fake_judge(calls)
        run = source.home / "run"
        try:
            start(source, source.home, _at(12))
            again, next_day = start(source, source.home, _at(12, 18)), start(source, source.home, _at(13))
            assert again["card"] and next_day["card"] and "안 푼 카드" in next_day["say"][0] and len(calls) == 1
            desk.send(run, "card_answer", desk.cards(run)[0]["card"], {"choice": 1}, now=_at(13, 15))
            table.write_bytes(table.read_bytes().replace("\r\n\r\n## 다른".encode(), ("\r\n" + NEW_ROW + "\r\n## 다른").encode("utf-8")))
            result = start(source, source.home, _at(13, 16))
            assert result["card"] and len(calls) == 2, "어제 낸 카드를 풀었고 오늘 문제는 아직이라 새 카드가 나온다"
            assert [len(a) for a in asked] == [4, 1], "새로 생긴 줄만 묶는다"
            ledger = Ledger(load_json(run / "ledger_after.json"))
            xss = next(c for c in ledger.data["concepts"] if c["name"] == "글자로 바꿔 넣기")
            assert [h["result"] for h in xss["history"]] == ["모름", "틀림"] and calls[1] == [xss["id"]]
            desk.send(run, "card_answer", desk.cards(run)[0]["card"], {"choice": 1}, now=_at(13, 17))
            result = start(source, source.home, _at(13, 18))
            assert result["ok"] and not result["card"] and len(calls) == 2, result
            dns_again = start(source, source.home, _at(16))
            assert "다시 확인" in dns_again["say"][0] and "카드 제목" not in " ".join(dns_again["say"])
        finally:
            restore()


def test_approval_writes_one_cell_of_the_real_table():
    """승인하면 그 개념의 가장 최근 줄 상태 칸 끝에만 한 번 덧붙고, 쓰기 전 판이 남는다. 줄바꿈 모양도 그대로."""
    from coach import approvals, study_table
    from study import start

    for verdict, text, want in (("approve", None, "다시 설명함 (2026-12-12, 코치)"),
                                ("edit", "한 번 더 봄 | 12/12\n그림으로", "한 번 더 봄 / 12/12 그림으로"), ("reject", None, None)):
        with tempfile.TemporaryDirectory() as d:
            source, table, _ = _my_study(Path(d))
            restore, run, before = _fake_judge([]), source.home / "run", table.read_bytes()
            try:
                start(source, source.home, _at(12))
            finally:
                restore()
            req = approvals.requests(run)[0]
            approvals.decide(run, req["id"], verdict, None, text)
            notes = [study_table.push(run), study_table.push(run)]
            after = table.read_bytes()
            if want is None:
                assert after == before and notes == [{}, {}]
                continue
            assert after == before.replace("설명함 (2026-12-05, 채점 때) |".encode("utf-8"),
                                           f"설명함 (2026-12-05, 채점 때) · {want} |".encode("utf-8")), want
            assert "4-5 ①" in notes[0][req["id"]] and want in notes[0][req["id"]] and notes[1] == {}
            assert [p.read_bytes() for p in (source.home / "backup").iterdir()] == [before]
            rows = study_table.keyed(study_table.parse_table(after.decode("utf-8")))
            assert len(rows) == 4 and len(study_table.explanations_from_status(rows["2026-12-05 4-5 ① 2번"]["status"])) == 1


def test_table_write_refuses_when_unsure():
    """같은 줄이 둘이거나 줄이 사라졌으면 쓰지 않고 까닭을 알린다. 같은 말은 두 번 쓰지 않는다."""
    from coach.study_table import append_status

    key, line = "2026-12-05 4-5 ① 2번", next(ln for ln in TABLE.splitlines() if "4-5 ①" in ln)
    for md, why in ((TABLE.replace(line, line + "\n" + line), "여러 개"), (TABLE.replace(line + "\n", ""), "찾지 못함")):
        try:
            append_status(md, key, "설명함 (2026-12-12, 코치)")
        except ValueError as e:
            assert why in str(e), e
        else:
            raise AssertionError(why)
    once, said = append_status(TABLE, key, "설명함 (2026-12-12, 코치)")
    assert once != TABLE and said == "다시 설명함 (2026-12-12, 코치)"
    assert append_status(once, key, "설명함 (2026-12-12, 코치)") == (once, said)


def test_bad_groups_wait_for_the_next_start():
    """AI가 잘못 묶은 줄(없는 장, 없는 개념, 두 개념에 걸침, 빠뜨림)은 장부에 넣지 않고 다음에 다시 본다."""
    from coach.grouping import Group, Groups, place

    def group(rows, chapter="12 DNS.md", existing=None):
        return Group(existing_id=existing, name="이름", missing_link="고리", chapter=chapter, rows=rows)

    ledger = Ledger({"concepts": []})
    groups = Groups(groups=[group([1, 2]), group([2, 3]), group([4], chapter="없는 장.md"), group([5], existing="R77"), group([99])])
    placed, problems = place(ledger, ["a", "b", "c", "d", "e", "f"], groups, ["12 DNS.md"], lambda c: ["웹"])
    assert placed == {"a": "R01", "c": "R02"} and [c["id"] for c in ledger.data["concepts"]] == ["R01", "R02"]
    assert "4줄은" in problems[-1], problems


def test_failed_judgement_keeps_the_grouping():
    """카드를 못 만들어도 묶은 것은 남아, 다시 부를 때 같은 줄을 또 묶지 않는다."""
    import coach.pipeline as pl
    from study import start

    with tempfile.TemporaryDirectory() as d:
        source, _, asked = _my_study(Path(d))
        original = pl.judge

        def broken(*_):
            raise RuntimeError("AI가 대답하지 않음")

        pl.judge = broken
        try:
            failed = start(source, source.home, _at(12))
        finally:
            pl.judge = original
        restore = _fake_judge([])
        try:
            result = start(source, source.home, _at(12, 15))
        finally:
            restore()
        assert not failed["ok"] and result["card"] and len(asked) == 1


def test_quiet_bundle_does_not_block_other_concepts():
    """묶음에 조용히 있을 개념만 남으면, 공부를 시작할 때 나머지 개념에서 고른다."""
    with tempfile.TemporaryDirectory() as d:
        coach, restore, _ = _study_coach(Path(d))
        try:
            quiet = coach.ledger.concept("C04")
            quiet["mentions"] = coach.profile["limits"]["max_mentions_per_concept"]
            coach.ledger.data["bundle"] = [{"concept_id": "C04", "since": "2026-11-23", "reason": "미룸"}]
            o = coach.handle({"event_id": "S1", "type": "study_start", "at": DAY1, "payload": {}})
        finally:
            restore()
        assert any(g["concept"] != "C04" and g["verdict"] == "candidate" for g in o["gate"]), o


def test_example_start_works_without_my_settings():
    """예제 기록으로도 시작할 수 있고, 이어진 진행표가 없으니 아무 파일에도 쓰지 않는다."""
    from coach import study_table
    from study import Example, start

    with tempfile.TemporaryDirectory() as d:
        restore = _fake_judge([])
        try:
            result = start(Example(), Path(d), _at(12))
        finally:
            restore()
        assert result["ok"] and result["card"] and study_table.push(Path(d) / "run") == {}


def test_book_copy_drops_footnotes():
    from study import without_notes

    text = "이름을 주소로 바꿔요.[^1] 주소록이에요.[^12]\n\n[^1]: 출처 https://a.example\n    이어진 줄\n[^12]: 출처 둘\n\n다음 문단이에요.\n"
    assert without_notes(text) == "이름을 주소로 바꿔요. 주소록이에요.\n\n\n다음 문단이에요.\n"


def test_one_solved_row_does_not_close_the_concept():
    """같은 날 놓친 문항이 둘이면 둘 다 풀려야 개념이 해결된다."""
    from coach import study_table

    row = "| 2026-12-05 | 4-5 | 내용 (퀴즈 {}번, 반만 맞음) | {} |"
    told, solved = "설명함 (2026-12-05, 채점 때)", "스스로 답함 (2026-12-08)"
    ledger = Ledger({"concepts": [{"id": "R01", "name": "이름", "history": [], "explanations": [], "status": "모름", "mentions": 0}]})
    placed = {"2026-12-05 4-5 6번": "R01", "2026-12-05 4-5 7번": "R01"}
    for six, seven, want in ((told, told, "설명함"), (told, f"{told} · {solved}", "설명함"), (solved, solved, "스스로 답함")):
        md = "\n".join(["## 아직 모르는 것", row.format(6, six), row.format(7, seven)])
        study_table.sync(ledger, study_table.keyed(study_table.parse_table(md)), placed, False)
        assert ledger.concept("R01")["status"] == want, (six, seven)


def test_edited_words_are_not_counted_as_new_explanations():
    """고쳐서 승인한 말에 '코치'가 없어도 Claude의 새 설명으로 세지 않는다. '못'이 들어 있어도 쓴 것은 쓴 것이다."""
    from coach import approvals, study_table
    from study import start

    with tempfile.TemporaryDirectory() as d:
        source, table, _ = _my_study(Path(d))
        restore, run = _fake_judge([]), source.home / "run"
        try:
            start(source, source.home, _at(12))
        finally:
            restore()
        req = approvals.requests(run)[0]
        approvals.decide(run, req["id"], "edit", None, "설명함 (2026-12-12, 아직 못 외움)")
        note = study_table.push(run)[req["id"]]
        assert study_table.wrote_it(note) and not study_table.wrote_it("진행표에는 쓰지 못함 (까닭)")
        ledger = Ledger(load_json(run / "ledger_after.json"))
        before = ledger.concept(req["concept_id"])["mentions"]
        rows = study_table.keyed(study_table.parse_table(table.read_bytes().decode("utf-8")))
        study_table.sync(ledger, rows, {}, False, study_table.written(run))
        assert ledger.concept(req["concept_id"])["mentions"] == before


def test_grouping_failure_still_gives_a_card():
    """새 줄을 못 묶은 날도 이미 아는 개념으로 카드를 내고, 새 줄은 다음에 다시 본다."""
    from coach import desk
    from study import start

    with tempfile.TemporaryDirectory() as d:
        source, table, asked = _my_study(Path(d))
        restore, run, ask = _fake_judge([]), source.home / "run", source.ask

        def broken(*_):
            raise RuntimeError("모양이 다름")

        try:
            start(source, source.home, _at(12))
            desk.send(run, "card_answer", desk.cards(run)[0]["card"], {"choice": 1}, now=_at(12, 15))
            table.write_bytes(table.read_bytes().replace("\r\n\r\n## 다른".encode(), ("\r\n" + NEW_ROW + "\r\n## 다른").encode("utf-8")))
            source.ask = broken
            result = start(source, source.home, _at(13))
            assert result["card"] and "묶지 못해" in " ".join(result["say"]), result
            desk.send(run, "card_answer", desk.cards(run)[0]["card"], {"choice": 2}, now=_at(13, 15))
            source.ask = ask
            start(source, source.home, _at(14))
            assert len(asked[-1]) == 1
        finally:
            restore()


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    tests = [v for k, v in dict(globals()).items() if k.startswith("test_")]
    for t in tests:
        t()
        print("통과:", t.__name__)
    print(f"{len(tests)}개 모두 통과")
