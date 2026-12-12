"""공부 시작: 「공부 시작해 줘」라고 하면 Claude가 부르는 명령. 오늘의 복습 카드 한 장을 만들고 코치 승인함을 연다.

실행:
    python study.py start            # 예제 기록으로 (누구나 해 볼 수 있음)
    python study.py start --mine     # 내 실제 기록으로 (local_config.json 의 study 칸이 있어야 함)

replay.py 와 다른 점: 결과 폴더 하나(study/<mine 또는 example>/run)를 계속 이어 쓰고, 날짜는 오늘이다.
카드의 문제와 정답은 여기서 말하지 않는다. 카드는 코치 승인함에서 푼다.
"""

import argparse
import os
import re
import subprocess
import sys
import time
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from approve_server import running
from coach import answers, approvals, desk, gate, grouping, study_table
from coach.env import ROOT, load_env
from coach.ledger import Ledger, event_day, load_json
from coach.pipeline import START_FILE, Coach
from coach.redact import redact

HOME = ROOT / "study"
PORTS = {"mine": 8765, "example": 8767}  # 8766 은 영상 녹화용
CANDIDATES = 6  # 실제 진행표는 개념이 많아, AI에게는 한 번에 이만큼만 넘긴다


class Example:
    """예제 기록: 장부가 이미 있고, 이어진 진행표는 없다."""

    name = "example"

    def __init__(self):
        self.textbook = ROOT / "examples" / "textbook"
        self.private_words: list[str] = []

    def first(self) -> tuple[dict, dict]:
        return load_json(ROOT / "examples" / "profile.json"), load_json(ROOT / "examples" / "ledger.json")

    def refresh(self, coach: Coach, run: Path, use_ai: bool) -> list[str]:
        return []


class Mine:
    """내 실제 기록: 진행표의 새 줄을 장부에 넣고, 책 원고의 가린 사본을 교재로 쓴다. 책은 읽기만 한다."""

    name = "mine"

    def __init__(self, config: dict, home: Path, ask: Callable = grouping.ask):
        self.cfg, self.home, self.ask = config["study"], home, ask
        self.real = Path(config["real_study_dir"])
        self.table = self.real / self.cfg["progress_table"]
        self.textbook = home / "textbook"
        self.private_words = config.get("private_words", [])

    def first(self) -> tuple[dict, dict]:
        profile = load_json(ROOT / "examples" / "profile.json")
        return profile, {"concepts": []}

    def goal_of(self, chapter: str) -> list[str]:
        """장 번호로 목표를 붙인다. goals: [[몇 장부터, 목표], …] (작은 번호부터)."""
        number = int(chapter[:2]) if chapter[:2].isdigit() else 0
        return [[goal for start, goal in self.cfg["goals"] if number >= start][-1]]

    def refresh(self, coach: Coach, run: Path, use_ai: bool) -> list[str]:
        coach.profile["goal"]["current"] = self.cfg["goal"]
        coach.profile["limits"]["candidates_per_review"] = CANDIDATES
        chapters = self._copy_book()
        study_table.link(run, self.table, self.home / "backup")
        rows = study_table.keyed(study_table.parse_table(self.table.read_bytes().decode("utf-8")))
        ledger, first = coach.ledger, not coach.ledger.data.get("table_rows")
        fresh, placed, notes = study_table.new_rows(ledger, rows), {}, []
        if fresh and use_ai:
            book = " ".join(p.read_text(encoding="utf-8") for p in self.textbook.glob("*.md")).lower()
            # 책에 이미 나오는 말(예제 가게 이름)까지 가리면 무슨 이야기인지 알 수 없다
            words = [w for w in self.private_words if w.lower() not in book]
            try:
                groups, info = self.ask([redact(r["content"], words)[0] for r in fresh.values()],
                                        ledger.data["concepts"], chapters)
            except Exception as e:  # noqa: BLE001  새 줄을 못 묶어도 이미 아는 개념으로 카드는 낼 수 있다
                if not ledger.data["concepts"]:
                    raise
                notes = [f"진행표의 새 줄 {len(fresh)}개는 묶지 못해 다음에 다시 봄 ({type(e).__name__})"]
            else:
                placed, problems = grouping.place(ledger, list(fresh), groups, chapters, self.goal_of)
                notes = [f"진행표의 새 줄 {len(placed)}개를 장부에 넣음", *problems]
                approvals.append_log(run, {"event_id": "TABLE", "type": "table_sync", "ai": info, "notes": notes, "placed": placed})
        for cid in study_table.sync(ledger, rows, placed, first, study_table.written(run)):
            coach.progress[cid] = ledger.concept(cid)["status"]
        if first and rows:
            ledger.data["last_study_date"] = max(r["date"] for r in rows.values())
        return notes

    def _copy_book(self) -> list[str]:
        """책 장 원고의 가린 사본을 새로 만든다. 파일 이름 목록을 돌려준다."""
        self.textbook.mkdir(parents=True, exist_ok=True)
        files = sorted((self.real / self.cfg["chapters_dir"]).glob("*.md"))
        if not files:
            raise ValueError(f"책 원고를 찾지 못함: {self.cfg['chapters_dir']}")
        for f in files:
            (self.textbook / f.name).write_text(redact(without_notes(f.read_text(encoding="utf-8")))[0], encoding="utf-8")
        return [f.name for f in files]


def without_notes(text: str) -> str:
    """각주와 각주 번호를 뺀 원고. 출처 목록은 카드에 쓰이지 않는데 글의 절반이라, 읽는 비용이 두 배가 된다."""
    text = re.sub(r"(?m)^\[\^\d+\]:.*(?:\n[ \t]+\S.*)*\n?", "", text)
    return re.sub(r"\[\^\d+\]", "", text)


def start(source, home: Path, now: datetime | None = None, use_ai: bool = True) -> dict:
    """공부 시작 한 번. {"ok": 잘 끝났나, "say": 사용자에게 전할 줄들, "card": 풀 카드가 있나}."""
    now = now or datetime.now().astimezone()
    run = home / "run"
    run.mkdir(parents=True, exist_ok=True)
    if approvals.coach_alive(run):
        return {"ok": False, "card": False, "say": ["코치가 지금 다른 일을 하는 중이에요. 잠시 뒤에 다시 불러 주세요."]}
    approver = approvals.QueueApprover(run, resume=True)  # 이어서 하는 동안 '일하는 중' 잠금을 쥔다
    out, notes = None, []
    try:
        if (run / START_FILE).exists():
            coach = Coach.resume(run, approver, use_ai, source.private_words)
            waiting = next((q for q in desk.cards(run) if not q["_answer"] and not q["_next"]), None)
        else:
            profile, ledger = source.first()
            coach, waiting = Coach(profile, Ledger(ledger), source.textbook, run, approver, use_ai, source.private_words), None
        event = {"event_id": f"START-{now:%Y%m%d-%H%M%S}", "type": "study_start", "at": now.isoformat(timespec="seconds"), "payload": {}}
        full = not gate.question_room(coach.ledger, coach.profile, event_day(event))
        if not waiting and not full:
            notes = source.refresh(coach, run, use_ai)
            coach._checkpoint()  # 묶은 것은 판단이 실패해도 남긴다 (같은 줄에 돈을 또 쓰지 않게)
            out = coach.handle(event)
        coach.save()
    finally:
        approver.close()
    notes += [note for note in study_table.push(run).values()]
    if waiting:
        return {"ok": True, "card": True, "say": ["아직 안 푼 카드가 있어서 새로 만들지 않았어요.", *_about(waiting), *notes]}
    if full:
        return {"ok": True, "card": False, "say": ["오늘 카드는 이미 냈어요. 하루에 한 장만 먼저 내요.", *notes]}
    if out["decision"] == "error":
        return {"ok": False, "card": False, "say": [f"코치가 카드를 만들지 못했어요 ({out['error'][:200]})", *notes]}
    if not out.get("card"):
        return {"ok": True, "card": False, "say": ["오늘은 코치가 낼 카드가 없어요.", *out["notes"], *out.get("verify_failed", []), *notes]}
    question = answers.load_question(run, Path(out["card"]).stem)
    return {"ok": True, "card": True, "say": [*_about(question), *notes]}


def _about(question: dict) -> list[str]:
    """카드를 소개하는 말. 문제·보기·정답은 넣지 않는다 (풀기 전에 대화에 드러나지 않게)."""
    if question["kind"] == answers.RECHECK:
        return ["다시 확인 카드: 며칠 전에 맞힌 내용을 설명 없이 한 번 더 풀어 보는 카드예요."]
    return [f"오늘의 복습 카드: {question['title'] or question['concept_name']}", question["why"]]


def open_inbox(runs: Path, port: int) -> str:
    """코치 승인함을 새 창으로 띄운다 (이미 켜져 있으면 브라우저만 연다). 전할 말 한 줄."""
    url = f"http://127.0.0.1:{port}/"
    if running(port, runs) == "other":
        return f"{port}번 자리에 다른 승인함이 켜져 있어요. 그 창을 닫고 바탕 화면의 「코치 승인함」을 열어 주세요."
    new_window = {"creationflags": subprocess.CREATE_NEW_CONSOLE} if os.name == "nt" else {
        "start_new_session": True, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}  # 부른 쪽의 출력 통로를 붙잡지 않게
    subprocess.Popen([sys.executable, str(ROOT / "approve_server.py"), "--runs", str(runs), "--port", str(port)],
                     cwd=ROOT, close_fds=True, **new_window)
    for _ in range(40):
        if running(port, runs) == "same":
            return f"푸는 곳: {url} (코치 승인함)"
        time.sleep(0.25)
    return "승인함이 저절로 열리지 않았어요. 바탕 화면의 「코치 승인함」을 두 번 눌러 주세요."


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="오늘의 복습 카드 한 장을 만든다")
    ap.add_argument("what", choices=["start"])
    ap.add_argument("--mine", action="store_true", help="예제 대신 내 실제 기록으로 (local_config.json)")
    ap.add_argument("--no-open", action="store_true", help="승인함을 열지 않기")
    args = ap.parse_args()
    load_env()
    name = "mine" if args.mine else "example"
    home = HOME / name
    try:
        if not os.environ.get("ANTHROPIC_API_KEY"):
            raise ValueError("AI 키가 없어요. .env 파일에 ANTHROPIC_API_KEY 를 넣어 주세요 (README '돌려 보기')")
        if args.mine:
            config = ROOT / "local_config.json"
            local = load_json(config) if config.exists() else {}
            if "study" not in local:
                raise ValueError("local_config.json 에 내 기록 설정(study)이 없어요")
            source = Mine(local, home)
        else:
            source = Example()
        result = start(source, home)
    except Exception as e:  # noqa: BLE001  부른 쪽(Claude)이 까닭을 전할 수 있게 한 줄로 알린다
        print(f"코치를 부르지 못했어요: {e if isinstance(e, ValueError) else f'{type(e).__name__}: {str(e)[:200]}'}")
        raise SystemExit(1) from None
    for line in result["say"]:
        print(line)
    if result["card"] and not args.no_open:
        print(open_inbox(home, PORTS[name]))
    raise SystemExit(0 if result["ok"] else 1)


if __name__ == "__main__":
    main()
