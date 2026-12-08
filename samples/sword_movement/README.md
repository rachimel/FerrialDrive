# 이동·UI 훈련장

효과음은 [사운드 준비·출처 안내](../sound_effects/README.md)를 따른다. `python automate/run.py sound-effects`로 공통 음원을 준비하며 `--demo` 음원은 같은 명령에 `--demo`를 붙여 따로 준비한다. `--mute`로 효과음을 끈다. 사용자 선택 음원은 별도 교체 bank가 있을 때 적용한다.

실제 에셋 실행 전에는 `python automate/run.py trail-texture`로 Trail 결 파일을 준비한다. 공개 도형 `--demo`는 파일이 없으면 로딩 중에 메모리에서 준비한다. `python automate/run.py trail-texture --demo`로 준비 파일을 미리 만들 수도 있다. [준비 파일과 로딩](../../docs/tool-usage/trail_texture_preparation.md)

Pico2D가 설치된 환경에서 프로젝트 루트 기준으로 실행한다.

총은 900 RPM·탄속 5,500 투영 월드 픽셀/초이며, `movement_config.json`의 `weapons.gun`에서 조정한다. `weapons.swap_speed=2`로 수납·인출을 가속한다. 우클릭 유지/해제는 대시·부스트 중에도 조준 진입/해제 모션을 재생한다. 총탄의 밝은 탄두·꼬리 텍스처는 `weapons.effects`로 크기와 색을 조정하며 추가 이미지 파일 없이 로딩에서 준비한다.

조준 진입·해제는 `weapons.aim_speed=2`로 가속하며 일반 상태에서 약 0.333초다. Overdrive 배율과 곱하며 표적 획득 대기 시간과 구분한다.

록온 첫 획득은 즉시, 이미 획득한 적에서 더 가까운 마우스 후보로 교체할 때만 1초를 기다린다. 사망·비활성 표적 또는 플레이어 기체 전체의 화면 이탈 시 해제한다. 총은 록온 표적을 향해 발사하고 실제로 맞은 적으로 록온을 바꾸지 않는다. 미획득 중에는 마우스로 자유 사격한다. 록온 중 카메라는 플레이어·표적의 중간점을 추적한다. 총탄 Trail 길이는 108픽셀이며 실제 누적 비행 거리까지 늘어난다.

`targeting.acquisition=visible`은 현재 화면에 본체 표시 영역이 일부라도 보이는 적만 획득·교체 후보로 사용한다. 획득 거리 제한과 조준별 거리 확장은 사용하지 않는다. 기존 표적은 거리 제한 없이 유지하며, 사망·비활성 또는 현재 록온 화면에서 플레이어 기체의 표시 사각형 전체가 벗어나면 해제한다. 일부가 보이면 유지하며 줌은 반영하고 피격 흔들림은 제외한다. 화면 이탈 표적은 플레이어 중심 화면에서도 해당 적이 보일 때 다시 허용한다. 우클릭 해제만으로 풀리지 않는다. 획득·유지와 총탄 사거리는 별도 규칙이다. 새 획득·교체 후보는 플레이어 중심 화면에서도 보여야 하며, 복귀 중인 록온 카메라에만 보이는 먼 적은 제외한다.

Q는 현재 화면에 보이는 적 중 커서에 가장 가까운 적을 고정 록온한다. 고정 중에는 자동 교체하지 않으며, 고정한 적에 다시 Q를 누르면 자동 록온으로 돌아간다. 후보가 없으면 기존 상태를 유지한다. Q는 종료 키로 사용하지 않고 F10으로 종료한다. `targeting.screen_distance_switch.enabled=true`로 화면 거리 교체를 시험한다. 화면 반폭·반높이로 정규화한 간격 0.7에서 시작·0.55에서 복귀하며, 기존보다 25% 이상 가까운 후보가 0.25초 유지되면 교체한다. 대체 후보가 없으면 유지한다. 모든 대기 시간은 Overdrive와 무관한 실제 초다. 세부 조건은 표적 규칙을 따른다.

이동별 임시 카메라 줌은 `movement_config.json`의 `camera_zoom`에서 조정한다. 정지·일반 이동 0.85배, 대시 0.72배·부스트 0.65배, 전환 0.45초다. 중앙 레이더는 `../ui_unit_test_v2/ui_config.json`의 `radar`로 조정한다. 정지 반경 360px·일반 이동 90%·대시 75%·부스트 70%이며 대시·부스트는 불투명 표시다.

```text
python tests/sword_movement_test.py
```

재미용 3배속은 `python tests/sword_movement_speed_test.py`로 실행한다. Runner에서도 별도로 선택할 수 있다. 일반 이동 90m/s·대시 300m/s·부스트 시작 750m/s이며 공격 전진도 3배다. 모션 재생·가감속 시간·맵 크기는 유지한다. 기체가 화면을 벗어나지 않도록 카메라 응답 시간은 0.05초로 맞춘다. 기본 설정 파일은 변경하지 않으며, 같은 실행 옵션을 지원한다.

Runner에서 `tests/sword_movement_test.py`를 선택하거나 창에 드롭해도 별도 프로세스로 실행한다. 게임 에셋 없이 입력·카메라·눈금을 시연하려면 같은 명령에 `--demo`를 붙인다. 공개 글꼴은 `data/fonts/SUITE-otf/SUITE-Bold.otf`를 사용한다.

실제 에셋으로 실행하는 이동·UI와 플레이어 메시 비교 훈련장은 본편의 `game/training_encounter.json`을 공유한다. Shock Bot 1기의 `r03` 파츠·군집 아틀라스와 Break 동작을 사용한다. 교전이 끝나면 F5로 다시 시작한다.

실제 에셋 경로에서는 회색 마찰·흙 파편·노즐 분사 연기·에너지 Trail을 함께 표시한다. 부스트/대시 공격에서는 효과를 강화하고 일반 공격은 3·4타에 발생한다. `movement_config.json`의 `ground_effects`로 조정한다. 마찰은 0.05초, 입자는 최대 128개다. 백웨폰 출력은 별도 준비 상태이며 이 훈련장의 장착·스왑에는 아직 연결하지 않았다.

| 입력 | 동작 |
| --- | --- |
| WASD | 화면 기준 약출력 대시 |
| Shift 유지 + WASD | 같은 활주 동작으로 강출력 대시 |
| Space | 0.08초 준비 후 350m/s에서 이동 목표 속도로 감속하는 부스트. 입력이 없으면 조준 방향 사용 |
| 마우스 | 대기·대시·부스트의 조준과 카메라 시선 오프셋 |
| 좌클릭 | 검 1→2→3→4타 / 총 사격. 유지 시 자동 공격·연사 |
| I | 플레이어 메시의 시간·방향 보간과 24Hz 단계 표시 비교 |
| 1 / 2 / 3 | 에너지 레벨. 기체 발광·검 Trail·명중 범위·전신 잔상 비교 |
| G | 거리 눈금 표시 전환 |
| H | 그림자 표시 전환 |
| F5 | 이동·표적·UI 초기화와 훈련장 중앙 복귀 |
| R | 완충 후 Standby에서 Overdrive 발동 |
| Esc | 일시정지·재개 |
| F1 / F2 | 선택 표적 피해 / 플레이어 피격 |
| F3 / F4 / 4 | 에너지 감소 / 흡수 회복 / 레벨 순환 |
| F6 / F7 / F8 / F9 | Overdrive 강제 발동·해제 / 록온 크기 / 흡수 / 대시 표시 |
| E / F | 검↔총 수납·인출 / 로드아웃 전환 |
| C | 가까운 제압 표적에 Break Assault |
| F11 | 가까운 표적에 연습용 제압 |
| T / V / B | 표적 활성 / 필살기 / 대화창 |
| 우클릭 유지 | 총 조준 자세·정확도 / 자동 표적 선택의 조준 범위 확대 |
| Q | 화면에 보이는 커서 최근접 적 고정 록온 / 고정한 적에 다시 누르면 해제 |
| F10 | 종료 |

- 흙바닥 1,000m × 1,000m, 중앙에서 시작한다. 10m 눈금과 100m 강조선·좌표·속도·미니맵을 표시한다.
- 정지·약출력 대시·강출력 대시 사이의 속도는 0.2초 SmoothStep으로 바뀐다. Shift 입력이 바뀌면 대시 애니메이션을 이어 재생한다. 이동 키를 놓으면 마지막 방향으로 관성 감속하며 최고 속도에서 약출력 약 5m·강출력 약 10m를 더 이동한다. 부스트 종료 후 이동 입력과 Shift에 맞춰 대시로 복귀한다.
- 창 포커스를 잃으면 일시정지하고 누른 키를 해제한다. 창을 선택한 뒤 Esc로 재개한다.
- 검 공격은 1.5배속으로 재생하며 타격 시작 순간의 마우스 방향으로 전진한다. 일반 공격 전진은 WASD로 조종하지 않으며 다음 타격에서 현재 마우스 방향을 다시 읽는다. 속도는 일반/대시 기준 1·2·4타 50/90m/s, 3타 70/120m/s다. `combat.acceleration=constant`로 첫 프레임부터 고정 속도를 적용한다. Shift 변경은 진행 중인 타격에도 적용한다. 부스트가 없는 연결 대기에서는 WASD로 일반 이동에 복귀한다.
- Space로 부스트해도 공격 시간·다음 타격 예약·자동 연계·Trail을 유지한다. 준비와 추진 중에도 공격을 계속 재생하고 위치 이동은 부스트가 우선한다. 종료 뒤 진행 중인 타격의 공격 이동으로 이어진다. 표적 A/B/C의 검 명중을 표시하며 시연용 HP·피해 숫자·HIT/DAMAGE·에너지 흡수를 함께 확인한다. 본편 피해 규칙·전용 부스트 공격은 별도 범위다.
- UI v2의 HUD·타이틀·일시정지·무기 카드·스캔라인과 월드 전용 카메라 블러를 재사용한다. HP·에너지·록온·피해 숫자·흡수·무장 전환은 훈련장 상태와 시연 입력으로 갱신한다. 미니맵 좌표·부스트 준비는 실제 상태를 사용한다.

검 Trail과 실제 판정은 레벨별 칼날 길이 2.4/3.6/5.0배, 대시 공격에서는 추가 1.35배의 시험값을 사용한다. 전신 잔상은 최대 0/4/8개이며 생성 당시 에너지색을 원래 명암과 55/70/85% 혼합하고 수명에 따라 투명도와 명도를 함께 낮춘다. 3타 찌르기는 `>`로 표시하고 Y축 판정은 위아래 ±1.5m의 여유를 준다. 상세 수치와 미연결 범위는 [검 효과 명세](../../docs/unit-tests/sword_movement.md#검-trail에너지-레벨명중-확인)를 따른다.

공개 수치 궤적 `trail_sample.json`은 게임 에셋을 포함하지 않는다. `python samples/sword_movement/make_trail_sample.py`로 재생성하며 `--demo`가 이를 읽는다. 실제 기체 전신 잔상은 로컬 게임 에셋이 있는 경로에서 확인한다.

상·하체 추종이 켜져 있으면 이동 중에도 기존 조준·록온 추종을 사용한다. 추종이 꺼진 경우 검의 기본 대시는 이동 방향을, 총은 조준 방향을 바라본다. [현재 명세와 과제](../../docs/unit-tests/sword_movement.md)를 따른다.

## Break Assault 훈련

Runner에서 **기본 훈련장**은 카타나로, **Break Assault · 샷건 시작**은 아킴보 샷건을 든 상태로 시작한다. 두 프리셋 모두 **F11 → C**로 바로 연습하고 **F5**로 다시 시작할 수 있다. 일반 전투에서 스왑 카운터나 원거리 명중으로 제압한 뒤에도 **C**를 사용한다.

~~~text
python tests/sword_movement_test.py --mute
python tests/sword_movement_test.py --break-assault-shotgun --mute
~~~

훈련용 임시값은 사거리 45m, 약타 35 × 3과 막타 260이다. 가장 가까운 제압 표적을 향해 접근하고, 막타 전진은 접촉 거리에서 제한한다. 막타 명중으로 제압이 해제된다. 3초 glTF 모션에 맞춰 상승·수평 후퇴 60m·착지를 재생하며, 맵 경계에서는 이동을 제한한다. 공중 후퇴 중에는 조작과 피격을 막는다. 카타나 R20과 샷건 R17은 로컬 플레이어 메시 카탈로그에서 불러온다.

## 접촉 스커트·총·Energy Mask 연결

플레이어 메시의 대기, 대시, 부스트, 공격과 전환 동작을 재생한다. 스커트는 Unreal의 다리 메시 접촉에 따른 최소 힌지 보정 결과를 사용한다.

플레이어는 `movement_config.json`이 가리키는 스킨 메시와 동작을 사용한다. 본체와 같은 스킨 포즈의 광원 깊이 맵으로 자체 그림자와 지면 그림자를 계산한다. [플레이어 렌더링](../../docs/rendering.md#플레이어-메시와-적-아틀라스)

총은 기존 시험 규칙인 45발·0.085초 연사·사격 후 1초 유예와 지수 탄약 회복을 사용한다. 빈 탄창 시도는 회복 유예를 다시 시작하지 않으며 수납 중에도 회복한다. Overdrive의 쿨다운 배율로 연사가 빨라지고 탄약 회복은 실제 경과 초를 따른다. 총 피해는 LV1/LV2/LV3/Overdrive에서 12/16/20/30이다. 발사 시 피해를 저장한다. Overdrive는 10초이며 빈 탄창에서도 탄약 소모 없이 사격한다. Bullet Trail은 현재 에너지색을 사용하고 금속 명중 불꽃은 4개·최대 0.18초다. 총탄 명중 카메라 진폭은 일반 6px·Overdrive 8px다. 총 효과음은 현재 사운드 bank를 재사용한다.

사격·조준·수납/인출 중에도 이동·대시·부스트를 유지한다. 일반 검 공격 중 전환은 막고 부스트 중에는 전환을 허용한다. 총 부스트는 총 대시 클립을 공유한다. 총구 섬광·검 Trail·접지 좌표는 저장된 Unreal 본 변환을 투영한다.

메시의 발광 재질은 레벨 1/2/3과 Overdrive 표시색을 HUD·Trail과 공유한다.

## 오버드라이브 무지개색 시험


## 설정과 에셋

`movement_config.json`의 거리는 미터, 속도는 m/s, 시간은 초다. 약출력 65m/s는 `run_speed_mps`, 강출력 130m/s는 `dash_speed_mps` 설정 키를 사용한다. 부스트는 0.08초 준비 후 350m/s에서 약출력 65·강출력 130·입력 없음 0m/s 중 현재 목표로 0.2초 동안 감속한다. 고정 입력의 추진 구간 거리는 속도 변경 전 40/45/35m였으며 현재 수치 기준으로 재측정하지 않았다. 모션 전환은 0.12초, 경계 반경은 2.5m다.

플레이어 이동 블러는 `upper_lower.movement_motion_blur`로 조절한다. 실제 이동 속도가 `min_speed_mps`를 넘으면 기체를 진행 반대 방향으로 끌어 늘이며, `full_speed_mps`에서 `max_length_pixels`에 이른다. 대시(130m/s)는 약하게, 부스트(350m/s)는 최대로 걸린다. 회전 블러가 걸리는 동안은 회전 쪽을 쓰고, 연출 설정의 모션 블러를 끄면 함께 꺼진다.

플레이어 보간은 스킨 메시 애니메이션을 사용한다. 대시 반복과 공격은 선형 위상 `p(t)=t`를 사용한다. 공격 이동은 가속 없이 고정 속도로 진행한다.

카메라 블러는 이동축을 따라 강도 계수 0.35·최대 9px·17회 샘플·방향 치우침 0.65를 사용한다. 월드에만 적용하고 HUD는 필터 밖에 둔다. 전신 잔상은 저장된 자세를 메시로 그린다.

- 플레이어 기본 카탈로그는 로컬 `data/runtime/player_mesh/r01/catalog.json`이다. 검날·총구·접지와 동작 시간은 `upper_lower.mesh_gameplay`의 전투 메타데이터를 읽는다.
- 흙: 로컬 `data/runtime/images/textures/polyhaven/dirt/dirt_diff_1k.png`(원본 1024×1024px). [Dirt / Charlotte Baglioni / Poly Haven](https://polyhaven.com/a/dirt), [CC0](https://polyhaven.com/license). 원래 촬영 범위는 폭 2m지만, 현재는 사용자 요청으로 10m 간격에 성기게 반복한다. 화면에서 약 256×82px이며 최종 지면 재질·스케일을 확정하지 않는다.
- 설정의 경로는 설정 파일 위치를 기준으로 해석한다. 실행 위치나 개인 절대 경로를 요구하지 않는다.
- AI 생성 기체·시트·화면 출력은 공개 저장소에 포함하지 않는다. 로컬 에셋이 없으면 `--demo`를 사용한다.

## 텍스처 품질

Esc 일시정지 또는 타이틀의 **설정**에서 그래픽 품질을 고른다. 플레이어 메시 비교는 `--mesh-catalog`와 `--mesh-texture-size`를 사용한다. 기본 저장 파일은 `data/settings/game_settings.json`이며 시험 파일은 `--settings-file 경로`로 분리한다.

## 재현 가능한 확인

```text
python tests/sword_movement_test.py --demo --script samples/sword_movement/smoke_input.json --frames 240
python tests/sword_movement_test.py --script samples/sword_movement/smoke_input.json --frames 240 --capture-frame 75 --capture output/sword_movement_20261113/movement.png --report output/sword_movement_20261113/input_report.json
python -m unittest discover -s tests/automated -p test_sword_movement.py -v
python tests/sword_movement_test.py --script samples/sword_movement/acceleration_input.json --frames 155 --report output/movement_acceleration/report.json
python tests/sword_movement_test.py --script samples/sword_movement/transition_input.json --frames 390 --report output/sword_movement/review/report.json --record-directory output/sword_movement/review/movie
python tests/sword_movement_test.py --script samples/sword_movement/energy_trail_input.json --frames 400 --report output/sword_energy_trail/report.json
python tests/sword_movement_test.py --demo --script samples/sword_movement/energy_trail_input.json --frames 400 --report output/sword_energy_trail/demo/report.json
python tests/sword_movement_test.py --script samples/sword_movement/feedback_combo_boost_input.json --frames 300 --report output/feedback_combo_boost/report.json
```

사전 지정 입력은 60Hz로 갱신하며 OS 포커스 변화에 의한 일시정지를 적용하지 않는다. 물리 키보드·마우스 조작과 구분한다. 일반 실행은 실제 경과 시간을 사용한다. `--profile output/performance/sword_movement.json`으로 공통 계측을 선택적으로 켤 수 있다. `--report`의 그리기 경과 시간은 CPU 호출 시간이며 GPU 시간이 아니다.

검 Trail은 휘두른 곡선을 따라 여러 가닥이 길게 흐르며 양끝이 가늘어지는 파란 검빛이다. 몸 주변의 붙어 있는 검풍은 공격 유효 구간에만 300° 근접 판정을 설명한다. 검풍은 회색·알파 0.28에 주변 바닥 텍스처 색을 45% 섞는다. 등 뒤 좌우 30°씩은 비우며 레벨별 크기 배율 1/1.25/1.5를 표시 반경·띠 폭·판정에 함께 적용한다. 완충 후 STANDBY가 뜨면 기체·검에 빨간 림과 1.8초 호흡을 표시한다. 에너지 마스크 밝기 제어는 보류한다.
