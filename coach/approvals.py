"""기다리는 승인: 코치가 물을 것을 파일로 남기고, 승인 화면에서 내린 결정을 진행표·장부에 반영한다.

흐름 (한 번의 실행 = runs/<시각>/ 폴더 하나)
    1. 코치가 승인이 필요하면 approvals/<번호>.json 에 '물을 것'을 남기고, 지금은 진행표에 쓰지 않는다.
    2. 사용자가 승인 화면에서 고르면 approvals/<번호>.decision.json 이 생긴다.
    3. 반영은 정확히 한 번만:
       - 코치가 아직 일하는 중이면 코치가 사건 하나를 끝낼 때마다(또는 마지막 저장 때) 반영한다.
       - 코치가 끝났거나 도중에 꺼졌으면 승인 화면이 결과 파일에 바로 반영한다.
       '일하는 중'은 코치가 쥐고 있는 운영체제 파일 잠금(running)으로 안다. 창을 닫거나 꺼지면 잠금이 저절로 풀린다.
       결과 파일은 같은 잠금(.lock) 안에서만 고치므로 빠지거나 두 번 반영되지 않는다.
"""

import json
import os
import time
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

from .ledger import Ledger, load_json, save_json

APPROVAL_DIR = "approvals"
DONE_MARK = "done"
VERDICTS = {"approve", "edit", "reject"}
WAITING_REASON = "코치 승인함에서 기다리는 중"


PROGRESS_ACTION = "진행표에 '설명함' 쓰기"
SOLVED_ACTION = "진행표에 '스스로 답함' 쓰기"


def written_text(day: str, action: str = PROGRESS_ACTION) -> str:
    """승인하면 진행표에 쓰는 말."""
    return f"스스로 답함 ({day}, 코치)" if action == SOLVED_ACTION else f"설명함 ({day}, 코치)"


# ---------------------------------------------------------------- 잠금
# 운영체제 파일 잠금: 쥔 프로그램이 꺼지면 저절로 풀려서 '오래된 잠금' 걱정이 없다.
if os.name == "nt":
    import msvcrt

    def _try_lock(f) -> bool:
        f.seek(0)
        try:
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            return True
        except OSError:
            return False

    def _unlock(f) -> None:
        f.seek(0)
        msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
else:
    import fcntl

    def _try_lock(f) -> bool:
        try:  # flock: 같은 프로그램 안에서도 파일을 따로 열면 서로 막힌다
            fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except OSError:
            return False

    def _unlock(f) -> None:
        fcntl.flock(f.fileno(), fcntl.LOCK_UN)


@contextmanager
def run_lock(run_dir: Path, timeout: float = 15.0):
    """한 실행 폴더의 결과 파일을 한 번에 한 쪽만 고치게 하는 잠금."""
    f = open(run_dir / ".lock", "a+b")
    deadline = time.monotonic() + timeout
    try:
        while not _try_lock(f):
            if time.monotonic() > deadline:
                raise TimeoutError(f"잠금을 얻지 못함: {run_dir / '.lock'}")
            time.sleep(0.05)
        try:
            yield
        finally:
            _unlock(f)
    finally:
        f.close()


RUNNING = "running"


def coach_alive(run_dir: Path) -> bool:
    """이 실행 폴더에서 코치가 아직 일하는 중인가 (코치가 running 잠금을 쥐고 있나)."""
    path = run_dir / RUNNING
    if not path.exists():
        return False
    with open(path, "a+b") as f:
        if _try_lock(f):
            _unlock(f)
            return False
        return True


# ---------------------------------------------------------------- 반영 (진행표·장부)
def apply_decision(ledger: Ledger, progress: dict, request: dict, decision: dict) -> str:
    """결정 하나를 장부·진행표에 반영하고, 무엇을 했는지 한 줄로 돌려준다."""
    cid, day = request["concept_id"], request["day"]
    verdict = decision["decision"]
    note = decision.get("reason") if verdict == "reject" else decision.get("text")
    concept, solved = ledger.concept(cid), request["action"] == SOLVED_ACTION
    if verdict != "reject":  # 묻고 나서 사정이 달라졌으면 쓰지 않는다
        late = ("그 뒤에 다시 놓쳐서" if solved and concept.get("confirmed_on") != day else
                "그 뒤에 '스스로 답함'으로 적어서" if not solved and day <= concept.get("solved_on", "") else None)
        if late:
            ledger.record_approval(cid, day, request["action"], "outdated", late)
            return f"진행표에 쓰지 않음 ({late} 지난 요청이 됨)"
    ledger.record_approval(cid, day, request["action"], verdict, note)
    if verdict in ("approve", "edit"):
        progress[cid] = decision["text"] if verdict == "edit" else written_text(day, request["action"])
        if solved:
            concept.update(status="스스로 답함", solved_on=day)
        elif concept["status"] == "모름":
            concept["status"] = "설명함"
        return f"진행표에 씀: {progress[cid]}" + (" (사용자가 고친 말)" if verdict == "edit" else "")
    if solved:  # 학습자가 아직 아니라고 함 → 다시 복습 후보가 된다
        concept.pop("confirmed_on", None)
    return "거절 → 진행표에 쓰지 않음" + (f" (이유: {note})" if note else "")


def render_progress(ledger_data: dict, progress: dict) -> str:
    rows = ["# 진행표 — 아직 모르는 것 (대역)", "", "| 개념 | 상태 |", "|---|---|"]
    for c in ledger_data["concepts"]:
        rows.append(f"| {c['id']} {c['name']} | {progress[c['id']]} |")
    return "\n".join(rows) + "\n"


def write_state(run_dir: Path, ledger_data: dict, progress: dict) -> None:
    save_json(run_dir / "ledger_after.json", ledger_data)
    save_json(run_dir / "progress.json", progress)
    (run_dir / "progress.md").write_text(render_progress(ledger_data, progress), encoding="utf-8")


def append_log(run_dir: Path, entry: dict) -> None:
    with (run_dir / "log.jsonl").open("a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")


# ---------------------------------------------------------------- 물을 것 / 결정 파일
def _dir(run_dir: Path) -> Path:
    return run_dir / APPROVAL_DIR


def requests(run_dir: Path) -> list[dict]:
    d = _dir(run_dir)
    if not d.is_dir():
        return []
    out = []
    for p in sorted(d.glob("*.json")):
        if p.name.endswith(".decision.json"):
            continue
        try:
            req = load_json(p)
            dec_path = d / f"{req['id']}.decision.json"
            req["_decision"] = load_json(dec_path) if dec_path.exists() else None
        except (json.JSONDecodeError, OSError):  # 다른 쪽이 막 쓰는 중 → 다음에 다시 읽음
            continue
        out.append(req)
    return out


def apply_pending_in_memory(run_dir: Path, ledger: Ledger, progress: dict) -> list[str]:
    """코치가 사건을 끝낼 때·마지막 저장 때: 내려졌지만 반영 안 된 결정을 메모리 위 장부에 반영한다 (잠금 안에서)."""
    notes = []
    for req in requests(run_dir):
        dec = req["_decision"]
        if dec and not dec.get("applied"):
            note = apply_decision(ledger, progress, req, dec)
            _mark_applied(run_dir, req, dec, "코치", note)
            notes.append(f"{req['id']}: {note}")
    return notes


def withdraw(run_dir: Path, event_id: str, cid: str) -> list[dict]:
    """근거가 된 퀴즈 결과가 고쳐졌을 때: 아직 답하지 않은 승인 요청을 거둔다. 이미 내린 결정은 그대로 둔다."""
    if not _dir(run_dir).is_dir():
        return []
    gone = []
    with run_lock(run_dir):
        for req in requests(run_dir):
            if req["event_id"] == event_id and req["concept_id"] == cid and req["_decision"] is None:
                (_dir(run_dir) / f"{req['id']}.json").unlink(missing_ok=True)
                gone.append(req)
    return gone


def _mark_applied(run_dir: Path, req: dict, dec: dict, by: str, note: str) -> None:
    dec.update(applied=True, applied_by=by, applied_note=note,
               applied_at=datetime.now().isoformat(timespec="seconds"))
    save_json(_dir(run_dir) / f"{req['id']}.decision.json", dec)
    append_log(run_dir, {"event_id": req["event_id"], "type": "approval_decision", "concept": req["concept_id"],
                         "action": req["action"], "decision": dec["decision"], "reason": dec.get("reason"),
                         "text": dec.get("text"), "decided_at": dec["decided_at"], "applied_by": by, "note": note})


def decide(run_dir: Path, request_id: str, verdict: str, reason: str | None = None,
           text: str | None = None) -> str:
    """승인 화면에서 고른 결정을 남긴다. 코치가 이미 끝났으면 결과 파일에 바로 반영한다."""
    if verdict not in VERDICTS:
        raise ValueError(f"모르는 결정: {verdict}")
    req_path = _dir(run_dir) / f"{request_id}.json"
    if not req_path.exists() or not request_id.replace("_", "").replace("-", "").isalnum():
        raise ValueError("없는 승인 요청")
    reason = (reason or "").strip() or None
    text = (text or "").strip() or None
    if verdict == "edit" and not text:
        raise ValueError("고쳐서 승인하려면 진행표에 쓸 말을 적어 주세요")
    with run_lock(run_dir):
        dec_path = _dir(run_dir) / f"{request_id}.decision.json"
        if dec_path.exists():
            raise ValueError("이미 결정한 요청")
        dec = {"decision": verdict, "reason": reason, "text": text,
               "decided_at": datetime.now().isoformat(timespec="seconds"), "applied": False}
        save_json(dec_path, dec)
        if coach_alive(run_dir):
            return "결정을 남김 — 코치가 지금 하는 일을 마치면 진행표에 반영돼요"
        notes = _apply_to_files(run_dir)
        return notes.get(request_id, "결정을 남김 — 코치가 남긴 결과 파일이 없어 반영하지 못했어요")


def _apply_to_files(run_dir: Path) -> dict[str, str]:
    """코치가 없을 때(끝났거나 꺼짐): 반영 안 된 결정을 결과 파일에 반영한다 (잠금 안에서 부를 것)."""
    if not (run_dir / "ledger_after.json").exists() or not (run_dir / "progress.json").exists():
        return {}
    todo = [r for r in requests(run_dir) if r["_decision"] and not r["_decision"].get("applied")]
    if not todo:
        return {}
    ledger = Ledger(load_json(run_dir / "ledger_after.json"))
    progress = load_json(run_dir / "progress.json")
    notes = {r["id"]: apply_decision(ledger, progress, r, r["_decision"]) for r in todo}
    write_state(run_dir, ledger.data, progress)
    for r in todo:
        _mark_applied(run_dir, r, r["_decision"], "승인 화면", notes[r["id"]])
    return notes


def finish_abandoned(run_dir: Path) -> None:
    """코치가 도중에 꺼진 실행: 그 사이 내려 둔 결정을 승인 화면이 대신 반영한다."""
    if not _dir(run_dir).is_dir() or coach_alive(run_dir):
        return
    if not any(r["_decision"] and not r["_decision"].get("applied") for r in requests(run_dir)):
        return
    with run_lock(run_dir):
        if not coach_alive(run_dir):
            _apply_to_files(run_dir)


class QueueApprover:
    """승인을 바로 받지 않고 '기다리는 승인'으로 남기는 승인자. 답은 승인 화면에서 받는다."""

    def __init__(self, run_dir: Path, resume: bool = False):
        """resume = 끝난 실행을 이어서 함 (카드 답이 들어왔을 때)."""
        self.run_dir = run_dir
        d = _dir(run_dir)
        if not resume and d.is_dir() and any(d.iterdir()):
            raise ValueError(f"이미 승인 요청이 있는 실행 폴더예요. 새 폴더를 쓰세요: {run_dir}")
        d.mkdir(parents=True, exist_ok=True)
        # 일하는 동안 쥐고 있는 잠금. 승인 화면은 이것으로 코치가 살아 있는지 안다.
        self._running = open(run_dir / RUNNING, "a+b")
        if not _try_lock(self._running):
            self._running.close()
            raise ValueError(f"다른 코치가 이 폴더에서 일하는 중이에요: {run_dir}")
        (run_dir / DONE_MARK).unlink(missing_ok=True)

    def close(self) -> None:
        """일을 마침: 잠금을 놓는다. 이후 결정은 승인 화면이 바로 반영한다."""
        if self._running and not self._running.closed:
            _unlock(self._running)
            self._running.close()

    def __call__(self, event_id: str, action: str, concept_id: str, context: dict | None = None):
        context = context or {}
        rid = f"{event_id}__{concept_id}".replace(" ", "_")
        rid = "".join(ch if ch.isalnum() or ch in "_-" else "-" for ch in rid)
        base, n = rid, 1
        while any((_dir(self.run_dir) / f"{rid}{end}").exists() for end in (".json", ".decision.json")):
            n += 1  # 정정이 거듭돼 같은 사건·개념을 다시 물음 → 예전 답과 겹치지 않게 순번을 붙인다
            rid = f"{base}-{n}"
        req = {"id": rid, "run": self.run_dir.name, "event_id": event_id, "action": action,
               "concept_id": concept_id, "asked_at": datetime.now().isoformat(timespec="seconds"), **context}
        save_json(_dir(self.run_dir) / f"{rid}.json", req)
        return "pending", WAITING_REASON
