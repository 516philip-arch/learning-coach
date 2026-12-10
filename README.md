# learning-coach — 내가 쓴 보안 책으로 나를 가르치는 코치

2026 LangChain Personal Agent Hackathon 출품작 (준비 중).

Claude Code와 대화하며 보안을 공부하는 비개발자 한 사람을 위한 학습 코치 에이전트입니다.
퀴즈에서 같은 개념을 다시 놓치면 교재의 그 부분을 다시 읽고 **설명 방식을 바꿔** 빠진 고리를 문제 하나로 짚어 줍니다.
끼어들 이유가 없으면 아무것도 하지 않습니다.

## 지금 상태

- [x] 가공 예제 데이터 (`examples/`)
- [x] 거름망 · 장부 · Deep Agents 판단 · 검증 · 복습 카드 (첫 시제품)
- [x] 시연 다시 틀기 + 자동 채점 (`replay.py`)
- [ ] 승인 화면 · LangSmith 기록 확인 · 비용 리포트

## 돌려 보기

```
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
copy .env.example .env        # .env 를 열어 ANTHROPIC_API_KEY 를 넣는다
.venv\Scripts\python replay.py           # 예제 사건 8개를 순서대로 틀기 (AI 판단 3번, 약 $0.18)
.venv\Scripts\python replay.py --no-ai   # AI 없이 거름망 흐름만 (비용 없음)
.venv\Scripts\python tests\test_core.py  # 핵심 규칙 시험 (비용 없음)
```

결과는 `runs/<시각>/` 에 남습니다: `summary.md`(사건별 결정·채점·비용), `cards/`(복습 카드), `log.jsonl`(사건마다 거름망 판단·AI 도구 호출·결정·이유), `ledger_after.json`, `progress.md`.

## 구조

| 파일 | 하는 일 |
|---|---|
| `coach/ledger.py` | 장부: 개념별 이력·설명 기록·알림 횟수·처리한 사건·미뤄 둔 묶음 |
| `coach/gate.py` | 거름망: AI를 부르지 않는 규칙 (해결된 개념·알림 한도·목표 순서) |
| `coach/judge.py` | Deep Agents 판단: 읽기 전용 도구로 장부·교재를 읽고 지금/묶음/침묵 |
| `coach/verify.py` | 검증: 근거 문장이 교재에 그대로 있나, 설명 방식이 바뀌었나, 문제 형식 |
| `coach/card.py` | 복습 카드 한 장 |
| `coach/redact.py` | 비밀 값 가리기 · 숨은 지시 찾기 |
| `coach/pipeline.py` | 사건 하나를 위 순서대로 처리 + 승인 묻기 + 기록 |
| `replay.py` | 예제 사건 다시 틀기 + `expected.json` 과 자동 채점 |

## 예제 데이터에 대해

`examples/` 는 실제 공부 기록의 **패턴을 본떠 새로 만든 가공 사본**입니다.
실제 퀴즈 문제·답, 책 원고, 개인 정보는 들어 있지 않습니다. 날짜도 옮겼습니다.

| 폴더 | 내용 |
|---|---|
| `examples/profile.json` | 학습자의 목표 · 선호 (문제 형식, 실습 방식, 알림 한도) |
| `examples/ledger.json` | 장부: 개념별 퀴즈 이력 · 설명 기록 · 상태 |
| `examples/textbook/` | 개념별 짧은 교재 발췌 (코치가 근거로 인용하는 원문) |
| `examples/scenario/events/` | 시연용 사건 파일 (순서대로 다시 틈) |
| `examples/scenario/scenario.json` | 사건 순서 + 사람이 내린 승인 결정 |
| `examples/scenario/expected.json` | 사건마다 코치가 해야 할 행동 (판단 채점용) |

## 비밀 값

API 키는 `.env` 에만 넣습니다 (`.env.example` 참고). `.env` 는 저장소에 올리지 않습니다.
