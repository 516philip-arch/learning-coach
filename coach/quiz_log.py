"""퀴즈 결과 정리: 들어온 결과가 새 것인지, 중복인지, 정정(고친 결과)인지, 지난 판인지 코드로 가린다. (AI 없음)

퀴즈 하나의 이름은 처음 온 사건 번호다. 정정은 두 가지로 들어온다.
- 같은 사건 번호로 내용을 고쳐 다시 보냄
- 새 사건 번호로 보내고 payload.corrects 에 고칠 사건 번호를 적음
정정이 오면 이력에는 고친 값 하나만 남기고, 고치기 전 값은 장부의 corrected 칸에 따로 둔다.
"""

import hashlib
import json
from dataclasses import dataclass
from datetime import timedelta

from .ledger import MISS, Ledger, event_day, is_later, moment

RESULTS = MISS | {"맞음"}
TWIN_WINDOW = timedelta(minutes=10)  # 번호만 다르고 내용이 같은 퀴즈를 '두 번 저장'으로 보는 시간


@dataclass
class Reading:
    kind: str  # new(새 결과) / duplicate(중복) / stale(지난 판) / correction(정정) / fill(정정에 없던 나머지 문항 채우기)
    quiz: str  # 이 결과가 속한 퀴즈 이름
    why: str = ""


def shape_problem(event) -> str | None:
    """사건의 모양이 깨져 판단할 수 없으면 이유를 돌려준다."""
    if not isinstance(event, dict):
        return "사건이 정해진 모양(이름표가 붙은 칸들)이 아님"
    for key in ("event_id", "type", "at"):
        if not isinstance(event.get(key), str) or not event[key].strip():
            return f"'{key}' 칸이 없거나 비어 있음"
    try:
        moment(event["at"])
    except ValueError:
        return f"시각을 읽을 수 없음: {event['at']!r}"
    if not isinstance(event.get("payload", {}), dict):
        return "'payload' 칸의 모양이 다름"
    if event["type"] == "quiz_result":
        items = event.get("payload", {}).get("items")
        if not isinstance(items, list) or not items:
            return "퀴즈 문항(items)이 없음"
        corrects = event["payload"].get("corrects")
        if corrects is not None and (not isinstance(corrects, str) or not corrects.strip()):
            return "'corrects' 칸에 고칠 사건 번호가 없음"
    return None


def item_problem(item) -> str | None:
    """문항 하나를 믿고 쓸 수 없으면 이유를 돌려준다. (그 문항만 보류하고 나머지는 처리)"""
    if not isinstance(item, dict):
        return "문항의 모양이 다름"
    if item.get("result") not in RESULTS:
        return f"결과를 읽을 수 없음: {item.get('result')!r} (맞음·반·틀림·모름 중 하나여야 함)"
    if not item.get("format"):
        return "문제 형식(객관식·서술)이 비어 있음"
    return None


def _print_of(event: dict) -> str:
    """문항 내용의 지문. 같은 내용이면 같은 값이 나온다 (메모와 보낸 시각은 빼고 본다)."""
    keys = ("no", "concept_id", "concept_name", "format", "result")
    rows = [[i.get(k) for k in keys] if isinstance(i, dict) else repr(i) for i in event["payload"]["items"]]
    return hashlib.sha256(json.dumps(rows, ensure_ascii=False).encode("utf-8")).hexdigest()[:16]


def _known(ledger: Ledger, quiz: str) -> bool:
    return (quiz in ledger.data["quizzes"] or ledger.is_processed(quiz)
            or any(h["quiz"] == quiz for c in ledger.data["concepts"] for h in c["history"])
            or any(o.get("quiz") == quiz for o in ledger.data["other_items"]))


def classify(ledger: Ledger, event: dict) -> Reading:
    """장부를 바꾸지 않고, 들어온 퀴즈 결과가 무엇인지만 정한다."""
    eid, corrects = event["event_id"], event["payload"].get("corrects")
    alias = ledger.data["quiz_alias"]
    quiz = alias.get(corrects or eid, corrects or eid)
    rec = ledger.data["quizzes"].get(quiz)
    mark, at = _print_of(event), moment(event["at"])

    if ledger.is_processed(eid):
        dup = Reading("duplicate", quiz, "이미 처리한 사건 → AI를 부르지 않고 기록만 (장부도 다시 바꾸지 않음)")
        if rec is None or mark == rec["current"]:
            return dup
        resent = [eid, mark] in rec["seen"]
        if resent and (rec["last"] != eid or at <= moment(rec["at"])):
            return dup  # 고치기 전 결과가 한 번 더 온 것
        if at < moment(rec["at"]) or (rec["last"] != eid and at == moment(rec["at"])):
            return Reading("stale", quiz, "더 나중에 고친 결과가 이미 있음 → 지난 판은 기록만")
        return Reading("correction", quiz, "같은 사건 번호로 고친 결과가 옴")

    if corrects:
        if not _known(ledger, quiz):
            return Reading("new", quiz, f"고치기 전 결과({corrects})가 아직 안 옴 → 이 결과를 그대로 씀")
        if rec and at < moment(rec["at"]):
            return Reading("stale", quiz, "더 나중에 고친 결과가 이미 있음 → 지난 판은 기록만")
        if rec and mark == rec["current"]:
            return Reading("duplicate", quiz, "이미 반영한 결과와 같은 정정 → 기록만")
        return Reading("correction", quiz, f"{corrects} 결과를 고친 것")
    if rec:  # 정정이 먼저 오고, 고치기 전 결과가 뒤늦게 도착함
        if missing_items(ledger, quiz, event["payload"]["items"]):
            return Reading("fill", quiz, "고친 결과가 먼저 와 있음 → 거기 없던 문항만 채움")
        return Reading("stale", quiz, "고친 결과가 먼저 와 있음 → 고치기 전 결과는 기록만")
    for name, r in ledger.data["quizzes"].items():
        if (r["chapter"] == event["payload"].get("chapter") and mark in [m for _, m in r["seen"]]
                and abs(at - moment(r["quiz_at"])) <= TWIN_WINDOW):
            return Reading("duplicate", name, f"사건 번호만 다르고 {name}와 같은 퀴즈 결과 → 기록만")
    return Reading("new", quiz)


def remember(ledger: Ledger, event: dict, reading: Reading) -> None:
    """이 사건을 어느 퀴즈의 몇 번째 판으로 보았는지 장부에 남긴다."""
    eid, quiz = event["event_id"], reading.quiz
    if eid != quiz:
        ledger.data["quiz_alias"][eid] = quiz
    rec = ledger.data["quizzes"].get(quiz)
    if reading.kind in ("new", "correction"):
        if rec is None:
            rec = {"quiz_at": event["at"], "chapter": event["payload"].get("chapter"), "seen": []}
            ledger.data["quizzes"][quiz] = rec
        rec.update(at=event["at"], current=_print_of(event), last=eid)
    if rec is not None and [eid, _print_of(event)] not in rec["seen"]:
        rec["seen"].append([eid, _print_of(event)])


def missed_in(ledger: Ledger, quiz: str) -> set[str]:
    return {c["id"] for c in ledger.data["concepts"]
            if any(h["quiz"] == quiz and h["result"] in MISS for h in c["history"])}


def is_late(ledger: Ledger, event: dict, quiz: str) -> bool:
    """이 사건보다 나중 날짜의 다른 퀴즈가 이미 장부에 있는가."""
    return any(h["quiz"] != quiz and h["date"] > event_day(event)
               for c in ledger.data["concepts"] for h in c["history"])


def _pair(ledger: Ledger, quiz: str, items: list[dict]) -> list[tuple[dict | None, dict] | None]:
    """문항마다 이 퀴즈의 예전 기록 (개념, 기록)을 하나씩 짝짓는다. 없으면 None. 한 기록은 한 번만 쓴다.
    확실한 짝부터: 번호와 개념이 같음 → 번호만 같음 → (번호가 없으면) 개념과 결과가 같음 → 개념만 같음."""
    pool = [(c, h) for c in ledger.data["concepts"] for h in c["history"] if h["quiz"] == quiz]
    pool += [(None, o) for o in ledger.data["other_items"] if o.get("quiz") == quiz]

    def who(i):
        return i["concept_id"] if ledger.concept(i.get("concept_id")) else (i.get("concept_name"),)

    def whose(c, h):
        return c["id"] if c else (h.get("concept_name"),)

    def number(i, h):
        return bool(i.get("no")) and i["no"] == h.get("no")

    def unnumbered(i, c, h):
        return not (i.get("no") and h.get("no")) and who(i) == whose(c, h)

    rules = [lambda i, c, h: number(i, h) and who(i) == whose(c, h) and i["result"] == h["result"],
             lambda i, c, h: number(i, h) and who(i) == whose(c, h),
             lambda i, c, h: number(i, h),
             lambda i, c, h: unnumbered(i, c, h) and i["result"] == h["result"] and i["format"] == h["format"],
             unnumbered]
    pairs: list[tuple[dict | None, dict] | None] = [None] * len(items)
    for rule in rules:
        for k, item in enumerate(items):
            if pairs[k] is None:
                at = next((n for n, (c, h) in enumerate(pool) if rule(item, c, h)), None)
                if at is not None:
                    pairs[k] = pool.pop(at)
    return pairs


def missing_items(ledger: Ledger, quiz: str, items: list) -> list[dict]:
    """이 퀴즈의 이력에 아직 없는 문항 (일부 문항만 고친 결과가 먼저 왔을 때, 원래 결과에서 채울 것)."""
    good = [i for i in items if not item_problem(i)]
    return [i for i, old in zip(good, _pair(ledger, quiz, good)) if old is None]


def _unclear(item: dict, old: tuple | None, items: list[dict], ledger: Ledger, quiz: str) -> bool:
    """번호가 없는 같은 개념이 이력에 더 많아, 어느 문항을 고친 것인지 알 수 없는가."""
    if not old or (item.get("no") and old[1].get("no")) or not old[0]:
        return False
    cid = old[0]["id"]
    return (sum(h["quiz"] == quiz for h in old[0]["history"])
            > sum(i.get("concept_id") == cid for i in items))


def correct(ledger: Ledger, event: dict, quiz: str, items: list[dict]) -> tuple[set[str], set[str], list[str]]:
    """고친 문항만 이력에서 바꿔 넣는다. (새로 놓친 개념, 놓치지 않은 것으로 바뀐 개념, 바뀐 점)을 돌려준다."""
    before, changes = missed_in(ledger, quiz), []
    known = [h for c in ledger.data["concepts"] for h in c["history"] if h["quiz"] == quiz]
    known += [o for o in ledger.data["other_items"] if o.get("quiz") == quiz]
    when = {"date": known[0]["date"], "quiz_at": known[0].get("quiz_at")} if known else \
           {"date": event_day(event), "quiz_at": event["at"]}
    pairs = _pair(ledger, quiz, items)
    unclear = [_unclear(item, pair, items, ledger, quiz) for item, pair in zip(items, pairs)]
    for item, pair, skip in zip(items, pairs, unclear):
        concept, old = pair or (None, None)
        cid = item.get("concept_id")
        if skip:
            changes.append(f"{cid}: 문항 번호가 없어 어느 문항을 고친 것인지 알 수 없음 → 그대로 둠 "
                           "(번호를 적거나 문항을 모두 보내면 고침)")
            continue
        if old:
            same = (concept["id"] if concept else None) == (cid if ledger.concept(cid) else None)
            if same and old["result"] == item["result"] and old["format"] == item["format"]:
                continue  # 이 문항은 달라진 것이 없음
            home = concept["history"] if concept else ledger.data["other_items"]
            home[:] = [h for h in home if h is not old]
            if not same or old["result"] != item["result"]:
                was = concept["id"] if concept else old.get("concept_name")
                changes.append(f"{item.get('no', '?')}번: {was} {old['result']} → {cid or item.get('concept_name')} "
                               f"{item['result']}")
            ledger.data["corrected"].append({**old, "concept_id": concept["id"] if concept else None,
                                             "corrected_by": event["event_id"], "corrected_at": event["at"]})
            if not same and concept:  # 다른 개념의 문항이었음 → 그 문항에 붙인 '헷갈림' 신호도 다시 붙이게 뗀다
                for s in ledger.data["signals"]:
                    if (s.get("concept_id") == concept["id"] and s["date"] == when["date"]
                            and s.get("attached_by") == f"그날 퀴즈 {item.get('no')}번 답"):
                        s["concept_id"] = None
        else:
            changes.append(f"{item.get('no', '?')}번: 새로 더함 {cid or item.get('concept_name')} {item['result']}")
        ledger.add_quiz_item(event, item, quiz=quiz, when=when, reset=cid not in before)
    after = missed_in(ledger, quiz)
    for cid in before - after:
        _undo_miss(ledger, cid, quiz, when)
    return after - before, before - after, changes


def _undo_miss(ledger: Ledger, cid: str, quiz: str, when: dict) -> None:
    """놓친 줄 알고 바꿔 둔 것(알림 횟수 다시 세기, 묶음에 넣기)을 되돌린다."""
    c = ledger.concept(cid)
    if c.get("mentions_reset_by") == quiz:
        c["mentions"] += c.pop("mentions_before_reset")
        del c["mentions_reset_by"]
    entry = next((b for b in ledger.data["bundle"] if b["concept_id"] == cid), None)
    if entry and entry.get("quiz") == quiz:
        # 그 뒤 다른 퀴즈에서 또 놓쳤으면 미뤄 둔 까닭이 남아 있다
        later = [h for h in c["history"] if h["result"] in MISS and is_later(h, when)]
        if later:
            entry["quiz"] = later[0]["quiz"]
        else:
            ledger.remove_from_bundle(cid)


def evidence(ledger: Ledger, cid: str, quiz: str | None) -> list[str]:
    """이 개념의 카드를 지금 낸다면 그 근거가 되는 퀴즈들: 방금 온 퀴즈, 묶음에 넣게 한 퀴즈와 그 뒤에 또 놓친 퀴즈."""
    out = [quiz] if quiz else []
    misses = [h for h in ledger.concept(cid)["history"] if h["result"] in MISS]
    entry = next((b for b in ledger.data["bundle"] if b["concept_id"] == cid), {})
    first = next((h for h in misses if h["quiz"] == entry.get("quiz")), None)
    if first:
        out += [h["quiz"] for h in misses if h is first or is_later(h, first)]
    return list(dict.fromkeys(out))


def cards_without_ground(ledger: Ledger, quiz: str, cids: set[str]) -> list[dict]:
    """이 퀴즈가 고쳐져서 근거가 모두 사라진 카드."""
    return [c for c in ledger.data["cards"]
            if c["concept_id"] in cids and quiz in c["quizzes"] and not c.get("retired")
            and not any(c["concept_id"] in missed_in(ledger, q) for q in c["quizzes"])]
