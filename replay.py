"""시연 다시 틀기: 예제 사건 파일을 순서대로 넣고, 코치가 한 일을 기록·채점한다.

실행:
    python replay.py              # AI 판단까지 (API 키 필요, 사건마다 비용 발생)
    python replay.py --no-ai      # AI 없이 거름망·장부 흐름만 확인 (비용 없음)
    python replay.py --only E01,E02,E03   # 앞에서부터 이 사건들만
    python replay.py --approve web        # 승인을 '코치 승인함' 화면에서 직접 고르기

결과는 runs/<시각>/ 에 남는다: log.jsonl(사건별 기록), cards/(복습 카드), ledger_after.json, progress.md, summary.md
"""

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

from coach.env import KRW_PER_USD, PRICES, ROOT, load_env, model_name
from coach.ledger import Ledger, load_json
from coach.answers import load_question
from coach.approvals import QueueApprover, requests
from coach.pipeline import Coach

SCENARIO = ROOT / "examples" / "scenario" / "scenario.json"


def make_approver(human_decisions: list[dict]):
    """미리 적어 둔 사람의 결정을 차례로 돌려준다 (시연·심사 때 같은 결과가 나오게)."""
    remaining = list(human_decisions)

    def approver(event_id: str, action: str, concept_id: str, context: dict | None = None):
        for d in remaining:
            if d["after_event"] == event_id and d["action"] == action:
                remaining.remove(d)
                return d["decision"], d.get("reason"), d.get("text")
        return "pending", "미리 적어 둔 결정이 없음"

    return approver


def grade(outcomes: list[dict], expected: dict) -> list[dict]:
    """expected.json 의 정답과 자동으로 비교할 수 있는 부분만 비교한다."""
    seen: dict[str, list[dict]] = {}
    for o in outcomes:
        seen.setdefault(o["event_id"], []).append(o)
    rows = []
    for case in expected["cases"]:
        eid = case["event"].split(" ")[0]
        nth = 1 if "duplicate" in case.get("file", "") else 0
        got = seen.get(eid, [])
        if len(got) <= nth:
            rows.append({"scene": case["scene"], "event": case["event"], "ok": None, "why": "실행 안 함",
                         "want": case["decision"]})
            continue
        o = got[nth]
        if case["decision"] == "bundle":
            ok = set(case["concepts"]) <= set(o["bundled"])
            why = f"미룬 개념 {o['bundled']} (정답 {case['concepts']})"
        else:
            ok = o["decision"] == case["decision"]
            why = f"결정 {o['decision']} (정답 {case['decision']})"
            if "result" in case:  # 카드 답: 채점 결과와, 진행표에 쓸지 물었는지도 본다
                asked = (o.get("approval") or {}).get("action")
                ok = ok and o.get("result") == case["result"] and asked == case["approval"]
                why += f", 채점 {o.get('result')} (정답 {case['result']}), 승인 요청 {asked or '없음'} (정답 {case['approval'] or '없음'})"
            if case["decision"] == "act":
                allowed = case.get("concept_one_of") or [case.get("concept")]
                ok = ok and o.get("concept") in allowed
                why += f", 개념 {o.get('concept')} (정답 {allowed})"
                if case.get("question_format"):
                    ok = ok and o.get("format") == case["question_format"]
                    why += f", 형식 {o.get('format')} (정답 {case['question_format']})"
        rows.append({"scene": case["scene"], "event": case["event"], "ok": ok, "why": why, "must": case["must"],
                     "want": case["decision"]})
    return rows


def fill_pick(event: dict, out_dir: Path) -> dict:
    """예제 사건의 '맞는 보기를 고른다'(_pick: right)를 이번 카드의 실제 보기 번호로 바꾼다 (보기 순서는 돌릴 때마다 다르다)."""
    payload = event.get("payload", {})
    question = load_question(out_dir, payload.get("card")) if payload.get("_pick") == "right" else None
    if question is None:
        return event
    return {**event, "payload": {**payload, "choice": question["choices"].index(question["answer"]) + 1}}


def split_score(done: list[dict]) -> str:
    """끼어들어야 하는 사례(act)와 끼어들지 말아야 하는 사례(bundle·silent·record_only)를 나눠 센다."""
    act = [r for r in done if r["want"] == "act"]
    quiet = [r for r in done if r["want"] != "act"]
    return (f"끼어들어야 함 {sum(1 for r in act if r['ok'])}/{len(act)} · "
            f"끼어들지 말아야 함 {sum(1 for r in quiet if r['ok'])}/{len(quiet)}")


def write_summary(out_dir: Path, outcomes: list[dict], rows: list[dict], use_ai: bool) -> str:
    ai_runs = [o for o in outcomes if o.get("ai") and o["ai"].get("tokens_in")]
    t_in = sum(o["ai"]["tokens_in"] for o in ai_runs)
    t_read = sum(o["ai"].get("tokens_cache_read", 0) for o in ai_runs)
    t_out = sum(o["ai"]["tokens_out"] for o in ai_runs)
    costs = [o["ai"]["cost_usd"] for o in ai_runs]
    if any(c is None for c in costs):
        cost_text = f"모름 (가격표에 없는 모델: {model_name()})"
    else:
        cost = sum(costs)
        cost_text = f"약 ${cost:.4f} (약 {cost * KRW_PER_USD:,.0f}원, 캐시 할인 반영)"
    errors = [o for o in outcomes if o["decision"] == "error"]
    done = [r for r in rows if r["ok"] is not None]
    lines = [
        f"# 다시 틀기 결과 — {out_dir.name}",
        "",
        f"- 모델: {model_name() if use_ai else 'AI 안 씀'}",
        f"- 사건 {len(outcomes)}개 중 AI를 부른 사건 {len(ai_runs)}개 (나머지는 거름망에서 끝남)"
        + (f" · **처리 실패 {len(errors)}개**" if errors else ""),
        f"- 토큰: 입력 {t_in:,} (그중 캐시에서 읽음 {t_read:,}) / 출력 {t_out:,} · 비용 {cost_text}",
        f"- 판단 채점: {sum(1 for r in done if r['ok'])}/{len(done)} 맞음 ({split_score(done)})",
        "",
        "| 사건 | 결정 | 개념 | 미룸 | AI | 메모 |",
        "|---|---|---|---|---|---|",
    ]
    for o in outcomes:
        ai = "부름" if o.get("ai", {}).get("tokens_in") else "-"
        notes = " / ".join(o["notes"] + o.get("verify_failed", []) + ([o["error"]] if o.get("error") else []))
        lines.append(f"| {o['event_id']} | {o['decision']} | {o.get('concept', '')} | "
                     f"{', '.join(o['bundled'])} | {ai} | {notes} |")
    lines += ["", "## 판단 채점 (장면 숫자 = 시연 장면, '채점' = 채점에만 쓰는 사례)", "",
              "| 장면 | 사건 | 결과 | 내용 |", "|---|---|---|---|"]
    for r in rows:
        mark = {True: "맞음", False: "**틀림**", None: "안 돌림"}[r["ok"]]
        lines.append(f"| {r['scene']} | {r['event']} | {mark} | {r['why']} |")
    text = "\n".join(lines) + "\n"
    (out_dir / "summary.md").write_text(text, encoding="utf-8")
    return text


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-ai", action="store_true", help="AI 없이 흐름만 확인")
    ap.add_argument("--only", help="이 사건 번호까지만 (쉼표로 구분, 파일 이름 앞부분 E01 등)")
    ap.add_argument("--out", help="결과 폴더 (기본: runs/<시각>)")
    ap.add_argument("--approve", choices=["script", "web"], default="script",
                    help="script: 시나리오에 미리 적은 결정 (기본, 누가 돌려도 같은 결과) / "
                         "web: 승인 화면에서 직접 고르기 (기다리는 승인으로 남김)")
    args = ap.parse_args()

    load_env()
    use_ai = not args.no_ai
    scenario = load_json(SCENARIO)
    base = SCENARIO.parent
    profile = load_json((base / scenario["start_state"]["profile"]).resolve())
    ledger = Ledger(load_json((base / scenario["start_state"]["ledger"]).resolve()))
    textbook_dir = (base / scenario["start_state"]["textbook_dir"]).resolve()
    expected = load_json(base / "expected.json")

    out_dir = Path(args.out) if args.out else ROOT / "runs" / datetime.now().strftime("%Y%m%d-%H%M%S")
    out_dir.mkdir(parents=True, exist_ok=True)
    approver = QueueApprover(out_dir) if args.approve == "web" else make_approver(scenario["human_decisions"])
    coach = Coach(profile, ledger, textbook_dir, out_dir, approver, use_ai)

    files = scenario["events"]
    if args.only:
        wanted = [w.strip() for w in args.only.split(",")]
        files = [f for f in files if any(Path(f).name.startswith(w) for w in wanted)]

    if use_ai and model_name() not in PRICES:
        print(f"주의: {model_name()} 은 가격표에 없어 비용을 '모름'으로 표시합니다 (coach/env.py PRICES).")

    outcomes = []
    try:
        for rel in files:
            event = load_json(base / rel)
            print(f"▶ {Path(rel).name} ...", flush=True)
            o = coach.handle(fill_pick(event, out_dir))
            outcomes.append(o)
            extra = f" {o.get('concept', '')}" + (f" (미룸: {', '.join(o['bundled'])})" if o["bundled"] else "")
            print(f"   → {o['decision']}{extra}")
            for n in o["notes"] + o.get("verify_failed", []) + ([o["error"]] if o.get("error") else []):
                print(f"     · {n}")
    finally:
        # 도중에 멈춰도(Ctrl+C 등) 여기까지의 장부·진행표·요약은 남긴다
        for n in coach.save():
            print(f"   · 승인 화면에서 이미 고른 결정 반영 — {n}")
        print()
        print(write_summary(out_dir, outcomes, grade(outcomes, expected), use_ai))
        print(f"결과 폴더: {out_dir}")
        waiting = [r for r in requests(out_dir) if r["_decision"] is None]
        if waiting:
            print(f"\n기다리는 승인 {len(waiting)}개 → 코치 승인함을 열어 주세요: python approve_server.py"
                  " (바탕 화면에 '코치 승인함' 바로가기를 만들어 두었다면 그것을 두 번 눌러도 됩니다)")


if __name__ == "__main__":
    main()
