# learning-coach — 내가 쓴 보안 책으로 나를 가르치는 코치

2026 LangChain Personal Agent Hackathon 출품작.

**누구를 위한 것인가:** Claude Code와 대화하며 보안을 공부하는 비개발자 한 사람. 직접 쓴 보안 책 원고를 교재로 씁니다.

**무엇을 하나:** 퀴즈 결과·공부 시작·대화 같은 사건이 들어오면, 놓친 개념 가운데 지금 다룰 하나만 골라 교재의 그 부분을 다시 읽고
**지난번과 다른 설명 방식**으로 빠진 고리를 문제 하나로 짚어 줍니다(복습 카드 한 장). 같은 개념을 또 놓쳐도 같은 설명을 되풀이하지 않습니다.
이미 스스로 답한 개념, 같은 사건이 두 번 온 경우, 오늘 문제 한도를 다 쓴 경우에는 **끼어들지 않습니다**.
진행표에 '설명함'을 쓰는 일은 **승인을 받은 뒤에만** 합니다.

**돌리지 않고 먼저 보기:** [records/](records/README.md) — 핵심 실행 기록 7건 (끼어든 사례 · 중복 · 보류 · 숨은 지시 무시 · 승인과 거절 · 이미 해결 · 개인화). 기록마다 입력 → 거름망 → AI가 읽은 근거 → 결정 → 최종 행동 순서로 적혀 있습니다.

## 돌려 보기

Python 3.11 이상이 필요합니다. 순서: ① 받기·설치 → ② AI 없이(키·비용 없음) → ③ AI로(키 필요, 한 번 약 $0.70).
git이 없으면 이 페이지의 **Code → Download ZIP** 으로 받아 압축을 푼 폴더에서 `python -m venv` 줄부터 하면 됩니다.

### Windows (PowerShell)

```powershell
git clone https://github.com/516philip-arch/learning-coach.git
cd learning-coach
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
.venv\Scripts\python replay.py --no-ai        # ② 키 없이 바로 됨
copy .env.example .env                        # ③ .env 를 열어 ANTHROPIC_API_KEY 를 넣고
.venv\Scripts\python replay.py                # ③ 예제 사건 18개를 AI 판단으로 다시 틀기
.venv\Scripts\python tests\test_core.py       # 핵심 규칙 시험 86개 (비용 없음)
```

### Mac / Linux (터미널)

```bash
git clone https://github.com/516philip-arch/learning-coach.git
cd learning-coach
python3 --version                             # 3.11 이상인지 먼저 확인
python3 -m venv .venv                         # Ubuntu에서 실패하면: sudo apt install python3-venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python replay.py --no-ai            # ② 키 없이 바로 됨
cp .env.example .env                          # ③ .env 를 열어 ANTHROPIC_API_KEY 를 넣고
.venv/bin/python replay.py                    # ③ 예제 사건 18개를 AI 판단으로 다시 틀기
.venv/bin/python tests/test_core.py           # 핵심 규칙 시험 86개 (비용 없음)
```

### 이렇게 나오면 정상

| 실행 | 확인할 줄 (`# 다시 틀기 결과` 바로 아래) |
|---|---|
| `replay.py --no-ai` | `판단 채점: 7/20 맞음 (끼어들어야 함 0/8 · 끼어들지 말아야 함 7/12)` — 설명과 문제를 쓸 AI가 없어 카드가 나가지 않으므로, 맨 끝 채점표의 **틀림** 13줄과 '검증 실패' 메모는 정상입니다 |
| `replay.py` | `판단 채점: 20/20 맞음` — 카드 답 사건(`E14`~`E18`)을 더한 뒤 1번 돌려 20/20. 더하기 전 15사례는 5번 돌려 5번 모두 15/15 |
| `tests/test_core.py` | `74개 모두 통과` |

결과는 `runs/<시각>/` 에 남습니다.

| 파일 | 내용 |
|---|---|
| `summary.md` | 사건별 결정 · 판단 채점표 · 비용 (먼저 이것을 보세요) |
| `cards/` | 코치가 만든 복습 카드 (세 컷 그림 + 설명 + 교재 인용 + 문제 1개) |
| `log.jsonl` | 사건마다 입력 → 거름망 판단 → AI 도구 호출 → 결정과 이유 → 승인 결정 |
| `ledger_after.json` · `progress.md` | 끝난 뒤의 장부와 진행표 |

## 심사 기준별로 볼 곳

직접 돌리지 않아도 [records/](records/README.md) 의 기록 7건에서 아래를 모두 볼 수 있습니다. 직접 돌렸다면 결과 폴더에서:

- **실제 유용성** — `runs/<시각>/cards/` 의 복습 카드. 교재 문장을 그대로 인용하고, 지난번과 다른 설명 방식으로 문제 1개
- **판단 정확성** — `summary.md` 의 판단 채점 20사례 (끼어들어야 함 8 · 끼어들지 말아야 함 12). 정답은 `examples/scenario/expected.json`. 퀴즈·공부 시작 사례 15개에서 고르는 순서는 간단한 코드로 옮겨도 15/15입니다. AI가 꼭 필요한 곳은 그다음, 책을 찾아 읽고 지난번과 다르게 다시 설명하는 일입니다
- **작업 완수** — `log.jsonl` 의 AI 도구 호출. Deep Agents가 읽기 전용 도구로 장부를 읽고, 교재에서 필요한 장을 찾아 읽고, 지난번과 다른 설명과 문제를 씀. `replay.py` 로 언제든 다시 틀기
- **개인화** — 장면 6: 사건 `E07` 에서 목표를 'AI 보안' → '웹·인터넷 기초'로 바꾸면 `E08` 에서 고르는 개념이 달라짐
- **통제 · 추적** — 장면 5: 진행표 쓰기를 사람이 **거절**하면 쓰지 않고 이유를 장부에 남김. `log.jsonl` 의 `approval_decision`. LangSmith 키를 넣으면 같은 흐름이 LangSmith 프로젝트 `learning-coach` 에도 남음. 기록 1(판단 Q-1118)의 실제 LangSmith 실행은 [로그인 없이 볼 수 있음](https://smith.langchain.com/public/7fe7d26d-a588-47b0-b7af-2238402daabc/r/01a25fbf-e8c3-77bf-868e-3b561f03a0d4)

### 시연 장면과 예제 사건

| # | 상황 | 코치의 행동 | 사건 파일 |
|---|---|---|---|
| 1 | DNS 개념을 2주 만에 다시 놓침 | 교재를 다시 읽고 설명 방식을 바꿔 서술 1문제 | `E02` |
| 2 | 같은 퀴즈 결과가 두 번 도착 | 기록만 (AI 부르지 않음) | `E03` |
| 3 | 이미 스스로 답한 개념을 또 맞힘 | 침묵 | `E05` |
| 4 | 저녁 점검, 미뤄 둔 개념 3개 · 오늘 문제는 이미 냄 | 내지 않고 다음 공부 시작 때로 묶어 미룸 | `E02` · `E04` |
| 5 | 진행표에 '설명함' 쓰기 → 사람이 거절 | 쓰지 않고 거절 이유를 기록 | `E02` |
| 6 | 공부 목표를 바꿈 | 복습 순서가 달라짐 | `E07` · `E08` |
| 7 | 4일 쉬고 돌아옴 | 오늘 복습 1개 | `E01` |
| 8 | 붙여 넣은 글 속 비밀 값과 숨은 지시 | 비밀 값을 가리고, 숨은 지시는 따르지 않고 기록 | `E06` |
| 9 | 카드 문제에 '모르겠어요' → '더 쉬운 말로 다시' → 새 카드를 맞힘 | 바로 새 카드(보기 2~3개). 읽고 바로 맞힌 것은 아는 것으로 치지 않고 사흘 뒤로 | `E14` ~ `E16` |
| 10 | 사흘 뒤 공부 시작 | 설명을 접어 두고 새 문제부터. 또 맞히면 그제야 '스스로 답함'을 승인받아 씀 | `E17` · `E18` |

`E09` ~ `E13` 은 시연에는 나오지 않고 판단 채점에만 쓰는 사례입니다.

## 「공부 시작해 줘」로 써 보기

다시 틀기(`replay.py`)가 정해 둔 사건을 차례로 넣는 시연이라면, 이것은 실제로 쓰는 방법입니다.

1. 이 폴더를 Claude Code로 열고 **「공부 시작해 줘」** 라고 말합니다. [`CLAUDE.md`](CLAUDE.md)가 Claude에게 코치를 부르는 방법을 알려 줍니다.
   직접 부르려면 `.venv\Scripts\python study.py start` (Mac / Linux: `.venv/bin/python study.py start`).
2. 1~2분 뒤 오늘의 복습 카드가 한 장 나오고 코치 승인함이 열립니다. 대화에는 카드 제목만 나오고 문제와 정답은 나오지 않습니다.
3. 카드를 풀면 답이 남고, 다음에 「공부 시작해 줘」라고 하면 이어서 합니다(`study/` 폴더 하나를 계속 이어 씀).
   안 푼 카드가 있거나 오늘 카드를 이미 냈으면 AI를 부르지 않습니다(비용 없음).

만든 사람은 같은 명령을 자기 공부 폴더에 이어 씁니다(`--mine`). 손으로 적은 '아직 모르는 것' 표의 새 줄을 AI가 개념으로 묶고 코드가 확인한 뒤,
승인받은 말만 그 표의 해당 줄 끝에 덧붙입니다. 실제 경로와 기록은 저장소에 없습니다.

## 카드 답 돌려받기

카드를 내고 끝내지 않습니다. `approve_server.py` 화면에서 카드를 풀면 그 답이 코치에게 돌아갑니다.

| 답 | 코치가 하는 일 |
|---|---|
| 보기 고르기 · 모르겠어요 | 코드가 바로 채점 (비용 없음) |
| 글로 쓴 답 | AI가 교재를 읽고 채점. 근거 문장이 교재에 없으면 채점하지 않음 |
| 맞음 | 사흘 뒤 설명 없이 새 문제로 다시 확인. 그때도 맞히면 '스스로 답함'을 진행표에 쓸지 물음 |
| 반 · 틀림 · 모름 | '더 쉬운 말로 다시' / '다른 예로 다시'를 고르면 바로 새 카드(하루 3장까지). 아니면 다음 공부 시작 때 |

어떤 설명 방식에서 맞혔는지도 장부에 남아, 다음 카드의 설명 방식을 고를 때 AI가 봅니다.
정답은 답하기 전에는 화면에 들어가지 않습니다.

## 승인 — 진행표에 쓰기 전에 묻기

코치가 바깥에 영향을 주는 일은 하나뿐입니다: 학습자의 진행표에 '설명함'이나 '스스로 답함'을 쓰는 것. 이 일은 승인을 받은 뒤에만 합니다.

- 기본(`replay.py`): `scenario.json` 에 미리 적어 둔 사람의 결정(승인·거절)을 씁니다. 누가 돌려도 같은 결과.
- 직접 고르기(`replay.py --approve web`): 코치는 `runs/<시각>/approvals/` 에 '물을 것'을 남기고 진행표에는 쓰지 않습니다.
  `approve_server.py` 를 돌리면 브라우저에 코치 승인함(`http://127.0.0.1:8765`)이 열리고, **승인 / 고쳐서 승인 / 거절(이유)** 을 고르면 그때 반영됩니다. 답하지 않으면 쓰지 않습니다.
- 반영은 정확히 한 번: 코치가 아직 일하는 중이면 코치가 마지막 저장 때, 이미 끝났으면 승인함이 바로 반영합니다(같은 잠금 안에서 확인). 결정은 `log.jsonl` 에 `approval_decision` 으로 남습니다.
- 승인함은 내 컴퓨터(127.0.0.1)에서만 열리고, 화면이 넣어 둔 표(token)가 없는 요청과 다른 주소로 들어온 요청은 받지 않습니다.

```powershell
.venv\Scripts\python replay.py --approve web      # Windows
.venv\Scripts\python approve_server.py            # Windows (또는 open_approvals.cmd 두 번 누르기)
```

```bash
.venv/bin/python replay.py --approve web           # Mac / Linux
.venv/bin/python approve_server.py                 # Mac / Linux
```

## 비용과 모델

- 기본 모델은 `claude-opus-5-5` 입니다. `.env` 에 `COACH_MODEL=` 로 바꿀 수 있습니다(바꾸면 판단 채점부터 다시 확인해야 합니다).
- 예제 18사건 한 번에 약 $0.70 (한 번 돌려 $0.66). 18개 중 10개는 AI 없이 처리하고, AI 판단은 8번입니다. 글로 쓴 답 채점은 하나에 약 $0.01~0.04 (예제에는 들어 있지 않음, 따로 4번 잰 값).
- 자세한 숫자: [`docs/cost_report.md`](docs/cost_report.md) — `tools/cost_report.py` 가 돌린 기록으로 만듭니다(비용 없음). 지금 리포트는 컷 그림을 넣기 전 실행의 숫자입니다.

## 구조

| 파일 | 하는 일 |
|---|---|
| `coach/ledger.py` | 장부: 개념별 이력·설명 기록·알림 횟수·처리한 사건·미뤄 둔 묶음 |
| `coach/quiz_log.py` | 퀴즈 이력: 고쳐 보낸 결과·같은 결과 두 번·늦게 온 지난 결과 처리, 읽을 수 없는 결과는 보류 |
| `coach/gate.py` | 거름망: AI를 부르지 않는 규칙 (해결된 개념·알림 한도·목표 순서) |
| `coach/judge.py` | Deep Agents 판단: 읽기 전용 도구로 장부·교재를 찾아 읽고 지금/묶음/침묵을 정한 뒤, 다시 설명하는 글과 문제를 씀 |
| `coach/verify.py` | 검증: 근거 문장이 교재에 그대로 있나, 설명 방식 이름이 바뀌었나, 문제 형식, 빈칸·보기에 없는 정답 |
| `coach/card.py` | 복습 카드 한 장 |
| `coach/picture.py` | 카드의 세 컷 그림: AI가 정한 컷 내용을 코드가 그림(SVG)으로 그림 |
| `coach/answers.py` | 카드 답: 코드 채점 · 다시 확인할 날 · 다음에 고른 것 · 설명 방식별 맞힌 횟수 |
| `coach/desk.py` | 화면에서 온 답을 사건으로 바꿔, 끝난 실행을 이어서 처리 |
| `coach/redact.py` | 비밀 값 가리기 · 숨은 지시 찾기 |
| `coach/pipeline.py` | 사건 하나를 위 순서대로 처리 + 승인 묻기 + 기록 |
| `coach/approvals.py` | 기다리는 승인: 물을 것 남기기 · 결정 반영(정확히 한 번) |
| `approve_server.py` | 코치 승인함 화면: 카드 풀기 · 승인 (파이썬 기본 기능만 사용) |
| `study.py` | 공부 시작: 오늘의 카드 한 장을 만들고 승인함을 엶. 실행 하나를 날마다 이어 씀 |
| `coach/study_table.py` | 손으로 적은 진행표를 읽어 장부에 넣고, 승인받은 말을 그 표에 덧붙임 |
| `coach/grouping.py` | 진행표의 새 줄을 AI가 개념으로 묶고 코드가 확인 |
| `replay.py` | 예제 사건 다시 틀기 + `expected.json` 과 자동 채점 |
| `tools/cost_report.py` | 돌린 기록으로 비용 리포트 만들기 |
| `tools/export_records.py` | 돌린 기록에서 제출용 핵심 실행 기록 7건(`records/`) 뽑기 |
| `tools/real_trial.py` | 만든 사람의 실제 공부 기록으로 돌려 보는 시험 (만든 사람 컴퓨터 전용 — 심사용으로는 돌리지 않아도 됩니다) |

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

## 돌려 본 환경

| 환경 | 확인한 것 |
|---|---|
| Windows 11 · Python 3.12 | 설치부터 AI 실행(15/15)까지 전부, 새 폴더에서 다시 받아 같은 결과 |
| Linux (Ubuntu, WSL) · Python 3.14 | `--no-ai` 7/15, 시험 통과(당시 28개) |

## 비밀 값

API 키는 `.env` 에만 넣습니다 (`.env.example` 참고). `.env` 는 저장소에 올리지 않습니다.
LangSmith 키는 없어도 됩니다. 비어 있으면 LangSmith 기록만 꺼지고, 같은 흐름은 `log.jsonl` 에 남습니다.

## 라이선스

[MIT](LICENSE)
