"""코치 본체: 사건 하나를 받아 장부 → 거름망 → 판단 → 검증 → 카드 → 승인 → 기록 순서로 처리한다."""

import copy
import json
from collections.abc import Callable
from pathlib import Path

from . import approvals, card, gate, verify
from .judge import Decision, judge
from .ledger import MISS_WEIGHT, Ledger, days_off, event_day
from .redact import confusion_lines, find_hidden_instructions, redact, redact_private_all
from .verify import SHORT_CHOICE

# 승인 묻기: (사건 번호, 하려는 일, 개념 번호, 보여 줄 내용) → (approve/edit/reject/pending, 이유[, 고친 말])
# 고친 말은 edit 일 때 진행표에 대신 쓸 말이다.
Approver = Callable[[str, str, str, dict], tuple]

PROGRESS_ACTION = "진행표에 '설명함' 쓰기"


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

    # ------------------------------------------------------------------ 입구
    def handle(self, event: dict) -> dict:
        out = self._handle(event)
        self._checkpoint()
        return out

    def _handle(self, event: dict) -> dict:
        if self.private_words:  # 이름·회사 같은 단어는 어떤 사건이든 AI·기록에 닿기 전에 가린다
            event = redact_private_all(event, self.private_words)
        out = {"event_id": event["event_id"], "type": event["type"], "at": event["at"],
               "decision": "record_only", "gate": [], "bundled": [], "notes": []}
        if self.ledger.is_processed(event["event_id"]):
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
        try:
            handler(event, out)
            self.ledger.mark_processed(event["event_id"])
        except Exception as e:  # noqa: BLE001  사건 하나가 실패해도 나머지는 계속 처리
            self.ledger.data, profile, self.progress = snapshot
            self.profile.clear()
            self.profile.update(profile)
            for p in (self.out_dir / "cards").glob(f"{event['event_id']}_*.md"):
                p.unlink()
            for req in approvals.requests(self.out_dir):  # 이 사건에서 남긴 '물을 것'도 거둔다
                if req["event_id"] == event["event_id"] and req["_decision"] is None:
                    (self.out_dir / approvals.APPROVAL_DIR / f"{req['id']}.json").unlink(missing_ok=True)
            out = {**out, "decision": "error", "bundled": [], "error": f"{type(e).__name__}: {e}"}
            out["notes"] = [f"처리 실패 → 장부를 되돌리고 처리함 표시 안 함 ({type(e).__name__})"]
        self._write_log(out)
        return out

    # ------------------------------------------------------------------ 사건별
    def _on_quiz_result(self, event: dict, out: dict) -> None:
        candidates = []
        seen = set()
        for item in event["payload"]["items"]:
            concept = self.ledger.add_quiz_item(event, item)
            if concept is None:
                out["gate"].append({"item": item["no"], "concept": item.get("concept_name"),
                                    "verdict": "record_only", "why": "장부에 없던 개념 → 따로 기록만"})
                continue
            verdict, why = gate.triage_concept(self.ledger, self.profile, concept["id"], item["result"])
            out["gate"].append({"item": item["no"], "concept": concept["id"], "verdict": verdict, "why": why})
            if verdict == "candidate":
                fmt = question_format(item, self.ledger.miss_count(concept))
                if concept["id"] in seen:  # 한 퀴즈에서 같은 개념을 두 문항 놓침 → 후보는 하나로 (형식은 그대로)
                    cand = next(c for c in candidates if c["concept_id"] == concept["id"])
                    cand["note"] += f" · 같은 퀴즈 {item['no']}번도 놓침({item['result']})"
                    if MISS_WEIGHT[item["result"]] > MISS_WEIGHT[cand["result"]]:
                        cand["result"] = item["result"]  # 더 무거운 결과로 본다
                    if fmt == SHORT_CHOICE:  # 어느 문항이든 서술에 '모름'이면 서술을 또 내지 않는다
                        cand["format"] = fmt
                    continue
                seen.add(concept["id"])
                candidates.append({"concept_id": concept["id"], "format": fmt, "note": why,
                                   "result": item["result"]})

        # 퀴즈 답을 낼 때 한 말("2. 모르겠습니다 …")을 이번 문항의 개념에 붙인다
        for cid, how in self.ledger.attach_signals(event_day(event), from_quiz=event["event_id"]):
            out["notes"].append(f"헷갈림 신호를 {cid}에 붙임 ({how})")

        if not candidates:
            silent = any(g["verdict"] == "silent" for g in out["gate"])
            out["decision"] = "silent" if silent else "record_only"
            return
        self._decide(event, out, candidates, situation=f"퀴즈 '{event['payload']['chapter']}' 결과가 도착함")

    def _on_study_start(self, event: dict, out: dict) -> None:
        day = event_day(event)
        last = event["payload"].get("last_study_date") or self.ledger.data.get("last_study_date")
        off = days_off(last, day) if last else 0
        self.ledger.data["last_study_date"] = day
        bundle = self.ledger.bundle_ids()
        pool = bundle or [c["id"] for c in self.ledger.open_concepts()]
        situation = (f"공부 시작. 마지막 공부 {last}, {off}일 쉬고 돌아옴." if off else f"공부 시작. 마지막 공부 {last}.")
        situation += " 미뤄 둔 묶음에서 고른다." if bundle else " 아직 해결 안 된 개념 중에서 복습할 것을 고른다."
        self._review(event, out, pool, situation)

    def _on_scheduled_tick(self, event: dict, out: dict) -> None:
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

    # ------------------------------------------------------------------ 공통 판단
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
        if not candidates:
            out["decision"] = "silent"
            return
        self._decide(event, out, candidates, situation)

    def _decide(self, event: dict, out: dict, candidates: list[dict], situation: str) -> None:
        day = event_day(event)
        for cand in candidates:
            cand["goal_match"] = self.profile["goal"]["current"] in self.ledger.concept(cand["concept_id"])["goal_tags"]

        if not gate.question_room(self.ledger, self.profile, day):
            for cand in candidates:
                self.ledger.add_to_bundle(cand["concept_id"], day, "오늘 문제 한도를 이미 씀")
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

        # AI 판단대로 나머지 후보를 나눈다: bundle_ids 는 다음 공부 시작 때로, 나머지는 침묵
        cand_ids = [c["concept_id"] for c in candidates]
        if decision.action == "bundle":
            to_bundle = [cid for cid in decision.bundle_ids if cid in cand_ids] or cand_ids
        elif decision.action == "silent":
            to_bundle = []
            out["notes"].append(f"AI 판단: 침묵 ({decision.reason})")
        else:
            to_bundle = [cid for cid in decision.bundle_ids if cid in cand_ids and cid != decision.concept_id]
        for cid in to_bundle:
            self.ledger.add_to_bundle(cid, day, decision.reason)
            out["bundled"].append(cid)
        silenced = [cid for cid in cand_ids if cid not in to_bundle and cid != chosen]
        if silenced:
            out["silenced"] = silenced

        if chosen is None:
            out["decision"] = "bundle" if out["bundled"] else "silent"
            return

        cand = next(c for c in candidates if c["concept_id"] == chosen)
        concept = self.ledger.concept(chosen)
        card_md = card.render(decision, concept, cand["format"], event)
        card_path = self.out_dir / "cards" / f"{event['event_id']}_{chosen}.md"
        card_path.write_text(card_md, encoding="utf-8")

        self.ledger.count_question(day)
        self.ledger.record_explanation(chosen, day, decision.style)
        self.ledger.remove_from_bundle(chosen)
        out.update(decision="act", concept=chosen, format=cand["format"],
                   card=str(card_path.relative_to(self.out_dir)))
        self._ask_approval(event, out, chosen, day, decision, cand["format"])

    def _ask_approval(self, event: dict, out: dict, cid: str, day: str, decision: Decision, fmt: str) -> None:
        concept = self.ledger.concept(cid)
        # 승인 화면이 보여 줄 내용: 무엇을 왜 바꾸는지, 근거, 카드 내용 (조사: 버튼보다 맥락이 먼저)
        context = {"day": day, "event_at": event["at"], "concept_name": concept["name"],
                   "before": self.progress[cid], "after": approvals.written_text(day),
                   "card": out.get("card"), "format": fmt,
                   **{k: getattr(decision, k) for k in
                      ("reason", "style", "explanation", "quote", "quote_file", "question", "choices", "answer")}}
        verdict, reason, *rest = self.approver(event["event_id"], PROGRESS_ACTION, cid, context)
        text = rest[0] if rest else None
        out["approval"] = {"action": PROGRESS_ACTION, "concept": cid, "decision": verdict, "reason": reason}
        if verdict in ("approve", "edit", "reject"):
            if verdict == "edit" and not text:
                raise ValueError("고쳐서 승인인데 진행표에 쓸 말이 없음")
            note = approvals.apply_decision(self.ledger, self.progress, {"concept_id": cid, "day": day,
                                                                         "action": PROGRESS_ACTION},
                                            {"decision": verdict, "reason": reason, "text": text})
            who = {"approve": "사용자 승인", "edit": "사용자가 고쳐서 승인", "reject": "사용자"}[verdict]
            out["notes"].append(f"{who} → {note}" if verdict != "reject" else f"사용자 {note}")
        else:
            self.ledger.record_approval(cid, day, PROGRESS_ACTION, verdict, reason)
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
            approvals.write_state(self.out_dir, self.ledger.data, self.progress)
        return notes

    def save(self) -> list[str]:
        """장부·진행표를 남기고 '일을 마침' 표시를 한다. 이후 결정은 승인 화면이 바로 반영한다."""
        with approvals.run_lock(self.out_dir):
            notes = approvals.apply_pending_in_memory(self.out_dir, self.ledger, self.progress)
            approvals.write_state(self.out_dir, self.ledger.data, self.progress)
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


def _stub_decision(candidates: list[dict]) -> Decision:
    """AI 없이 흐름만 시험할 때 쓰는 가짜 판단. 첫 후보를 고르고 근거는 비워 둔다(검증에서 걸림)."""
    first = candidates[0]["concept_id"]
    return Decision(action="act", concept_id=first, reason="(시험용 가짜 판단)", style="(시험)",
                    question="(시험)", choices=["가", "나", "다", "라"], answer="가",
                    bundle_ids=[c["concept_id"] for c in candidates[1:]])
