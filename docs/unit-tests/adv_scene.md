# 독립 ADV Unit Test

Pico2D가 설치된 Python으로 실행한다. 실행 창에서 `1`로 한국어, `2`로 영어를 고른다. Unit Test Runner에서도 같은 언어 선택지를 제공한다.

```powershell
python tests/adv_scene_test.py
python tests/adv_scene_test.py --language en
```

- **진행** — Enter, Space 또는 대사 영역 클릭으로 다음 항목을 표시한다. 마지막 항목 다음에 완료 화면을 표시한다.
- **Save / Load** — 일반 슬롯 3칸에서 선택한다. Q.Save와 Q.Load는 별도 퀵 슬롯 1칸을 사용한다. 불러오면 저장된 언어와 위치로 돌아간다.
- **AUTO** — 글의 길이에 따라 대기한 뒤 다음 항목을 표시한다. AUTO 또는 SKIP을 다시 누르면 해당 동작을 끈다.
- **Ctrl / SKIP** — Ctrl을 누르는 동안 또는 SKIP을 켜 둔 동안 읽은 항목을 빠르게 넘긴다. ADV 설정에서 안 읽은 대사, Live2D 연출, 음성의 스킵 여부를 각각 바꾼다.
- **Backlog** — 현재 위치까지의 내용을 마우스 휠, 방향키 또는 Page Up / Down으로 탐색한다. Esc로 닫는다.

한·영 [재생 데이터](../tutorial/scene_00.json)는 각 원고의 `SCENE 00`에 따라 28개 항목을 기록한다. 작업용 저장, 읽은 위치, 설정은 로컬 `data/local/adv/scene_00/`에 보존한다.

대사와 화자명을 하단 그라데이션 위에 표시한다. 이 장면의 배경은 단색이며 화상·Live2D·음성·비프는 연결하지 않았다. Live2D와 음성 옵션의 진행 판단을 자동으로 확인했다. 실제 연출·음원 중단과 사용자 직접 조작은 미검증이다.
