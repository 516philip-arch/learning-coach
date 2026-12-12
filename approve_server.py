"""코치 승인함: 복습 카드를 풀고, 코치가 진행표를 고치기 전에 묻는 것에 답하는 작은 화면.

실행: 바탕 화면의 '코치 승인함'을 두 번 누르거나  python approve_server.py
내 컴퓨터(127.0.0.1)에서만 열리고, 바깥에서는 들어올 수 없다.
"""

import argparse
import hashlib
import html
import http.client
import json
import re
import secrets
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from coach import answers, desk, picture, study_table  # noqa: E402
from coach.approvals import decide, finish_abandoned, requests  # noqa: E402
from coach.card import korean_day  # noqa: E402
from coach.env import load_env  # noqa: E402
from coach.ledger import MISS  # noqa: E402
from coach.pipeline import START_FILE  # noqa: E402

PORT = 8765
HEALTH = "learning-coach-approvals"
VERDICT_LABEL = {"approve": "승인", "edit": "고쳐서 승인", "reject": "거절"}


def esc(x) -> str:
    return html.escape("" if x is None else str(x))


def nice_day(day: str | None) -> str:
    try:
        d = datetime.fromisoformat(day)
        return f"{d.month}월 {d.day}일"
    except (TypeError, ValueError):
        return esc(day)


# 판단 이유 끝에 붙는 '읽은 자료에 지시가 없었다'는 한 문장 — 이유 글과 떼어 따로 보인다
NO_INJECTION = re.compile(r"\s*읽은 자료[^.]*?지시[^.]*?없었(?:습니다|어요|다)\.?\s*$")


def split_reason(reason: str | None) -> tuple[str, bool]:
    """(이유 글, 지시 점검 문장이 있었는지)."""
    text = reason or ""
    m = NO_INJECTION.search(text)
    if not m or any(w in m.group() for w in ("있었", "있지만", "따르지", "무시")):  # 지시를 봤다는 말이면 숨기지 않는다
        return text, False
    return text[:m.start()].rstrip(), True


def after_label(before: str | None, after: str | None) -> str:
    """'설명함 (2026-11-18, 코치)' → '설명함 · 11/18 코치가 다시 설명' — 이미 같은 상태일 때도 무엇이 바뀌는지 보이게."""
    m = re.fullmatch(r"(.+?) \((\d{4})-(\d{2})-(\d{2}), 코치\)", after or "")
    if not m:
        return after or ""
    status, _, month, day = m.groups()
    again = "다시 " if (before or "").strip() == status else ""
    if status == "스스로 답함":
        return f"{status} · {int(month)}/{int(day)} 확인"
    return f"{status} · {int(month)}/{int(day)} 코치가 {again}설명"


def collect(runs_dir: Path) -> tuple[list[dict], list[dict]]:
    """(기다리는 것, 처리한 것) — 최근 실행부터."""
    waiting, done = [], []
    if runs_dir.is_dir():
        for run in sorted((p for p in runs_dir.iterdir() if p.is_dir()), reverse=True):
            try:
                finish_abandoned(run)  # 코치가 도중에 꺼졌으면 그사이 내린 결정을 대신 반영
            except (TimeoutError, OSError, ValueError):
                pass
            for req in requests(run):
                req["_run_dir"] = run
                (done if req["_decision"] else waiting).append(req)
    done.sort(key=lambda r: r["_decision"]["decided_at"], reverse=True)
    return waiting, done[:10]


# ---------------------------------------------------------------- 화면
CSS = """
:root { --ink:#1f2328; --muted:#5b6470; --line:#d8dde3; --bg:#f6f7f9; --card:#fff;
        --accent:#1f6f5c; --accent-ink:#fff; --warn:#9a3b1f; --soft:#eef5f2; }
* { box-sizing:border-box; }
body { margin:0; background:var(--bg); color:var(--ink);
       font:16px/1.6 "Pretendard","Malgun Gothic","Apple SD Gothic Neo","Noto Sans KR",system-ui,sans-serif;
       word-break:keep-all; overflow-wrap:anywhere; }
main { max-width:760px; margin:0 auto; padding:32px 20px 64px; }
h1 { font-size:26px; margin:0 0 4px; }
.lead { color:var(--muted); margin:0 0 24px; }
h2 { font-size:18px; margin:32px 0 12px; }
.flash { background:var(--soft); border:1px solid #b9d8cc; padding:12px 16px; border-radius:8px; margin-bottom:16px; }
.flash.err { background:#fbeee9; border-color:#e6b9a8; }
.newbar { display:none; background:#fff8e1; border:1px solid #ecd58a; padding:10px 16px; border-radius:8px; margin-bottom:16px; }
.newbar a { color:inherit; font-weight:600; }
.item { background:var(--card); border:1px solid var(--line); border-radius:12px; padding:20px 22px; margin-bottom:16px; }
.meta { color:var(--muted); font-size:13px; margin:0; }
.check { color:var(--muted); font-size:13px; margin:-4px 0 12px; }
.check::before { content:"✓ "; color:var(--accent); font-weight:700; }
.item h3 { font-size:20px; margin:4px 0 12px; text-wrap:balance; }
.change { display:flex; align-items:center; gap:10px; flex-wrap:wrap; background:var(--bg);
          border-radius:8px; padding:12px 14px; margin:0 0 14px; }
.change .label { color:var(--muted); font-size:14px; width:100%; }
.pill { padding:2px 10px; border-radius:999px; border:1px solid var(--line); background:#fff; }
.pill.after { border-color:var(--accent); color:var(--accent); font-weight:600; }
.why { margin:0 0 12px; }
.why b { display:block; font-size:14px; color:var(--muted); font-weight:600; }
details.card { border-top:1px solid var(--line); padding-top:10px; margin:12px 0 4px; }
details.card summary { cursor:pointer; color:var(--accent); font-weight:600; }
.study svg, details.card svg { display:block; width:100%; height:auto; margin:12px 0; }
p, li { text-wrap:pretty; }
ol.cuts { padding-left:24px; } ol.cuts li { margin:6px 0; }
.study h4 { scroll-margin-top:16px; font-size:17px; margin:24px 0 8px; }
.study .q { font-weight:600; margin:0 0 12px; }
.study details { margin:14px 0; } .study summary { cursor:pointer; color:var(--accent); font-weight:600; }
.pick { display:flex; gap:10px; align-items:flex-start; border:1px solid var(--line); border-radius:8px; padding:10px 14px; margin:0 0 8px; cursor:pointer; }
.pick:has(input:checked) { border-color:var(--accent); background:var(--soft); }
.pick input { margin:5px 0 0; accent-color:var(--accent); flex:none; }
textarea { font:inherit; width:100%; min-height:110px; padding:10px 12px; border:1px solid var(--line); border-radius:8px; resize:vertical; }
.result { border-radius:8px; padding:14px 16px; margin:16px 0; background:var(--soft); border:1px solid #b9d8cc; }
.result.miss { background:#fff8e1; border-color:#ecd58a; }
.result p { margin:6px 0 0; } .result b.big { font-size:18px; }
.busy { background:var(--soft); border:1px solid #b9d8cc; border-radius:8px; padding:14px 16px; margin-top:16px; }
.others { list-style:none; padding:0; margin:0; } .others li { padding:8px 0; border-bottom:1px solid var(--line); }
.others .state { color:var(--muted); font-size:14px; margin-left:8px; }
blockquote { margin:10px 0; padding:6px 14px; border-left:3px solid var(--line); color:var(--muted); }
.actions { display:flex; gap:10px; flex-wrap:wrap; align-items:flex-start; margin-top:16px; }
.actions form { margin:0; }
button { font:inherit; font-size:15px; border-radius:8px; padding:9px 18px; cursor:pointer;
         border:1px solid var(--line); background:#fff; color:var(--ink); }
button.primary { background:var(--accent); border-color:var(--accent); color:var(--accent-ink); font-weight:600; }
button.danger { border-color:var(--warn); color:var(--warn); }
button[aria-expanded=true] { background:var(--bg); border-color:var(--muted); }
.panel { margin-top:12px; padding:14px; background:var(--bg); border-radius:8px; }
.panel[hidden] { display:none; }
.panel form { display:flex; flex-direction:column; gap:8px; }
.panel label { font-size:14px; color:var(--muted); }
.panel .row { display:flex; gap:8px; }
input[type=text] { font:inherit; padding:8px 10px; border:1px solid var(--line); border-radius:8px; width:100%; }
.note { color:var(--muted); font-size:13px; margin:12px 0 0; }
.empty { background:var(--card); border:1px dashed var(--line); border-radius:12px; padding:22px; color:var(--muted); }
table { width:100%; border-collapse:collapse; background:var(--card); border:1px solid var(--line); border-radius:12px; overflow:hidden; }
th, td { text-align:left; padding:10px 12px; border-bottom:1px solid var(--line); font-size:14px; vertical-align:top; }
th { color:var(--muted); font-weight:600; background:var(--bg); }
th, td:nth-child(1), td:nth-child(3) { white-space:nowrap; }
td:nth-child(2) { min-width:8em; }
tr:last-child td { border-bottom:none; }
"""

POLL_JS = """
// 고쳐서 승인·거절: 누른 칸 하나만 아래에 연다
document.querySelectorAll('[data-panel]').forEach(btn => btn.addEventListener('click', () => {
  const item = btn.closest('.item');
  const target = document.getElementById(btn.getAttribute('aria-controls'));
  const open = target.hidden;
  item.querySelectorAll('[data-panel]').forEach(b => {
    b.setAttribute('aria-expanded', 'false');
    document.getElementById(b.getAttribute('aria-controls')).hidden = true;
  });
  if (open) { target.hidden = false; btn.setAttribute('aria-expanded', 'true'); target.querySelector('input[type=text]').focus(); }
}));
const shown = %d, busy = %s;
setInterval(async () => {
  try {
    const r = await fetch('/count'); const now = await r.json();
    if (busy && !now.busy) { location.href = now.to; return; }
    if (!busy && now.waiting !== shown) document.getElementById('newbar').style.display = 'block';
  } catch (e) {}
}, busy ? 2000 : 5000);
// 한 번 누르면 잠근다 (두 번 눌러 같은 답이 두 번 가지 않게)
document.querySelectorAll('.study form').forEach(f => f.addEventListener('submit', () =>
  setTimeout(() => document.querySelectorAll('.study button').forEach(b => b.disabled = true))));
"""


def render_explanation(req: dict) -> str:
    """카드의 설명 부분: 세 컷 그림(있으면) → 컷마다 붙은 글 → 이름을 알려 주는 말."""
    scenes = req.get("scenes") or []
    drawn = picture.draw(scenes) if scenes and not picture.problems(scenes) else ""
    cuts = "".join(f"<li>{esc(s.get('caption'))}</li>" for s in scenes)
    return drawn + (f'<ol class="cuts">{cuts}</ol>' if cuts else "") + f'<p>{esc(req.get("explanation"))}</p>'


RESULT_WORDS = {"맞음": "맞았어요", "반": "반은 맞았어요", "틀림": "아쉽게 틀렸어요", "모름": "괜찮아요, 같이 다시 봐요"}


def render_result(q: dict) -> str:
    """채점 결과와 정답. 답한 뒤에만 보인다."""
    a = q["_answer"]
    miss = a["result"] in MISS
    lines = [f'<b class="big">{RESULT_WORDS[a["result"]]}</b>', f'<p>내 답: {esc(a["said"])}</p>']
    lines += [f"<p>{esc(a[k])}</p>" for k in ("good", "missing") if a.get(k)]
    if miss or not q["choices"]:
        lines.append(f'<p><b>{"정답" if q["choices"] else "모범 답"}:</b> {esc(q["answer"])}</p>')
    if not miss:
        if q["kind"] == answers.RECHECK:
            lines.append("<p>설명 없이도 떠올렸어요. 진행표에 '스스로 답함'으로 적을지 아래에서 골라 주세요.</p>")
        elif q["_recheck_on"]:
            lines.append(f'<p>{korean_day(q["_recheck_on"])}부터, 공부를 시작할 때 설명 없이 한 번 더 물어볼게요.</p>')
    elif q["_next"] == "skip":
        lines.append("<p>다음 공부를 시작할 때 다른 방식으로 다시 볼게요.</p>")
    return f'<div class="result{" miss" if miss else ""}" role="status">{"".join(lines)}</div>'


def render_study(q: dict, run: str, token: str, busy: bool, draft: str = "") -> str:
    """복습 카드 한 장: 설명 → 문제 → 답 적기 → 채점과 다음에 할 것. 다시 확인 카드는 문제가 먼저다."""
    hidden = (f'<input type="hidden" name="token" value="{esc(token)}"><input type="hidden" name="run" value="{esc(run)}">'
              f'<input type="hidden" name="card" value="{esc(q["card"])}">')
    again, done = q["kind"] == answers.RECHECK, q["_answer"]
    quote = f'<blockquote>{esc((q.get("quote") or "").replace("**", ""))}<br><small>교재 {esc(q["quote_file"])}</small></blockquote>'
    explain = render_explanation(q) + quote
    if again:
        head, why = "다시 확인", f'{korean_day(q["solved_on"])}에 맞힌 내용이에요. 설명 없이 먼저 풀어 보세요.'
        explain = f'<details><summary>설명 보기</summary><h4>{esc(q["title"])}</h4>{explain}</details>' if done else ""
    else:
        head, why = q["title"] or q["concept_name"], f"'{q['asked']}'를 골라서 새로 썼어요." if q["asked"] else q["why"]
    if done:
        answer = render_result(q)
    else:
        field = "".join(f'<label class="pick"><input type="radio" name="choice" value="{n}" required><span>{esc(c)}</span></label>'
                        for n, c in enumerate(q["choices"], 1)) or (
            '<textarea name="text" aria-label="내 답" placeholder="짧게 내 말로 적어도 돼요" maxlength="2000" required>' + esc(draft) + "</textarea>")
        answer = (f'<form method="post" action="/answer">{hidden}{field}<div class="actions">'
                  '<button class="primary" type="submit">답 내기</button>'
                  '<button type="submit" name="unknown" value="1" formnovalidate>모르겠어요</button></div></form>')
    after = ""
    if not q["_next"] and (done["result"] in MISS if done else not again):
        # 맞혔으면 더 할 것이 없다. 답하기 전에도 설명이 어려우면 바로 부탁할 수 있다 (넘어가기는 답한 뒤에만)
        picks = [(k, v) for k, v in answers.NEXT.items() if done or k != "skip"]
        after = (f'<h4>{"다음에 할 것" if done else "설명이 잘 안 와닿나요?"}</h4><form method="post" action="/next">{hidden}<div class="actions">'
                 + "".join(f'<button type="submit" name="want" value="{k}">{v}</button>' for k, v in picks) + "</div></form>")
    if busy:
        after = '<div class="busy" role="status">코치가 교재를 읽고 쓰는 중이에요. 1분쯤 걸리고, 끝나면 화면이 저절로 바뀌어요.</div>'
        answer = answer if done else ""
    question = f'<h4 id="answer">문제</h4><p class="q">{esc(q["question"])}</p>'
    body = question + answer + explain if again else explain + question + answer
    return (f'<article class="item study"><p class="meta">{esc(why)}</p><h3>{esc(head)}</h3>{body}{after}</article>')


def render_cards(runs_dir: Path, token: str, pick: str, busy: bool, drafts: dict) -> str:
    """오늘의 카드: 가장 최근 실행의 마지막 카드 한 장과, 그 밖의 카드 목록."""
    run = desk.latest_run(runs_dir)
    cards = desk.cards(run) if run else []
    if not cards:
        return ""
    now = next((q for q in cards if q["card"] == pick), cards[0])
    rows = "".join(
        f'<li><a href="/?card={urllib.parse.quote(q["card"])}">{esc("다시 확인: " if q["kind"] == answers.RECHECK else "")}'
        f'{esc(q["concept_name"] if q["kind"] == answers.RECHECK else q["title"] or q["concept_name"])}</a>'
        f'<span class="state">{esc(q["_answer"]["result"] if q["_answer"] else "아직 안 풀었어요")}</span></li>'
        for q in cards if q is not now)
    others = f'<details><summary>다른 카드 {len(cards) - 1}장</summary><ul class="others">{rows}</ul></details>' if rows else ""
    return f"<h2>복습 카드</h2>{render_study(now, run.name, token, busy, drafts.get(now['card'], ''))}{others}"


def render_item(req: dict, token: str) -> str:
    hidden = (f'<input type="hidden" name="token" value="{esc(token)}">'
              f'<input type="hidden" name="run" value="{esc(req["_run_dir"].name)}">'
              f'<input type="hidden" name="id" value="{esc(req["id"])}">')
    rid = esc(req["id"])
    choices = "".join(f"<li>{esc(c)}</li>" for c in req.get("choices") or [])
    quote = (f'<blockquote>{esc((req.get("quote") or "").replace("**", ""))}<br><small>— 교재 {esc(req.get("quote_file"))}</small></blockquote>'
             if req.get("quote") else "")
    card = f"""
      <details class="card"><summary>어떤 문제였는지 보기</summary>
        <p>{esc(req.get("question"))}</p><p><b>내 답:</b> {esc(req["said"])}</p></details>""" if "said" in req else f"""
      <details class="card"><summary>코치가 낸 복습 카드 보기</summary>
        <p><b>설명 방식:</b> {esc(req.get("style"))}</p>
        {f"<p><b>{esc(req['title'])}</b></p>" if req.get("title") else ""}
        {render_explanation(req)}
        {quote}
        <p><b>문제 ({esc(req.get("format"))}):</b> {esc(req.get("question"))}</p>
        {f"<ol>{choices}</ol>" if choices else ""}
      </details>"""
    reason, checked = split_reason(req.get("reason"))
    check = '<p class="check">읽은 자료에 코치에게 몰래 시키는 글은 없었어요</p>' if checked else ""
    return f"""
    <article class="item">
      <p class="meta">{nice_day(req.get("day"))} 공부{"" if "said" in req else " · 사건 " + esc(req["event_id"])}</p>
      <h3>{esc(req["concept_id"])} {esc(req.get("concept_name"))}</h3>
      <div class="change">
        <span class="label">진행표에 이렇게 적을까요?</span>
        <span class="pill">{esc(req.get("before"))}</span><span aria-hidden="true">→</span>
        <span class="pill after">{esc(after_label(req.get("before"), req.get("after")))}</span>
      </div>
      <p class="why"><b>{"이렇게 적으려는 이유" if "said" in req else "코치가 이 개념을 고른 이유"}</b>{esc(reason)}</p>
      {check}
      {card}
      <div class="actions">
        <form method="post" action="/decide">{hidden}<input type="hidden" name="verdict" value="approve">
          <button class="primary" type="submit">승인</button></form>
        <button type="button" aria-expanded="false" aria-controls="e-{rid}" data-panel>고쳐서 승인</button>
        <button type="button" aria-expanded="false" aria-controls="x-{rid}" data-panel>거절</button>
      </div>
      <div class="panel" id="e-{rid}" hidden>
        <form method="post" action="/decide">{hidden}<input type="hidden" name="verdict" value="edit">
          <label for="t-{rid}">진행표에 쓸 말</label>
          <input type="text" id="t-{rid}" name="text" value="{esc(req.get("after"))}" required>
          <div class="row"><button class="primary" type="submit">이 말로 쓰기</button></div>
        </form></div>
      <div class="panel" id="x-{rid}" hidden>
        <form method="post" action="/decide">{hidden}<input type="hidden" name="verdict" value="reject">
          <label for="r-{rid}">이유 (안 적어도 돼요)</label>
          <input type="text" id="r-{rid}" name="reason" placeholder="예: {"아직 자신이 없어요" if "said" in req else "서술 문제를 아직 안 풀었어요"}">
          <div class="row"><button class="danger" type="submit">거절하기</button></div>
        </form></div>
      <p class="note">답하지 않으면 진행표에 쓰지 않아요. 고른 것은 기록에 남아요.</p>
    </article>"""


def render_page(runs_dir: Path, token: str, flash: str = "", error: bool = False, pick: str = "", busy: bool = False, drafts: dict | None = None) -> str:
    waiting, done = collect(runs_dir)
    items = "".join(render_item(r, token) for r in waiting) or (
        '<div class="empty">지금 기다리는 승인이 없어요. 코치가 물을 것이 생기면 여기에 나타나요.</div>')
    rows = "".join(
        f"<tr><td>{nice_day(r.get('day'))}</td><td>{esc(r['concept_id'])} {esc(r.get('concept_name'))}</td>"
        f"<td>{VERDICT_LABEL[r['_decision']['decision']]}</td>"
        f"<td>{esc(r['_decision'].get('table') or r['_decision'].get('applied_note') or '코치가 지금 하는 일을 마치면 반영돼요')}</td></tr>"
        for r in done)
    history = (f"<h2>최근에 고른 것</h2><table><thead><tr><th>공부한 날</th><th>개념</th><th>고른 것</th>"
               f"<th>결과</th></tr></thead><tbody>{rows}</tbody></table>") if done else ""
    flash_html = f'<div class="flash{" err" if error else ""}" role="status">{esc(flash)}</div>' if flash else ""
    return f"""<!DOCTYPE html>
<html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>코치 승인함</title><style>{CSS}</style></head>
<body><main>
  <h1>코치 승인함</h1>
  <p class="lead">복습 카드를 풀고, 코치가 내 진행표를 고쳐도 되는지 여기서 골라요.</p>
  {flash_html}
  <div class="newbar" id="newbar">새 요청이 왔어요. <a href="/">새로 보기</a></div>
  {render_cards(runs_dir, token, pick, busy, drafts or {})}
  <h2>기다리는 승인 ({len(waiting)})</h2>
  {items}
  {history}
</main><script>{POLL_JS % (len(waiting), json.dumps(busy))}</script></body></html>"""


# ---------------------------------------------------------------- 서버
def make_handler(runs_dir: Path, token: str, port: int):
    working, notice = threading.Event(), []  # AI가 뒤에서 쓰는 중인가 / 끝나고 보여 줄 말 (글, 오류인가)
    one_at_a_time = threading.Lock()
    done_at = ["/"]  # 뒤에서 하던 일이 끝나면 보여 줄 곳
    drafts: dict[str, str] = {}  # 채점에 실패하면 다시 쓰지 않게, 낸 글을 카드별로 잠깐 들고 있는다

    def send(run_dir: Path, kind: str, card: str, payload: dict) -> str:
        out = desk.send(run_dir, kind, card, payload)
        study_table.push(run_dir)  # 코치가 일하는 사이에 승인해 둔 말이 있으면 실제 진행표에 쓴다
        if kind == "card_next" and payload["want"] != "skip" and not out.get("card"):
            why = ("오늘 더 만들 수 있는 카드를 다 썼어요." if out.get("capped") else
                   "새 카드가 검사를 통과하지 못해 내지 않았어요." if out.get("verify_failed") else "코치가 이번에는 새 카드를 쓰지 않았어요.")
            return why + " 다음 공부를 시작할 때 다시 볼게요."
        return ""

    def in_background(run_dir: Path, kind: str, card: str, payload: dict) -> None:
        # 때를 붙여 주소가 늘 달라지게 한다 (주소가 같으면 브라우저가 새로 읽지 않는다)
        here = "/?" + urllib.parse.urlencode({"card": card, "t": time.time_ns()})
        try:
            msg = send(run_dir, kind, card, payload)
            if msg:
                notice.append((msg, False))
            done_at[0] = f"{here}#answer" if kind == "card_answer" else here if msg else "/"  # 새 카드는 맨 위에 나온다
            drafts.pop(card, None)
        except Exception as e:  # noqa: BLE001  뒤에서 난 오류도 화면에 알린다
            done_at[0] = here
            notice.append((str(e) if isinstance(e, ValueError) else f"처리하지 못했어요: {type(e).__name__}", True))
        finally:
            working.clear()

    allowed_hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):  # 창을 조용히
            pass

        def _send(self, code: int, body: str, ctype: str = "text/html; charset=utf-8") -> None:
            data = body.encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        def _host_ok(self) -> bool:
            # 다른 사이트가 이름을 바꿔 이 화면에 들어오는 것(DNS rebinding)을 막는다
            return self.headers.get("Host", "") in allowed_hosts

        def do_GET(self):
            if not self._host_ok():
                return self._send(403, "forbidden", "text/plain; charset=utf-8")
            url = urllib.parse.urlparse(self.path)
            if url.path == "/health":
                return self._send(200, health_of(runs_dir), "text/plain; charset=utf-8")
            if url.path == "/count":
                waiting, _ = collect(runs_dir)
                return self._send(200, json.dumps({"waiting": len(waiting), "busy": working.is_set(), "to": done_at[0]}), "application/json")
            if url.path != "/":
                return self._send(404, "없는 페이지", "text/plain; charset=utf-8")
            q = urllib.parse.parse_qs(url.query)
            msg, err = q.get("msg", [""])[0], "err" in q
            if notice and not working.is_set():
                msg, err = notice.pop(0)
            self._send(200, render_page(runs_dir, token, msg, err, q.get("card", [""])[0], working.is_set(), drafts))

        def do_POST(self):
            if not self._host_ok() or self.path not in ("/decide", "/answer", "/next"):
                return self._send(403, "forbidden", "text/plain; charset=utf-8")
            try:
                length = max(0, min(int(self.headers.get("Content-Length") or 0), 40_000))
            except ValueError:
                return self._send(400, "bad request", "text/plain; charset=utf-8")
            form = urllib.parse.parse_qs(self.rfile.read(length).decode("utf-8", errors="replace"))
            get = lambda k: form.get(k, [""])[0]  # noqa: E731
            # 이 화면이 직접 넣어 둔 표가 있어야만 받는다 (다른 사이트가 몰래 보내는 것을 막음)
            if not secrets.compare_digest(get("token"), token):
                return self._send(403, "forbidden", "text/plain; charset=utf-8")
            run_dir = (runs_dir / get("run")).resolve()
            try:
                if run_dir.parent != runs_dir.resolve() or not run_dir.is_dir():
                    raise ValueError("없는 실행 폴더")
                if self.path != "/decide":
                    return self._study(run_dir, get)
                note = decide(run_dir, get("id"), get("verdict"), get("reason"), get("text"))
                wrote = study_table.push(run_dir).get(get("id"))  # 실제 진행표에 이어진 실행이면 거기에도 쓴다
                label = VERDICT_LABEL[get("verdict")]
                msg = wrote or (note if note.startswith(("거절", "진행표")) else f"{label} — {note}")
                err = bool(wrote) and not study_table.wrote_it(wrote)
            except (ValueError, TimeoutError) as e:
                msg, err = f"처리하지 못했어요: {e}", True
            self._go(msg=msg, **({"err": "1"} if err else {}))

        def _go(self, at: str = "", **query) -> None:
            self.send_response(303)
            self.send_header("Location", f"/?{urllib.parse.urlencode(query)}{'#' + at if at else ''}")
            self.end_headers()

        def _study(self, run_dir: Path, get) -> None:
            """카드 답과 고른 것. 코드로 끝나는 일은 바로, AI가 읽고 쓰는 일은 뒤에서 한다."""
            card = get("card")
            if self.path == "/next":
                kind, payload = "card_next", {"want": get("want")}
            elif get("unknown"):
                kind, payload = "card_answer", {"unknown": True}
            else:
                kind, payload = "card_answer", ({"choice": int(get("choice"))} if get("choice").isdecimal() else {"text": get("text")})
            with one_at_a_time:
                if working.is_set():
                    raise ValueError("코치가 지금 쓰는 중이에요. 끝나면 다시 눌러 주세요")
                if desk.needs_ai(run_dir, kind, card, payload):
                    working.set()
                    if payload.get("text"):
                        drafts[card] = payload["text"][:2000]
                    threading.Thread(target=in_background, args=(run_dir, kind, card, payload), daemon=True).start()
                    msg = ""
                else:
                    msg = send(run_dir, kind, card, payload)
            # 알릴 말이 있으면 맨 위에, 없으면 채점 결과가 보이는 자리로
            self._go(card=card, **({"msg": msg} if msg else {"at": "answer"}))

    return Handler


def health_of(runs_dir: Path) -> str:
    """어느 폴더를 보여 주는 승인함인지 알 수 있는 이름표 (폴더 경로는 드러내지 않는다)."""
    return f"{HEALTH} {hashlib.sha256(str(runs_dir.resolve()).encode('utf-8')).hexdigest()[:12]}"


def running(port: int, runs_dir: Path) -> str | None:
    """이 자리에 켜진 승인함: same(같은 폴더) / other(다른 폴더의 승인함이나 다른 프로그램) / None(비어 있음)."""
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=1) as r:
            return "same" if r.read().decode("utf-8", errors="replace") == health_of(runs_dir) else "other"
    except (urllib.error.HTTPError, http.client.HTTPException):  # 승인함이 아닌 다른 프로그램
        return "other"
    except OSError:
        return None


def default_runs() -> Path:
    """내 실제 기록으로 시작한 적이 있으면 그것을, 아니면 예제를 다시 튼 결과를 보여 준다."""
    mine = ROOT / "study" / "mine"
    return mine if (mine / "run" / START_FILE).exists() else ROOT / "runs"


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs", default=str(default_runs()), help="코치 실행 결과가 모이는 폴더")
    ap.add_argument("--port", type=int, default=PORT)
    ap.add_argument("--no-browser", action="store_true", help="브라우저를 자동으로 열지 않기")
    args = ap.parse_args()
    load_env()  # 서술 답을 채점하거나 새 카드를 쓸 때 AI 키가 필요하다
    url = f"http://127.0.0.1:{args.port}/"

    state = running(args.port, Path(args.runs))
    if state == "other":
        print(f"다른 기록을 보여 주는 승인함이 {args.port}번 자리에 켜져 있어요. 그 창을 닫고 다시 열어 주세요.")
        raise SystemExit(1)
    if state == "same":
        print("코치 승인함이 이미 켜져 있어요. 브라우저에서 엽니다.")
        if not args.no_browser:
            webbrowser.open(url)
        return

    server = ThreadingHTTPServer(("127.0.0.1", args.port),
                                 make_handler(Path(args.runs), secrets.token_urlsafe(24), args.port))
    print(f"코치 승인함이 켜졌어요: {url}")
    print("이 창을 닫으면 승인함도 꺼져요. (승인한 내용은 그대로 남아요)")
    if not args.no_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
