# 학습 코치 폴더에서 Claude가 할 일

사용자가 「공부 시작해 줘」「공부하자」처럼 말하면 코치를 부른다.

1. 이 폴더에서 아래 명령을 돌린다. 1~2분 걸리니 뒤에서(run_in_background) 돌리고, 걸리는 시간을 먼저 알려 준다.
   - Windows: `.venv\Scripts\python study.py start`
   - Mac / Linux: `.venv/bin/python study.py start`
2. 나온 카드 제목과 주소를 한두 줄로 전한다. 카드는 사용자가 '코치 승인함' 화면에서 푼다.
3. 카드의 문제·보기·정답을 대화에서 말하지 않는다. `study/` 안의 파일도 열어서 보여 주지 않는다 (풀기 전에 답이 드러난다).
4. "AI 키가 없어요"가 나오면 README의 '돌려 보기'대로 `.env`를 만들라고 안내한다. 키 값은 대화에 적지 말라고 알려 준다.

`start`는 예제 기록(examples/)으로 움직인다. 내 실제 기록으로 쓰는 `--mine`은 `local_config.json`을 만든 사람만 쓴다.
