# learning-coach — 내가 쓴 보안 책으로 나를 가르치는 코치

2026 LangChain Personal Agent Hackathon 출품작 (준비 중).

Claude Code와 대화하며 보안을 공부하는 비개발자 한 사람을 위한 학습 코치 에이전트입니다.
퀴즈에서 같은 개념을 다시 놓치면 교재의 그 부분을 다시 읽고 **설명 방식을 바꿔** 빠진 고리를 문제 하나로 짚어 줍니다.
끼어들 이유가 없으면 아무것도 하지 않습니다.

## 지금 상태

- [x] 가공 예제 데이터 (`examples/`)
- [ ] 거름망 · 장부 · Deep Agents 판단 · 복습 카드
- [ ] 승인 화면 · 기록(LangSmith) · 비용 리포트
- [ ] 시연 재생 명령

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
