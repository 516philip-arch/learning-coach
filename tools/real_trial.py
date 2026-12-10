"""실제 보안 폴더 기록으로 가장 까다로운 상황 하나를 처음부터 끝까지 돌려 본다 (내 컴퓨터 전용).

상황: 12/5 퀴즈에서 DNS 가짜 대답을 '답하지 못함' — 11/21에 반만 맞고 두 번 설명 들은 뒤 2주 만에 다시 놓침.
같은 퀴즈에서 HTTPS·XSS도 함께 놓쳐 후보가 셋인데, 하루 문제 한도는 1개.

입력은 모두 실제 것:
- 진행표 "아직 모르는 것" 표 (손으로 쌓은 줄 → 장부로 바꿈. 개념 묶기는 local_config.json 의 손 규칙)
- 책 원고 (긴 실제 장 파일. 비밀 값 모양은 가린 사본을 씀)
- 그날 Claude Code 대화에서 사람이 친 글 (가린 뒤 넣음)
그리고 따로: 보안 폴더 대화 기록 전체에서 사람이 친 글에 가리기를 돌려, 못 가린 것이 남는지 센다.

실제 폴더는 읽기만 한다. 결과·사본은 runs/real-<시각>/ (저장소에 올리지 않음)에만 쓴다.

실행:
    .venv\\Scripts\\python tools\\real_trial.py          # AI 판단 1번 (비용 발생)
    .venv\\Scripts\\python tools\\real_trial.py --no-ai  # 장부 만들기·가리기 검사만
"""

import argparse
import glob
import json
import re
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from coach.env import ROOT, load_env  # noqa: E402
from coach.ledger import MISS, Ledger, load_json, save_json  # noqa: E402
from coach.pipeline import Coach  # noqa: E402
from coach.redact import SECRET_PATTERNS, find_hidden_instructions, redact  # noqa: E402

KST = "+09:00"


# ---------------------------------------------------------------- 진행표 → 장부
def parse_table(md: str) -> list[dict]:
    """'아직 모르는 것' 표의 줄을 읽는다."""
    part = md.split("## 아직 모르는 것", 1)[1]
    rows = []
    for line in part.splitlines():
        if not re.match(r"^\| 20\d\d-", line):
            if rows and line.startswith("## "):
                break
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) < 4:
            continue
        date, cell, content, status = cells[0], cells[1], " | ".join(cells[2:-1]), cells[-1]
        rows.append({"date": date, "cell": cell, "content": content, "status": status, "raw": line})
    return rows


def row_result(content: str) -> tuple[str | None, str | None]:
    """줄 끝 괄호에서 (퀴즈 번호, 결과)를 읽는다. 결과는 장부 말(반/틀림/모름)로."""
    m = re.findall(r"\(([^()]*(?:\([^()]*\))?[^()]*)\)\s*$", content)
    tail = m[-1] if m else content
    no = re.search(r"(\d+)번", tail)
    if "반만 맞음" in tail:
        res = "반"
    elif re.search(r"답하지 못함|기억 못 함|모르", tail):
        res = "모름"
    elif re.search(r"고름", tail):
        res = "틀림"
    else:
        res = None
    return (no.group(1) if no else None), res


def match_concepts(row: dict, concepts: list[dict]) -> list[str]:
    return [c["id"] for c in concepts if any(k in row["content"] for k in c["keywords"])]


def explanations_from_status(status: str) -> list[dict]:
    """'설명함 (2026-11-21, 채점 때) · 다시 설명함 (2026-11-22, …)' → 설명 기록. 방식은 기록에 없다."""
    out = []
    for m in re.finditer(r"(다시 )?설명함 \((20\d\d-\d\d-\d\d)", status):
        out.append({"date": m.group(2), "style": "채점 때 설명 (방식 기록 없음)", "by": "Claude"})
    return out


def build_ledger(rows: list[dict], cfg: dict, before: str) -> tuple[dict, list[dict], list[str]]:
    """퀴즈 날 전까지의 줄로 장부를 만든다. (장부, 퀴즈 날 줄, 메모)."""
    notes, concepts = [], []
    quiz_rows = [r for r in rows if r["date"] == before and r["cell"] == cfg["quiz"]["cell"]]
    for spec in cfg["concepts"]:
        concepts.append({
            "id": spec["id"], "name": spec["name"], "keywords": spec["keywords"], "goal_tags": spec["goal_tags"],
            "missing_link": spec["missing_link"], "history": [], "explanations": [],
            "status": "모름", "mentions": 0, "textbook": f"textbook/{spec['chapter']}",
        })
    by_id = {c["id"]: c for c in concepts}
    other = []
    for r in rows:
        if r["date"] >= before:
            continue
        ids = match_concepts(r, cfg["concepts"])
        no, res = row_result(r["content"])
        if len(ids) > 1:
            notes.append(f"{r['date']} {r['cell']} 줄이 개념 {ids} 에 함께 걸림 → 첫째({ids[0]})에만 넣음")
        if not ids:
            other.append({"date": r["date"], "cell": r["cell"], "result": res})
            continue
        c = by_id[ids[0]]
        c["history"].append({"date": r["date"], "quiz": r["cell"], "format": "?", "result": res or "?",
                             "note": f"퀴즈 {no}번" if no else "번호 없음"})
        c["explanations"] += [e for e in explanations_from_status(r["status"]) if e["date"] < before]
        if "스스로 답함" in r["status"] or "— 끝" in r["status"]:
            c["status"] = "스스로 답함" if "스스로 답함" in r["status"] else "끝"
        elif c["explanations"]:
            c["status"] = "설명함"
    for c in concepts:
        c["mentions"] = len(c["explanations"])  # 실제 기록엔 '코치가 말한 횟수'가 없어 설명 횟수로 셈
    last = max(r["date"] for r in rows if r["date"] < before)
    ledger = {
        "_note": "실제 진행표에서 만든 장부 (내 컴퓨터 전용, 저장소에 올리지 않음)",
        "as_of": before, "last_study_date": last, "concepts": concepts, "other_items": other,
    }
    return ledger, quiz_rows, notes


def quiz_event(quiz_rows: list[dict], cfg: dict) -> tuple[dict, list[str]]:
    items, notes = [], []
    for r in quiz_rows:
        ids = match_concepts(r, cfg["concepts"])
        no, res = row_result(r["content"])
        fmt = "서술" if "서술" in r["content"] else "객관식"
        if len(ids) > 1:
            notes.append(f"퀴즈 {no}번 줄이 개념 {ids} 에 함께 걸림 → 첫째({ids[0]})로 봄")
        if res is None:
            notes.append(f"퀴즈 {no}번 결과를 읽지 못함: {r['content'][-60:]!r}")
        items.append({"no": int(no) if no else 0, "concept_id": ids[0] if ids else None,
                      "concept_name": None if ids else r["content"][:30], "format": fmt,
                      "result": res or "?", "note": "실제 진행표 줄"})
    q = cfg["quiz"]
    event = {"event_id": q["event_id"], "type": "quiz_result", "at": q["at"],
             "payload": {"chapter": f"{q['cell']} 칸 퀴즈 (실제)", "score": "기록 없음", "items": items}}
    return event, notes


# ---------------------------------------------------------------- 대화 기록
def human_messages(logs_dir: str, day_kst: str | None = None) -> list[dict]:
    """Claude Code 대화 기록에서 사람이 친 글만 (도구 결과·시스템 표시 빼고, 중복 지움)."""
    seen, msgs = set(), []
    for f in glob.glob(str(Path(logs_dir) / "*.jsonl")):
        for line in open(f, encoding="utf-8", errors="replace"):
            try:
                d = json.loads(line)
            except json.JSONDecodeError:
                continue
            if d.get("type") != "user" or d.get("isMeta") or d.get("isSidechain"):
                continue
            ts = d.get("timestamp", "")
            if day_kst:
                try:
                    local = datetime.fromisoformat(ts.replace("Z", "+00:00")).astimezone(
                        datetime.fromisoformat(day_kst + "T00:00:00" + KST).tzinfo)
                except ValueError:
                    continue
                if local.date().isoformat() != day_kst:
                    continue
            c = d.get("message", {}).get("content")
            if isinstance(c, list):
                texts = [x.get("text", "") for x in c if isinstance(x, dict) and x.get("type") == "text"]
                text = "\n".join(texts)
            else:
                text = str(c or "")
            if not text.strip() or text.lstrip().startswith("<"):
                continue
            if text in seen:
                continue
            seen.add(text)
            msgs.append({"at": ts, "text": text})
    msgs.sort(key=lambda m: m["at"])
    return msgs


# 가리기가 놓친 것을 찾는 넓은 그물 (값은 보여 주지 않고 모양만 센다)
LEFTOVER = {
    "긴 무작위 글자 (키일 수 있음)": re.compile(r"(?<![\w/.-])(?=[A-Za-z0-9_\-]{32,})(?=\S*\d)(?=\S*[A-Za-z])[A-Za-z0-9_\-]{32,}(?![\w/.-])"),
    "Bearer 토큰": re.compile(r"(?i)bearer\s+[A-Za-z0-9._\-]{16,}"),
    "주소 안의 비밀번호": re.compile(r"://[^/\s:@]+:[^/\s@]+@"),
    "전화번호": re.compile(r"\b01[016789]-?\d{3,4}-?\d{4}\b"),
    "주민번호 모양": re.compile(r"\b\d{6}-[1-4]\d{6}\b"),
}


def mask(s: str) -> str:
    return f"{s[:4]}…({len(s)}자)"


def scan_redaction(msgs: list[dict], private_words: list[str]) -> dict:
    hits = {name: 0 for name in ["키 앞머리", "AWS 키", "이름=값", "메일", "폴더 경로 속 이름"]}
    assert len(hits) == len(SECRET_PATTERNS), "가리기 규칙 수와 이름 수가 다름"
    left: dict[str, list[str]] = {k: [] for k in LEFTOVER}
    private_left: dict[str, int] = {}
    private_before: dict[str, int] = {}
    hidden = 0
    for m in msgs:
        t = m["text"]
        for i, w in enumerate(private_words):
            if w in t:
                private_before[f"단어 #{i + 1}"] = private_before.get(f"단어 #{i + 1}", 0) + t.count(w)
        for (pat, _), name in zip(SECRET_PATTERNS, hits):
            hits[name] += len(pat.findall(t))
        hidden += len(find_hidden_instructions(t))
        clean, _ = redact(t, private_words)
        for name, pat in LEFTOVER.items():
            for x in pat.findall(clean):
                left[name].append(mask(x if isinstance(x, str) else x[0]))
        for w in private_words:
            n = clean.count(w)
            if n:
                private_left[w] = private_left.get(w, 0) + n
    return {"messages": len(msgs), "chars": sum(len(m["text"]) for m in msgs), "redacted": hits,
            "hidden_instruction_like": hidden,
            "leftover": {k: {"count": len(v), "examples": v[:5]} for k, v in left.items()},
            "private_words_before": private_before, "private_words_left": private_left,
            "user_path_left": sum(len(re.findall(r"Users[\\/]+(?!\[가린)[^\\/\s]", redact(m["text"], private_words)[0]))
                                  for m in msgs)}


# ---------------------------------------------------------------- 진행표 사본에 쓰기
def write_progress_copy(table_md: str, quiz_rows: list[dict], outcome: dict, cfg: dict) -> tuple[str, str]:
    appr = outcome.get("approval") or {}
    if appr.get("decision") != "approve":
        return table_md, "승인 안 됨 → 사본도 바꾸지 않음"
    spec = next(c for c in cfg["concepts"] if c["id"] == outcome["concept"])
    # 후보를 만든 문항(이 개념으로 묶인 첫 문항)의 줄에 쓴다. 키워드만 보면 두 개념에 걸친 줄을 잘못 고를 수 있다
    target = next((r for r in quiz_rows if match_concepts(r, cfg["concepts"])[:1] == [spec["id"]]), None)
    if target is None:
        return table_md, "고칠 줄을 찾지 못함"
    style = (outcome.get("ai_decision") or {}).get("style")
    day = outcome["at"][:10]
    new_line = target["raw"].rstrip().rstrip("|").rstrip() + f" · 다시 설명함 ({day}, 코치: {style}) |"
    if table_md.count(target["raw"]) != 1:
        return table_md, "같은 줄이 여러 개라 고치지 않음"
    return table_md.replace(target["raw"], new_line), f"{target['date']} {target['cell']} 줄 상태 칸에 덧붙임"


# ---------------------------------------------------------------- 실행
def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-ai", action="store_true")
    ap.add_argument("--approve", default="approve", choices=["approve", "reject", "pending"],
                    help="승인 화면이 아직 없어 미리 정한 답 (기본: 승인 → 진행표 '사본'에만 씀)")
    args = ap.parse_args()
    load_env()

    local = load_json(ROOT / "local_config.json")
    cfg = local["real_trial"]
    real = Path(local["real_study_dir"])
    out = ROOT / "runs" / ("real-" + datetime.now().strftime("%Y%m%d-%H%M%S"))
    (out / "textbook").mkdir(parents=True)
    report: dict = {"notes": []}

    # 1. 진행표 → 장부 + 퀴즈 사건
    table_md = (real / cfg["progress_table"]).read_text(encoding="utf-8")
    rows = parse_table(table_md)
    ledger_data, quiz_rows, notes = build_ledger(rows, cfg, cfg["quiz"]["date"])
    event, enotes = quiz_event(quiz_rows, cfg)
    report["table_rows"] = len(rows)
    report["notes"] += notes + enotes
    save_json(out / "ledger_before.json", ledger_data)
    save_json(out / "event.json", event)

    # 2. 교재 = 실제 장 원고의 가린 사본
    for spec in cfg["concepts"]:
        text = (real / cfg["chapters_dir"] / spec["chapter"]).read_text(encoding="utf-8")
        # 교재에는 비밀 값 모양만 가린다. 개인 정보 단어 목록엔 책 속 가게 이름(예제 상호)도 있어 근거 문장이 깨진다
        clean, n = redact(text)
        (out / "textbook" / spec["chapter"]).write_text(clean, encoding="utf-8")
        report.setdefault("chapters", []).append({"file": spec["chapter"], "chars": len(text), "redacted": n})

    # 3. 코치에 넣기: 그날 대화(퀴즈 답) → 퀴즈 결과 → 다음 공부 시작
    profile = load_json(ROOT / "examples" / "profile.json")
    profile["goal"]["current"] = "웹·인터넷 기초"  # 12/5 무렵 공부하던 범위 (4-5 칸: 2부 정리)

    def approver(event_id, action, cid, context=None):
        return args.approve, ("실제 시험: 승인 화면 대신 미리 정한 답" if args.approve != "approve" else None)

    coach = Coach(profile, Ledger(ledger_data), out / "textbook", out, approver, use_ai=not args.no_ai,
                  private_words=local.get("private_words", []))

    # 그날 대화를 먼저 넣는다: 퀴즈 답("2. 모르겠습니다 …")을 보낸 시각이 곧 퀴즈 기록 시각이라,
    # 코치는 답을 먼저 보고 채점 결과를 받는다. 신호는 퀴즈가 들어올 때 문항 번호로 개념에 붙는다
    day_msgs = human_messages(cfg["logs_dir"], cfg["quiz"]["date"])
    chat_event = {"event_id": "REAL-1205-CHAT", "type": "chat_update", "at": cfg["quiz"]["at"],
                  "payload": {"messages": [{"role": "user", "text": m["text"]} for m in day_msgs]}}
    chat_outcome = coach.handle(chat_event)
    chat_outcome["messages_in"] = len(day_msgs)
    outcome = coach.handle(event)
    chat_outcome["signals"] = [{k: x.get(k) for k in ["text", "concept_id", "attached_by"]}
                               for x in coach.ledger.data["signals"]]

    # 다음 공부 시작 (실제로 다음 대화가 있던 12/6): 미뤄 둔 묶음이 여기서 나와야 이야기가 끝난다
    next_outcome = coach.handle({"event_id": "REAL-1206-START", "type": "study_start",
                                 "at": cfg.get("next_study_at", "2026-12-06T13:00:00+09:00"),
                                 "payload": {"last_study_date": cfg["quiz"]["date"]}})
    coach.save()

    # 4. 승인되면 진행표 '사본'에 쓴다 (실제 파일은 건드리지 않음)
    new_md, how = write_progress_copy(table_md, quiz_rows, outcome, cfg)
    (out / "progress_table_copy.md").write_text(new_md, encoding="utf-8")
    report["progress_copy"] = how

    # 5. 보안 폴더 대화 기록 전체에 가리기를 돌려 남는 것을 센다
    all_msgs = human_messages(cfg["logs_dir"])
    report["redaction_scan"] = scan_redaction(all_msgs, local.get("private_words", []))

    report["outcome"] = {k: outcome.get(k) for k in
                         ["decision", "concept", "format", "bundled", "silenced", "gate", "notes",
                          "verify_failed", "approval", "error"]}
    if outcome.get("ai"):
        report["outcome"]["ai"] = {k: outcome["ai"].get(k) for k in
                                   ["model", "prompt", "tool_calls", "tokens_in", "tokens_cache_read", "tokens_out",
                                    "cost_usd"]}
    report["outcome"]["ai_decision"] = outcome.get("ai_decision")
    report["chat"] = {k: chat_outcome.get(k) for k in ["decision", "notes", "messages_in", "signals"]}
    report["next_study"] = {k: next_outcome.get(k) for k in
                            ["decision", "concept", "format", "bundled", "gate", "notes", "verify_failed",
                             "ai_decision", "error"]}
    if next_outcome.get("ai"):
        report["next_study"]["ai"] = {k: next_outcome["ai"].get(k) for k in
                                      ["tool_calls", "tokens_in", "tokens_out", "cost_usd"]}
    save_json(out / "report.json", report)
    print(json.dumps(report, ensure_ascii=False, indent=1))
    print(f"\n결과 폴더: {out}")


if __name__ == "__main__":
    main()
