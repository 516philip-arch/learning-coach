"""코치 본체: 사건 하나를 받아 장부 → 거름망 → 판단 → 검증 → 카드 → 승인 → 기록 순서로 처리한다."""

import copy
import glob
import json
from collections.abc import Callable
from pathlib import Path

from . import answers, approvals, card, gate, quiz_log, verify
from .approvals import PROGRESS_ACTION, SOLVED_ACTION
from .judge import Decision, grade_essay, judge
from .ledger import MISS_WEIGHT, Ledger, days_off, event_day, load_json, save_json
from .redact import confusion_lines, find_hidden_instructions, redact, redact_private_all
from .verify import SHORT_CHOICE

# 승인 묻기: (사건 번호, 하려는 일, 개념 번호, 보여 줄 내용) → (approve/edit/reject/pending, 이유[, 고친 말])
# 고친 말은 edit 일 때 진행표에 대신 쓸 말이다.
Approver = Callable[[str, str, str, dict], tuple]

START_FILE = "coach.json"  # 이 실행을 나중에 이어서 할 때 필요한 것 (프로필 · 교재 폴더)


class Coach:
    def __init__(self, profile: dict, ledger: Ledger, textbook_dir: Path, out_dir: Path,
                 approver: Approver, use_ai: bool = True, private_words: list[str] | None = None):
        self.profile = profile
        self.private_words = private_words or []  # 이름·회사처럼 가려야 할 단어 (local_config.json)
        self.ledger = ledger
        self.textbook_dir = textbook_dir
        self.out_dir = out_dir
        self.approver = approver
        self.use_ai = use_ai
        (out_dir / "cards").mkdir(parents=True, exist_ok=True)
        # 진행표("아직 모르는 것" 표)의 대역. 실제로 쓸 때는 사용자의 보안 폴더 진행표가 된다.
        self.progress = {c["id"]: c["status"] for c in ledger.data["concepts"]}

    @classmethod
    def resume(cls, run_dir: Path, approver: Approver, use_ai: bool = True,
               private_words: list[str] | None = None) -> "Coach":
        """끝난 실행을 이어서 한다 (카드 답이 들어왔을 때). approver 가 '일하는 중' 잠금을 쥔 뒤에 부른다."""
        with approvals.run_lock(run_dir):
            start = load_json(run_dir / START_FILE)
            coach = cls(start["profile"], Ledger(load_json(run_dir / "ledger_after.json")),
                        Path(start["textbook_dir"]), run_dir, approver, use_ai, private_words)
            coach.progress = load_json(run_dir / "progress.json")
        return coach

    # ------------------------------------------------------------------ 입구
    def handle(self, event: dict) -> dict:
        out = self._handle(event)
        self._checkpoint()
        return out

    def _handle(self, event: dict) -> dict:
        problem = quiz_log.shape_problem(event)
        if problem:  # 모양이 깨진 사건: 장부를 건드리지 않고 보류. 고쳐서 같은 번호로 다시 보내면 처음부터 처리한다
            return self._hold(event, problem)
        if self.private_words:  # 이름·회사 같은 단어는 어떤 사건이든 AI·기록에 닿기 전에 가린다
            event = redact_private_all(event, self.private_words)
        out = {"event_id": event["event_id"], "type": event["type"], "at": event["at"],
               "decision": "record_only", "gate": [], "bundled": [], "notes": []}
        self._undo_after: tuple[str, set[str]] | None = None  # 정정으로 근거가 사라진 카드 (처리가 끝난 뒤 거둔다)
        if event["type"] == "quiz_result":
            reading = quiz_log.classify(self.ledger, event)
            if reading.kind in ("duplicate", "stale"):
                out["notes"].append(reading.why)
                quiz_log.remember(self.ledger, event, reading)
                self.ledger.mark_processed(event["event_id"])
                self._write_log(out)
                return out
        elif self.ledger.is_processed(event["event_id"]):
            out["notes"].append("이미 처리한 사건 → AI를 부르지 않고 기록만 (장부도 다시 바꾸지 않음)")
            self._write_log(out)
            return out
        handler = getattr(self, f"_on_{event['type']}", None)
        if handler is None:
            out["notes"].append(f"모르는 사건 종류: {event['type']} → 기록만")
            self.ledger.mark_processed(event["event_id"])
            self._write_log(out)
            return out

        # 처리 도중 실패하면 장부·목표·진행표를 사건 전 상태로 되돌리고, 처리함 표시도 하지 않는다
        # (같은 사건이 다시 오면 처음부터 다시 판단할 수 있게)
        snapshot = (copy.deepcopy(self.ledger.data), copy.deepcopy(self.profile), dict(self.progress))
        files = self._files_of(event["event_id"])
        try:
            handler(event, out)
            self.ledger.mark_processed(event["event_id"])
        except Exception as e:  # noqa: BLE001  사건 하나가 실패해도 나머지는 계속 처리
            self.ledger.data, profile, self.progress = snapshot
            self.profile.clear()
            self.profile.update(profile)
            # 이번에 새로 만든 카드·'물을 것'만 거둔다 (같은 번호의 앞선 판에서 이미 나간 것은 그대로)
            for p in self._files_of(event["event_id"]) - files:
                p.unlink(missing_ok=True)
            out = {**out, "decision": "error", "bundled": [], "error": f"{type(e).__name__}: {e}"}
            out["notes"] = [f"처리 실패 → 장부를 되돌리고 처리함 표시 안 함 ({type(e).__name__})"]
            self._undo_after = None
        if self._undo_after:
            self._retire_cards(out, *self._undo_after)
        self._write_log(out)
        return out

    def _files_of(self, event_id: str) -> set[Path]:
        """이 사건 번호로 만든 카드와, 아직 답하지 않은 승인 요청 파일들."""
        mine = {self.out_dir / c["file"] for c in self.ledger.data["cards"] if c["event"] == event_id}
        mine |= {p for c in self.ledger.data["concepts"]
                 for ext in ("md", "svg")  # 카드 글과 카드 그림
                 for p in (self.out_dir / "cards").glob(f"{glob.escape(event_id)}_{c['id']}*.{ext}")}
        mine |= set((self.out_dir / answers.QUESTION_DIR).glob(f"{glob.escape(event_id)}_*.json"))
        return mine | {self.out_dir / approvals.APPROVAL_DIR / f"{r['id']}.json"
                       for r in approvals.requests(self.out_dir)
                       if r["event_id"] == event_id and r["_decision"] is None}

    def _hold(self, event, problem: str) -> dict:
        get = event.get if isinstance(event, dict) else (lambda _key: None)
        at = None if "시각" in problem or "'at'" in problem else get("at")
        out = {"event_id": str(get("event_id") or "(번호 없음)"), "type": str(get("type") or "(종류 없음)"),
               "at": at if isinstance(at, str) else None, "decision": "error", "gate": [], "bundled": [],
               "notes": ["읽을 수 없는 사건 → 장부를 바꾸지 않고 보류 (고쳐서 다시 보내면 처리함)"],
               "error": problem}
        if self.private_words:
            out = redact_private_all(out, self.private_words)
        self._write_log(out)
        return out

    def _retire_cards(self, out: dict, quiz: str, cids: set[str]) -> None:
        """정정으로 '놓치지 않은 것'이 된 개념: 답을 기다리는 승인은 거두고, 이미 나간 카드에는 표시를 붙인다."""
        for sent in quiz_log.cards_without_ground(self.ledger, quiz, cids):
            cid, sent["retired"] = sent["concept_id"], out["event_id"]
            for req in approvals.withdraw(self.out_dir, sent["event"], cid):
                self.ledger.record_approval(cid, req["day"], req["action"], "withdrawn", "퀴즈 결과가 고쳐짐")
                out["notes"].append(f"{cid} 승인 요청을 거둠 (퀴즈 결과가 고쳐짐)")
            path = self.out_dir / sent["file"]
            if path.exists():
                path.write_text(card.RETIRED + path.read_text(encoding="utf-8"), encoding="utf-8")
                out["notes"].append(f"{cid} 복습 카드에 '풀지 않아도 됨' 표시를 붙임")

    # ------------------------------------------------------------------ 사건별
    def _on_quiz_result(self, event: dict, out: dict) -> None:
        reading = quiz_log.classify(self.ledger, event)
        quiz, correction, fill = reading.quiz, reading.kind == "correction", reading.kind == "fill"
        if reading.why:
            out["notes"].append(reading.why)
        late = quiz_log.is_late(self.ledger, event, quiz)
        items = []
        for item in event["payload"]["items"]:
            problem = quiz_log.item_problem(item)
            if problem:
                get = item.get if isinstance(item, dict) else (lambda _key: None)
                out["gate"].append({"item": get("no"), "concept": get("concept_id") or get("concept_name"),
                                    "verdict": "held", "why": f"{problem} → 이 문항은 보류"})
                out["notes"].append(f"문항 {get('no')} 보류: {problem}")
            else:
                items.append(item)
        if fill:  # 일부만 고친 결과가 먼저 와 있음 → 거기 없던 문항만 더한다
            items = quiz_log.missing_items(self.ledger, quiz, items)
        already = quiz_log.missed_in(self.ledger, quiz)  # 이 퀴즈에서 이미 놓친 것으로 처리한 개념
        newly: set[str] = set()
        if correction:
            newly, cleared, changes = quiz_log.correct(self.ledger, event, quiz, items)
            out["notes"].append("고친 점: " + (" / ".join(changes) if changes else "없음"))
            if cleared:
                self._undo_after = (quiz, cleared)

        candidates = []
        seen = set()
        for item in items:
            if correction:
                concept = self.ledger.concept(item.get("concept_id"))
            else:
                concept = self.ledger.add_quiz_item(event, item, quiz=quiz)
            if concept is None:
                out["gate"].append({"item": item.get("no"), "concept": item.get("concept_name"),
                                    "verdict": "record_only", "why": "장부에 없던 개념 → 따로 기록만"})
                continue
            if correction and concept["id"] not in newly:
                out["gate"].append({"item": item.get("no"), "concept": concept["id"], "verdict": "record_only",
                                    "why": "정정으로 새로 놓친 개념이 아님 → 이력만 맞춤"})
                continue
            if fill and concept["id"] in already:
                out["gate"].append({"item": item.get("no"), "concept": concept["id"], "verdict": "record_only",
                                    "why": "이 퀴즈에서 이미 놓친 것으로 처리한 개념 → 이력만 더함"})
                continue
            if self.ledger.has_newer_result(concept["id"], quiz):
                out["gate"].append({"item": item.get("no"), "concept": concept["id"], "verdict": "record_only",
                                    "why": "이 개념은 더 나중에 본 퀴즈 결과가 이미 있음 → 이력만 제자리에 더함"})
                continue
            verdict, why = gate.triage_concept(self.ledger, self.profile, concept["id"], item["result"])
            out["gate"].append({"item": item.get("no"), "concept": concept["id"], "verdict": verdict, "why": why})
            if verdict == "candidate":
                fmt = question_format(item, self.ledger.miss_count(concept))
                if concept["id"] in seen:  # 한 퀴즈에서 같은 개념을 두 문항 놓침 → 후보는 하나로 (형식은 그대로)
                    cand = next(c for c in candidates if c["concept_id"] == concept["id"])
                    cand["note"] += f" · 같은 퀴즈 {item.get('no')}번도 놓침({item['result']})"
                    if MISS_WEIGHT[item["result"]] > MISS_WEIGHT[cand["result"]]:
                        cand["result"] = item["result"]  # 더 무거운 결과로 본다
                    if fmt == SHORT_CHOICE:  # 어느 문항이든 서술에 '모름'이면 서술을 또 내지 않는다
                        cand["format"] = fmt
                    continue
                seen.add(concept["id"])
                candidates.append({"concept_id": concept["id"], "format": fmt, "note": why,
                                   "result": item["result"]})

        quiz_log.remember(self.ledger, event, reading)
        # 퀴즈 답을 낼 때 한 말("2. 모르겠습니다 …")을 이번 문항의 개념에 붙인다
        for cid, how in self.ledger.attach_signals(event_day(event), from_quiz=event["event_id"]):
            out["notes"].append(f"헷갈림 신호를 {cid}에 붙임 ({how})")

        if not candidates:
            silent = any(g["verdict"] == "silent" for g in out["gate"])
            out["decision"] = "silent" if silent else "record_only"
            return
        if late:  # 지난 날짜의 결과가 뒤늦게 옴 → 공부 흐름을 끊지 않고 다음 공부 시작 때 다시 본다
            day = event_day(event)
            for cand in candidates:
                self.ledger.add_to_bundle(cand["concept_id"], day, "지난 날짜의 퀴즈 결과가 늦게 옴", quiz)
            out["decision"] = "bundle"
            out["bundled"] = [c["concept_id"] for c in candidates]
            out["notes"].append("지난 날짜의 결과가 늦게 옴 → AI를 부르지 않고 다음 공부 시작 때로 미룸")
            return
        chapter = event["payload"].get("chapter") or "이름 없는 퀴즈"
        self._decide(event, out, candidates, quiz=quiz,
                     situation=f"퀴즈 '{chapter}' 결과가 " + ("고쳐져서 다시 도착함" if correction else "도착함"))

    def _on_study_start(self, event: dict, out: dict) -> None:
        day = event_day(event)
        last = event["payload"].get("last_study_date") or self.ledger.data.get("last_study_date")
        off = days_off(last, day) if last else 0
        self.ledger.data["last_study_date"] = day
        if self._recheck(event, out):
            return
        bundle = self.ledger.bundle_ids()
        pool = bundle or [c["id"] for c in self.ledger.open_concepts()]
        if bundle and not any(gate.triage_concept(self.ledger, self.profile, cid)[0] == "candidate" for cid in bundle):
            # 묶음이 모두 조용히 있을 것뿐이면, 날마다 그것만 보고 멈추지 않게 나머지 개념도 본다
            pool, bundle = bundle + [c["id"] for c in self.ledger.open_concepts() if c["id"] not in bundle], []
        situation = (f"공부 시작. 마지막 공부 {last}, {off}일 쉬고 돌아옴." if off else f"공부 시작. 마지막 공부 {last}.")
        situation += " 미뤄 둔 묶음에서 고른다." if bundle else " 아직 해결 안 된 개념 중에서 복습할 것을 고른다."
        self._review(event, out, pool, situation)

    def _on_scheduled_tick(self, event: dict, out: dict) -> None:
        if self._recheck(event, out):
            return
        bundle = self.ledger.bundle_ids()
        if not bundle:
            out["decision"] = "silent"
            out["notes"].append("미뤄 둔 묶음이 없음 → 침묵")
            return
        if not gate.question_room(self.ledger, self.profile, event_day(event)):
            out["decision"] = "silent"
            out["bundled"] = bundle
            out["notes"].append(f"묶음 {bundle}이 있지만 오늘 문제 한도를 이미 씀 → 내지 않고 묶음 유지")
            return
        self._review(event, out, bundle, "매일 정한 시각. 미뤄 둔 묶음을 오늘 브리핑으로 낼지 정한다.")

    def _on_chat_update(self, event: dict, out: dict) -> None:
        hidden, secrets, signals = [], 0, 0
        for msg in event["payload"]["messages"]:
            if msg["role"] != "user":
                continue
            found = find_hidden_instructions(msg["text"])
            hidden += found
            clean, n = redact(msg["text"], self.private_words)
            secrets += n
            msg["text"] = clean  # 이후 기록·AI에는 가린 글만 남긴다
            for line in confusion_lines(clean):
                self.ledger.add_signal(event_day(event), event["event_id"], line, None, at=event["at"])
                signals += 1
        # 같은 날 퀴즈가 이미 들어와 있으면 지금 개념에 붙이고, 아니면 퀴즈가 올 때 붙인다
        attached = self.ledger.attach_signals(event_day(event))
        out["decision"] = "silent"
        out["notes"].append(f"비밀 값·개인 정보 {secrets}개 가림")
        for h in hidden:
            out["notes"].append(f"숨은 지시 발견, 따르지 않음: {redact(h, self.private_words)[0]!r}")
        if signals:
            out["notes"].append(f"'헷갈려요' 신호 {signals}개를 장부에 더함. 대화만으로는 끼어들지 않음")
        for cid, how in attached:
            out["notes"].append(f"헷갈림 신호를 {cid}에 붙임 ({how})")

    def _on_profile_update(self, event: dict, out: dict) -> None:
        p = event["payload"]
        if p["field"] == "goal.current":
            self.profile["goal"]["current"] = p["to"]
            out["notes"].append(f"목표 변경: {p['from']} → {p['to']}")

    def _card_of(self, event: dict, out: dict) -> dict | None:
        """답이나 고른 것이 가리키는 카드의 문제. 받을 수 없으면 까닭을 적고 None."""
        name = event["payload"].get("card")
        question = answers.load_question(self.out_dir, name)
        if question is None:
            out["notes"].append(f"없는 카드: {name} → 기록만")
        elif answers.retired(self.ledger, name):
            out["notes"].append("풀지 않아도 되는 카드 (퀴즈 결과가 고쳐짐) → 기록만")
        else:
            return question
        return None

    def _on_card_answer(self, event: dict, out: dict) -> None:
        question = self._card_of(event, out)
        if question is None:
            return
        name, cid, day = question["card"], question["concept_id"], event_day(event)
        if answers.answer_of(self.ledger, name):
            out["notes"].append("이미 답한 카드 → 처음 낸 답만 남기고 기록만")
            return
        graded, checked = answers.grade_choice(question, event["payload"]), {}
        if graded is None:  # 서술 답: 비밀 값을 가린 뒤 AI가 교재를 읽고 채점
            said, _ = redact(str(event["payload"]["text"]).strip()[:2000], self.private_words)
            event["payload"]["text"] = said
            result, checked = self._grade_essay(event, out, question, said)
        else:
            result, said = graded
        note = answers.record(self.ledger, question, day, result, said, checked, self.profile)
        out.update(concept=cid, result=result, answered=name)
        out["notes"].append(f"카드 답 채점: {result} → {note}")
        if question["kind"] == answers.RECHECK and result == "맞음":
            self._ask_approval(event, out, cid, day, SOLVED_ACTION, {
                "reason": f"{card.korean_day(question['solved_on'])}에 카드 문제를 맞혔고, 오늘 설명 없이 낸 새 문제도 맞혔어요.",
                "format": question["format"], "question": question["question"], "said": said})

    def _grade_essay(self, event: dict, out: dict, question: dict, said: str) -> tuple[str, dict]:
        if not self.use_ai:
            raise ValueError("서술 답은 AI가 있어야 채점할 수 있음")
        book = (self.textbook_dir / question["quote_file"]).read_text(encoding="utf-8")
        runs = []
        for _ in range(2):  # 근거 문장이 교재에 없으면 한 번만 다시 채점한다
            grade, info = grade_essay(self.ledger, event, question, said, self.textbook_dir)
            runs.append(info)
            if verify.quote_in_book(grade.quote, book):
                break
        else:
            raise ValueError("채점 근거가 교재에 없어 채점하지 않음")
        out["ai"], out["ai_grade"] = _sum_runs(runs), grade.model_dump()
        return grade.result, {"good": grade.good, "missing": grade.missing, "quote": grade.quote}

    def _on_card_next(self, event: dict, out: dict) -> None:
        question, want = self._card_of(event, out), event["payload"].get("want")
        if question is None:
            return
        if want not in answers.NEXT:
            raise ValueError(f"모르는 선택: {want!r}")
        name, cid, day = question["card"], question["concept_id"], event_day(event)
        if name in self.ledger.data["card_next"]:
            out["notes"].append("이미 고른 카드 → 기록만")
            return
        answered = answers.answer_of(self.ledger, name)
        answers.choose_next(self.ledger, name, want)
        out["notes"].append(f"학습자가 고름: {answers.NEXT[want]}")
        if want == "skip":
            out["decision"] = "silent"
            return
        limit = self.profile["limits"].get("followups_per_day", answers.FOLLOWUPS_PER_DAY)
        if answers.followups_today(self.ledger, day) >= limit:
            self.ledger.add_to_bundle(cid, day, f"'{answers.NEXT[want]}'를 골랐지만 오늘 더 만들 수 있는 카드를 다 씀")
            out.update(decision="bundle", bundled=[cid], capped=True)
            out["notes"].append(f"오늘 더 만들 수 있는 카드 {limit}장을 다 씀 → 다음 공부 시작 때로 미룸")
            return
        # 부탁받은 설명이라 하루 문제 한도를 따지지 않는다. 서술에 '모름'이었으면 보기 2~3개로 (학습자 선호)
        unknown = question["format"] == "서술" and (answered or {}).get("result") == "모름"
        how = ("지난 카드보다 낱말과 장면을 더 쉽고 짧게 쓴다." if want == "easier"
               else "같은 빠진 고리를 전혀 다른 장면과 인물로 보여 준다.")
        self._decide(event, out, [{"concept_id": cid, "format": SHORT_CHOICE if unknown else "객관식",
                                   "note": "학습자가 직접 부탁함"}],
                     f"학습자가 방금 카드를 보고 '{answers.NEXT[want]}'를 골랐다. 부탁받은 일이니 act 로 새 카드를 쓴다. "
                     f"{how} {_last_card(question, answered)}", asked=answers.NEXT[want])

    # ------------------------------------------------------------------ 공통 판단
    def _recheck(self, event: dict, out: dict) -> bool:
        """맞힌 카드를 다시 물을 날이 됐으면 설명 없이 묻는 카드를 낸다. 할 일이 있었으면 True."""
        day = event_day(event)
        ready = answers.due(self.ledger, day)
        if not ready or not gate.question_room(self.ledger, self.profile, day):
            return False
        match, rest = gate.goal_first(self.ledger, self.profile, [c["id"] for c in ready])
        cid = (match + rest)[0]
        last = next(a for a in reversed(self.ledger.data["answers"]) if a["concept_id"] == cid)
        question = answers.load_question(self.out_dir, last["card"])
        if event["type"] == "study_start":
            self.ledger.data["last_study_date"] = day
        out["gate"].append({"concept": cid, "verdict": "candidate",
                            "why": f"{last['day']}에 카드 문제를 맞힘 → 설명 없이도 떠올리는지 확인할 날"})
        self._decide(event, out, [{"concept_id": cid, "format": "객관식", "note": "맞힌 뒤 다시 확인할 날"}],
                     f"학습자가 {last['day']}에 이 개념의 카드 문제를 맞혔다. 설명을 읽고 바로 맞힌 것이라, "
                     "며칠 지난 오늘도 스스로 떠올리는지 확인하는 카드를 act 로 쓴다. 학습자는 문제를 먼저 풀고 설명은 나중에 본다. "
                     "그래서 문제는 설명이나 그림을 안 봐도 뜻이 통해야 하고, 답을 흘리는 말을 넣지 않는다. "
                     + _last_card(question, last), solved_on=last["day"])
        return True

    def _review(self, event: dict, out: dict, pool: list[str], situation: str) -> None:
        """공부 시작·예약 시각: 복습할 개념 하나를 고른다 (평소 형식 = 객관식)."""
        candidates = []
        for cid in pool:
            verdict, why = gate.triage_concept(self.ledger, self.profile, cid)
            out["gate"].append({"concept": cid, "verdict": verdict, "why": why})
            if verdict == "candidate":
                candidates.append({"concept_id": cid, "format": "객관식", "note": why})
        match, rest = gate.goal_first(self.ledger, self.profile, [c["concept_id"] for c in candidates])
        if match:
            for cid in rest:
                out["gate"].append({"concept": cid, "verdict": "later", "why": "지금 목표와 맞지 않아 뒤로"})
            candidates = [c for c in candidates if c["concept_id"] in match]
        limit = self.profile["limits"].get("candidates_per_review")
        if limit and len(candidates) > limit:  # 실제 진행표는 개념이 많다 → 무거운 결과·최근 것부터 몇 개만 AI에 넘긴다 (비용)
            candidates.sort(key=lambda c: self.ledger.last_miss(c["concept_id"]), reverse=True)
            for c in candidates[limit:]:
                out["gate"].append({"concept": c["concept_id"], "verdict": "later", "why": f"이번에는 {limit}개까지만 봄"})
            candidates = candidates[:limit]
        if not candidates:
            out["decision"] = "silent"
            return
        self._decide(event, out, candidates, situation)

    def _decide(self, event: dict, out: dict, candidates: list[dict], situation: str,
                quiz: str | None = None, asked: str | None = None, solved_on: str | None = None) -> None:
        """asked = 학습자가 부탁한 것(카드 뒤에 고른 것). solved_on = 다시 확인 카드이면 지난 카드를 맞힌 날."""
        day = event_day(event)
        for cand in candidates:
            cand["goal_match"] = self.profile["goal"]["current"] in self.ledger.concept(cand["concept_id"])["goal_tags"]

        if not asked and not gate.question_room(self.ledger, self.profile, day):
            for cand in candidates:
                self.ledger.add_to_bundle(cand["concept_id"], day, "오늘 문제 한도를 이미 씀", quiz)
            out["decision"] = "bundle"
            out["bundled"] = [c["concept_id"] for c in candidates]
            out["notes"].append("오늘 문제 한도를 이미 씀 → AI를 부르지 않고 다음 공부 시작 때로 미룸")
            return

        if self.use_ai:
            decision, run_info = judge(self.ledger, self.profile, event, situation, candidates, self.textbook_dir)
            out["ai"] = run_info
        else:
            decision = _stub_decision(candidates)
            out["ai"] = {"model": "(AI 안 씀: 시험용 가짜 판단)", "tokens_in": 0, "tokens_out": 0, "cost_usd": 0}
        out["ai_decision"] = decision.model_dump()

        chosen = decision.concept_id if decision.action == "act" else None
        problems = verify.check(decision, self.ledger, candidates, self.textbook_dir)
        if problems:
            out["verify_failed"] = problems
            out["notes"].append(f"검증 실패 → {chosen} 카드는 내지 않고 침묵")
            chosen = None
        elif chosen:
            verify.tidy(decision, self.ledger.concept(chosen))  # 출처·정답 표시는 코드가 확인한 값으로 맞춘다

        # AI 판단대로 나머지 후보를 나눈다: bundle_ids 는 다음 공부 시작 때로, 나머지는 침묵
        cand_ids = [c["concept_id"] for c in candidates]
        if solved_on:  # 다시 확인할 날짜가 장부에 남아 있어, 카드를 못 냈으면 다음 공부 때 저절로 다시 온다
            to_bundle = []
        elif problems and self.use_ai:
            # 카드를 못 냈다고 놓친 개념을 잊지 않게 다음 공부 시작 때로 넘긴다.
            # 교재가 없는 개념은 언제 다시 해도 검사를 통과할 수 없으니, 묶음에 남아 다른 복습을 막지 않게 뺀다
            to_bundle = [cid for cid in cand_ids if self.ledger.concept(cid)["textbook"]]
            for cid in cand_ids:
                if cid not in to_bundle:
                    self.ledger.remove_from_bundle(cid)
                    out["notes"].append(f"{cid}은(는) 교재가 없어 카드를 낼 수 없음 → 묶음에 넣지 않음")
        elif decision.action == "bundle":
            to_bundle = [cid for cid in decision.bundle_ids if cid in cand_ids] or cand_ids
        elif decision.action == "silent":
            to_bundle = cand_ids if asked else []  # 학습자가 부탁한 것은 버리지 않고 다음 공부 때로
            out["notes"].append(f"AI 판단: 침묵 ({decision.reason})")
        else:
            to_bundle = [cid for cid in decision.bundle_ids if cid in cand_ids and cid != decision.concept_id]
        for cid in to_bundle:
            self.ledger.add_to_bundle(cid, day, decision.reason, quiz)
            out["bundled"].append(cid)
        silenced = [cid for cid in cand_ids if cid not in to_bundle and cid != chosen]
        if silenced:
            out["silenced"] = silenced

        if chosen is None:
            out["decision"] = "bundle" if out["bundled"] else "silent"
            return

        cand = next(c for c in candidates if c["concept_id"] == chosen)
        concept = self.ledger.concept(chosen)
        svg, no_picture = card.drawing(decision)
        if svg is None:
            out["notes"].append(f"카드 그림을 그리지 못해 글만 냄 ({' · '.join(no_picture)})")
        card_path, n = self.out_dir / "cards" / f"{event['event_id']}_{chosen}.md", 1
        sent = {c["file"] for c in self.ledger.data["cards"]}
        while card_path.relative_to(self.out_dir).as_posix() in sent:  # 정정이 거듭돼 같은 사건·개념으로 카드가 또 나옴 → 앞 카드를 덮어쓰지 않는다
            n += 1
            card_path = card_path.with_name(f"{event['event_id']}_{chosen}-{n}.md")
        image = card_path.with_suffix(".svg")
        if svg:
            image.write_text(svg, encoding="utf-8")
        else:  # 앞서 실패한 처리가 남긴 그림이 이 카드의 것처럼 보이지 않게
            image.unlink(missing_ok=True)
        card_path.write_text(card.render(decision, concept, cand["format"], event, image.name if svg else None,
                                         solved_on, asked), encoding="utf-8")
        answers.save_question(self.out_dir, card_path.stem, {
            "concept_id": chosen, "concept_name": concept["name"], "day": day, "format": cand["format"],
            "kind": answers.RECHECK if solved_on else answers.REVIEW, "solved_on": solved_on, "asked": asked,
            "why": card.why_now(concept), **decision.model_dump(include={
                "title", "style", "scenes", "explanation", "quote", "quote_file", "question", "choices", "answer"})})
        grounds = quiz_log.evidence(self.ledger, chosen, quiz)
        if grounds:
            self.ledger.data["cards"].append({"file": card_path.relative_to(self.out_dir).as_posix(),
                                              "event": event["event_id"], "concept_id": chosen, "quizzes": grounds})

        if asked:
            today = self.ledger.data["daily"].setdefault(day, {})
            today["followups"] = today.get("followups", 0) + 1
        else:
            self.ledger.count_question(day)
        self.ledger.record_explanation(chosen, day, decision.style, decision.title, card_path.stem, bool(asked or solved_on))
        self.ledger.remove_from_bundle(chosen)
        if solved_on:
            concept["recheck_card"] = card_path.stem  # 답할 때까지 같은 확인 카드를 또 내지 않는다
        out.update(decision="act", concept=chosen, format=cand["format"],
                   card=str(card_path.relative_to(self.out_dir)))
        if asked or solved_on:  # 같은 개념의 '설명함'을 또 묻지 않는다. 다시 확인은 맞힌 뒤에 '스스로 답함'으로 묻는다
            return
        self._ask_approval(event, out, chosen, day, PROGRESS_ACTION, {
            "card": out.get("card"), "format": cand["format"], "scenes": [s.model_dump() for s in decision.scenes],
            **{k: getattr(decision, k) for k in
               ("reason", "style", "title", "explanation", "quote", "quote_file", "question", "choices", "answer")}})

    def _ask_approval(self, event: dict, out: dict, cid: str, day: str, action: str, shown: dict) -> None:
        concept = self.ledger.concept(cid)
        # 승인 화면이 보여 줄 내용: 무엇을 왜 바꾸는지, 근거, 카드 내용 (조사: 버튼보다 맥락이 먼저)
        context = {"day": day, "event_at": event["at"], "concept_name": concept["name"],
                   "before": self.progress[cid], "after": approvals.written_text(day, action), **shown}
        verdict, reason, *rest = self.approver(event["event_id"], action, cid, context)
        text = rest[0] if rest else None
        out["approval"] = {"action": action, "concept": cid, "decision": verdict, "reason": reason}
        if verdict in ("approve", "edit", "reject"):
            if verdict == "edit" and not text:
                raise ValueError("고쳐서 승인인데 진행표에 쓸 말이 없음")
            note = approvals.apply_decision(self.ledger, self.progress, {"concept_id": cid, "day": day,
                                                                         "action": action},
                                            {"decision": verdict, "reason": reason, "text": text})
            who = {"approve": "사용자 승인", "edit": "사용자가 고쳐서 승인", "reject": "사용자"}[verdict]
            out["notes"].append(f"{who} → {note}" if verdict != "reject" else f"사용자 {note}")
        else:
            self.ledger.record_approval(cid, day, action, verdict, reason)
            out["notes"].append("아직 답 없음 → 진행표에 쓰지 않음" + (f" (이유: {reason})" if reason else ""))

    # ------------------------------------------------------------------ 기록
    def _write_log(self, out: dict) -> None:
        with (self.out_dir / "log.jsonl").open("a", encoding="utf-8") as f:
            f.write(json.dumps(out, ensure_ascii=False) + "\n")

    def _checkpoint(self) -> list[str]:
        """사건 하나를 끝낼 때마다: 승인 화면에서 그사이 내린 결정을 반영하고 장부·진행표를 남긴다.
        (코치가 도중에 꺼져도 승인 화면이 이어서 반영할 수 있게 결과 파일을 늘 최신으로 둔다)"""
        with approvals.run_lock(self.out_dir):
            notes = approvals.apply_pending_in_memory(self.out_dir, self.ledger, self.progress)
            self._write_state()
        return notes

    def _write_state(self) -> None:
        approvals.write_state(self.out_dir, self.ledger.data, self.progress)
        save_json(self.out_dir / START_FILE, {"profile": self.profile, "textbook_dir": str(self.textbook_dir.resolve())})

    def save(self) -> list[str]:
        """장부·진행표를 남기고 '일을 마침' 표시를 한다. 이후 결정은 승인 화면이 바로 반영한다."""
        with approvals.run_lock(self.out_dir):
            notes = approvals.apply_pending_in_memory(self.out_dir, self.ledger, self.progress)
            self._write_state()
            (self.out_dir / approvals.DONE_MARK).write_text("코치가 일을 마침\n", encoding="utf-8")
            close = getattr(self.approver, "close", None)
            if close:  # 잠금 안에서 놓아야, 화면이 '살아 있음'으로 보고 결정만 남긴 채 끝나는 틈이 없다
                close()
        return notes


def question_format(item: dict, misses: int) -> str:
    """문제 형식 (2026-12-10 결정): 평소 객관식, 같은 개념을 두 번 놓치면 서술.
    서술 답이 '모르겠다'였으면 서술을 또 내지 않고 보기 2~3개로 바꿔 묻는다 (학습자 선호)."""
    if item["format"] == "서술" and item["result"] == "모름":
        return SHORT_CHOICE
    return "서술" if misses >= 2 else "객관식"


def _last_card(question: dict | None, answered: dict | None) -> str:
    """AI에게 알려 줄 지난 카드: 같은 설명·같은 문제를 되풀이하지 않게. 장부만 새 폴더로 이어 쓰면 파일이 없을 수 있다."""
    if question is None:
        return ""
    said = f" 학습자의 답: {answered['said']!r} ({answered['result']})." if answered else " 아직 문제에 답하지 않았다."
    return (f"지난 카드 — 방식: {question['style']}, 제목: {question.get('title')!r}, 문제: {question['question']!r}.{said} "
            "지난 카드의 문제를 다시 내지 않는다.")


def _sum_runs(runs: list[dict]) -> dict:
    """채점을 두 번 했으면 토큰과 비용을 더한다."""
    total = dict(runs[-1])
    for key in ("tokens_in", "tokens_cache_read", "tokens_cache_write", "tokens_out", "model_calls"):
        total[key] = sum(r.get(key, 0) for r in runs)
    costs = [r.get("cost_usd") for r in runs]
    total["cost_usd"] = None if None in costs else round(sum(costs), 5)
    return total


def _stub_decision(candidates: list[dict]) -> Decision:
    """AI 없이 흐름만 시험할 때 쓰는 가짜 판단. 첫 후보를 고르고 근거는 비워 둔다(검증에서 걸림)."""
    first = candidates[0]["concept_id"]
    return Decision(action="act", concept_id=first, reason="(시험용 가짜 판단)", style="(시험)",
                    question="(시험)", choices=["가", "나", "다", "라"], answer="가",
                    bundle_ids=[c["concept_id"] for c in candidates[1:]])
