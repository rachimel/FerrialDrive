# CPU·메모리·GPU 기능 제한 벤치마크

`tests/hardware_profile_benchmark.py`는 Combat Test와 튜토리얼 플레이의 하드웨어 벤치마크 체크박스가 호출하는 실행 엔진이며 직접 CLI로도 실행한다. **직접 CLI의 기본은 실제 검 이동 훈련장을 직접 조작한다.** Windows와 Pico2D/OpenGL이 필요하다. 게임 이미지·모델 없는 공개 도형 시연은 `--scenario demo`로 선택한다.

```text
python tests/hardware_profile_benchmark.py
python tests/hardware_profile_benchmark.py --scenario demo
python tests/hardware_profile_benchmark.py --auto --warmup 165 --frames 600
python tests/hardware_profile_benchmark.py --auto --no-resource-limits --gpu-profile none --warmup 165 --frames 600
python tests/hardware_profile_benchmark.py --auto --target-fps 165 --warmup 165 --frames 600
```

## Combat Test 연결과 보고서

직접 조작 교전을 같은 조건에서 반복 비교하려면 아래처럼 보고서를 지정한다.

```powershell
python tests/hardware_profile_benchmark.py --scenario combat --report-replay <report.json> --enemy-count 1000 --enemy-spacing-m 24 --player-hp 100000 --warmup 20 --target-fps 60 --unpaced --mute --no-resource-limits --gpu-profile none
```

첫 실행은 보고서의 프레임 시작 간격, 장비 전환, 일반·후속 사격, 궁극기 이동 구간을 읽는다. HUD 업로드에 남은 이동 상태·표적 ID·Overdrive 글자를 참고해 이동 방향과 커서를 추정한다. 원래 키와 마우스 궤적, 기록 시작 전 게임 상태는 저장되지 않는다. 부스트 표본이 없으면 첫 프레임에 부스트를 한 번 시도한다.

복원 실행이 생성한 `combat-input.json`을 두 번째 실행부터 같은 `--report-replay` 인자로 넘긴다. 이렇게 하면 적 수나 최적화에 관계없이 같은 프레임의 입력·시뮬레이션 간격을 사용한다. `report_replay`에 입력 SHA-256, 시드, 장비 조합, 시전 프레임·성공 여부, 무장별 발사 수를 기록한다. 측정 시작과 관측된 궁극기 입력의 자원 조건이 모자랄 때 벤치마크가 에너지 3단계를 설정한다. 탄약·쿨다운·승패 판정은 실제 교전 경로를 통과한다. 품질·적 배치·해상도·HP도 직접 맞춘다.

직접 플레이 보고서가 필요 없는 고정 입력은 [검 교전 샘플](../../samples/hardware_profile_benchmark/README.md#검-교전-고정-입력)을 사용한다.

FPS는 기본 실행, 등록된 함수 시간과 플레임 그래프는 `--detail`, GPU 패스는 `--gpu-passes`로 따로 측정한다. 모든 함수 호출과 호출 경로는 별도 실행의 `--full-call-frames`로 `full-calls/`에 저장한다. 범위와 해석은 [전수 호출 추적](performance_timing.md#전수-호출-추적)을 따른다. `--detail`과 함께 사용할 수 없다. `--compare`의 상세 구간은 조건별로 기록한다. 예산을 넘긴 개별 재생 프레임의 함수·전투 이벤트는 `--replay-slow-frames`로 진단한다. 화질 대조는 `--replay-checkpoints 95 415 630`처럼 1부터 시작하는 프레임 번호를 지정한다. 해당 프레임의 PNG와 적·탄환 저장소 해시, 플레이어 위치·체력·표적·누적 피해가 출력된다. 캡처 시간은 `capture_ms`에 따로 기록하고 구간·작업 시간과 실측 FPS에서 제외한다. 읽기 되돌림이 GPU를 동기화하므로 캡처한 실행은 여전히 프레임 성능 비교에서 제외한다.

보고서는 `--target-fps`와 무관하게 최소 보장 60 FPS(16.67ms)와 권장 165 FPS(6.06ms)의 초과 횟수를 함께 기록한다. 가장 느린 5프레임의 구간 시간은 계측 옵션 없이도 남는다. `--replay-slow-frames`에서는 `PartPainter.paint`를 `frame_arrays`·`pose_uniforms`·`upload`·`bind_atlas_textures`·`draw`·`submit_quad`로 나눈다. `submit_quad`의 자체 시간은 draw 호출과 드라이버 내부 비용을 포함하며 둘을 분리하지 않는다. 프레임 중 셰이더 생성은 `ShaderProgram.__init__`에 기록한다.

### 반복 편차 판정

전후 비교 전에 같은 코드·조건의 계측 없는 실행을 4회 이상 순서대로 측정하고 판정한다.

```powershell
python -m ferrial_drive.diagnostics.benchmark_repeat <run1>/report.json <run2>/report.json <run3>/report.json <run4>/report.json
```

프레임 작업 평균이 실행 중앙값에서 5% 이내면 합격이다. 종료 코드는 합격 0, 불합격 1, 판정 불가 2다. 입력·설정·적 수·HP·군집 backend·해상도·프레임 수가 다르거나, 상세 계측·캡처를 켰거나, 측정 중 교전이 끝난 실행은 판정 불가로 처리한다. P99 편차는 참고값이다. CPU 클럭·전원 상태·백그라운드 부하는 기록하거나 판정하지 않는다. Python과 C++ backend는 각각 따로 판정한다.

Combat Test 기본 교전의 `crowd_compute`는 직접 OpenGL 군집 아틀라스에 적용한다. Compute 비교용 명령줄 옵션은 제공하지 않는다. `crowd_frame_instances`는 GPU 가시 판정 전 입력 행 수이며 `crowd_layered_body_submits`는 유형별 아틀라스 본체 명령 제출 횟수다. `humanoid_mesh_draws`는 같은 프레임에 제출한 인간형 glTF 본체 수다. 보고서의 `humanoid_mesh`는 원본 경로·삼각형 수·텍스처 해상도·GPU 저장량을 기록한다.

`humanoid_mesh.instance_batch`는 실제 스킨 메시·광원 깊이 인스턴스 제출과 처리 기체 수, 시트와 필터의 GPU 저장량을 기록한다. 타이밍의 `enemy.mesh.batch_body`, `batch_upscale`, `batch_shadow_depth`, `batch_shadow_ground`는 CPU 경과 시간이다.

기본 렌더러는 `native_gl`이다. SDL OpenGL과 비교할 때는 `--render-driver opengl`을 사용한다. 보고서의 `render_driver`에 요청한 경로를 기록한다. 직접 경로에서 `NativeGlRenderer.flush`는 호환 호출이 정점 상태를 정리한 비용이다. SDL 큐 제출 시간은 `SDL_RenderFlush`로 따로 기록한다.

직접 렌더러는 항상 VBO로 제출하며 `native_vertex_submission`에 `vbo`를 저장한다. 이전 보고서의 `client` 값은 제거된 클라이언트 배열 경로다. 상세계측은 `NativeGlRenderer._draw`, `NativeVertexStream.submit`, `NativeVertexStream.draw_direct`, `NativeVertexStream.upload`를 구분한다. VBO에서는 클립 변경·셰이더 진입 등 큐를 비우는 지점에 제출 시간이 나타난다.

군집 경로는 프로세스 시작 전에 `FDRIVE_CROWD_BACKEND`로 지정한다. 지정하지 않으면 `arrays`이며 대조군은 `python`을 직접 지정한다. `python automate/run.py render-batch` 빌드가 필요하고 `--gpu-profile none`에서 비교한다. 같은 입력·적 수·HP·품질로 python→arrays→arrays→python 순서를 반복한다. `report_replay.finished_frame`이 있으면 교전 종료 뒤 구간이 섞였는지 확인한다. 화면 캡처·상세·GPU·전수 호출 추적은 기본 프레임 측정과 분리한다.

화면 해상도는 게임 설정의 저장값을 적용한다. `resolution_initial`·`resolution`에 시작·종료 시 실제 출력 픽셀 수를, `logical_resolution`에 UI·월드의 논리 크기를 기록한다. `resolution_changed=true`이면 한 실행 중 서로 다른 출력 조건이 섞였으므로 고정 해상도 성능으로 해석하지 않는다. 텍스처 품질과 출력 해상도는 별도 설정이다.

Unit Test Runner에서는 `tests/combat_test_v1_5.py`를 선택한 뒤 30기·180기·1,000기 중 하나를 고르고 `하드웨어 벤치마크` 체크박스를 켠다. 세 선택 항목은 등록된 상세 함수 시간과 함수별 메모리 경로를 기본으로 기록한다. 모든 함수 호출은 별도의 `--full-call-frames` 실행에서 확인한다. 창을 정상 종료하면 직접 조작 보고서를 저장한다. 벤치마크 엔진 파일은 Runner 탐색 목록에서 숨기며 직접 명령줄 진입점은 유지한다. 이동 훈련장 벤치마크는 [Runner 명령줄](../../Tools/unit_test_runner/README.md#시나리오-선택-실행)에서 `--preset movement`로 실행한다.

Combat Test의 `1,000기 · 24m · HP 10만`에서 벤치마크를 켜면 자원 제한 없이 24m 간격으로 적 1,000기를 배치한다. F5 재시작 때 HP를 회복한다. 선택창의 `무음` 체크박스를 켜면 이번 실행의 효과음을 끈다. 벤치마크 창 제목에는 CPU·GPU 모델, FPS, RAM과 GPU 메모리를 표시한다. `player_health_initial`에 시작한 현재·최대 HP를 기록한다. 상세 구간은 관측 가능한 기록 비용을 별도 표시하고 메모리 경로 측정·래퍼 비용은 남을 수 있다. 전수 cProfile은 별도 실행의 원시 시간이다.

Combat Test의 **180기**에서 벤치마크를 켜면 현재 기본 플레이어 메시, 플레이어 최대 HP 100,000, 그래픽 품질 보통, SMAA 끔, 기본 2 GiB 상한과 등록된 상세 함수·메모리 경로 계측을 사용한다. 별도 원본 메시 비교는 Runner 명령줄에서 `--preset mesh_full_180`으로 실행한다. 보고서에는 실제 메시 카탈로그·텍스처 크기·삼각형 수가 나온다. `report/직접조작.md`의 해당 실행 보고서에서 **Flamegraph 열기**를 선택한다.

`--scenario training`은 `tests/tutorial_training_test.py`와 같은 본편 실행부로 SCENE 04 맵 훈련을 연다. Runner에서는 튜토리얼 플레이를 선택해 시작 단계(처음·TRAINING 02·03)를 고르고 `하드웨어 벤치마크` 체크박스를 켠다. 직접 CLI는 `--checkpoint training_02`처럼 시작 단계를 지정한다. 직접 조작 전용이며 `--auto`·`--report-replay`·`--config`·`--encounter`는 받지 않는다. 체크포인트 저장은 임시 폴더에 격리하고 훈련을 마치거나 메뉴로 나가면 보고서를 저장한다. 보고서의 `scenario`는 `training`, 시작 단계는 `training_checkpoint`에 남는다. 기본 자원 제한은 combat 30기와 같다.

`--scenario combat`은 `tests/combat_test_v1_5.py`와 같은 `EncounterApplication`과 적 배치 JSON을 사용한다. 기본 배치는 소형 22기·중형 6기·인간형 2기이며 `--encounter`로 다른 배치를 지정한다. 기존 훈련장 기본 실행은 유지한다.

대규모 교전은 `--enemy-count`와 `--enemy-spacing-m`으로 플레이어 중심 격자에 배치한다. 원본 출현 목록의 적 종류를 순서대로 반복한다. `--player-hp`는 벤치마크 프로세스 안에서 시작·재시작 HP를 지정한다. 조기 패배가 섞였는지는 보고서의 `running_frames`에서 확인한다.

```text
python tests/hardware_profile_benchmark.py --mute --scenario combat --enemy-count 1000 --enemy-spacing-m 12 --player-hp 100000 --auto --auto-weapon smg --target-fps 60 --warmup 30 --frames 120 --unpaced --no-resource-limits --gpu-profile none
```

현재 그래픽 설정과 카메라에서 직접 조작하는 무음 시험은 다음과 같이 실행한다. 창을 닫으면 보고서를 저장한다.

```text
python tests/hardware_profile_benchmark.py --mute --scenario combat --enemy-count 1000 --enemy-spacing-m 24 --player-hp 100000 --no-resource-limits --gpu-profile none
```

같은 조건에서 24m 간격을 주면 더 넓게 분산된다. `--auto`의 시뮬레이션 시간은 고정 스텝이며 실제 표시 FPS와 프레임 시간은 `report.json`에 별도로 기록한다.

일반 교전에서는 록온 HUD로 선택한 적의 이름과 체력을 표시한다. 무음 자동 교전에 `--compare baseline debug_enemy_labels no_hud --rounds 2`를 추가해 비용을 비교한다. `debug_enemy_labels`는 화면 내 각 적에 이름·상태·체력 막대와 Break 글자를 추가한다. 기존 `no_enemy_labels` 인자도 기본 표시로 실행된다. `no_hud`는 플레이어 HUD 그리기를 생략한다. 각 회차의 `cpu_ms.draw_submit_ms`와 `work_ms.p95`를 확인한다.

기체 묶음의 비용은 위 명령에 `--compare individual_enemy_parts individual_enemy_shadows baseline --rounds 2`를 추가해 같은 프로세스에서 실행 순서를 뒤집어 비교한다. 첫 조건은 근거리 본체·그림자를 개별 제출하고 둘째는 그림자만 개별 제출한다. 기본 경로는 둘 다 묶는다. 세 조건 모두 근거리 보간율과 원거리 공유 정책이 같다. `enemy_rendering_last`의 `batched_bodies`는 묶어 그린 기체 수, `body_batch_submits`와 `near_shadow_batch_submits`는 각각 본체 PBR과 지면 그림자 표시의 인스턴스 드로우 횟수다. 깊이 타일 갱신과 최종 화면 합성은 이 두 횟수에 포함하지 않는다.

```text
python tests/hardware_profile_benchmark.py --scenario combat
python tests/hardware_profile_benchmark.py --scenario combat --detail --quality medium
python tests/hardware_profile_benchmark.py --scenario combat --auto --auto-weapon smg --frames 600 --warmup 120
python tests/hardware_profile_benchmark.py --scenario combat --auto --auto-weapon smg --auto-overdrive --detail --quality medium --frames 600
python tests/hardware_profile_benchmark.py --scenario combat --auto --compare baseline no_hud no_camera_blur --rounds 2
python tests/hardware_profile_benchmark.py --scenario combat --demo --auto --frames 120
```

- 직접 조작은 창을 닫으면 저장한다. `--auto`는 레벨 3으로 2초마다 전투·HP·무장을 초기화하고 가장 가까운 생존 적을 조준한다. 기본 무장은 검이며 `--auto-weapon smg`로 기관단총을 선택한다. 전환 애니메이션과 재초기화 비용도 측정에 포함한다. `--auto-overdrive`는 매 반복 시작에 기존 강제 발동 경로를 사용한다. 실제 충전 구간을 측정하는 옵션은 아니다. 두 옵션은 `--auto`와 함께 사용한다.
- 매 실행의 `report.json`에 원자료, `<시각>.md`에 한국어 표 보고서를 저장한다. 실패한 실행도 원인이 있는 범위에서 보고서를 생성하며 미측정값을 0으로 채우지 않는다. `limits_final.json`을 읽어 최대 프로세스 커밋을 보고한다. `python -m ferrial_drive.diagnostics.benchmark_report <실행폴더>/report.json`으로 보고서와 계측 데이터가 있는 Flamegraph를 다시 생성할 수 있다.
- 측정한 계측 구간이 있으면 보고서 옆에 `flamegraph.svg`를 저장한다. 직접 조작은 `report/interactive/<시각>/`에서 보고서의 링크로 연다. 아래 블록이 호출자이며, 폭은 측정 구간 전체에서 누적한 wall 시간 비중이다. 마우스를 올리면 경로와 포함·자체 시간을 확인할 수 있다. 자동 대조는 조건·회차마다 폭을 따로 정규화하므로 절대 시간은 각 합계나 블록의 ms 값을 확인한다.
- Flamegraph 아래의 표는 블록과 같은 호출 경로 순서와 깊이로 전체 함수·구간 이름을 표시한다. 포함 시간·자체 시간은 ms이며, 시간 비중은 해당 그래프에서 계측한 전체 시간 대비 포함 시간이다. 같은 부모 아래에서는 첫 호출 순서로 배치하고 반복 호출은 경로별로 누적한다. 순서가 없는 이전 원자료는 이름순으로 배치하고 표에 표시한다.
- Flamegraph는 벤치마크에서 실제로 계측된 함수·구간만 표시한다. 준비 프레임은 제외하며 대기와 계측 오버헤드는 포함할 수 있다. 전체 Python 스택 샘플링은 [FDrive Profiler](../../Tools/profiler/README.md)를 사용한다.
- 직접 조작은 보존한 예산 초과 프레임 중 `draw_live_combat_motion`이 실행된 프레임의 포즈 준비·그림자 준비·그림자 제출·파츠 합성 시간을 별도 표에 남긴다. 호출 경로의 자체 wall 시간은 가장 가까운 계측 구간에 한 번만 집계한다. 그림자 준비에는 캐스터 표면 생성이 포함되며 그 밖의 모션 비용은 기타로 표시한다. 각 행에서 `flamegraphs/frame-<번호>.svg`를 열 수 있다. 해당 호출 경로만 보존하며 직접 조작의 기존 최근 3,600프레임 보존 범위를 따른다.
- 직접 조작의 예산 초과 프레임은 대화창 그리기를 텍스트·필터 폴리곤·스캔라인·기타로 나눠 `dialogue_timings_ns`와 Markdown 표에 남긴다. 텍스트에는 `rich_text` 안의 글자 측정과 배치가 포함된다. 스캔라인 내부의 호출은 스캔라인에만 집계하며 HUD 레이아웃 사전 탐색과 다른 패널 비용은 제외한다.
- `draw_breakdown.combat_activity`는 **측정 구간 update 직후**의 생존 적 수·양측 투사체 수 평균/최대, 전투 진행·Overdrive 프레임 수와 마지막 적 렌더링 통계를 기록한다. 마지막 렌더링 통계는 전체 평균이 아니다. 적 사망·전투 종료로 부하가 낮아진 구간을 확인한다.
- 기본 계측에 `update.total`을 추가한다. `--detail`에서 `update.targets`, `update.guns`, `update.hud`, `update.encounter`, `update.enemies.*`, `world.enemies`, `world.gun_effects`를 구분한다. `update.enemies._move`는 다수 적 이동·밀어내기 호출을 포함한다. 중첩 구간은 합산하지 않는다. 준비 프레임과 반복 초기화 내부 호출은 이 구간 집계에서 제외하지만 프레임 작업 시간에는 반복 초기화를 포함한다.
- 보고서는 p50/p95/p99·최대 프레임 시간, 예산 초과율, 처리 구간, 조건별 각 회차를 표시한다. 병목 확정이나 자동 최적화를 수행하지 않는다. cProfile·상세 계측 결과로 FPS 목표 달성을 확정하지 않고 같은 조건의 기본 계측 실행과 함께 검토한다.

기본 프로필은 `samples/hardware_profile_benchmark/profile.json`이다. 최소 사양 검증 기준은 i3-10100·UHD 630·RAM 8GB·SSD 256GB에서 FHD 60FPS이며, **현재 PC를 해당 장비 성능으로 보정한 것이 아니다.** 권장 목표는 FHD 165FPS이며 구체적인 부품은 미정이다. 현재 기본 제한은 논리 CPU 8개·Job CPU 시간 상한 50%·프로세스/Job 커밋 상한 2048MiB다. 메모리 상한은 사용자가 지정한 2GiB 여유이며, 자원 사용량 절감이나 목표 예산 충족을 뜻하지 않는다. 8개 논리 CPU의 affinity는 4코어/8스레드의 구조나 성능을 재현하지 않는다. P/E 코어 구성·클럭·캐시·메모리 대역폭·GPU 처리량·저장 장치 속도는 바뀌지 않으며, 전체 RAM 8GB 환경도 에뮬레이션하지 않는다.

## 자원 제한

- 부모가 테스트 자식을 시작하고, 자식은 게임·Pico2D import 전에 stdin 신호를 기다린다. 부모는 Windows Job과 affinity를 적용하고 조회 결과가 요청과 일치할 때만 신호를 보낸다. 제한을 적용하지 못하면 종료한다.
- `--logical-cpus 8`, `--cpu-percent 50`, `--memory-mib 2048`로 덮어쓴다. 이전 1GiB 상한을 별도 확인하려면 `--memory-mib 1024`를 사용한다. 현재 허용된 CPU 중 낮은 번호부터 선택한다. CPU 번호와 실제 상한은 보고서에 남긴다. 다중 processor group의 전체 코어 선택은 구현하지 않았다.
- CPU 상한은 스케줄링 구간의 실행 시간 할당량이다. 소진하면 다음 구간까지 멈출 수 있다. 느린 CPU의 명령 처리 속도와 같지 않다. 50%가 메인 스레드를 절반 속도로 만든다는 뜻도 아니다.
- 메모리 상한은 물리 RAM이나 VRAM이 아닌 **committed virtual memory**다. 프로세스/Job 전체에 적용한다. 기존 1GiB 게임 전체 예산의 모든 CPU/GPU 자원을 통합 제한하지 않는다. GPU 전용/공유 메모리는 WDDM 카운터를 별도 기록하며 private bytes와 단순 합산하지 않는다.
- 커밋 상한의 1/16과 128MiB 중 작은 값을 종료 여유로 둔다. 프레임 시작 전 Private Bytes가 이 구간에 들어오면 측정을 중단하고 그때까지의 결과와 `memory_stop`을 저장한다. Runner 명령줄의 `--preset combat_native`는 30기 교전을 CPU·커밋 제한 없이 실행한다.
- 전투 수치 커널은 NumPy가 초기화되기 전에 OpenBLAS 작업 스레드 기본값을 1로 둔다. 이동·탄환의 Numba 커널은 같은 경로를 사용한다. 호출자가 지정한 OpenBLAS·OpenMP 스레드 설정과 이미 초기화된 NumPy를 존중한다.
- Job 핸들을 닫으면 그 Job의 자식만 정리한다. Codex·Runner 부모나 컴퓨터 전체의 CPU·전원·RAM 설정은 바꾸지 않는다.
- Windows API 의미는 [CPU rate control](https://learn.microsoft.com/en-us/windows/win32/api/winnt/ns-winnt-jobobject_cpu_rate_control_information), [extended limits](https://learn.microsoft.com/en-us/windows/win32/api/winnt/ns-winnt-jobobject_extended_limit_information)를 따른다. 별도 psutil/pywin32 설치는 필요 없다.

## UHD 630 검토 프로필의 검사 범위

기본 Combat·Movement는 플레이어 스킨 메시와 PBR을 실제 GPU에서 실행하며 CPU·커밋 제한을 적용한다. UHD 630 기능 가드는 `--gpu-profile uhd630_gl45_conservative`로 선택한다.

[Intel 명세](https://www.intel.com/content/www/us/en/products/sku/199283/intel-core-i310100-processor-6m-cache-up-to-4-30-ghz/specifications.html)의 OpenGL 4.5를 기준으로, 현재 프로젝트가 쓰는 기능만 허용한다. `uhd630_gl45_conservative`라는 이름은 **UHD 630 실기의 전체 cap 덤프나 드라이버 에뮬레이터**를 뜻하지 않는다. 수치들은 실기 확인 전의 보수적인 검사 상한이다. Compute·SSBO·Instancing·BC7을 사용할 수 있다.

| 검사 항목 | 상한·정책 |
| --- | --- |
| GL 진입점 | 현재 프로젝트의 검토된 함수 목록. 새 함수·벤더 전용 함수는 차단 |
| GLSL | 450 이하, 확장의 require/enable/warn 차단 |
| 2D 텍스처 | 한 변 16,384px 이하 |
| 활성 텍스처 단위 | 16개 이하 |
| 단일 버퍼 할당 | 128MiB 이하. SSBO 외 버퍼에도 적용하는 보수적 정책 |
| SSBO binding | 8개 이하 |
| Compute dispatch | 축마다 65,535 이하 |
| Compute local size | 숫자로 선언한 축 1,024/1,024/64 이하, 총 1,024 이하 |
| shared memory 질의 | 32KiB 이하로 제한. 셰이더 실제 선언 용량 분석은 제외 |

호스트가 더 낮은 cap이면 올리지 않는다. `actual_caps`와 `effective_caps`를 따로 기록한다. 실제 GPU 이름과 버전을 위장하지 않는다. 프로젝트 공통 `bind_gl` 및 SDL 텍스처 생성 3경로를 검사한다. SDL 내부 GL 호출, 전체 GLSL 자원 사용량·매크로로 만든 local size, GL 상수·형식 전체, 드라이버 특이 동작은 완전히 검증하지 않는다. [OpenGL 명세](https://registry.khronos.org/OpenGL/specs/gl/glspec45.core.pdf)의 전체 적합성 검사를 대체하지 않으며, 실제 UHD 630 실행 검증이 필요하다.

## 계측과 결과

- 직접 조작은 WASD·마우스 조준·좌클릭 공격·Shift 대시·Space 부스트 등 기존 입력을 그대로 받는다. Esc는 일시정지이며 **창 닫기로 종료·결과 저장**한다. F3/F4 에너지 조절·E/F 무장/로드아웃 등 기존 HUD 입력도 전달한다. 자동 공격·자동 초기화는 하지 않는다.
- 직접 조작은 `--frames`를 생략하면 시간 제한 없이 실행한다. 직접 조작과 자동 측정 모두 창 제목에 최근 약 1초 FPS, 직전 프레임의 HUD·월드 ms, 최신 프로세스 RAM Working Set과 GPU 메모리를 표시한다. GPU는 WDDM 전용·공유 값 또는 DXGI 로컬 값을 보여 준다. 현재 저장 설정을 결과 폴더로 복사해 사용하며 사용자 설정 파일은 건드리지 않는다. 품질을 고정하려면 `--quality`로 등급을 지정한다. 이름별 해상도는 현행 설정을 따르고 실제 아틀라스 `divisor`를 함께 기록한다.
- `--mute`는 효과음을 초기화하지 않고 계측하며 결과의 `audio_muted`에 적용 여부를 기록한다.
- `--upscale-aa off` 또는 `--upscale-aa smaa`는 계측용 설정 복사본에서 직접 OpenGL 월드 안티앨리어싱을 지정한다. `world_smaa` 보고 항목은 준비 프레임을 포함한 실행 횟수·타깃 해상도·저장 바이트를 기록한다. `--gpu-passes`는 `world_smaa`의 세 패스를 함께 재며, 전체 Draw GPU 시간은 별도 실행에서 기록한다.
- 장시간 조작 시 프레임·GPU 표본은 최근 최대 3,600개만 보관한다. `observed_fps`·분포·목표 판정은 그 표본 구간, `session_observed_fps`와 `total_measured_frames`는 전체 측정 세션이다. HUD/월드 구간 집계는 측정 시작부터 전체 세션을 포함한다.
- 직접 조작에서는 `--detail`과 관계없이 보존 표본 중 작업 예산을 넘긴 각 프레임에 실제 발사 수·총기 슬롯, 백웨폰 미사일 발사 수, 로드아웃 전환 시작·적용과 현재 상태를 붙인다. 예열 이후부터 기록하며 입력이 거절되거나 공발이면 발사 기록을 남기지 않는다.
- Markdown의 **느린 프레임과 전투 이벤트** 표는 프레임 번호, 측정 시작 이후 초, 작업 시간, 실제 이벤트와 함수별 포함·자체 wall 시간 및 호출 수를 함께 표시한다. 자체 시간 기준 상위 5개와 이벤트에 해당하는 함수를 보여 준다. `benchmark.frames[].function_timings_ns`에 계측한 모든 함수가 있고 각 값은 `[호출 횟수, 포함 ns, 자체 ns]`다. `function_scopes`는 구간 이름과 함수 이름을 연결한다. 자체 시간은 계측한 하위 호출을 뺀 값이며 계측 오버헤드와 드라이버의 내부 실행 시간은 따로 보정하지 않는다.

- 기본은 FHD 1920×1080, 최소 목표 60FPS 제한, VSync 꺼짐이다. 권장 목표의 시간 예산은 `--target-fps 165`로 선택한다. `--unpaced`면 프레임 대기를 없앤다. `--target-fps`는 자동 갱신 시간과 프레임 예산을 같이 바꾼다. 일반 게임 실행의 60FPS 기본값은 유지한다.
- 직접 조작은 실제 프레임 경과 시간으로 갱신한다. `--auto`만 고정 `1 / target_fps`초로 레벨 3 공격을 유지하고, **측정 시작을 기준으로** 시뮬레이션 2초마다 초기화한다. 기본은 `1/60`초이며 권장 목표는 `1/165`초다. 자동 시험은 종료 이벤트만 반영하며 렌더가 느리면 시뮬레이션도 실제 시간보다 느리다. catch-up 테스트는 아니다.
- 기본 준비는 120프레임이며 자동 시험의 기본 측정은 600프레임이다. 초기 셰이더 준비와 에셋 로딩은 전투 프레임에서 제외하고 `load_seconds`에 따로 기록한다. 이 값은 전체 프로세스 시작 시간이 아니다.
- `work_ms`는 이벤트·갱신·그리기 제출·present의 wall 시간이다. 대기는 `interval_ms`에 포함한다. `observed_fps`는 샘플링 비용을 포함한 측정 구간 전체 시간으로 계산한다. 계측 오버헤드는 별도 보정하지 않는다.
- p50/p95/p99, 선택한 프레임 예산(최소 약 16.67ms·권장 약 6.06ms)의 초과 횟수·비율, 전체 완료 여부를 함께 기록한다. `target_met`은 측정 완료·work 초과 0회·실측 FPS가 목표의 99% 이상일 때만 참이다. 기능 위반이 있으면 `status=feature_violation`이므로 성공한 실행으로 해석하지 않는다.
- `GL_TIME_ELAPSED`는 draw와 SDL flush 구간이며 제출 간격도 포함할 수 있다. CPU wall 시간이나 GPU 전용 실행 시간과 같지 않다. HUD와 월드는 공통 `TimingRecorder`로 측정 구간만 분리한다.
- 직접 조작 결과는 `report/interactive/<시각>/`에 저장하고, `report/직접조작.md`는 기존 폴더를 포함해 `input_mode=interactive` 보고서만 모아 링크한다. 기본 자동 결과는 `output/performance/hardware_profile/<시각>/`에 저장한다. `--output`으로 새 폴더를 지정할 수 있다. 각 실행 폴더에 `report.json`, 시각을 붙인 Markdown, `limits_final.json`, `timings.json`을 함께 남긴다.

## HUD·월드 병목 분석

전투 HUD의 화면 패널 배경과 스캔라인 배치는 `hud.panel_backgrounds`, 실제 스캔라인 제출은 `hud.submit.scanlines`에서 확인한다. 전환·피격 블러의 별도 제출은 해당 호출 경로를 함께 확인한다.

지면 효과 대조는 다음 명령을 사용한다. `--auto-dash`는 자동 반복마다 오른쪽 이동과 대시를 유지해 입자 부하를 만든다. 생략한 기존 자동 입력은 유지한다. 지면 입자 난수 상태는 각 조건 시작에 같은 상태로 복원한다. 게임의 정상 초기화 규칙은 바꾸지 않는다.

```text
python tests/hardware_profile_benchmark.py --scenario combat --auto --auto-weapon smg --auto-dash --quality low --detail --compare ground_individual ground_batched --rounds 2 --warmup 60 --frames 240
```

`ground_individual`은 파티클별 uniform·쿼드 제출, `ground_batched`는 공통 아틀라스·인스턴스 제출이다. 앞·뒤 레이어와 입자 순서는 유지한다. `draw_breakdown.ground_effects_backend`, `ground_effects_per_frame`에 실제 경로와 입자·드로우·업로드 bytes·CPU 버퍼 재할당의 프레임 평균을 기록한다. 입자는 앞·뒤 레이어 제출 합계이므로 두 레이어에 걸친 공간 분할 입자는 중복 집계될 수 있다. `--detail`에서는 `world.ground_effects` wall 시간도 기록하고 Markdown에 조건별 표를 만든다. 상세 계측·CPU 제한을 포함한 결과이며 전체 게임 FPS 개선과 해당 구간의 절감량을 구분한다.

기본 배치 경로는 입자당 28개 float를 재사용 버퍼에 직접 기록한다. 연기·쓸림처럼 `depthMode=0`인 입자는 셰이더에서 발사점 거리를 사용하지 않으므로 발사점 화면 투영을 생략한다. 공간 분할 입자는 기존 투영과 앞·뒤 판정을 유지한다.

`--detail`은 입자 처리, GL 업로드 준비·호출, 뷰포트·클립, 제출, 상태 복원으로 나눈다. `--ground-effects-detail`은 앞·뒤 레이어를 각각 열고 입자 선별·아틀라스 영역·위치·투영·깊이 분할·색과 페이드·버퍼 패킹·GL API를 세분화한다. `ground-effects-flamegraph.svg`를 전체 Flamegraph와 함께 생성한다. 확인한 계측 자체 시간은 `ground.detail_probe_overhead`에 표시한다. 세분화 실행의 프레임 시간은 성능 판정용 가벼운 실행과 따로 해석한다. `--gpu-passes`는 배치의 `glTexSubImage2D`와 `glDrawArraysInstanced`에 GL 시간 질의를 붙인다. 제출 스레드의 API 경과 시간과 비교할 때 같은 입력으로 별도 실행한다.

```text
python tests/hardware_profile_benchmark.py --auto --detail --frames 660 --warmup 90
python tests/hardware_profile_benchmark.py --auto --full-call-frames --frames 330 --warmup 90
python tests/hardware_profile_benchmark.py --auto --compare baseline no_hud no_trail no_ui_blur no_camera_blur no_actor_blur no_rings --rounds 2 --frames 330 --warmup 90
python tests/hardware_profile_benchmark.py --auto --quality medium --compare cpu_trail compute_trail --rounds 2 --frames 660 --warmup 90
python tests/hardware_profile_benchmark.py --auto --compare no_hud_batch baseline --rounds 2 --frames 360 --warmup 120 --unpaced
```

`--detail`은 HUD 표시/패널 사전 순회·구성 요소·월드 지형/그림자/Trail/잔상/기체/지면 효과·블러 준비/합성 시간을 구분하고 SDL 호출 수를 센다. `draw_breakdown.timings`의 중첩 구간은 합산하지 않는다. 상세 계측 오버헤드를 포함하므로 실제 절감량은 별도 대조를 우선한다. 플레이어 메시의 논리 GPU 저장량과 제출 횟수는 보고서의 `player_mesh`에서 확인한다.

`--variant`는 테스트 프로세스에서만 해당 표시를 생략한다. 게임 규칙·판정·제품 설정 변경이 아니다. `--compare`는 한 번 로드한 같은 장면·설정에서 여러 조건을 순차 실행하고 홀수/짝수 회차의 순서를 뒤집는다. 중간에 파일을 편집해도 이미 로드한 장면을 다시 읽지 않는다. 기본 조건마다 준비 프레임을 실행해 캐시를 준비한다. 보고서의 `comparisons`와 `progress.jsonl`에 각 결과를 남기고 `config_snapshot`에 실제 사용 설정을 기록한다. 맨 위 benchmark는 마지막 실행 조건이며 비교 평균이 아니다.

`no_hud_batch`는 표시를 생략하지 않고 HUD 큐만 끈다. baseline은 같은 도형을 연속 상태별로 묶고 정점·인덱스·사각형 버퍼를 재사용한다. `hud_batch_enabled`는 활성 여부, `hud_batch_last`는 마지막 HUD 배치의 요청·실제 제출·버퍼 할당 수다. 마지막 배치 값은 측정 전체의 평균이 아니다. 큐를 끈 경우 마지막 배치 값은 null이다. 상세 SDL 호출 수에는 `SDL_RenderFillRects`도 포함한다. 큐를 켜기 전의 다른 소스·품질 결과와 이 대조를 합산하지 않는다.

`--compare baseline shared_hud_panel_atlas`는 개별 패널 마스크와 블렌드별 공용 페이지 후보를 비교한다. native GL에서만 적용하며, 페이지 한도는 합계 8MiB이고 가득 찬 뒤에는 개별 텍스처를 쓴다. 표시 순서·노이즈·클립·블러를 보존한다. 기본 적용은 보류 상태다. 제출 횟수 감소와 시간 절감을 구분하고, 상세 계측 없는 반복 실행을 먼저 비교한다. [구현 범위와 검사](performance_timing.md)

블러 대조는 UI 영역 필터·카메라 월드 필터·기체 시간축 셔터를 각각 구분한다. 잔상 자체나 프레임 보간을 끄는 조건은 아니다. `--detail`은 등록된 구간을 재고 `--full-call-frames`는 별도 실행에서 전수 호출을 기록한다. 둘을 동시에 켜지 않는다. 두 옵션의 결과는 계측 오버헤드가 있어 FPS 판정용으로 사용하지 않는다. 전체 draw의 GPU elapsed는 기록하지만 세부 항목별 GPU 전용 시간은 아직 측정하지 않는다.

`cpu_trail`과 `compute_trail`은 같은 전투·판정을 유지한 채 정점 생성 경로만 바꾼다. `trail_backend`와 `trail_fallback`으로 실제 Compute 사용을 확인한다. 현재 기본 baseline은 Compute이며 이전 CPU 기본 기록과 구분한다. 이 가드는 UHD 630 처리량을 에뮬레이션하지 않는다.

## 다른 프로그램 연결

### 총기 효과·HUD 배치 계산 대조

```text
python tests/hardware_profile_benchmark.py --scenario combat --auto --auto-weapon smg --auto-overdrive --quality low --compare previous_render_paths cpu_gun_effects full_hud_probe baseline --rounds 2 --warmup 60 --frames 180
```

- `baseline`은 OpenGL 총기 효과 인스턴싱과 전투 HUD의 배경·스캔라인 범위 동시 수집을 사용한다. `separate_hud_panel_layout`은 배경을 그리기 전에 패널 배치만 별도로 조사한다. `full_hud_probe`는 조사에 전체 내용 계산 경로를 사용한다. `cpu_gun_effects`는 총기 명중·폭발·불똥을 SDL 정점 생성으로 되돌린다. `previous_render_paths`는 `cpu_gun_effects`와 `full_hud_probe`를 함께 선택한다. 진단 프로세스에서만 적용하며 종료 시 원래 객체 참조를 복원한다.
- 상세 업데이트 계측은 플레이어 이동·전투, 카메라, 오디오, 지면 효과와 HUD 타깃 갱신을 분리한다. 직접 조작 표본의 `benchmark.frames[].update_thread_cpu_ms`는 업데이트 호출 스레드의 CPU 사용 시간이다. Windows는 짧은 구간을 비교할 수 있도록 `update_thread_cpu_cycles`도 기록한다. CPU 사이클은 원시 수치로 비교한다. 같은 프레임의 `update_ms`에는 OS 선점과 대기가 포함된다. [Windows 스레드 사이클](https://learn.microsoft.com/en-us/windows/win32/api/realtimeapiset/nf-realtimeapiset-querythreadcycletime)
- OpenGL 총기 효과는 효과당 실수 8개(32bytes)를 재사용 데이터 배열에 채운다. 고정 삼각형 연결과 명중·폭발·불똥의 정점 전개·회전·확대·페이드는 Vertex Shader가 처리한다. 효과 종류별 최대 3회 제출이며 픽셀 해상도·원 분할 수는 유지한다. 비 OpenGL 렌더러는 기존 SDL 경로를 사용한다. 탄환 Trail·총구 화염의 SDL 정점과 인덱스 배열도 재사용한다.
- `tests/automated/test_gun_contact_instances.py`의 실제 GPU 검사는 `FDRIVE_GPU_TESTS=1`을 지정해 선택 실행한다. 카메라·클리핑·렌더 타깃·수명·제출 실패 시 GL 상태 복원을 SDL 경로와 대조한다. `test_ui_v2_panel_layout.py`는 패널 범위의 현재 프레임 일치와 내용 생략·예외 복원을 검사한다.
- `--compare no_hit_shockwaves baseline`은 명중·피격 충격파 표시만 생략한 대조다. 피해·충격파 수명 갱신은 유지한다. `--detail`의 `world.hit_shockwaves`는 실제 표시가 있던 호출을 집계하며, 보고서의 프레임당 시간은 표시 없는 프레임도 분모에 포함한다. `test_hit_shockwaves.py`와 기존 도형 인스턴싱의 GPU 검사는 `FDRIVE_GPU_TESTS=1`로 선택한다.
- Overdrive 표현 분리는 `--compare baseline no_overdrive_shake no_overdrive_afterimage no_overdrive_screen no_overdrive_blend`로 수행한다. 앞의 세 조건은 각각 흔들림 진폭·이전 화면 합성·전체 화면 타깃 합성을 생략한다. `no_overdrive_blend`는 HUD 팔레트만 즉시 Overdrive 색으로 전환하고 다른 표현의 진행은 유지한다. 제품 설정을 바꾸는 옵션이 아니다. 자동 입력은 2초마다 Overdrive를 다시 시작하므로 색 보간 비용의 반복 비율이 실제 10초 유지 전투와 다르다. 상세 SDL 생성 호출과 프레임 분포를 함께 확인한다.
- 현재 기본 HUD는 색과 무관한 마스크 캐시다. `--compare baked_ui_colors baseline`은 동일한 색 보간·흔들림·잔상·게임 입력을 유지하고 텍스처의 색 굽기/표시 시점 tint만 바꾼다. 준비 프레임을 포함해 같은 렌더러 캐시를 사용하며 조건별 키는 두 경로를 구분한다. `SDL_CreateTextureFromSurface`의 잔여 호출에는 피해·HP 등 실제 문자열 변경이 포함될 수 있다. 색 보간 제거 대조와 이 결과를 혼합하지 않는다.

재사용 모듈은 `ferrial_drive/diagnostics/`에 있다. `resource_limits.ResourceLimits/WindowsJobLimits/run_gated_child/wait_for_limits`로 제한 적용을 구성한다. 자식 진입점은 게임 import 전에 반드시 게이트를 기다린다. 제한 없는 일반 실행과 분리한다.

캔버스를 만든 뒤 리소스를 불러오기 전에 `gpu_profile.Uhd630Profile(pico)` 범위를 열고, 리소스를 닫은 뒤 범위를 끝낸다. GL 함수는 같은 모듈의 `bind_gl`로 가져온다. `frame_benchmark.benchmark_program`은 공통 `update/draw/running` 실행 규약과 열린 `PicoCanvas`에 연결한다. 창과 `enter/exit`는 호출자가 소유하며 모듈 import는 창이나 제한을 만들지 않는다.

기본 도형·플레이어 1기 훈련장과 `combat`의 현재 설정 배치를 측정한다. 수백 기·여러 에셋 기종과 QHD는 별도 시나리오로 측정해야 한다. 실기 보정 전 결과를 i3-10100/UHD 630의 FPS로 환산하지 않는다.

## 플레이어 메시 배치·텍스처 비교

`--auto --combat-cycle`은 고정 입력으로 원형 조준, 이동과 검·총 스왑을 반복한다. `--mesh-catalog`로 원본 또는 저폴리 메시를 선택하고 `--mesh-texture-size`만 바꿔 256²·512²를 대조할 수 있다. 그래픽 품질과 SMAA, 적 수와 자원 제한을 고정한다.

```powershell
python tests/hardware_profile_benchmark.py --scenario combat --enemy-count 180 --player-hp 100000 --mute --auto --combat-cycle --quality medium --upscale-aa off --warmup 45 --frames 180 --mesh-catalog data/runtime/player_mesh/lod_r02_256/catalog.json --mesh-texture-size 256
```

비교를 반복할 때 조건 순서를 바꾼다. 상세 Flamegraph는 별도 실행에서 `--detail`로 기록하고 패스별 GPU 시간은 `--gpu-passes`를 함께 지정한다. `player_mesh` GPU 구간은 본체·잔상·미사일의 색상 패스와 합성을 포함하고, `player_mesh_shadow`는 광원 깊이와 지면 그림자 합성을 포함한다. GPU 경과 시간은 호출 단위 집계다.

보고서는 본체·그림자·잔상·투사체의 제출 수를 구분한다. 메시 저장량은 정점·인덱스·재질 배열·재사용 타깃의 논리 GPU 바이트이며 어댑터 메모리 표본과 구분한다. [실행 결과](../ai-dev-log/2026-11-23-player-mesh-lod.md)
## 함수별 메모리 계측

같은 프리셋의 **프레임 구간별 메모리 변화** 표는 `update`, `draw_submit`(SDL flush 포함), `present`(후처리 포함), `report_sample`의 Working Set·Private Bytes 순변화와 최대 증가 프레임을 보여준다. 보고서 표본 저장은 프레임 행 생성·상세 추적 결과 보관·30프레임 주기 자원 수집을 포함한다. 워밍업·입력 처리·프레임 대기·종료 후 파일 쓰기는 이 표에서 제외한다. `benchmark.frames[].phase_memory`는 보존된 프레임별 바이트, `benchmark.phase_memory`는 전체 측정 구간 집계다. update와 하위 함수 표에는 중첩 구간이 있다.

Combat Test의 하드웨어 벤치마크 체크박스는 30기·180기·1,000기에 `--memory-paths`를 기본으로 사용한다. 프리셋 없이 직접 조작 교전을 실행할 때도 `--memory-paths`를 추가할 수 있다. 상세 시간 계측도 함께 켜진다. 창을 닫으면 보고서에 `update.enemies.advance`, `update.targets`, `update.hud.world_view`의 호출 경로별 Working Set·Private Bytes 순변화가 표시된다. 여러 번 호출된 경로는 프레임 안에서 합산한다.

JSON의 `benchmark.frames[].memory_paths`에 빠른 프레임을 포함한 보존 구간의 프레임별 변화량(바이트)이 남는다. `draw_breakdown.memory_paths`는 전체 유효 프레임을 누적한다. 선택 경로 밖은 같은 프레임에서 나머지 시간에 관측된 변화이며 워밍업과 프레임 사이의 보고서 기록은 제외한다. 값에는 다른 스레드의 작업과 OS의 페이지 상주 변동이 포함된다. 개별 할당의 소유자는 별도 힙 추적으로 확인한다.

적 진행·표적·두 HUD 시야 외에도 HUD 갱신, 피해 숫자와 입자, 오디오, 궁극기 적중 처리, 월드·적·지면 효과·HUD 그리기의 경계에서 메모리를 읽는다. 중첩 호출 동안 부모 경로의 메모리 집계는 멈춘다. 이 옵션은 경계마다 프로세스 카운터를 조회하므로 일반 프레임 비용은 별도 실행으로 측정한다.

## 군집·메시 내부 구간

`--detail`의 `world.hit_shockwaves.rings`와 `world.hit_shockwaves.orbs`는 각각 총탄·궁극기 고리와 월드 에너지 오브의 화면 선별·버퍼 작성·제출 경과를 기록한다. 두 구간은 `world.hit_shockwaves`에 포함된다.

`--detail`은 `world.enemies.cull`, `world.enemies.prepare_bodies`, `world.enemies.draw_near_shadows`, `world.enemies.draw_bodies`와 그 아래 군집 본체 제출을 구분한다. `update.enemies.compiled_step`은 공간 버킷 구축·이동·근접 탐색을 포함하는 컴파일된 커널이며 연속 레코드의 네이티브 투사체 이동과 Python 피격 이벤트 전달은 `update.enemies.projectiles`로 기록한다. `player.mesh.sample`, `player.mesh.world_pose`, `player.mesh.palette`는 요청한 포즈의 시간 보간, 골격 계층 계산, 스키닝 행렬 생성을 나타낸다. 포함 시간과 자체 시간을 따로 읽는다.
- 군집 이동 배치의 공격 대기·회수 중 타이머 감소만 필요한 적은 `update.enemies.compiled_step` 안에서 처리한다. 새 공격, 단계 전환 및 아직 명중 판정이 필요한 활성 근접 공격은 출현 순서대로 Python 전투 이벤트 경로에서 처리한다. 전후 비교는 이 두 경로를 포함하는 `update.enemies.movement_step`으로 확인한다.

## 표적 배열 경로 선택

교전 HUD의 시야·레이더 접촉 판정, 거리 교체 판정과 커서 최근접 선택은 `columns` 하나만 쓴다. NumPy 배열이 교전 표적 좌표의 원본이며 적 수와 관계없이 같은 경로로 동기화한다. HUD 항목에는 좌표를 쓰지 않는다. 훈련 표적은 dict 좌표를 쓴다. 항목에 좌표를 기록하던 이전 방식은 `tests/automated/legacy_target_sync.py`의 테스트 전용 기준으로만 남는다. 보고서의 `target_backend`는 항상 `columns`다.

## 생존 적 수별 구간

교전 벤치마크는 계측 옵션과 무관하게 프레임마다 `alive_enemies`, `enemy_projectiles`, `combat_result`를 기록한다. 단계 시간을 잰 뒤에 읽으므로 단계별 시간에는 포함하지 않는다. 보고서의 `생존 적 수별 구간`은 교전 중 프레임을 0·1·2~10·11~100·101~500·501기 이상으로 나누고 교전 종료 뒤는 따로 둔다. 보존한 최근 프레임 전체를 사용한다. `느린 프레임과 전투 이벤트`와 함수별 시간(`function_timings_ns`)은 작업 예산을 넘긴 프레임만의 값이므로 구간의 대표값으로 쓰지 않는다.

## 그린 적 수별 구간과 GPU

프레임마다 `drawn_enemies`(화면과 여유 200px 안의 그리기 대상)를 기록한다. GPU 질의를 켠 실행은 늦게 도착한 결과를 측정한 프레임의 `gpu_draw_ms`에 넣고, 도착하지 않은 프레임은 값을 비운다. 보고서의 `그린 적 수별 구간`은 CPU 단계와 GPU 경과를 나란히 보여 준다. GPU 값은 draw+flush의 GL_TIME_ELAPSED라 단독으로 GPU 병목을 확정하지 않는다.

## 군집 backend 선택

`FDRIVE_CROWD_BACKEND=python|cpp|arrays`. 기본은 `arrays`이며 보고서의 `crowd_backend`에 실제 경로를, 대체했으면 `crowd_backend_reason`에 사유를 기록한다. `crowd_array_path_last`는 마지막 프레임이 배열 구성을 사용했는지 나타낸다. 값이 다른 실행은 반복 편차 판정에 섞지 않는다.
