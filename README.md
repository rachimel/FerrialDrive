# Ferrial Drive

Python과 Pico2D로 개발 중인 **2D 실시간 메카 액션 RPG**.
JRPG식 3/4 Top-Down 화면과 사전 렌더링한 2D 에셋을 사용한다.

## 현재 상태

본편 진입점은 `python main.py`다. 타이틀에서 **START → NEW GAME**을 선택하면 ADV 프롤로그부터 로제의 훈련 시뮬레이션 데모가 이어진다. **Esc**로 일시정지 메뉴를 열고 **F10**으로 종료한다. 기본 도형으로 실행하려면 `python main.py --demo --mute`를 사용한다.

| 구간 | 진행 | 명세 |
| --- | --- | --- |
| SCENE 00~03 | 한·영 ADV, 저장·불러오기·AUTO·SKIP·Backlog·Jump | [본편 ADV 스크립트](docs/tutorial/README.md) |
| SCENE 04 | 튜토리얼 맵 훈련: 이동·대시 → 사격·근접 → 가드 막기·피하기·카운터·Break·Break Assault, 단계별 조작 공개와 체크포인트, 교관 반응과 분노 누적 시 불합격 재시작 | [맵 훈련](docs/unit-tests/tutorial_map.md#맵-훈련-scene-04) |
| SCENE 04 종합 평가 | 같은 씬·같은 맵에서 이어지는 낙하 웨이브 교전, 패배 시 맵 위 대사 뒤 평가 시작부터 재시도, 승리 시 결과 ADV | [종합 평가](docs/unit-tests/tutorial_map.md#종합-평가) |
| SCENE 06 | 마무리 ADV 후 타이틀 복귀 | [캠페인 목록](game/scenes/campaign.json) |

본편 연결과 완성은 구분한다. 훈련·평가의 사람 직접 플레이, 난이도, 프레임 시간, 외관 승인의 확인 범위는 각 명세를 따른다. 로제의 Live2D 스탠딩·통신창은 로컬 시험 모델로 연결했으며 모델이 없는 환경에서는 대사만 표시한다. 타이틀·ADV에서 교전으로 들어갈 때는 별도 스레드가 그리는 [교전 로딩화면](docs/unit-tests/loading_boot.md)을 표시한다.

3D 에셋은 **Blender 모델링 → 리그 없는 형상 인계 → Unreal 새 리깅·애니메이션 → 전체 재생 검수** 순서로 제작한다. 플레이어는 glTF 스킨 메시·동작과 전투 메타데이터를 Pico2D/OpenGL에서 직접 사용하며, 동작 전환 블렌드와 가속·부스트·사격 반응은 [런타임 자세 보정](docs/ai-asset-pipeline/basic_weapon_animations.md#런타임-자세-보정)이 더한다. 적과 2D 에셋은 Unreal의 프리렌더 파츠를 아틀라스로 패킹해 재생한다. [제작·인계 규약](docs/ai-asset-pipeline/unreal_pipeline.md)

맵 훈련만 플레이하려면 `tests/tutorial_training_test.py`를 실행한다. 이동·UI 훈련장은 `tests/sword_movement_test.py`에서 이동·검 공격·표적 명중과 UI v2를 함께 확인한다. 게임 에셋 없는 공개 도형 시연은 `--demo`로 실행한다. [현재 범위와 조작](docs/unit-tests/ui_unit_test.md)을 따른다.

- [사전 PRD](docs/Ferrial_Drive_PRE_PRD_v0.1.md): 게임 방향, 현재 결정한 규칙, 미정 사항
- [본편 ADV 스크립트](docs/tutorial/README.md): 캠페인 씬 목록·대본 형식·맵 훈련 필드
- [튜토리얼 맵](docs/unit-tests/tutorial_map.md): 맵 구성·맵 훈련·종합 평가·남은 작업
- [전투 테스트](samples/combat_test_v1_5/README.md): 다수 적 교전 실행·조작·검증 범위
- [전투 밸런스 CSV](combat_balance.csv): 무기·필살기·Break 등의 훈련장 시험값
- [검 이동 Unit Test](docs/unit-tests/sword_movement.md): 검 장착 기체·1km 흙바닥·눈금·달리기/대시/부스트·그림자
- [UI Unit Test 명세](docs/unit-tests/ui_unit_test.md): 이동·UI 훈련장의 입력·HUD·애니메이션과 검증 범위
- [독립 Unit Test 실행기](Tools/unit_test_runner/README.md): 공통 실행 규약과 테스트 `.py` 실행 방법
- [대화 기록](Tools/conversation_log_viewer/README.md): 루트 `대화 기록.lnk`로 요약 검색·누락 보완·되돌리기
- [공통 테마 기준](docs/theme_reference.md): 도구의 색상·글꼴·간격 역할과 공통 JSON
- [선택적 성능 계측](docs/tool-usage/performance_timing.md): 게임·테스트 공통 시간/호출 수 수집·반복 측정·JSON 로그
- [문서 목록](docs/README.md): 제작 도구와 데이터 준비 문서
- [데이터 배치](data/README.md): 제작 원본·실행 데이터·참고 자료·보관 기록의 경로
- [이미지 제작 파이프라인](docs/ai-asset-pipeline/image_pipeline.md): 캐릭터 일러스트용 JANIMA 레퍼런스 생성 → GPT 디테일 보정
- [상세 기획서 PPT](docs/presentation/기획서.pptx): 기존 29쪽 초안. 이후 결정은 PRE-PRD를 따른다.
- [3차 발표 HTML](docs/presentation/Ferrial_Drive_3rd_Presentation.html): [발표 서버](Tools/presentation_server/README.md)로 여는 발표 페이지와 [대본](docs/presentation/Ferrial_Drive_3rd_Script.md)
- [발표자료 PPT](docs/presentation/발표자료.pptx): AI 콘셉트 이미지를 제외한 기존 10쪽 공개본

## 저장소 구성

| 경로 | 내용 |
| --- | --- |
| `docs/` | 기획과 제작 도구 사용 문서 |
| `main.py`, `game/` | 본편 진입점·타이틀·설정·캠페인 연결과 게임 데이터 |
| `ferrial_drive/` | FDrive 재사용 모듈: 실행부·렌더링·전투·맵·ADV·UI·오디오·에셋 |
| `ferrial_drive/diagnostics/` | 화면·게임에 의존하지 않는 선택적 성능 계측 |
| `samples/ui_unit_test_v2/` | 훈련장 HUD 설정·시연 상태 |
| `data/fonts/` | 지정 공개 폰트와 저작권·이용 조건 |
| `tests/` | 직접 실행하는 [독립 Unit Test](tests/README.md) |
| `tests/automated/`, `tests/rendering/` | 자동 검사와 실제 GPU 픽셀 검사 |
| `Tools/unit_test_runner/` | 게임과 독립된 공통 테스트 실행 도구 |
| `Tools/conversation_log_viewer/` | 대화 요약 열람·검색·누락 보완 도구 |
| `Tools/theme_reference/` | 도구 공통 색상·글꼴·간격 설정 |
| `samples/conversation_log_viewer/` | 실제 기록과 분리된 가짜 대화 시연 데이터 |
| `samples/unit_test_runner/` | 공통 실행기의 두 화면·흐름 전환 샘플 |
| `Tools/asset_loader/` | 2D 파츠·애니메이션 조립·등록 |
| `Tools/tutorial_map/`, `Tools/adv_background/` | 튜토리얼 맵 굽기, ADV 배경 제작 코어 |
| `Tools/presentation_server/` | 3차 발표 페이지 서버 |
| `Tools/portrait_editor/` | 표정 스튜디오와 영역 지정 도구 |
| `Tools/blender_pipeline/` | Blender 모델링·형상 인계·검사 |
| `Tools/unreal_pipeline/` | Unreal FK/Sequencer 작업본·동작 검토 |
| `automate/` | 자동화 진입점·실행 파일/런타임·필수 입력 분리·Unreal 새 리그 작업 |
| `Tools/SSheetCutil.py` | 기존 스프라이트 시트 편집 도구 |
| `run_portrait_editor.cmd` | 로컬 표정 스튜디오 실행 파일 |

루트 `Unit Test Runner.lnk`를 열고 `tests/sword_movement_test.py`를 선택하거나 열린 Runner 창에 드롭한다. `python tests/sword_movement_test.py`로도 직접 실행한다. [실행·입력·설정](samples/sword_movement/README.md)을 따른다.

## 실행 환경 설치 (Windows x64)

필요한 것은 **Python 3.13(64비트, `py` 실행기 포함)** 이다. 네이티브 확장까지 빌드하려면 CMake 3.20 이상(PATH에 등록)과 Visual Studio의 `C++를 사용한 데스크톱 개발`도 설치한다. 저장소 루트에서 `setup.bat`을 실행한다.

```powershell
.\setup.bat
```

`setup.bat`은 `.venv`를 만들고 [`requirements.txt`](requirements.txt)를 설치한 뒤, 없는 네이티브 확장(오디오 엔진, C++ 군집 렌더 확장)을 빌드하고 확인 결과를 출력한다. 설치에는 인터넷 연결이 필요하다. 오디오 엔진의 첫 빌드는 고정 버전 miniaudio 원본을 GitHub에서 받아 SHA-256을 확인한다. 확장 빌드에 실패해도 게임은 실행할 수 있으며, 오디오 엔진이 없으면 효과음·음악이 나오지 않고 렌더 확장이 없으면 Python 경로를 사용한다.

| 옵션 | 동작 |
| --- | --- |
| `--check` | 설치·빌드 없이 현재 상태만 확인 |
| `--tools` | 제작 도구 의존성([`requirements-tools.txt`](requirements-tools.txt))까지 설치 |
| `--skip-native` | 네이티브 확장 빌드 생략 |
| `--rebuild-native` | 이미 있는 확장도 다시 빌드 |

다른 가상환경 폴더를 쓰려면 환경 변수 `FDRIVE_VENV`에 지정한다. 설치 후 `.venv\Scripts\python.exe main.py`로 실행한다. **게임 에셋(`data/`)은 저장소에 포함하지 않으므로** 에셋이 없으면 `main.py --demo`를 사용한다.

UI와 전투 실행 환경의 나머지 구성은 다음과 같다. 플레이어 메시 렌더러는 NumPy를 사용한다. Pico2D는 창·입력을 맡고 Numba와 orjson은 전투 수치 계산과 아틀라스 JSON 읽기에 사용한다. [역할별 폰트와 이용 조건](data/fonts/README.md)은 저장소에 포함한다.

공통 실행기는 Pico2D가 설치된 Python으로 실행한다. 파일 인자 없이 실행하면 대기 GUI가 열린다. 그 창에 `samples/unit_test_runner/basic_flow.py`를 드롭해 두 화면 샘플을 실행한다. 이 샘플은 위 UI 메뉴·전투 HUD와 별개다.

```text
python Tools/unit_test_runner/run.py
```

바로가기는 `Tools/unit_test_runner/create_launcher.py`로 프로젝트 루트에 생성한다. `Unit Test Runner.lnk`를 열면 `tests/` 폴더에서 탐색을 시작한다. 목록에서 실행하거나 테스트 파일을 **열린 GUI 창에 드롭**한다. 파일 경로를 인자로 주는 직접 실행도 지원한다. [실행기 안내](Tools/unit_test_runner/README.md)에 사용법을 정리했다.

## 제작 도구 실행 조건

도구별 의존성은 각 폴더의 `requirements.txt`에 있다.
현재 실행 파일은 로컬 `.venv-capability-test` 환경을 사용한다.

**저장소를 복제하는 것만으로 제작 도구를 바로 실행할 수는 없다.**
표정 스튜디오와 Blender 생성기는 로컬 `data/source/portrait_editor/`의 원본·텍스처·생성 입력을 참조한다. 저장 프로젝트·레이아웃·영역 작업의 기본 위치는 툴 내부 `Tools/portrait_editor/workspace/`다. `output/`에는 재생성 가능한 출력·캐시·검증 결과만 둔다.
스프라이트 시트 도구의 테스트 데이터도 별도로 준비해야 한다.

툴마다 게임과 독립된 최소 시연 데이터를 제공한다. 실행기·UI·모델링·에셋 렌더와 Unreal 교환의 샘플은 [시연 데이터 기준](docs/tool-usage/tool_demo_data.md)을 따른다. 샘플 존재, 일부 자동 확인, 실제 창 조작과 전체 제작 경로 완료를 구분한다. 신규 Unreal 리그에서 기존 출력까지의 독립 시연은 미검증이다.

- [표정 스튜디오](docs/tool-usage/portrait_editor.md)
- [Blender 모델링·기존 출력](docs/ai-asset-pipeline/blender_pipeline.md)
- [Unreal 제작과 게임용 메시·아틀라스 인계](docs/ai-asset-pipeline/unreal_pipeline.md)
- [Unreal 동작 검토](Tools/unreal_pipeline/README.md)

## Git 관리 범위

기획 문서와 도구 소스를 관리한다. 다음 항목은 로컬에 보관하며 업로드에서 제외한다.

- Python 가상환경과 캐시
- `data/`의 기존 테스트 이미지와 애니메이션 데이터. 공개 폰트·이용 조건의 지정 경로만 예외로 포함
- `output/`의 생성 이미지·모델·검증 결과와 발표자료 작업본
- `docs/report-archive/`의 과거 실험 기록
- `docs/`의 발표자료 작업 원본. 공개용 `발표자료.pptx`와 `기획서.pptx`는 관리 대상
- 환경변수 파일과 개인 편집기 설정

저작권 이슈를 고려해 **AI 생성 이미지·모델과 이를 가공한 에셋은 업로드하지 않는다.**
문서와 발표자료에 포함된 경우도 공개 대상에서 제외한다.
그 밖의 발표자료와 게임용 에셋은 공개할 파일이 확정되면 별도로 추가한다.

작성 방식과 파일 관리 규칙은 [작업 지침](AGENTS.md)을 따른다.

## 제3자 소스

`Tools/portrait_editor/export_moc3.py`에는 기존 GPL-3.0-or-later 표기가 있다.
참고·수정에 사용한 Ayatsuri2D 소스의 출처와 라이선스는
[`Tools/portrait_editor/vendor/ayatsuri_2d/UPSTREAM.md`](Tools/portrait_editor/vendor/ayatsuri_2d/UPSTREAM.md)에 보관한다.
해당 폴더의 라이선스와 고지 파일을 함께 유지한다.

프로젝트 전체에 적용할 라이선스는 아직 정하지 않았다.
