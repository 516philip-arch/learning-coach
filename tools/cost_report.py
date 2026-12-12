"""비용 리포트: 이미 돌린 실행 기록(runs/<폴더>/log.jsonl)을 모아 사건별 토큰·금액과
거름망이 아낀 AI 호출을 한 장으로 정리한다. AI를 새로 부르지 않는다 (돈 안 듦).

실행:
    .venv\\Scripts\\python tools\\cost_report.py                      # runs/ 에서 알맞은 실행을 골라서
    .venv\\Scripts\\python tools\\cost_report.py runs\\ai15-1 runs\\ai15-2  # 고른 실행만

고르는 기준 (폴더를 따로 주지 않을 때):
- 예제: 시나리오 사건을 처음부터 끝까지 AI로 돌린 실행 (사건 수가 시나리오와 같고, AI를 한 번 이상 부름)
- 실제 기록 시험: runs/real-*/ 중 AI를 부른 실행 (금액·토큰만 싣고 내용은 싣지 않음)

결과: docs/cost_report.md
"""

import argparse
import json
import sys
from datetime import date, datetime
from pathlib import Path
from statistics import mean

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from coach.env import KRW_PER_USD, PRICES, ROOT  # noqa: E402

SCENARIO = ROOT / "examples" / "scenario" / "scenario.json"
OUT = ROOT / "docs" / "cost_report.md"
OLD_CACHE_READ_RATE = 0.1  # price_version 1: 캐시 읽기를 입력 가격의 0.1배로 계산했었음


# ---------------------------------------------------------------- 기록 읽기
def load_run(run_dir: Path) -> list[dict]:
    path = run_dir / "log.jsonl"
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def used_ai(o: dict) -> bool:
    """실제로 AI를 부른 사건 (AI 없이 돌린 시험 실행의 가짜 판단은 빼고)."""
    return bool((o.get("ai") or {}).get("tokens_in"))


def cost(ai: dict) -> float | None:
    """그 사건의 AI 비용(달러). 예전 기록은 캐시 읽기를 0.1배로 셌으므로 지금 가격표로 고쳐 셈한다."""
    c = ai.get("cost_usd")
    if c is None or ai.get("model") not in PRICES:
        return None
    if ai.get("price_version", 1) >= 2:
        return c
    if "tokens_cache_read" not in ai:
        return None  # 캐시를 따로 세기 전의 기록: 캐시 읽기도 정가로 셌으므로 고쳐 셀 수 없음
    p_in, _, p_read = PRICES[ai["model"]]
    read = ai.get("tokens_cache_read", 0)
    return c - read * (p_in * OLD_CACHE_READ_RATE - p_read) / 1e6


def cost_without_cache(ai: dict) -> float | None:
    """캐시가 없었다면: 모든 입력을 정가로."""
    if ai.get("model") not in PRICES:
        return None
    p_in, p_out, _ = PRICES[ai["model"]]
    return (ai["tokens_in"] * p_in + ai["tokens_out"] * p_out) / 1e6


def reprice(ai: dict, model: str) -> float | None:
    """같은 토큰 수를 다른 모델 가격에 넣은 어림. 그 모델이 실제로 쓸 토큰 수·판단 품질은 모름."""
    c = cost(ai)  # 캐시 칸이 없는 옛 기록이면 None
    if c is None or model not in PRICES:
        return None
    base = _plain(ai, ai["model"])
    return c * _plain(ai, model) / base if base else None


def _plain(ai: dict, model: str) -> float:
    p_in, p_out, p_read = PRICES[model]
    read = ai.get("tokens_cache_read", 0)
    return ((ai["tokens_in"] - read) * p_in + read * p_read + ai["tokens_out"] * p_out) / 1e6


def gate_reason(o: dict) -> str:
    """AI를 부르지 않고 끝난 사건이 왜 거기서 끝났는지 (기록에 남은 메모·거름망 판정으로)."""
    notes = " ".join(o.get("notes", []))
    verdicts = [g.get("verdict") for g in o.get("gate", [])]
    whys = " ".join(g.get("why", "") for g in o.get("gate", []))
    if o["decision"] == "error":
        return "처리 실패"
    if "이미 처리한 사건" in notes:
        return "같은 사건이 두 번 옴 → 기록만"
    if "사건 번호만 다르고" in notes:
        return "번호만 다른 같은 퀴즈 결과 → 기록만"
    if "이미 반영한 결과와 같은 정정" in notes:
        return "이미 반영한 정정이 또 옴 → 기록만"
    if "더 나중에 고친 결과가 이미" in notes:
        return "더 나중에 고친 결과가 이미 있음 → 기록만"
    if "고치기 전 결과는 기록만" in notes:
        return "고치기 전 결과가 뒤늦게 옴 → 기록만"
    if o["type"] == "chat_update":
        return "대화 기록 → 헷갈림 신호만 장부에 적음"
    if o["type"] == "profile_update":
        return "목표 바뀜 → 기록만"
    if "지난 날짜의 결과가 늦게 옴" in notes:
        return "지난 날짜의 결과가 늦게 옴 → 다음 공부 시작 때로 미룸"
    if "한도" in notes:
        return "오늘 문제 한도를 이미 씀 → 묶음으로 미룸"
    if "묶음이 없음" in notes:
        return "미뤄 둔 묶음이 없음 → 침묵"
    if "스스로 답함" in whys:
        return "해결된 개념(스스로 답함) → 침묵"
    if "고친 점:" in notes:
        return "정정 → 새로 놓친 개념이 없어 이력만 고침"
    if "더 나중에 본 퀴즈 결과가 이미 있음" in whys:
        return "지난 결과가 늦게 옴 → 이력만 제자리에 더함"
    if verdicts and all(v == "record_only" for v in verdicts):
        return "다 맞혔거나 장부에 없던 개념 → 이력만"
    if "3번" in whys:
        return "같은 개념을 이미 3번 설명함 → 침묵"
    return "끼어들 후보 없음"


def keyed(rows: list[dict]) -> list[tuple[str, int]]:
    """사건마다 (사건 번호, 같은 번호가 몇 번째로 왔는지). 중복 사건(Q-1118 두 번째)도 따로 맞춘다."""
    seen: dict[str, int] = {}
    keys = []
    for o in rows:
        seen[o["event_id"]] = seen.get(o["event_id"], 0) + 1
        keys.append((o["event_id"], seen[o["event_id"]]))
    return keys


def scenario_ids() -> list[str]:
    base = SCENARIO.parent
    files = json.loads(SCENARIO.read_text(encoding="utf-8"))["events"]
    return [json.loads((base / f).read_text(encoding="utf-8"))["event_id"] for f in files]


def scenario_runs() -> list[Path]:
    """지금 시나리오와 사건 순서가 같고, 실패한 사건 없이 AI를 한 번 이상 부른 실행."""
    want = scenario_ids()
    found = []
    for log in sorted((ROOT / "runs").glob("*/log.jsonl")):
        if log.parent.name.startswith("real-"):
            continue
        rows = load_run(log.parent)
        if ([o["event_id"] for o in rows] == want and any(used_ai(o) for o in rows)
                and not any(o["decision"] == "error" for o in rows)):
            found.append(log.parent)
    return found


def real_runs() -> list[Path]:
    return [log.parent for log in sorted((ROOT / "runs").glob("real-*/log.jsonl"))
            if any(used_ai(o) for o in load_run(log.parent))]


# ---------------------------------------------------------------- 숫자 모으기
def usd(x: float | None, digits: int = 3) -> str:
    return "모름" if x is None else f"${x:.{digits}f}"


def krw(x: float | None) -> str:
    return "모름" if x is None else f"약 {x * KRW_PER_USD:,.0f}원"


def safe_sum(xs: list) -> float | None:
    return None if any(x is None for x in xs) else sum(xs)


def days_covered(rows: list[dict]) -> int:
    days = sorted({datetime.fromisoformat(o["at"]).date() for o in rows if o.get("at")})
    return (days[-1] - days[0]).days + 1 if days else 0


def build(runs: list[Path], real: list[Path]) -> str:
    data = {r: load_run(r) for r in runs}
    first = data[runs[0]]
    n_events = len(first)

    # 실행마다
    per_run = []
    for r, rows in data.items():
        ai_rows = [o for o in rows if used_ai(o)]
        gated = [o for o in rows if not used_ai(o) and o["decision"] != "error"]
        per_run.append({
            "name": r.name,
            "events": len(rows),
            "ai": len(ai_rows),
            "gated": gated,
            "errors": sum(1 for o in rows if o["decision"] == "error"),
            "t_in": sum(o["ai"]["tokens_in"] for o in ai_rows),
            "t_read": sum(o["ai"].get("tokens_cache_read", 0) for o in ai_rows),
            "t_out": sum(o["ai"]["tokens_out"] for o in ai_rows),
            "recorded": safe_sum([o["ai"].get("cost_usd") for o in ai_rows]),
            "cost": safe_sum([cost(o["ai"]) for o in ai_rows]),
            "nocache": safe_sum([cost_without_cache(o["ai"]) for o in ai_rows]),
            "models": sorted({o["ai"]["model"] for o in ai_rows}),
            "ai_costs": [cost(o["ai"]) for o in ai_rows],
            "rows": rows,
        })
    run_costs = [p["cost"] for p in per_run]
    avg_run = None if None in run_costs else mean(run_costs)
    all_ai_costs = [c for p in per_run for c in p["ai_costs"]]
    avg_call = None if None in all_ai_costs else mean(all_ai_costs)
    avg_ai_events = mean(p["ai"] for p in per_run)
    skipped = mean(len(p["gated"]) for p in per_run)  # 실패한 사건은 거름망 몫에 넣지 않음
    errors = sum(p["errors"] for p in per_run)
    saved = None if avg_call is None else skipped * avg_call
    nocache = [p["nocache"] for p in per_run]
    avg_nocache = None if None in nocache else mean(nocache)
    span = days_covered(first)
    models = sorted({m for p in per_run for m in p["models"]})

    lines = [
        "# 비용 리포트 — 학습 코치",
        "",
        f"만든 날: {date.today().isoformat()} · `tools/cost_report.py` 로 다시 만들 수 있음 (AI를 새로 부르지 않음)",
        f"읽은 실행: {', '.join(f'`runs/{p}`' for p in [r.name for r in runs])} "
        f"(예제 사건 {n_events}개를 처음부터 끝까지, {len(runs)}번)",
        f"모델: {', '.join(models)} · 가격: Anthropic 공개 가격표 (`coach/env.py`), 환율 1달러 = {KRW_PER_USD:,}원으로 어림",
        "",
        "## 한눈에",
        "",
        f"- 예제 사건 {n_events}개를 한 번 다 처리하는 데 **{usd(avg_run)} ({krw(avg_run)})**",
        f"- 그중 AI를 부른 사건은 평균 **{avg_ai_events:g}개**. 나머지 **{skipped:g}개({skipped / n_events:.0%})는 "
        f"거름망(AI 없이 정하는 규칙)에서 끝나 돈이 들지 않음**",
        f"- AI 판단 한 번에 평균 **{usd(avg_call)} ({krw(avg_call)})**",
        *([f"- **처리 실패 {errors}개**: 비용·거름망 계산에서 뺌 (실패한 판단에 든 비용은 기록에 없음)"] if errors else []),
        f"- 거름망이 없어서 모든 사건을 AI에 보냈다면: 한 번 다 처리하는 데 약 "
        f"{usd(None if avg_call is None else avg_call * n_events)} → 거름망이 약 **{usd(saved)} 아낌** (어림, 아래 계산 방법)",
        f"- 캐시(이미 보낸 지시문·글을 다시 보낼 때 싸게 받는 할인)가 없었다면 {usd(avg_nocache)} → "
        f"캐시가 약 **{usd(None if avg_nocache is None or avg_run is None else avg_nocache - avg_run)} 아낌**",
        "",
        "## 사건별 (실행 여러 번의 평균)",
        "",
        "| 사건 | 종류 | 결정 | AI | 입력 토큰 (그중 캐시) | 출력 토큰 | 도구 호출 | 금액 | AI를 안 부른 이유 |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    by_key = [dict(zip(keyed(p["rows"]), p["rows"])) for p in per_run]
    for k, o in zip(keyed(first), first):
        same = [m[k] for m in by_key if k in m]
        ai_same = [x for x in same if used_ai(x)]
        decisions = sorted({x["decision"] for x in same})
        if ai_same:
            c = [cost(x["ai"]) for x in ai_same]
            row_cost = None if None in c else mean(c)
            ai_mark = "부름" if len(ai_same) == len(same) else f"{len(ai_same)}/{len(same)}번 부름"
            lines.append(
                f"| {o['event_id']} | {o['type']} | {', '.join(decisions)} | {ai_mark} | "
                f"{mean(x['ai']['tokens_in'] for x in ai_same):,.0f} "
                f"({mean(x['ai'].get('tokens_cache_read', 0) for x in ai_same):,.0f}) | "
                f"{mean(x['ai']['tokens_out'] for x in ai_same):,.0f} | "
                f"{mean(len(x['ai'].get('tool_calls', [])) for x in ai_same):g} | {usd(row_cost)} | |")
        else:
            why = sorted({gate_reason(x) for x in same})
            lines.append(f"| {o['event_id']} | {o['type']} | {', '.join(decisions)} | - | 0 | 0 | 0 | $0 | "
                         f"{' / '.join(why)} |")

    reasons: dict[str, float] = {}
    for p in per_run:
        for o in p["gated"]:
            reasons[gate_reason(o)] = reasons.get(gate_reason(o), 0) + 1 / len(per_run)
    lines += [
        "",
        "## 거름망이 AI를 부르지 않은 이유",
        "",
        f"실행 {len(per_run)}번의 평균, AI 없이 끝난 사건 {sum(reasons.values()):g}개:",
        "",
        "| 이유 | 사건 수 |",
        "|---|---|",
    ]
    lines += [f"| {k} | {round(v, 2):g} |" for k, v in sorted(reasons.items(), key=lambda kv: -kv[1])]
    lines += [
        "",
        "AI를 부른 사건에서도 거름망이 후보를 먼저 줄인다 (이미 3번 설명한 개념, 해결된 개념, 지금 목표와 먼 개념은 빼고 넘김). "
        "그만큼 AI가 읽을 교재가 줄지만, 이 몫은 따로 재지 않았다.",
        "",
        "## 실행별",
        "",
        "| 실행 | 사건 | AI 부른 사건 | 입력 토큰 (그중 캐시) | 출력 토큰 | 금액 | 기록 당시 적힌 금액 |",
        "|---|---|---|---|---|---|---|",
    ]
    for p in per_run:
        lines.append(f"| `{p['name']}` | {p['events']} | {p['ai']} | {p['t_in']:,} ({p['t_read']:,}) | "
                     f"{p['t_out']:,} | {usd(p['cost'])} | {usd(p['recorded'])} |")
    lines += [
        "",
        "'기록 당시 적힌 금액'은 캐시 읽기를 입력 가격의 0.1배로 셌던 때의 값이다. "
        "Opus 5.5의 실제 캐시 읽기 가격은 0.05배($0.20)라서 2026-12-10에 고쳤고, 위 '금액'은 고친 가격으로 다시 셈한 값이다.",
    ]

    # 실제 기록 시험
    if real:
        real_ai = [o for r in real for o in load_run(r) if used_ai(o)]
        rc = [cost(o["ai"]) for o in real_ai]
        avg_real = None if None in rc else mean(rc)
        lines += [
            "",
            "## 실제 기록으로 돌렸을 때 (내 컴퓨터 전용 시험)",
            "",
            f"실제 보안 폴더 기록·책 원고로 돌린 시험 {len(real)}번, AI 판단 {len(real_ai)}번 "
            f"(내용은 싣지 않고 숫자만):",
            "",
            f"- AI 판단 한 번에 평균 **{usd(avg_real)} ({krw(avg_real)})**, 입력 토큰 평균 "
            f"{mean(o['ai']['tokens_in'] for o in real_ai):,.0f}",
            f"- 예제보다 비싼 이유: 실제 책 원고 한 장이 예제 교재보다 훨씬 길어 AI가 읽는 양이 많다",
        ]
    else:
        avg_real = None

    # 한 달 어림
    month = lambda per_day, per_call: None if per_call is None else per_day * 30 * per_call  # noqa: E731
    lines += [
        "",
        "## 한 달 쓰면 얼마쯤 (어림)",
        "",
        f"- 예제 일정 그대로라면: 예제는 {span}일 동안의 사건이라 한 달이면 약 "
        f"{usd(None if avg_run is None else avg_run / span * 30, 2)} ({krw(None if avg_run is None else avg_run / span * 30)})",
        "- 아래 표는 하루 AI 판단을 1~2번으로 가정했다. 하루 문제 한도가 1개라, 한도를 쓴 뒤 오는 후보는 AI 없이 묶음으로 미루기 때문이다.",
        "",
        "| 하루 AI 판단 | 예제 교재 기준 | 실제 원고 기준 |",
        "|---|---|---|",
    ]
    for per_day in (1, 2):
        lines.append(f"| {per_day}번 | {usd(month(per_day, avg_call), 2)} ({krw(month(per_day, avg_call))}) | "
                     f"{usd(month(per_day, avg_real), 2)} ({krw(month(per_day, avg_real))}) |")

    # 다른 모델 어림
    others = [m for m in PRICES if m not in models]
    if others and avg_run is not None:
        lines += [
            "",
            "## 같은 일을 다른 모델로 했다면 (가격만 바꾼 어림)",
            "",
            "같은 토큰 수에 다른 모델 가격을 넣었을 뿐이다. 그 모델이 실제로 같은 판단을 내리는지, "
            "토큰을 얼마나 쓰는지는 **돌려 보지 않아 모른다**. 판단 채점을 그 모델로 다시 돌려야 확인된다.",
            "",
            "| 모델 | 예제 한 번 다 처리 | AI 판단 한 번 |",
            "|---|---|---|",
        ]
        for m in others:
            run_m = [safe_sum([reprice(o["ai"], m) for o in p["rows"] if used_ai(o)]) for p in per_run]
            call_m = [reprice(o["ai"], m) for p in per_run for o in p["rows"] if used_ai(o)]
            lines.append(f"| {m} | {usd(None if None in run_m else mean(run_m))} | "
                         f"{usd(None if None in call_m else mean(call_m))} |")

    lines += [
        "",
        "## 계산 방법과 확인 못 한 것",
        "",
        "- 토큰 수는 AI 응답마다 돌아오는 사용량(`usage_metadata`)을 사건별로 더한 값이다 (`log.jsonl` 의 `ai` 칸).",
        "- 금액 = 정가 입력 × 입력 가격 + 캐시 읽기 × 캐시 읽기 가격 + 캐시 쓰기 × 1.25배 + 출력 × 출력 가격.",
        "- '거름망이 아낌'은 AI 없이 끝난 사건 수 × AI 판단 한 번 평균 비용으로 어림했다. "
        "거름망이 없으면 후보가 더 많아 AI가 더 많이 읽었을 테니 실제로는 더 아꼈을 것이다 (재지 않음).",
        "- '캐시가 없었다면'은 모든 입력을 정가로 셈한 값이다.",
        "- 확인 못 함: Anthropic 청구서와 맞춰 보지 않았다 (콘솔의 사용량 화면과 비교하면 확인된다). "
        "Haiku 5.5 캐시 읽기 가격은 찾지 못해 입력의 0.1배로 어림했다.",
        "",
    ]
    return "\n".join(lines)


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("runs", nargs="*", help="예제 실행 폴더 (기본: runs/ 에서 자동으로 고름)")
    ap.add_argument("--no-real", action="store_true", help="실제 기록 시험 숫자를 싣지 않음")
    ap.add_argument("--out", default=str(OUT))
    args = ap.parse_args()

    runs = [Path(r) for r in args.runs] or scenario_runs()
    if not runs:
        print("고를 실행이 없습니다. 먼저 `python replay.py` 로 예제를 AI와 함께 한 번 돌려 주세요.")
        sys.exit(1)
    real = [] if args.no_real else real_runs()
    text = build(runs, real)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8")
    print(text)
    print(f"저장: {out}")


if __name__ == "__main__":
    main()
