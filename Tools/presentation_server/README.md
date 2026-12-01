# 발표 서버

3차 발표 HTML(`docs/presentation/Ferrial_Drive_3rd_Presentation.html`)을 제공하고, 조작 장의 미리보기에 실제 훈련장을 실시간으로 보낸다.

`Tools/presentation_server/open_presentation.cmd`를 더블클릭하면 서버가 켜지고 기본 브라우저로 `http://localhost:8765/`가 열린다. 명령줄에서는 다음과 같다.

```text
.venv\Scripts\python.exe Tools/presentation_server/run.py
```

- 이미 서버가 켜져 있으면 새로 띄우지 않고 페이지만 연다. `--no-browser`는 브라우저를 열지 않는다.
- 창을 닫거나 Ctrl+C로 서버와 숨긴 게임을 함께 끈다.
- 브라우저는 보안상 HTML이 로컬 프로그램을 실행하지 못하므로, HTML 파일을 직접 열어 서버를 켤 수는 없다. 서버 없이 열면 로고 입자 결집·실시간 화면·Git 보고서 iframe이 동작하지 않는다.

## 조작 장의 실시간 화면

- 조작 장에 들어가면 `tests/sword_movement_test.py`를 창을 숨긴 채 실행한다. 로딩 동안은 사전 입력 캡처를 재생하고, 화면이 준비되면 `LIVE`로 바뀐다.
- 키를 누르면 `demo_sequences.json`의 연출 입력을 실제 게임이 재생한다. 사용자가 직접 조작하지 않는다. 각 연출은 재시작 후 훈련장 안내 패널·상단 띠를 닫고 시작한다.
- 연출 항목은 사전 지정 입력(`--script`)과 같은 형식이며 `frame`은 연출 시작 기준 60Hz 프레임이다. 이름은 발표 페이지의 `LIVE_SEQUENCES`와 맞춘다.
- 게임은 `--stream-frame`으로 960×540 JPEG를 초당 최대 30장 쓰고, 서버가 MJPEG(`/api/stream`)로 보낸다. 입력은 `--stream-control` 파일로 넘긴다. 구현은 `ferrial_drive/combat/live_stream.py`다.
- 서버는 1초마다 입력 파일을 다시 써 생존을 알린다. 10초 동안 갱신이 없으면 숨긴 게임이 스스로 종료한다. 서버를 Ctrl+C로 끄면 게임도 종료한다.

## 발표용 사본

- 적은 쓰러지지 않게 `game/training_encounter.json` 사본의 모든 적 체력을 1,000만으로 올린다. 렌더링 자원 경로는 원본 기준 절대 경로로 바꾼다.
- 사용자 설정 사본에서 하단 사용키 표시만 끈다.
- 사본·실행 로그·스트림 프레임은 `output/presentation_server/`에 둔다. 원본 설정은 바꾸지 않는다.
- 127.0.0.1에서만 열린다. 실행 항목은 `run.py`의 `PRESETS`에 고정하며 요청에서 인자·경로를 받지 않는다.
