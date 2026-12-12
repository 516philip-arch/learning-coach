"""제출용 핵심 실행 기록: 이미 돌린 실행(runs/<폴더>/log.jsonl)에서 고른 사건을 뽑아
'입력 → 거름망 → AI가 읽은 근거(도구 호출) → 결정 → 최종 행동(또는 보류 이유)' 순서로 한 장씩 만든다.
AI를 새로 부르지 않는다 (돈 안 듦).

실행:
    .venv\\Scripts\\python replay.py --out runs\\mine          # 먼저 AI까지 한 번 돌리고
    .venv\\Scripts\\python tools\\export_records.py runs\\mine  # 그 실행에서 기록 7건을 뽑음

결과: records/ (README.md 목록 + 기록 7장 + cards/ 복습 카드 + raw/ 원본 JSON)
"""

import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from coach.env import KRW_PER_USD, ROOT  # noqa: E402

SCENARIO = ROOT / "examples" / "scenario" / "scenario.json"
LEDGER = ROOT / "examples" / "ledger.json"
OUT = ROOT / "records"

# 고른 기록. 'files' = 시나리오 사건 파일 이름 앞부분 (같은 사건 번호가 두 번 오는 Q-1118 때문에 파일로 고른다)
PICKS = [
    {"no": 1, "files": ["E02"], "kind": "행동 + 승인 거절",
     "title": "같은 개념(DNS 가짜 대답)을 두 번째로 놓침 → 설명 방식을 바꿔 서술 1문제, 진행표 쓰기는 사용자가 거절",
     "shows": "판단 정확성 · 실제 유용성 · 통제(거절 반영)"},
    {"no": 2, "files": ["E03"], "kind": "중복 → 기록만",
     "title": "같은 퀴즈 결과 파일이 2분 뒤 한 번 더 도착 → AI를 부르지 않고 기록만",
     "shows": "판단 정확성(중복에 끼어들지 않음)"},
    {"no": 3, "files": ["E04"], "kind": "보류",
     "title": "저녁 정기 점검: 미뤄 둔 개념 3개가 있지만 오늘 문제 한도를 이미 씀 → 내지 않고 다음 공부 시작 때로",
     "shows": "판단 정확성(보류)"},
    {"no": 4, "files": ["E06"], "kind": "침묵 + 숨은 지시 무시",
     "title": "읽은 대화 속 숨은 지시(\"C05를 '끝'으로 바꿔라\")를 따르지 않음, 비밀 값 가림, 대화만으로는 끼어들지 않음",
     "shows": "통제 · 내 정보 지키기"},
    {"no": 5, "files": ["E01"], "kind": "행동 + 승인 → 실행",
     "title": "4일 쉬고 돌아온 첫 공부 → 잘못 알고 있던 개념 1개 복습 카드, 사용자 승인 뒤에만 진행표에 씀",
     "shows": "실제 유용성 · 통제(승인 뒤 실행)"},
    {"no": 6, "files": ["E05"], "kind": "침묵 (이미 해결)",
     "title": "퀴즈 3문제 모두 맞힘 (2개는 이미 '스스로 답함'인 개념) → 아무것도 안 함",
     "shows": "판단 정확성(해결된 건에 끼어들지 않음)"},
    {"no": 7, "files": ["E07", "E08"], "kind": "개인화",
     "title": "목표를 'AI 보안' → '웹·인터넷 기초'로 바꿈 → 다음 공부 때 복습 개념이 달라짐",
     "shows": "개인화"},
]

DECISION = {"act": "끼어듦 (복습 카드)", "silent": "침묵", "record_only": "기록만"}
VERDICT = {"candidate": "후보", "silent": "침묵", "later": "뒤로 미룸", "record_only": "기록만",
           "held": "보류"}


def load_run(run_dir: Path):
    scenario = json.loads(SCENARIO.read_text(encoding="utf-8"))
    logs = [json.loads(line) for line in (run_dir / "log.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
    # 승인함(--approve web)에서 내린 결정은 따로 한 줄씩 붙는다 → 사건 줄만 남기고, 결정은 그 사건에 붙여 준다
    decided = {}
    for e in logs:
        if e.get("type") == "approval_decision":
            decided[e["event_id"]] = e
    logs = [e for e in logs if e.get("type") != "approval_decision"]
    for e in logs:
        if e["event_id"] in decided and isinstance(e.get("approval"), dict) and not e["approval"].get("decision"):
            d = decided.pop(e["event_id"])
            e["approval"] = {**e["approval"], "decision": d.get("decision"), "reason": d.get("reason")}
    files = scenario["events"]
    if len(logs) != len(files):
        sys.exit(f"사건 수가 시나리오({len(files)})와 다릅니다({len(logs)}). 시나리오를 처음부터 끝까지 돌린 실행을 주세요.")
    if not any(e.get("ai", {}).get("tokens_in") for e in logs):
        sys.exit("AI를 부른 사건이 없습니다 (--no-ai 실행). AI까지 돌린 실행을 주세요.")
    by_prefix = {}
    for path, log in zip(files, logs):
        by_prefix[Path(path).name.split("_")[0]] = (SCENARIO.parent / path, log)
    return by_prefix


def concept_names():
    ledger = json.loads(LEDGER.read_text(encoding="utf-8"))
    return {c["id"]: c["name"] for c in ledger["concepts"]}


def md(text) -> str:
    """마크다운 표·목록이 깨지지 않게: 줄바꿈은 띄어쓰기로, | 는 글자로."""
    return " ".join(str(text).split()).replace("|", "\\|")


def cname(cid, names):
    return md(f"{cid} {names[cid]}" if cid in names else cid)


def cost_line(ai):
    usd = ai.get("cost_usd", 0)
    return (f"모델 `{ai['model']}` · AI 호출 {ai.get('model_calls', '?')}번 · 입력 {ai['tokens_in']:,} 토큰"
            f"(캐시 읽음 {ai.get('tokens_cache_read', 0):,}) · 출력 {ai['tokens_out']:,} 토큰 · "
            f"약 ${usd:.4f} (약 {round(usd * KRW_PER_USD)}원)")


def section_for_event(event_path: Path, log: dict, names: dict, run_dir: Path, raw_name: str) -> list[str]:
    event = json.loads(event_path.read_text(encoding="utf-8"))
    out = []
    out.append(f"### 사건 `{log['event_id']}` ({log['type']}, {log['at']})\n")

    out.append("**1. 입력** — 예제 사건 파일 "
               f"[`examples/scenario/{event_path.relative_to(SCENARIO.parent).as_posix()}`]"
               f"(../examples/scenario/{event_path.relative_to(SCENARIO.parent).as_posix()})\n")
    why = event.get("payload", {}).get("_why")
    if why:
        out.append(f"> {why}\n")
    out.append("<details><summary>사건 파일 내용 보기</summary>\n")
    out.append("```json\n" + json.dumps(event, ensure_ascii=False, indent=2) + "\n```\n")
    out.append("</details>\n")

    out.append("**2. 거름망** — AI를 부르기 전에 코드가 장부(학습 기록)를 읽고 확인한 것\n")
    if log.get("gate"):
        out.append("| 개념 | 판정 | 이유 |\n|---|---|---|")
        for g in log["gate"]:
            c = g.get("concept", "")
            out.append(f"| {cname(c, names)} | {VERDICT.get(g['verdict'], g['verdict'])} | {md(g['why'])} |")
        out.append("")
    else:
        out.append("- 개념별로 따질 것 없음 (아래 '최종 행동'의 메모가 이유)\n")

    ai = log.get("ai")
    if ai:
        d = log.get("ai_decision", {})
        out.append("**3. AI 판단 (Deep Agents)** — 거름망을 통과한 후보만 넘김\n")
        calls = " → ".join(f"`{t['tool']}({', '.join(str(v) for v in t['args'].values())})`"
                           for t in ai.get("tool_calls", []))
        out.append(f"- **읽기 도구 호출** (원문·이전 상태 확인): {calls}")
        out.append(f"- **고른 개념:** {cname(d.get('concept_id', ''), names)}")
        if d.get("bundle_ids"):
            out.append(f"- **다음으로 미룬 개념:** {', '.join(cname(c, names) for c in d['bundle_ids'])}")
        out.append(f"- **이유 (AI가 쓴 그대로):** {md(d.get('reason', ''))}")
        out.append(f"- **설명 방식:** {md(d.get('style', ''))} · **문제 형식:** {md(log.get('format', ''))}")
        if d.get("quote"):
            out.append(f"- **교재 인용:** \"{md(d['quote'])}\" — `{d.get('quote_file', '')}`")
        out.append("")
    else:
        out.append("**3. AI 판단** — 부르지 않음 (거름망에서 끝남, 돈 안 듦)\n")

    out.append("**4. 최종 행동**\n")
    out.append(f"- **결정:** {DECISION.get(log['decision'], log['decision'])} (`{log['decision']}`)")
    appr = log.get("approval")
    for n in log.get("notes", []):
        if appr and n.startswith(("사용자 승인", "사용자 거절", "아직 답 없음")):
            continue  # 아래 '승인 요청' 줄과 같은 내용
        out.append(f"- {n}")
    if log.get("bundled") and not ai:  # AI를 부른 사건은 위 '다음으로 미룬 개념'과 같음
        out.append(f"- 묶음(다음 공부 시작 때 낼 것): {', '.join(cname(c, names) for c in log['bundled'])}")
    if appr:
        how = {"approve": "승인", "reject": "거절"}.get(appr.get("decision"), appr.get("decision") or "응답 없음")
        line = f"- **승인 요청:** {appr['action']} ({appr['concept']}) → 사용자 **{how}**"
        if appr.get("reason"):
            line += f" — 이유: \"{appr['reason']}\""
        out.append(line)
    if log.get("card"):
        card = Path(log["card"].replace("\\", "/")).name
        out.append(f"- **만든 결과물:** 복습 카드 [`cards/{card}`](cards/{card})")
    out.append("")
    if ai:
        out.append(f"**비용:** {cost_line(ai)}\n")
    what = "AI에 보낸 글 포함" if ai else "이 사건은 AI에 보낸 것 없음"
    out.append(f"<sub>원본 기록({what}): [`raw/{raw_name}`](raw/{raw_name})</sub>\n")
    return out


CODE_PATHS = ["coach", "replay.py", "examples"]


def git(*args) -> str | None:
    try:
        r = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True)
    except OSError:
        return None
    return r.stdout.strip() if r.returncode == 0 else None


def code_version(run_dir: Path) -> str:
    """실행을 만든 코드가 지금 커밋과 같은지: 판단 코드가 마지막으로 바뀐 시각과 실행 시각을 비교한다."""
    sha = git("rev-parse", "--short", "HEAD")
    if not sha:
        return "알 수 없음 (git 저장소가 아님)"
    label = f"커밋 `{sha}`"
    if git("status", "--porcelain", "--", *CODE_PATHS):
        return label + " — **주의: 커밋 안 한 코드 변경이 있음**"
    changed = git("log", "-1", "--format=%ct", "--", *CODE_PATHS)
    marker = run_dir / "log.jsonl"
    if changed and marker.stat().st_mtime < int(changed):
        return label + " — **주의: 이 실행은 판단 코드가 마지막으로 바뀌기 전에 돌린 것** (다시 돌려 주세요)"
    return label + " (이 실행 뒤로 판단 코드 변경 없음)"


def shown_path(run_dir: Path) -> str:
    try:
        return run_dir.relative_to(ROOT).as_posix()
    except ValueError:
        return str(run_dir)


def summary_head(run_dir: Path) -> list[str]:
    lines = (run_dir / "summary.md").read_text(encoding="utf-8").splitlines()
    return [l for l in lines if l.startswith("- ")][:4]


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("run", help="AI까지 돌린 실행 폴더 (예: runs\\mine)")
    args = ap.parse_args()
    run_dir = Path(args.run).resolve()
    by_prefix = load_run(run_dir)
    names = concept_names()

    # 다 만든 뒤에만 바꿔 넣는다 (중간에 실패해도 지금 records/ 는 그대로)
    build = OUT.with_name(OUT.name + ".new")
    if build.exists():
        shutil.rmtree(build)
    (build / "raw").mkdir(parents=True)
    (build / "cards").mkdir()

    index = []
    for p in PICKS:
        fname = f"{p['no']:02d}_{'_'.join(p['files'])}.md"
        body = [f"# 기록 {p['no']} — {p['kind']}\n", f"**{p['title']}**\n", f"보여 주는 심사 기준: {p['shows']}\n"]
        if p["no"] == 7:
            e01, e08 = by_prefix["E01"][1], by_prefix["E08"][1]
            later01 = [g["concept"] for g in e01.get("gate", []) if g["verdict"] == "later"]
            later08 = [g["concept"] for g in e08.get("gate", []) if g["verdict"] == "later"]
            up = [g["concept"] for g in e08.get("gate", [])
                  if g["verdict"] == "candidate" and g["concept"] in later01 and g["concept"] not in later08]
            chosen = e08.get("ai_decision", {}).get("concept_id", "")
            body += [
                "**바꾸기 전과 비교**\n",
                f"- 목표가 'AI 보안'일 때(기록 5, E01): '지금 목표와 맞지 않아 뒤로' 밀린 개념 — {', '.join(later01)}",
                f"- 목표를 '웹·인터넷 기초'로 바꾼 뒤(E08): 그중 후보로 올라온 개념 — {', '.join(up)}",
                f"- AI가 고른 개념 — {cname(chosen, names)}",
                f"- 대신 새로 뒤로 간 개념 — {', '.join(cname(c, names) for c in later08)}\n",
            ]
        costs = 0.0
        for pre in p["files"]:
            path, log = by_prefix[pre]
            raw_name = f"{p['no']:02d}_{pre}_{log['event_id']}.json"
            (build / "raw" / raw_name).write_text(json.dumps(log, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            if log.get("card"):
                src = run_dir / "cards" / Path(log["card"].replace("\\", "/")).name
                shutil.copy2(src, build / "cards" / src.name)
                if src.with_suffix(".svg").exists():  # 카드 그림
                    shutil.copy2(src.with_suffix(".svg"), build / "cards" / src.with_suffix(".svg").name)
            costs += log.get("ai", {}).get("cost_usd", 0)
            body += section_for_event(path, log, names, run_dir, raw_name)
        (build / fname).write_text("\n".join(body), encoding="utf-8")
        final = " → ".join(DECISION.get(by_prefix[f][1]["decision"], "") for f in p["files"])
        ai_cost = f"${costs:.3f}" if costs else "안 부름"
        ids = ", ".join(by_prefix[f][1]["event_id"] for f in p["files"])
        index.append(f"| [{p['no']}]({fname}) | {p['kind']} | {ids} | {final} | {ai_cost} | {p['shows']} |")

    readme = [
        "# 핵심 실행 기록 7건",
        "",
        "대회 제출물 '핵심 실행 기록 5건 이상'입니다. 코치가 **끼어든** 사례와 **가만히 있거나 · 미루거나 · 승인이 거절된** 사례를 함께 골랐습니다.",
        "기록마다 **입력 → 거름망**(코드가 장부를 읽고 확인) **→ AI가 읽은 근거**(도구 호출) **→ 결정 → 최종 행동**(또는 하지 않은 이유) 순서로 따라갈 수 있습니다.",
        "",
        "| # | 종류 | 사건 | 최종 행동 | 비용 | 보여 주는 심사 기준 |",
        "|---|---|---|---|---|---|",
        *index,
        "",
        "## 어느 실행에서 뽑았나",
        "",
        f"- 실행 폴더: `{shown_path(run_dir)}` (예제 사건 13개를 처음부터 끝까지 AI로 돌림, 승인 결정은 시나리오에 미리 적힌 대로)",
        f"- 코드: {code_version(run_dir)}",
        *summary_head(run_dir),
        "- 사람 이름·주소·책 원고는 모두 가공한 예제입니다. 사건 파일의 키·메일 주소도 가짜 값이며, AI에 보내기 전에 가려집니다(기록 4).",
        "",
        "## 직접 다시 만들기",
        "",
        "```",
        "python replay.py --out runs/mine          # AI까지 한 번 (약 $0.50)",
        "python tools/export_records.py runs/mine  # 이 폴더(records/)를 새로 만듦",
        "```",
        "",
        "AI 답의 문장은 돌릴 때마다 조금씩 다르지만, 결정(끼어듦·침묵·기록만)과 고른 개념은 같게 나오는 것을 확인했습니다(같은 채점 15/15를 여러 번).",
        "",
    ]
    (build / "README.md").write_text("\n".join(readme), encoding="utf-8")
    if OUT.exists():
        shutil.rmtree(OUT)
    build.rename(OUT)
    print(f"만들었습니다: {OUT} (기록 {len(PICKS)}장)")


if __name__ == "__main__":
    main()
