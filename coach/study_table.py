"""실제 진행표('아직 모르는 것' 표)를 읽어 장부에 넣고, 승인받은 말을 그 표에 덧붙인다.

표 모양: | 날짜 | 칸 | 내용 (… 퀴즈 N번, 반만 맞음) | 상태 |
- 읽기: 새로 생긴 줄만 장부에 넣는다. 줄은 「날짜 · 칸 · 퀴즈 번호」로 알아본다.
- 쓰기: 승인받은 것만, 그 개념의 가장 최근 줄 '상태' 칸 끝에 덧붙인다. 다른 글자는 건드리지 않는다.
"""

import hashlib
import re
from datetime import datetime
from pathlib import Path

from . import approvals
from .ledger import MISS, RESOLVED, Ledger, load_json, save_json, write_atomic

HEADING = "## 아직 모르는 것"
LINK_FILE = "table_link.json"  # 이 실행이 이어진 진행표 (내 컴퓨터 전용)
OLD_STYLE = "채점 때 설명 (방식 기록 없음)"


# ---------------------------------------------------------------- 표 읽기
def parse_table(md: str) -> list[dict]:
    """'아직 모르는 것' 표의 줄을 읽는다."""
    if HEADING not in md:
        raise ValueError(f"진행표에서 '{HEADING}' 부분을 찾지 못함")
    rows = []
    for line in md.split(HEADING, 1)[1].splitlines():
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


def without_coach(status: str) -> str:
    """상태 칸에서 코치가 덧붙인 말을 뺀 것 (코치가 한 일은 장부에 이미 있다)."""
    return " · ".join(part for part in status.split(" · ") if "코치)" not in part)


def explanations_from_status(status: str) -> list[dict]:
    """'설명함 (2026-11-21, 채점 때) · 다시 설명함 (2026-11-22, …)' → 설명 기록. 방식은 기록에 없다."""
    return [{"date": day, "style": OLD_STYLE, "by": "Claude"}
            for day in re.findall(r"설명함 \((20\d\d-\d\d-\d\d)", without_coach(status))]


def resolved_word(status: str) -> str | None:
    status = without_coach(status)
    return "스스로 답함" if "스스로 답함" in status else "끝" if re.search(r"—\s*끝", status) else None


def keyed(rows: list[dict]) -> dict[str, dict]:
    """줄마다 이름표를 붙인다. 내용을 조금 고쳐도 같은 줄로 알아보게 번호를 먼저 쓴다."""
    out = {}
    for r in rows:
        no, _ = row_result(r["content"])
        mark = f"{no}번" if no else hashlib.sha256(r["content"][:40].encode("utf-8")).hexdigest()[:8]
        base = key = f"{r['date']} {r['cell']} {mark}"
        n = 1
        while key in out:
            n += 1
            key = f"{base} #{n}"
        out[key] = r
    return out


def new_rows(ledger: Ledger, rows: dict[str, dict]) -> dict[str, dict]:
    known = ledger.data.get("table_rows", {})
    return {key: r for key, r in rows.items() if key not in known}


# ---------------------------------------------------------------- 장부에 넣기
def written(run_dir: Path) -> list[str]:
    """코치가 지금까지 진행표에 쓴 말들 (사용자가 고친 말 포함)."""
    return [r["_decision"]["wrote"] for r in approvals.requests(run_dir) if (r["_decision"] or {}).get("wrote")]


def sync(ledger: Ledger, rows: dict[str, dict], placed: dict[str, str], first: bool, wrote: list[str] = ()) -> list[str]:
    """새 줄(placed: 줄 이름표 → 개념 번호)을 날짜 순서로 장부에 넣고, 이미 아는 줄의 달라진 상태를 맞춘다.
    wrote = 코치가 표에 쓴 말 (Claude의 설명으로 또 세지 않게 뺀다). 바뀐 개념 번호를 돌려준다. 묶지 못한 줄(placed 에 없음)은 넣지 않아 다음에 다시 본다."""
    known = ledger.data.setdefault("table_rows", {})
    changed = []
    for key, r in sorted(rows.items(), key=lambda kv: kv[1]["date"]):  # 같은 날짜는 표에 적힌 순서대로
        cid = known[key]["concept_id"] if key in known else placed.get(key)
        concept = ledger.concept(cid) if cid else None
        if concept is None:
            continue
        if key not in known:
            known[key] = {"concept_id": cid, "date": r["date"], "explained": 0, "resolved": None}
            quiz = f"{r['date']} {r['cell']}"
            no, result = row_result(r["content"])
            item = {"no": int(no) if no else None, "concept_id": cid, "result": result or "?",
                    "format": "서술" if "서술" in r["content"] else "기록 없음"}
            ledger.add_quiz_item({}, item, quiz=quiz, when={"date": r["date"], "quiz_at": None})
            changed.append(cid)
            if not ledger.has_newer_result(cid, quiz):
                if concept["status"] in RESOLVED:  # 해결로 남으면 거름망이 막아 다시 나오지 않는다
                    concept["status"] = "설명함"
                    concept.pop("solved_on", None)
                if not first and result in MISS:
                    ledger.add_to_bundle(cid, r["date"], "새로 놓친 개념", quiz)
        seen, status = known[key], r["status"]
        for said in wrote:
            status = status.replace(said, "")
        told = explanations_from_status(status)
        for e in told[seen["explained"]:]:
            concept["explanations"].append(e)
            concept["mentions"] += 1  # 실제 기록엔 '코치가 말한 횟수'가 없어 설명 횟수로 센다
            changed.append(cid)
            if concept["status"] == "모름":
                concept["status"] = "설명함"
        seen["explained"] = max(seen["explained"], len(told))
        word, before = resolved_word(status), seen["resolved"]
        seen["resolved"] = word
        mine = [k for k in known.values() if k["concept_id"] == cid]
        last = max(k["date"] for k in mine)
        if word and not before and all(k["resolved"] for k in mine if k["date"] == last):  # 같은 날 놓친 문항이 모두 풀려야 해결
            concept["status"] = word
            ledger.remove_from_bundle(cid)
            for waiting in ("recheck_on", "recheck_card"):
                concept.pop(waiting, None)
            changed.append(cid)
    return list(dict.fromkeys(changed))


# ---------------------------------------------------------------- 표에 쓰기
def link(run_dir: Path, table: Path, backup_dir: Path) -> None:
    """이 실행에서 승인한 말을 어느 진행표에 쓸지 적어 둔다."""
    save_json(run_dir / LINK_FILE, {"table": str(table), "backup": str(backup_dir)})


def append_status(md: str, key: str, text: str) -> tuple[str, str]:
    """key 줄의 상태 칸 끝에 text 를 덧붙인 글과, 실제로 덧붙인 말. 쓸 줄이 분명하지 않으면 ValueError."""
    row = keyed(parse_table(md)).get(key)
    if row is None:
        raise ValueError("진행표에서 그 줄을 찾지 못함")
    text = " ".join(text.replace("|", "/").split())  # 칸을 나누는 기호나 줄바꿈이 표를 깨지 않게
    if text.startswith("설명함") and "설명함" in row["status"]:
        text = f"다시 {text}"
    if text in row["status"].split(" · "):  # 쓰고 나서 표시를 남기기 전에 꺼졌던 경우
        return md, text
    if md.count(row["raw"]) != 1:
        raise ValueError("똑같은 줄이 여러 개라 어느 줄인지 알 수 없음")
    body = row["raw"].rstrip()
    body = body[:-1].rstrip() if body.endswith("|") else body
    return md.replace(row["raw"], f"{body}{' ·' if row['status'] else ''} {text} |"), text


def push(run_dir: Path) -> dict[str, str]:
    """승인받았지만 아직 진행표에 안 쓴 말을 쓴다. {요청 번호: 한 일}. 이어진 진행표가 없으면(예제) 아무것도 안 한다."""
    if not (run_dir / LINK_FILE).exists():
        return {}
    notes = {}
    try:
        _push(run_dir, notes)
    except TimeoutError:  # 승인은 이미 남아 있다 → 다음에 부를 때 쓴다
        pass
    return notes


def wrote_it(note: str) -> bool:
    """push 가 돌려준 말이 '썼다'는 뜻인가 (사용자가 고친 말에 무엇이 들어 있든 상관없이)."""
    return bool(re.match(r"진행표 20\d\d-\d\d-\d\d ", note))


def _push(run_dir: Path, notes: dict[str, str]) -> None:
    with approvals.run_lock(run_dir):
        to = load_json(run_dir / LINK_FILE)
        rows = load_json(run_dir / "ledger_after.json").get("table_rows", {})
        for req in approvals.requests(run_dir):
            dec = req["_decision"]
            if (not dec or not dec.get("applied") or "table" in dec or dec["decision"] == "reject"
                    or not str(dec.get("applied_note")).startswith("진행표에 씀")):
                continue
            text = dec["text"] if dec["decision"] == "edit" else approvals.written_text(req["day"], req["action"])
            mine = [(r["date"], n, key) for n, (key, r) in enumerate(rows.items()) if r["concept_id"] == req["concept_id"]]
            try:
                if not mine:
                    raise ValueError("진행표에 이 개념의 줄이 없음")
                key = max(mine)[2]
                text = _write(Path(to["table"]), Path(to["backup"]), key, text)
                dec["wrote"] = text
                note = dec["table"] = f"진행표 {key} 줄에 씀: {text}"
            except ValueError as e:
                note = dec["table"] = f"진행표에는 쓰지 못함 ({e})"
            except OSError as e:  # 다른 프로그램이 열어 둠 → 표시를 남기지 않아 다음에 다시 쓴다
                notes[req["id"]] = f"진행표가 잠겨 있어 아직 못 씀, 다음에 다시 씀 ({type(e).__name__})"
                continue
            save_json(run_dir / approvals.APPROVAL_DIR / f"{req['id']}.decision.json", dec)
            approvals.append_log(run_dir, {"event_id": req["event_id"], "type": "table_write",
                                           "concept": req["concept_id"], "text": text, "note": note})
            notes[req["id"]] = note


def _write(table: Path, backup_dir: Path, key: str, text: str) -> str:
    before = table.read_bytes()
    md = before.decode("utf-8")  # 바이트로 읽어 줄바꿈 모양을 그대로 둔다
    after, text = append_status(md, key, text)
    if after == md:
        return text
    backup_dir.mkdir(parents=True, exist_ok=True)
    (backup_dir / f"{datetime.now():%Y%m%d-%H%M%S-%f}_{table.name}").write_bytes(before)
    write_atomic(table, after.encode("utf-8"))
    return text
