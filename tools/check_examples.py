"""examples/ 가공 사본이 서로 맞물리는지, 실제 개인 정보가 섞이지 않았는지 점검한다.

실행: python tools/check_examples.py
개인 정보 점검 단어는 저장소에 올리지 않는 local_config.json 의 "private_words" 에서 읽는다.
"""
import json
import re
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EX = ROOT / "examples"
STATUSES = {"모름", "설명함", "스스로 답함", "끝"}
RESULTS = {"맞음", "반", "틀림", "모름"}
FORMATS = {"객관식", "서술"}
EVENT_TYPES = {"quiz_result", "study_start", "scheduled_tick", "chat_update", "profile_update",
               "card_answer", "card_next"}

problems = []


def bad(msg):
    problems.append(msg)


def load(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception as e:  # noqa: BLE001
        bad(f"JSON을 읽지 못함: {path.relative_to(ROOT)} ({e})")
        return None


def check_date(value, where):
    try:
        datetime.fromisoformat(value)
    except Exception:  # noqa: BLE001
        bad(f"날짜 형식이 이상함: {where} = {value!r}")


profile = load(EX / "profile.json")
ledger = load(EX / "ledger.json")
scenario = load(EX / "scenario" / "scenario.json")
expected = load(EX / "scenario" / "expected.json")

concept_ids = set()
if ledger:
    for c in ledger["concepts"]:
        cid = c["id"]
        if cid in concept_ids:
            bad(f"장부: 개념 번호가 겹침 {cid}")
        concept_ids.add(cid)
        if c["status"] not in STATUSES:
            bad(f"장부 {cid}: 상태 값이 이상함 {c['status']!r}")
        if not 0 <= c["mentions"] <= profile["limits"]["max_mentions_per_concept"]:
            bad(f"장부 {cid}: 알림 횟수가 한도를 넘음 {c['mentions']}")
        for h in c["history"]:
            check_date(h["date"], f"장부 {cid} 이력")
            if h["format"] not in FORMATS:
                bad(f"장부 {cid}: 문제 형식이 이상함 {h['format']!r}")
            if h["result"] not in RESULTS:
                bad(f"장부 {cid}: 결과 값이 이상함 {h['result']!r}")
        for e in c["explanations"]:
            check_date(e["date"], f"장부 {cid} 설명")
        for tag in c["goal_tags"]:
            if tag not in profile["goal"]["options"]:
                bad(f"장부 {cid}: 프로필에 없는 목표 {tag!r}")
        if c["textbook"]:
            tb = EX / c["textbook"]
            if not tb.exists():
                bad(f"장부 {cid}: 교재 파일 없음 {c['textbook']}")
            else:
                text = tb.read_text(encoding="utf-8")
                if "가공 교재" not in text:
                    bad(f"교재 {tb.name}: '가공 교재' 표시 없음")
                if "## 핵심 문장" not in text:
                    bad(f"교재 {tb.name}: '핵심 문장' 절 없음")

event_ids = []
if scenario:
    last_at = None
    for rel in scenario["events"]:
        ev = load(EX / "scenario" / rel)
        if ev is None:
            continue
        event_ids.append(ev["event_id"])
        if ev["type"] not in EVENT_TYPES:
            bad(f"사건 {rel}: 종류가 이상함 {ev['type']!r}")
        check_date(ev["at"], f"사건 {rel}")
        at = datetime.fromisoformat(ev["at"])
        if last_at and at < last_at:
            bad(f"사건 {rel}: 시간 순서가 거꾸로임")
        last_at = at
        for item in ev["payload"].get("items", []):
            cid = item.get("concept_id")
            if cid and cid not in concept_ids:
                bad(f"사건 {rel}: 장부에 없는 개념 {cid}")
            if item["format"] not in FORMATS or item["result"] not in RESULTS:
                bad(f"사건 {rel} {item['no']}번: 형식·결과 값이 이상함")
    for d in scenario["human_decisions"]:
        if d["after_event"] not in event_ids:
            bad(f"승인 결정: 없는 사건 {d['after_event']}")
        if d["decision"] not in {"approve", "edit", "reject"}:
            bad(f"승인 결정: 값이 이상함 {d['decision']!r}")
        if d["decision"] == "edit" and not d.get("text"):
            bad(f"승인 결정 {d['after_event']}: 고쳐서 승인(edit)이면 진행표에 쓸 말(text)이 있어야 함")

if expected:
    for case in expected["cases"]:
        ids = [case.get("concept")] + case.get("concepts", []) + case.get("concept_one_of", [])
        for cid in filter(None, ids):
            if cid not in concept_ids:
                bad(f"기대 결과 {case['event']}: 장부에 없는 개념 {cid}")
        if case["decision"] not in {"act", "bundle", "silent", "record_only"}:
            bad(f"기대 결과 {case['event']}: 결정 값이 이상함")

# 개인 정보 점검: 저장소에 올리지 않는 local_config.json 의 단어 + 실제 키 모양
private_words = []
local = ROOT / "local_config.json"
if local.exists():
    private_words = json.loads(local.read_text(encoding="utf-8")).get("private_words", [])
else:
    print("주의: local_config.json 이 없어 개인 정보 단어 점검은 건너뜀")

real_key = re.compile(r"sk-ant-(?!FAKE)[A-Za-z0-9_-]{8,}")
for f in EX.rglob("*"):
    if not f.is_file():
        continue
    text = f.read_text(encoding="utf-8")
    for w in private_words:
        if w and w.lower() in text.lower():
            bad(f"개인 정보 단어가 들어 있음: {f.relative_to(ROOT)} (단어 #{private_words.index(w) + 1})")
    if real_key.search(text):
        bad(f"진짜 키처럼 보이는 문자열: {f.relative_to(ROOT)}")

n_files = sum(1 for f in EX.rglob("*") if f.is_file())
print(f"점검한 파일 {n_files}개, 개념 {len(concept_ids)}개, 사건 {len(event_ids)}개, 개인 정보 단어 {len(private_words)}개")
if problems:
    print(f"문제 {len(problems)}개:")
    for p in problems:
        print(" -", p)
    sys.exit(1)
print("문제 없음")
