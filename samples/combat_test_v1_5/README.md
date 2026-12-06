# Combat Test v1.5

기존 플레이어 이동·검·기관단총·록온·HUD에 적 30기의 교전을 연결한다.

| 유형 | 초기 수 | 배치·역할 |
| --- | --- | --- |
| 소형 | 22기 | 2~3기씩 8무리, 중앙에서 23/31m 부근의 근접 접근형 |
| 중형 | 6기 | 중앙에서 48m 부근의 사격·거리 조절형 |
| 인간형 | 2기 | 중앙에서 37m 부근, 거리에 따라 근접·사격 선택 |

Pico2D가 설치된 Python으로 프로젝트 루트에서 실행하거나 Runner에서 `tests/combat_test_v1_5.py`를 선택한다.

```text
python tests/combat_test_v1_5.py
python tests/combat_test_v1_5.py --demo --mute
python tests/combat_test_v1_5.py --enemy-count 1000 --enemy-spacing-m 24 --player-hp 100000 --mute
python tests/combat_test_v1_5.py --enemy-count 180 --player-hp 100000 --hardware-benchmark --mute
```

3배속 진입점은 플레이어 약출력 대시 150m/s·강출력 대시 300m/s·부스트 시작 750m/s와 공격 전진 3배를 적용한다. 모션·공격 시간·적 이동·적 공격·탄환·넉백·효과 시간은 기본 교전과 같다. 카메라 이동 응답은 0.05초이며 Overdrive의 기존 이동 배율과 곱한다. 동일한 `--demo`·`--mute`·`--script`·`--report` 옵션을 지원한다.

WASD 이동·Shift 대시·Space 부스트·좌클릭 공격·우클릭 조준·Q 커서 최근접 고정 록온·해제·E 검/총 전환·F5 전체 재시작·Esc 일시정지·F10 종료. 화면 거리 교체 실험은 공통 이동 설정을 따른다. 적 전멸 또는 플레이어 HP 소진 시 교전을 종료한다. F5는 시작할 때 선택한 수와 위치로 재배치한다.

교전이 열리면 순환 자동 GC를 끈다. 전투를 닫으면 리소스와 장면 참조를 정리하고 종료 로딩을 먼저 표시한 뒤 전체 GC를 한 번 실행한다. F5는 같은 세션을 초기화하며, 테스트의 타이틀 화면에서는 기존 교전으로 돌아올 수 있다. 본편의 ‘타이틀로’는 교전을 닫고 같은 창에서 타이틀을 다시 연다.

Runner에서 기본 30기, 180기, `500기 · HP 10만` 또는 `1,000기 · 24m · HP 10만`을 선택한다. `무음`과 `하드웨어 벤치마크` 체크박스를 독립적으로 켠다. 벤치마크를 켜면 30기·180기·500기는 2 GiB 상한, 1,000기는 자원 제한 없이 실행하고 상세 함수·메모리·전체 호출 보고서를 저장한다. 180기 벤치마크는 Medium·SMAA 끔을 사용한다. 부하 시험은 기존 출현 순서대로 기종을 반복해 플레이어를 중심으로 배치한다. 밀집 비교는 `--enemy-spacing-m 12`를 사용한다.

일반 Combat Test 화면 오른쪽 위에는 CPU·GPU 모델, 실시간 FPS, 프로세스 RAM과 GPU 메모리를 표시한다. 벤치마크 체크 시에는 측정 화면을 추가로 그리지 않고 같은 정보를 창 제목에 표시한다. GPU 메모리 카운터를 읽을 수 없으면 미측정으로 표시한다.

프레임이 멈추면 명령행 실행 옵션에 `--hang-log`를 추가한다. 프레임 진행이 2초 이상 멈추면 현재 구간, 프레임 번호, 전체 스레드 스택을 `output/performance/combat_hangs/`의 새 로그에 바로 기록한다. 원하는 로그 파일을 `--hang-log 경로`로 지정할 수 있다.

Combat Test의 설정에서 본편과 같은 FPS 제한 60·120·144·165와 수직동기화를 선택한다. 기본값은 60FPS와 수직동기화 끔이다. 저장한 값을 현재 창과 다음 실행에 적용한다. 플레이어 포즈는 표시 프레임마다, 인간형 적 포즈는 최대 60fps로 갱신한다.

HP 10만 프리셋은 플레이어의 현재·최대 HP를 100,000으로 시작한다. 피해가 적용되며 F5를 누르면 100,000으로 돌아간다. 직접 실행에서는 `--enemy-count 1000 --enemy-spacing-m 24 --player-hp 100000 --mute`를 전달한다.

플레이어·무장 구성은 본편의 `game/player_hud.json`을 쓰고, 설정 화면과 UI 색 테마도 본편 것을 `game/practice_hud.py`로 연결한다. 설정 화면의 ADV 탭은 흐리게 표시하며 선택할 수 없다. 설정을 저장하면 본편과 같은 설정 파일에 반영된다. 타이틀 메뉴는 본편 타이틀이 아닌 테스트의 기존 화면이다. 하드웨어 벤치마크에는 이 연결이 적용되지 않는다.

F11은 가까운 적을 제압하는 연습 키이고, 제압한 적에게 C를 누르면 Break Assault를 시전한다.

`encounter.json`의 `spawns`에서 출현 수·위치를, `profiles`에서 체력·속도·공격 수치를 조정한다. 거리 단위는 m, 시간 단위는 초다. 초기 배치에서는 적끼리 겹치지 않는다. 기존 프로필의 HP·피해량·공격 간격을 사용하며 동시 공격 수를 제한하지 않는다.

PBR 적은 현재 록온 대상과 `rendering.shared_frame_distance_m` 안쪽에서 기존 보간 품질을 사용한다. 기본 반경 0m에서는 록온 대상을 제외한 소형·중형 적이 기종별 카탈로그 옆의 `crowd_atlas.json` 공유 시트를 사용한다. 공유 시트는 방향·포즈와 Box 투영 그림자를 포함한다. 로컬 시트가 없으면 기존 포즈 캐시를 사용한다. 이 거리는 AI·공격·접촉 판정에 영향을 주지 않는다. `H`로 그림자를 전환한다.

공유 시트는 Pico2D·OpenGL 환경에서 한 번 생성한다. 실행 중에는 압축된 RGBA 시트를 읽는다. 벤치마크의 `--legacy-enemy-render`는 이전 원거리 렌더 경로로 비교한다.

```text
python automate/run.py enemy-crowd-atlas data/runtime/part_motion/enemy_sparse_r02/enemy_parts.json data/runtime/part_motion/player_pbr_24/lighting.json --output data/runtime/part_motion/enemy_sparse_r02/crowd_atlas.json
```

적 스프라이트 프로필의 선택 필드 `attack_motions`는 공격 종류별 클립과 12fps 원본 기준 공격·회수 시작 프레임 두 개를 지정한다. 각 항목은 `motion`과 `attack_frames`를 사용한다. 지정하지 않은 공격 종류에는 기존 `attack`과 공통 `attack_frames`를 적용한다. 피격 처리는 공격자 ID·근접/사격 종류·피해량·방향을 묶은 `EnemyHit`를 받는다.

검 명중 시 0.12초 동안 선형 감속하는 넉백을 적용한다. 소형 3m·중형 1.4m·인간형 0.7m이며 `knockback`에서 조정한다. 검날 궤적의 실제 이동 방향을 지면 미터 좌표로 환산하고, 궤적이 없는 경우 공격 방향을 사용한다. 넉백 중 적의 이동·공격은 중단한다. HP가 0이면 판정·록온에서 즉시 제외하고 파괴 모션을 재생한다. 기본 도형의 피격 사망은 0.22초 분리 페이드를 사용한다. 마지막 적을 처치해도 파괴 모션은 마무리되며 일시정지 중에는 멈춘다. 총탄은 탄도 방향을 역투영해 소형 0.3m·중형 0.14m·인간형 0.07m를 0.06초 동안 약하게 민다. `gun_knockback`에서 조정한다. 총탄 넉백은 적 이동·공격을 중단하지 않으며 재명중은 속도를 누적하지 않고 반응만 갱신한다. 진행 중인 검 넉백은 총탄이 덮어쓰지 않는다.

PDW·샷건·미사일 명중으로 제압치가 누적되며, 제압 전에는 누적치를 유지한다. 게이지가 완충되거나 카운터에 성공하면 적이 쓰러지며 표적 HP 아래의 게이지가 3초에 걸쳐 줄어든다. 이 동안 게이지와 같은 색의 `BREAK` 표식을 표시하고, 게이지가 0이 되면 적이 이동과 공격을 재개한다. 시험용 조정값은 [전투 밸런스 CSV](../../combat_balance.csv)의 `break.*` 항목을 사용한다.

일반 PBR 실행은 `rendering.enemy_primary_part_sprites`의 사용 가능한 적 카탈로그를 우선한다. 소형 Spider Bot·중형 Mech는 각각 여섯 독립 파츠, 24fps 및 8방향 Move·Attack·Hit·Break를 사용한다. Mech는 사격 회수 중 실제로 후퇴하면 조준 방향을 유지하며 역순 보행으로 바뀐다. 플레이어는 이동 설정의 glTF 메시를 사용한다. `--demo`는 기본 도형으로 표시한다. [적 카탈로그](../../docs/tool-usage/atlas_memory_options.md#적의-방향별-아틀라스-제한) · [이동 훈련장](../sword_movement/README.md)

전투 규칙은 `ferrial_drive/combat/enemy_encounter.py`, 기존 전투/HUD 연결은 `encounter_application.py`, 도형 표시는 `encounter_view.py`가 소유한다. 플레이어의 검/총 판정은 기존 투영 원형 표적을 재사용하며, 적 탄환은 이동 선분과 플레이어 이동을 함께 검사한다. 지형 길찾기·플레이어와 적의 몸체 차단·무적 시간은 이 교전 모듈에 추가하지 않았다.

관련 자동 검사는 `python -m unittest tests.automated.test_enemy_encounter`로 실행한다. 자동 검사·렌더 확인과 30기 전투의 실제 조작감·성능 평가는 구분한다.

## 적 렌더링

`rendering.backend=auto`는 OpenGL에서 `instanced`, 소프트웨어 렌더러에서 `batched`를 선택한다. 몸체·선·HP바·적 탄환을 순서대로 모으고 공통 쿼드 인스턴스로 한 번에 제출한다. 이름·상태 문구는 도형 뒤의 텍스트 층이다. `batched`는 기존 SDL 정점 배치를 재사용하고 `immediate`는 비교용 개별 호출이다. 선은 1px 쿼드와 정사각 끝점으로 통일하므로 기존 SDL 선과 픽셀 단위로 완전히 동일하지는 않다.

`--profile`에서 `combat.enemies.draw` 시간을 수집한다. `--report`의 별도 `_encounter.json`에 최종 프레임 도형 수·제출 수·인스턴스 업로드 바이트와 PBR 파츠로 그린 적 수(`part_draws`), 유형별 재생 모션(`enemy_motions`)을 기록한다.

## SMG·Overdrive

총탄 사거리는 총구에서 방향에 관계없이 월드 거리 75m이며 `weapons.range_m`으로 조정한다. 록온 거리와 구분한다. Bullet Trail의 LV1/LV2/LV3 길이는 108/135/162 투영 px이며 Overdrive도 현재 레벨 길이를 사용한다. `weapons.effects.length_pixels`·`length_scales_by_energy_level`에서 조정하며 실제 이동 거리까지만 표시한다.

SMG 피해는 레벨 1/2/3·Overdrive에서 15/20/25/35이며 발사 시 탄환에 저장한다. 탄창은 60발, 관통은 1회로 서로 다른 적 최대 2기를 맞힌다. Overdrive는 실제 10초, 탄약 소모 없이 빈 탄창에서도 사격하며 명중점마다 반경 3m·추가 피해 18의 폭발을 생성한다. 직격 대상도 폭발 범위 안이면 추가 피해를 받는다. 자동으로 탄창을 채우지는 않으며 종료 후에는 현재 잔탄으로 일반 소모·회복 규칙을 사용한다. 사격 사건은 기존 회복 유예 시계를 갱신한다. 검 피해는 60/80/100·Overdrive 150이며 검·총·폭발의 명중 흡수 배율은 0.5다. 발사 반동·폭발/피격 VFX는 [훈련장 전투 수치](../../docs/unit-tests/sword_movement.md)를 따른다.

Bullet Trail은 현재 에너지색을 정점 색상으로 공급한다. 텍스처를 매 프레임 재생성하지 않는다. 실제 총탄 충돌점에는 재질과 관계없이 현재 에너지색의 작은 광륜·십자형 섬광을 0.16초 동안 표시한다. 기본 반경은 36px, 상한은 64개이며 `contact_effects.energy_impact`에서 조정한다. 강철·금속 명중은 한 발에 4개의 불꽃을 폭 3.2px·최대 0.24초 동안 함께 표시하며, 주황색 외곽과 흰 중심을 가산 합성한다. 검의 22개·0.55초와 구분한다. 총탄 명중 카메라 피드백은 일반 10px·Overdrive 16px, 타격별 재시작 방식이며 누적 진폭을 더하지 않는다. `movement_config.json`의 `weapons.damage_by_energy_level`·`overdrive_damage`·`contact_effects`·`effects.*hit_camera_pixels`에서 조정한다.

넉백 재현은 `--script samples/combat_test_v1_5/knockback_input.json --frames 120 --report output/combat_test_v1_5/knockback/report.json`을 추가한다. 검 반복·일시정지·재개·초기화를 포함하며 실제 HP에 따라 사망 여부는 달라진다. 현재 확인 범위와 잠정 수치는 [개발 기록](../../docs/ai-dev-log/2026-11-17-combat-v1-5-crowd-knockback.md)을 따른다.
