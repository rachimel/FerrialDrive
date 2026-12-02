# 공통 성능 계측

`draw_submit_ms`는 그리기 단계 전체의 경과이며 `draw_call_ms`(`program.draw()`)·`draw_flush_ms`(렌더러 flush)·`draw_measure_ms`(그리기 전후의 GPU 질의·단계 메모리 조회·스레드 시계 등 측정용 호출)의 합이다. 게임 그리기 호출에는 적 선별·포즈·HUD/텍스트 구성·버퍼 작성·업로드·GL 호출과 내부 대기, 선택한 계측의 비용이 포함된다. 순수 GL 명령 제출 비용이나 전부 네이티브 이식으로 제거할 수 있는 시간으로 해석하지 않는다. `present_ms`는 별도다. CPU 스레드 실행 시간·준비 함수·GL 호출 경계·GPU 패스를 함께 확인하고 필요 작업·중복 작업·관측 비용을 구분한다.

보고서의 **그리기 단계 분해** 표는 위 세 구간과 직접 잰 계측 비용을 보인다. `update_record_ms`·`draw_record_ms`는 함수 구간의 시간 기록 비용, `update_memory_read_ms`·`draw_memory_read_ms`는 단계·호출 경로의 메모리 카운터 조회 시간이다. 계측 비용은 각 단계 시간에 포함된 값이라 단계에 더하지 않는다. 기록 비용은 함수 구간 시간에서 제외돼 있고 메모리 조회는 함수 구간 시간에도 남는다. 감싼 함수의 진입·복귀, 보조 계측(적·GPU 단계·GL API), 대화창·아틀라스 래퍼, 캐시·대기 변화는 분리하지 않으므로 값을 빼서 계측 없는 시간을 만들지 않는다. 함수 구간 계측을 설치하지 않은 실행의 해당 항목은 미측정이다. 처리 구간 표는 일시정지·메뉴를 포함한 전체 측정 프레임의 평균이고 직접 조작의 프레임 분포는 최근 최대 3,600개다. 두 대상이 다르면 값을 빼거나 비율로 만들지 않는다.

30프레임 간격의 자원 표본은 단계 시간을 잰 뒤에 실행되며 어느 단계 시간에도 들어가지 않는다. DXGI 조회는 로딩 직후·측정 종료 후와 PDH의 전용·공유 값이 모두 없는 표본에서만 실행한다. 원자료의 `dxgi_sampling=outside_frames_or_pdh_missing`이 이 방식을 표시하며 이때 DXGI 최대 표본은 프레임 중의 피크가 아니다.

PyOpenGL의 GL 호출별 오류 검사는 게임·직접 실행 테스트(Combat Test 포함)·벤치마크에서 끈다. 자동 검사(`python -m unittest`, 또는 `tests/automated`·`tests/rendering`의 파일 직접 실행)에서만 켠다. `FDRIVE_GL_ERROR_CHECK`를 지정하면 `0`은 끄고 그 밖의 값은 켜며 이 판정보다 우선한다. PowerShell 창에 지정한 값은 그 창의 이후 실행에도 남는다. 설정은 `ferrial_drive` 패키지를 불러올 때 적용되므로 그보다 먼저 `OpenGL.GL`을 불러온 프로그램에는 적용되지 않는다. 벤치마크 보고서의 **PyOpenGL 호출별 오류 검사** 항목은 설정값이 아니라 실제 연결 상태다. 끈 상태에서는 프레임 중의 PyOpenGL GL 오류가 예외가 되지 않는다. 런타임 메시·인간형 인스턴스 타깃·군집 버퍼를 만든 직후의 명시적 확인은 두 설정에서 모두 실행한다. 직접 묶은 GL 함수는 이 설정의 대상이 아니다. 끈 상태와 켠 상태의 보고서 ms는 서로 다른 조건이다.

켬·끔 비교는 `python -m ferrial_drive.diagnostics.gl_error_check_ab`로 실행한다. 검 교전 고정 입력을 번갈아 재생하며 회차마다 순서를 뒤집는다. 기본 `--mode plain`은 상세 계측과 GPU 질의를 끄고 조건별 4회, 301~650프레임을 비교한다. `--mode detail`은 조건별 2회의 구간 구성이며 두 모드의 ms는 서로 비교하지 않는다. 전원 모드가 최고 성능이 아니면 시작하지 않는다. 미완료, 실제 검사 상태 불일치, 게임 상태 차이, 실행 중 전원 모드나 코드·설정 변경이 있는 실행은 비교에서 제외한다. 결과는 `output/performance/<시각>_glcheck_<mode>/summary.md`에 쓴다. `--dry-run`은 순서와 명령만 출력한다.

상세 계측 없는 전체 프레임 대조는 하드웨어 벤치마크의 `--no-gpu-timer`로 전체 draw GPU 질의도 끈다. `--detail`, `--gpu-passes`, `--full-call-frames`, 체크포인트 캡처를 함께 사용하지 않는다. 기본 프레임 경과 측정·기록은 남으므로 문자 그대로 비용 0인 실행은 아니다. `gpu_timer_available=false`와 같은 입력·설정을 보고서에서 확인한다. GPU 패스와 전수 호출·픽셀 캡처는 별도 실행으로 분리한다.

## RenderDoc 인간형 타깃 진단

`ferrial_drive.diagnostics.renderdoc_capture <새 출력 폴더> export`는 기존 1,000기 재생의 프레임 600에서 인간형 입력을 저장한다. 현재 진단은 기존 `output/performance/enemy_1000_20261127/baseline_a/combat-input.json`을 요구하며 범용 자동화/필수 게임 입력이 아니다. `export`를 생략하면 주입된 RenderDoc으로 교전 캡처를 시도한다.

`mesh_target_replay <snapshot 폴더> <새 출력 폴더>`는 독립 Core 재현이다. `--flush`는 색상 clear 뒤 제출, `--flush-position before_clear|after_clear|after_draw`는 제출 위치 대조, `--skip-composite`는 bicubic draw·최종 blit 생략이다. `--capture`는 RenderDoc 주입 프로세스에서만 사용한다. 본편 프로필 전환이나 게임 전체 상태 복제가 아니다.

프로젝트 루트의 PowerShell에서 실행한다. 출력 폴더는 매번 새 경로를 지정한다.

```powershell
& 'C:\Program Files\RenderDoc\renderdoccmd.exe' capture --wait-for-exit --opt-hook-children --working-dir (Get-Location).Path .\.venv-capability-test\Scripts\python.exe -m ferrial_drive.diagnostics.mesh_target_replay <snapshot> <output> --capture
$env:FDRIVE_RDC_INPUT = '<RDC 절대 경로>'
$env:FDRIVE_RDC_OUTPUT = '<새 분석 폴더 절대 경로>'
$env:FDRIVE_RDC_KEEP_UI = '0'
$env:FDRIVE_RDC_FINAL_ONLY = '1' # 0이면 clear/draw별 읽음
$rdScript = Join-Path (Get-Location) 'ferrial_drive/diagnostics/renderdoc_inspect.py'
$rdProcess = Start-Process 'C:\Program Files\RenderDoc\qrenderdoc.exe' -ArgumentList @('--python', $rdScript) -WindowStyle Hidden -PassThru
$rdProcess.WaitForExit()
```

첫 실행 동의 팝업은 사용자 선택 후 다시 실행한다. 종료 코드와 `inspection.json`의 OpenFile/OpenCapture·error·원시 파일을 함께 확인한다. inspector는 RenderDoc 내장 Python에서 실행한다. `export_cpu_ns`, `capture_control_cpu_ns`, `offline_analysis_wall_ms`는 입력 저장·캡처 Start/End·오프라인 분석 비용이며 총 후킹/GPU/readback 오버헤드가 아니다. 이 실행의 FPS·API duration을 기본 성능에 섞지 않는다. [결과와 한계](../ai-dev-log/2026-11-27-renderdoc-human-target.md).

## 인간형 셰이더 부하 진단

픽셀 차이 추적은 `FDRIVE_SHADER_CAPTURE=<별도 출력 폴더>`로 600프레임의 인간형 깊이/색상 타깃과 적 종류별 합성 전후를 저장한다. 현재 1920×1080 고정 재생용이며 성능 비교에서 제외한다. `capture_cpu_ns`에 읽기/저장/clear 대조 비용을 별도 기록한다. `FDRIVE_SHADER_CAPTURE_CLEAR=inspect/finish/flush/legacy_only`는 색상 clear 직후 읽기/완료 대기/제출/추가 glClear 대조다. `legacy`는 읽기 후 추가 clear라 별도 효과로 해석하지 않는다. `FDRIVE_SHADER_CAPTURE_TARGETS=0`은 중간 읽기를 끄고 finish/flush/legacy_only만 실행한다. 기본 게임 경로에 적용하는 설정이 아니다. [78픽셀 후속 조사](../ai-dev-log/2026-11-27-humanoid-target-residue.md).

`FDRIVE_ENEMY_RENDER_PROBE=1`, `FDRIVE_GPU_STAGE_PROBE=end_flush`, `FDRIVE_SHADER_STATIC=1`과 기존 벤치마크 `--gpu-passes --mute --report-replay <입력>`을 함께 사용한다. `FDRIVE_SHADER_PROBE`를 아래 조건 중 하나로 지정한다. 프레임·예열·적 수·품질·해상도를 맞추고 조건별 별도 프로세스와 출력 폴더를 쓴다. 평상시에는 환경 변수를 지정하지 않는다.

- `reference`: 원본 프로그램. `control`: 진단 소스의 변경 분기를 컴파일 시점에 비활성화한 프로그램. 둘을 대조해 진단 코드 자체 영향을 확인한다. static 옵션 없는 동적 분기는 프로그램 복잡도 자체가 비용을 바꿀 수 있어 주 결론과 분리한다.
- `no_material`, `no_environment`, `no_textures`: 재질맵, 환경맵, 둘 모두의 읽기를 상수로 바꾼다. 마지막 이름도 self-shadow 깊이 조회나 SSBO 읽기를 제거한다는 뜻은 아니다.
- `simple_pbr`, `simple_pbr_no_textures`: GGX·직접광·Fresnel·coat 조합을 단순화하고, 후자는 재질/환경 읽기도 대체한다. 샘플 수·좌표 의존성을 유지하려는 조건이지만 결과 재질·점유율·드라이버 최적화까지 동일한 실험은 아니다.
- `depth_dedicated_full`, `depth_minimal`, `depth_sparse_weights`: 전체 셰이더의 깊이 전용 프로그램, 위치/스키닝만 남긴 깊이 프로그램, 여기에 0인 추가 웨이트를 건너뛰는 조건이다. `depth_no_clip`, `depth_no_write`는 타일 clip distance/깊이 쓰기를 비활성화한 변경 부하 대조다.
- `bicubic_no_samples`, `bicubic_one_sample`, `bicubic_no_blend`: 16회 읽기 대체, 한 번의 읽기와 알파 복원, blend 비활성화다. 화면·투명도·overdraw가 달라지는 진단이며 게임 품질 변경안이 아니다.

`stage_probe.shader_probe`에 프로그램/자원 준비 총 `setup_ns`와 실행 중 선택·복원 `runtime_control_cpu_ns`를 기록한다. 준비 시간은 측정 프레임 밖이며 실행 제어에는 예열이 포함될 수 있다. 단계/외곽 질의의 직접 CPU 비용과 별도로 보고하고, boundary flush는 외곽 질의의 부분 비용으로만 계산한다. GPU 질의의 장치 비용과 간접 캐시/스케줄 간섭은 완전히 제거하지 못한다. 변경 조건의 차이를 독립 ALU/TEX/ROP 비용으로 합산하지 않는다.

측정 결과와 한계는 [인간형 셰이더 비용 분석](../ai-dev-log/2026-11-27-humanoid-shader-cost.md), 로컬 `output/performance/shader_parts_20261127/`에 기록한다. CPU 전체 호출 자료와 GPU 실험은 별도 실행이며 GLSL 함수별 배타적 실행 시간을 Python 호출 추적으로 얻을 수 없다.

## 적 렌더 준비·HUD·종류별 GPU 진단

`FDRIVE_ENEMY_RENDER_PROBE=1`을 실행 환경에 지정하고 기존 하드웨어 벤치마크의 `--replay-slow-frames`로 CPU 준비 단계/HUD 하위를 기록하거나 `--gpu-passes`로 GPU timestamp를 기록한다. 두 실행과 `--full-call-frames` 전수 추적 실행은 분리한다. 평상시에는 환경 변수를 지정하지 않는다. 무음 측정은 `--mute`를 명시한다. 동일 `--report-replay` 입력·적 수·품질·해상도·프레임 설정을 유지한다.

- `draw_breakdown.enemy_probe.cpu_phases`: `(frame, phase, wall_ns, nested_probe_ns)`. 등록한 중첩 계측 비용을 뺄 때 `wall_ns - nested_probe_ns`를 사용한다. 단계 mark 기록 비용은 `mark_overhead_ns`다. 미측정된 래퍼 진입·타이머 호출의 잔여 비용은 남는다.
- HUD 하위는 `hud.detail.*`, 구성요소는 `hud.draw.*`, 배경은 `hud.panel_backgrounds`다. 클래스 메서드를 직접 조회하는 radar/colored_rects도 해당 클래스에서 감싼다. 포함/자체 시간·호출 수와 프레임별 P99를 구분한다. 공통 renderer 함수의 월드 호출을 HUD 전용 비용으로 합산하지 않는다.
- `gpu_samples`: `(frame, label, elapsed_ms)`. `humanoid.body`/`humanoid.shadow`, `medium.body`/`medium.effects`, mesh depth/color 및 실제 submit 근처를 분리한다. `medium`이 원거리형이다. 공유 군집 그림자와 compute는 임의로 종별 배분하지 않는다.
- GPU는 비동기 중첩 `GL_TIMESTAMP` 차이다. 부모/자식 합산 금지. CPU 명령 공급 공백·전송·의존성 대기가 포함될 수 있으며 순수 shader busy 카운터가 아니다. `shared.compute` 전체를 dispatch 비용으로 간주하지 않는다. 이 모드에서는 기존 외곽 enemy `GL_TIME_ELAPSED` 대신 timestamp `enemy.total`을 사용한다.
- `gpu_query_cpu_overhead_ns`는 질의 생성/발행/회수의 직접 CPU 경과다. GPU 질의 자체의 장치 비용과 간접 간섭은 분리하지 못한다. `gpu_pending`을 확인하고 미회수 질의를 누락 없이 보고한다.
- 전수 호출 추적의 범위·출력·한계는 [전수 호출 추적](#전수-호출-추적)을 따른다. 콜백을 빼도 평상시 성능으로 역산할 수 없다.

2026-11-27 실제 측정과 한계는 [적 준비·HUD·GPU 상세 분석 기록](../ai-dev-log/2026-11-27-enemy-hud-deep-profile.md)에 연결한다. 원시 출력은 로컬 `output/performance/enemy_1000_deep_20261127/`에 보존한다.

### 공유 compute와 인간형 내부 단계

위 옵션과 함께 `FDRIVE_GPU_STAGE_PROBE=normal`을 지정하면 compute의 업로드·출력 저장소 교체·상태 조회/설정/복원·dispatch·barrier·flush, 인간형의 타깃 clear·본 팔레트·상태·mesh draw를 인접 경계로 기록한다. `stage_probe.results`의 CPU 단계와 GPU 단계는 같은 순서다. 모든 GPU 단계 합은 해당 블록 total과 같아야 한다. `probe_empty`·`wrapper_tail`은 계측 구간으로 분리한다. 질의 회수는 적 렌더 외곽 GPU 구간 밖에서 수행한다.

- `cpu`: 단계 CPU 경계만 기록한다. `--gpu-passes`를 함께 쓰면 기존 외곽 GPU 질의는 유지해 추가 timestamp의 간섭을 비교할 수 있다.
- `end_flush`: `--gpu-passes` 필수. `shared.compute` 종료 timestamp를 발행한 직후 진단용 `glFlush`를 추가해 종료 질의 제출 지연을 확인한다. GPU 완료를 기다리지 않는다. `boundary_flush_cpu_ns`는 `gpu_query_cpu_overhead_ns`에 포함된 부분 비용이므로 중복 합산하지 않는다.
- `drain`: compute 진입 전에 `glFinish`로 이전 GPU 작업 완료를 기다리는 별도 진단이다. 기다린 wall을 `experiments`에 기록한다. 정상 실행의 대기 성분으로 직접 환산하지 않는다.
- `half`: 인간형 color/depth viewport 가로·세로를 절반으로 줄인다. 타깃 할당 크기는 유지한다. `discard`: 인간형 mesh draw에서 래스터화를 끈다. 두 모드는 부하 민감도 실험이며 화면·FPS를 정상 품질 검증/최적화 성과로 사용하지 않는다.

GPU 구간 안에서 `glFlush` 후 종료 timestamp를 발행하면, 해당 질의가 다음 제출까지 지연돼 GPU idle/공급 공백을 포함할 수 있다. 외곽/내부 절대 timestamp(`gpu_timeline`, `gpu_start_ns`, `gpu_end_ns`)와 CPU wall을 대조하고, 종료 질의 제출 실험으로 확인한다. 2026-11-27의 이전 공유 compute 잔여 4.81ms는 이 영향이 큰 값으로 정정했다. [후속 실측과 한계](../ai-dev-log/2026-11-27-compute-timestamp-humanoid-gpu.md)

적의 Numba 이동·겹침 해소는 기본 `grid_incremental` 경로를 사용한다. 첫 충돌 뒤 주변 후보를 비트셋에 기록하고 출현 순서대로 소비한다. 밀려난 위치의 셀이 바뀌면 이전 3×3 영역과 겹치지 않는 셀만 추가하고 남은 후보 비트를 유지한다. 한 몸체의 밀어내기 도중에는 다른 몸체가 움직이지 않는 순차 실행 규칙에 의존한다. 실제 좌표·반경·거리 판정과 순차 밀어내기 연산은 유지한다. 버킷 후보 읽기, 비트셋 후보 읽기, 정밀 거리 판정, 실제 밀어내기 횟수는 서로 다른 지표다. 한 스냅샷의 탐색량 감소를 전체 프레임의 같은 비율 개선으로 해석하지 않는다.

기본 `grid_incremental`은 교전 구역 `bounds_m`을 덮는 조밀 격자(칸 번호 = 가로 + 세로 × 줄 폭)를 쓴다. 셀 크기는 몸체 최대 지름이며 가장자리에 빈 줄을 한 겹 덧대 3×3 조회에 경계 검사가 없다. 칸 수가 max(65,536, 적 수 × 64)를 넘으면 셀 크기를 두 배씩 키워 후보만 늘리고 결과는 같다. 적 이동은 적 수와 무관하게 이 배치 경로 하나이며 numba가 없으면 실패한다. `test_enemy_grid_candidates.py`가 전수 밀어내기·기존 해시 격자 후보와 대조하고 `test_enemy_movement_batch.py`가 `tests/automated/legacy_enemy_encounter.py`(테스트 전용 Python 기준)와 매 틱 대조한다.

이 변경은 전체 O(N log N)을 보장하지 않는다. Grid 구축은 O(N)이지만 후보 읽기, 비트셋 초기화·빈 워드 탐색, 이동 시 버킷 연결 해제 비용이 별도로 남는다. 첫 충돌이 있는 이동 수를 H라 하면 비트셋 전역 처리는 최악 O(H·⌈N/64⌉)다. 밀집한 입력에서는 검사 후보 자체도 늘어난다. 실제 읽기 횟수와 다른 N에서의 증가율을 확인하지 않고 자료구조 이름만으로 복잡도 개선을 보고하지 않는다.

HUD 네온·빛띠의 최초 CPU 마스크는 `ui/glow_pixels.py`의 NumPy 배열 연산을 사용한다. `text.glow_surface`는 글꼴 표면 생성·마스크 계산·SDL 표면 기록을 포함한다. 캐시 적중 프레임과 최초 생성 프레임을 분리하고, 원본 RGBA8·실제 합성 화면을 대조한다. 최초 생성의 절감량을 매 프레임 절감량으로 보고하지 않는다.

`UiV2View.polygon(..., filled=True)`의 네 꼭짓점 도형은 `PicoV2Renderer.filled_quad`와 `HudBatchQueue.solid_quad`로 기록한다. 기존 두 삼각형의 독립 정점 6개·순서·색·UV를 유지하면서 Python 버퍼 포장을 한 번으로 줄인다. 일반 다각형·외곽선과 쿼드 함수 없는 검사 렌더러는 기존 경로를 유지한다. `PicoRenderer.rect`의 픽셀 반올림 및 사각형 배치 경로와는 구분한다. `test_hud_batch.py`의 소프트웨어 검사와 `FDRIVE_GPU_TESTS=1`의 SDL OpenGL·native GL 픽셀 검사로 클립·배율·타깃 전환·작은 버퍼 경계의 전후 동일성을 확인한다. CPU 포장 미세 벤치마크의 개선율을 전체 프레임 개선율로 해석하지 않는다.

미니맵 표식은 `colored_rects`에서 같은 색이 연속한 구간만 묶어 `solid_rectangles`에 기록한다. native GL의 단색 아틀라스 경로는 버퍼 공간을 묶어서 확보하고 정점을 직접 쓴다. 색별 전체 재정렬은 하지 않으며 좌표 반올림·클립·겹침 순서를 유지한다. 단일 `rect`와 아틀라스 없는 경로는 기존 동작을 유지한다.

HIT/DAMAGE의 정지 숫자와 라벨은 `CounterProjection.text_geometry`에서 투영면·오프셋·그림자·글자 크기·클립이 같은 정점과 UV를 최대 1,024개 재사용한다. 색·알파·아틀라스 위치는 매번 반영한다. 움직이는 숫자는 캐시 조회/등록 없이 네 점을 투영하고 UV 계산을 공유한다. 이동 중 캐시 미적중 비용과 정지 중 적중 이득을 따로 비교한다. 대화의 `rich_text`는 잘리지 않는 런을 아틀라스 조회 후 바로 큐에 넣고, 말줄임·아틀라스 미지원은 일반 `text` 경로를 사용한다. 페이지 초기화 뒤의 위치를 캐시하지 않는다.

`test_hud_preparation.py`는 표식의 순서·반올림·작은 버퍼 경계, 카운터의 이동/정지·자릿수 증가·그림자·클립, 대화의 색·굵기·말줄임·동적 접두부·아틀라스 초기화를 검사한다. `FDRIVE_GPU_TESTS=1`로 SDL OpenGL과 native GL 픽셀 검사를 추가한다. 패널 배경 수집과 스캔라인 배치는 유지하며, HUD 전체를 별도 화면 텍스처로 합성하는 경로는 적용하지 않는다.

고정 패널 마스크 공용 페이지는 선택 후보 `shared_hud_panel_atlas`다. 기본은 개별 마스크 캐시이며 하드웨어 벤치마크의 `--variant shared_hud_panel_atlas` 또는 `--compare baseline shared_hud_panel_atlas`로 비교한다. native GL에서만 `HudPanelAtlas`의 1,024×1,024 RGBA8 페이지를 일반 알파·가산 합성별로 하나씩 지연 할당한다(최대 8MiB). 초과 크기·용량은 개별 텍스처를 유지하고, LRU 퇴출 슬롯은 같은 블렌드·크기에만 재사용한다. 외곽 텍셀 한 칸을 복제하며, 원본 마스크 생성·표시 순서·색·클립·블러는 유지한다. 페이지 기록 전에는 큐를 비우고 렌더 타깃·배율·뷰포트·클립을 복원한다. SDL 경로는 배율별 픽셀 호환을 위해 적용하지 않는다.

이 후보는 연속한 호환 텍스처 구간의 제출만 줄인다. 노이즈의 BLEND→ADD 순서, 텍스트·클립·블러 경계를 넘겨 재정렬하거나 HUD 전체를 한 번에 합성하지 않는다. 1,000기에서 제출 감소는 확인했지만 전체 프레임·고정 HUD 반복의 시간 이득이 일관되지 않아 기본으로 적용하지 않았다. `panel_atlas_enabled`는 첫 그리기 전에 선택한다. 그리는 중의 전환은 기존 캐시를 재배치하지 않는다. `test_hud_panel_atlas.py`는 원본 RGBA·cold/warm 표시·배율 전환·LRU 재사용·용량 초과·복사 실패 복원을 검사한다.

`ranged_combat.explosion_targets`는 후보마다 임시 `Vec2`를 생성하지 않고 원시 좌표로 지면 거리를 구한다. 기존 뺄셈 순서와 `hypot <= radius`의 경계 포함·대상 순서를 유지한다. 지면 좌표가 없는 표적은 기존 화면 역투영 경로를 사용한다. `test_explosion_radius.py`가 혼합 좌표와 반경 경계의 인접 부동소수점 값을 대조한다. 제너레이터의 프로파일 호출 횟수는 재개 횟수이며 폭발 수가 아니다.

일반 게임과 하드웨어 벤치마크는 한 CPU 스레드에서 이벤트, Update, Draw, Present를 순서대로 실행한다. `draw_submit_ms`는 해당 스레드에서 그리기 시작부터 렌더러 flush까지의 경과 시간이다. GPU 실행은 별도 질의로 확인한다. 군집 적의 `EnemyCrowdAtlas._draw_quads`는 보이는 적별 정점 네 개를 CPU 버퍼에 채워 일괄 제출하므로 드로우콜 수와 정점 작성량을 따로 본다.

검 명중 리본의 정점·투명도 숫자 반복은 사용 가능한 경우 Numba로 계산한다. SDL 정점 구조체의 크기와 필드 배치가 맞을 때만 사용하고, Numba가 없거나 JIT가 꺼져 있으면 Python 경로를 쓴다. 첫 컴파일은 전투 진입 준비 단계에서 실행한다. 리본 순서·색상·인덱스는 같아야 하며 `test_sword_effects.py`에서 성장·소멸 단계의 정점 버퍼와 인덱스를 직접 비교한다. 벤치마크의 고정 입력 재생은 검 효과 이미지까지 항상 동일하게 재현하지 않으므로 화면 차이만으로 이 커널의 회귀를 판정하지 않는다.

`mesh.world_pose`는 플레이어·인간형 적의 관절 계층 행렬을 Numba로 계산한다. Numba가 없거나 입력이 지원 형식이 아니면 기존 NumPy 계산을 사용한다. 단일·묶음 자세의 수치 오차와 실제 화면 픽셀을 별도로 대조하며, 상세 계측의 함수 절감량을 GPU 시간이 섞인 전체 Draw Submit 개선폭으로 취급하지 않는다.

플레이어 메시의 고정 조명·투영·샘플러 값은 프로그램 생성 때 설정한다. 화면 크기는 공통 패스가 덮어쓰므로 메시 타깃에 맞춰 다시 설정한다. native GL의 클라이언트 배열은 같은 버퍼 주소를 연속 제출할 때 포인터 설정을 재사용하고, 패스에서 복귀하면 다시 설정한다.

플레이어 메시 보고서의 `echo_draws`는 잔상 포즈의 실제 메시 제출 횟수, `echo_composites`는 화면에 합성한 잔상 횟수다. `echo_cache_storage_bytes`는 잔상 아틀라스의 추가 GPU 저장량이며 `gpu_storage_bytes`에도 포함된다. `player.mesh.echo_prepare`는 새 잔상 셀을 만드는 CPU 구간이다. 복합 효과의 GPU 시간과 최종 화면 차이는 별도로 확인한다.

직접 조작에서 복원한 입력은 `--report-replay`로 다시 실행한다. `--replay-slow-frames`를 더하면 예산을 초과한 프레임의 전투 상태와 함수별 시간이 같이 남는다. `update.ultimate_hits` 아래의 `update.ultimate_hit_accents`는 첫 명중의 보조 효과를 나타낸다. `update.effects.spawn_energy_orbs`, `spawn_metal_sparks`, `spawn_hit_flash`에서 오브·불똥·섬광의 생성 횟수와 경과 시간을 확인한다. 공통 효과 생성기는 궁극기 이외의 호출도 집계하므로 같은 프레임의 전투 상태를 함께 본다.

교전의 `world.enemies.draw_total`(이전 이름 `world.enemies`)은 `EncounterView.draw` 전체 경과 시간이다. 가시 판정, 자세·타일 준비, 본체·그림자·공격 효과 제출, 테스트 상태 문구를 포함한다. 적 시뮬레이션은 Update에 기록된다. `world.mesh_player`는 `world.total` 아래의 별도 구간이다. `update.hud.world_view`는 사격 직전 0초로 표적 유효성을 확인하고 HUD 갱신 때 실제 경과 시간으로 교체 지연·마커를 진행한다. 후자의 적 순회에서 레이더와 가시 후보를 함께 계산한다.

다수 적의 CPU 분석에서는 `update.encounter`를 `update.enemies.advance`·`update.enemies.movement_step`·`update.enemies.compiled_step`과 `update.targets`로 나눠 본다. `update.targets`는 적 이동 뒤 전투·HUD 공유 표적을 동기화한다. 검과 적의 근접 공격은 좌표 범위로 먼 후보를 먼저 거른 뒤 정밀 판정한다. `collision_checks_per_frame`은 검의 정밀 판정에 진입한 횟수이므로 범위 필터 전후의 수치를 같은 의미의 전체 적 순회 횟수로 해석하지 않는다. 실제 개선폭은 `--detail` 없이 같은 입력의 Update를 비교한다.

`update.targets`는 생존 적의 이동 좌표를 매 프레임 반영한다. 적별 프로필·스프라이트 경계 오프셋은 프로필이나 표시 설정이 바뀔 때만 갱신하고, 배치 이동 경로에서는 화면 투영 좌표를 배열로 계산한다. 표적 좌표·검 판정 좌표와 HUD 좌표는 같은 갱신 결과를 사용한다. 경계 설정의 제자리 변경도 변경으로 인식한다. 1,000기에서는 표적 객체 순회가 남아 있으므로(기본 `columns` 경로는 HUD 항목에 좌표를 쓰지 않는다) 이 구간을 0 비용으로 간주하지 않는다.

배치 좌표를 Python 표적에 전달할 때는 `zip`·`map`으로 연결해 적마다 Python 제너레이터를 재실행하는 중간 단계를 피한다. NumPy 배열의 목록 변환과 최종 표적 기록 순회는 남으며, 사격 전·이동 후 갱신 시점을 합치지 않는다. 화면 본체 좌표가 필요 없는 HUD 항목은 해당 키가 있을 때만 제거한다. `test_target_sync.py`에서 생존 순서·처치 보류·투영 계산·리셋·스냅샷 및 표시 경계 변경을 확인한다.

상세 계측의 함수 목록은 `draw_breakdown.scope_functions`에 기록된다. Flame Graph의 자체 시간에는 계측 목록에 없는 하위 함수도 포함된다. 호출 목록 없이 확인하려면 [전수 호출 추적](#전수-호출-추적)을 사용한다.

`draw_breakdown.timings`와 Flame Graph는 자식 구간의 기록·집계 시간을 부모 함수 시간에서 빼고 `instrumentation_overhead_ms_per_frame`에 따로 표시한다. 지면 세부 계측의 기록 시간도 함수 경로로 출력하지 않는다. `--detail`과 `--full-call-frames`는 동시에 실행하지 않는다. 관측 가능한 기록 비용만 분리할 수 있으며 래퍼 진입·타이머 호출·메모리 경로 표본화와 계측으로 달라진 GL 대기 시간은 정확히 역산할 수 없다. 실제 함수 성능의 전후 비교에는 계측 없는 실행을 사용한다.

`shader_cache`의 `after_enter`와 `after_benchmark`로 GLSL 링크 횟수와 메모리·디스크 바이너리 적중을 비교한다. 벤치마크에서 빈 캐시와 재실행을 비교할 때는 `FDRIVE_SHADER_CACHE_DIR`에 같은 별도 출력 경로를 지정한다.

상세 계측에서 `render.total`은 화면 필터까지 포함한 앱의 그리기 함수다. `world.enemies.humanoid` 아래에서 포즈 준비, 본체 묶음, 그림자 묶음을 확인할 수 있다. `mesh.sample`, `mesh.sample_many`, `mesh.world_pose`, `mesh.palette`는 플레이어와 인간형이 공유하는 함수이므로 Flame Graph의 상위 호출로 구분한다.

상태 문구의 변동 부분·HP·탄약·누적 피해 숫자의 적중·업로드·초기화는
`dynamic_text_atlas`에 집계한다. 고정 페이지의 문자열별 복구 표는 `hud_atlas_uploads`다.
피해 팝업 갱신은 `damage_numbers.advance_popups`(애니메이션·만료),
`release_pending`(합산 마감·방출), `prune_hit_counts`(소유자 정리)로 나뉜다.
방출 아래의 `create_popup`, `popup_metrics`, `vacant_position`, `vacant_cone_position`에서
생성 횟수, 측정 시간과 일반·방향성 배치 탐색 시간을 확인한다. 하위 구간은 부모에 포함된다.

직접 조작 상세 보고서의 **고정 HUD 아틀라스 초기화** 표는 초기화를 유발한 문자열과 HUD,
해당 프레임 및 다음 프레임에서 조회 비용이 큰 업로드를 보여준다. JSON의 프레임별
`hud_atlas_uploads`에는 예산 이내 프레임도 포함해 성공한 고정 아틀라스 업로드를 전부 기록한다.
`reset`은 해당 삽입으로 페이지가 초기화됐음을, `restored`는 직전에 비운 페이지에 같은 키가 있었음을 뜻한다.
`surface_ns`, `atlas_pack_ns`, `atlas_upload_ns`는 생성·패딩·텍스처 갱신 시간이며
`total_ns`는 세 단계와 기타 조회 작업을 포함한다. 위젯의 전체 텍스트 시간에는 캐시 적중·배치 등도 포함된다.
텍스처 페이지가 초기화된 후 같은 문자열의 패딩된 RGBA 마스크를 다시 올릴 수 있다. 이 경우 이벤트의 `mask_reused`가 참이며 `surface_ns`는 0이다. 마스크 페이로드는 아틀라스마다 최대 512KiB를 유지한다.

직접 조작 보고서의 **패널 마스크 생성** 표는 `filtered_polygons`의 캐시 미스를 HUD 구성요소별로 모은다. JSON의 프레임별
`hud_panel_masks`에 예산 이내 프레임도 포함해 생성 한 건마다 `hud`(호출 구성요소), `width`·`height`·`samples`,
`passes`(노이즈 짝 마스크면 2), `build_ns`(렌더 타깃 그리기 wall 시간, GPU 실행 제외), `reason`, `evicted`(이 생성으로
캐시에서 밀려난 마스크 수), `cached`를 기록한다. `reason=new`는 처음 본 모양·색·배율, `restored`는 그린 적 있으나
캐시 상한(`FILTERED_MASK_LIMIT`·`FILTERED_MASK_CACHE_BYTES`)에 밀려 다시 그린 키다. 준비 프레임의 생성도 이력에 넣는다.
한 구성요소의 크기 종류가 많으면 모양이 애니메이션되는 패널, 재생성이 많으면 캐시 상한 부족으로 판단한다.
느린 프레임 표에는 해당 프레임의 생성 수·시간·구성요소를 이벤트로 붙인다.

Live2D 스탠딩(`ferrial_drive/rendering/live2d_portrait.py`)이 있으면 `Live2DPortrait.update`·`draw`·`_render`·
`_face_offset`·`_apply_camera`·`composite`, 본편 렌더러 비우기(`flush_sdl_renderer`), 전용 컨텍스트 전환
(`context_enter`·`context_exit`)을 별도 구간으로 기록한다. 느린 프레임 표는 이 구간을 상위 5개 밖이어도 표시한다.
`_render` 자체 시간에는 포즈 값 계산, Cubism `Update`·`Draw`, `glFlush`·`glWaitSync` 호출이 남는다.
`glWaitSync`는 GPU 쪽 대기라 CPU를 멈추지 않으며 Live2D의 GPU 실행 시간은 이 구간에 없다. Cubism 호출을 나누려면
`--full-call-frames` 전수 추적을 별도 실행한다. 이 하드웨어 벤치마크는 교전 장면만 측정하므로 ADV의 Live2D는 대상이 아니다.

직접 조작 상세 보고서의 예산 초과 프레임은 `text_by_caller`에 HUD 호출 위치별
최상위 텍스트 호출 수와 포함 경과 시간(ns)을 기록한다. 네온·서식 텍스트 내부의 일반 텍스트는 중복 집계하지 않는다.
`other`는 계측한 HUD 위젯 밖에서 호출된 텍스트다. `hud_text_atlas`와 `damage_text_atlas`는 각각
일반 HUD와 피해 숫자 페이지의 프레임별 캐시 적중·업로드·초기화 횟수다. 분리 이전 보고서의
`hud_text_atlas`에는 피해 숫자도 포함된다. `function_timings_ns`의 `text.*`는 크기 측정, 표면 생성,
네온 광·본문, 아틀라스 조회·패딩·업로드, 큐 등록으로 나뉜다. 실제 HUD 배치 제출은
`hud.submit.text_atlas`에서 확인한다. 큐 등록 때 제출을 유발할 수 있으므로 포함 시간을 합산하지 않는다.
작은 함수마다 계측 비용이 추가된다. 최적화 전후 프레임타임 비교에는 같은 계측 설정을 쓴다.

`native_gl` 교전에서 HUD의 `SDL_RenderGeometry`·`SDL_RenderDrawLine` 호출은 FDrive 직접 OpenGL 구현으로 연결된다. 상세 보고서의 SDL 함수명과 호출 횟수는 제출 경로를 나누는 단서지만, 실제 SDL 렌더러 사용이나 그 시간으로 해석하지 않는다. HUD CPU 비용은 `hud.submit.*`와 상위 포함 시간·자체 시간을 함께 본다.

전투 HUD의 `hud.draw.damage_popups`는 연속 피해 숫자의 팔레트 설정과 큐 등록을 포함한다. 호출 횟수는 표시 묶음 개수다. 클립 없는 피해 문자열의 사각형 기록도 `text.enqueue`에 포함된다.

직접 조작 교전의 `--memory-paths` 보고서에서 필살기 명중 프레임은
`benchmark.frames[].function_timings_ns`의 `world.effects` 아래에서 확인한다.
`world.ultimate_effects`는 버퍼 확보(`reserve`), 명중 섬광 정점 작성(`hit_vertices`),
배치 flush와 제출(`submit`)로 나뉜다. OpenGL 명중 섬광은 `instances`에 묶이며 그 안의
`instance_submit`은 인스턴스 uniform 업로드와 그리기 호출을 포함한다. `hit_vertices`는
SDL 호환 경로에서 사용하며 베임선·시전 스파크는 기존 `submit`에서 확인한다.
단위는 ns이며 배열 순서는 호출 수·포함 시간·자체 시간이다.
같은 프레임의 `memory_paths`에서 적 포즈 준비·업로드, 그림자, 본체 배치,
시트 확보·타깃 준비·그룹 그리기·확대를 구분한다. 부모 메모리 값은 계측한 자식의 증감을 제외한다.
Working Set과 Private Bytes는 각 호출 경계 사이의 프로세스 전체 변화량이다.

프로젝트의 성능 분석 도구 이름은 **성능 프로파일러(FDrive Profiler)**다. 전체 Python 호출 스택·Flame Graph와 AI 분석용 요약은 [py-spy 연결 도구](../../Tools/profiler/README.md)를 사용한다. 이 문서의 `TimingRecorder`는 지정한 함수·구간의 시간 집계와 반복 측정을 담당하는 기존 API로 유지한다.

## 병목 분석의 완료 조건

분석 시작 때 사용자 요청을 측정 항목으로 고정하고, 아래 산출물의 실제 존재와 유효성을 확인한다. 이 절은 요구 기준이며 도구가 이미 전부 구현되었다는 설명이 아니다.

| 항목 | 필수 결과 |
| --- | --- |
| 기준 실행 | 같은 입력·장면·해상도·품질·음향·제한 조건의 상세 계측 없는 반복, FPS·평균·P95·P99·느린 프레임 수 |
| 전수 호출 | 지정 측정 구간에서 실제 호출된 전체 함수와 호출 경로·호출 수·포함/자체 ms, 대상 프레임·스레드·언어 경계 |
| HUD | 무기·자원·HP·표적·미니맵·레이더·대화·피해 표시 등 실행된 각 구성요소의 ms. 비실행 항목은 미실행으로 표시 |
| HUD 내부 | 레이아웃/투영·색/정점 준비·글자 측정·표면 생성·아틀라스 조회/업로드·큐 작성·실제 제출. 비용이 큰 구성요소의 하위 호출 경로 |
| 적 렌더 준비 | 가시 후보·동작 선택·상태 조회·분류/정렬·포즈·군집 입력/버퍼 작성·업로드/제출을 분리하고 남은 자체 시간을 표시 |
| GPU | 요청한 기체 종류의 본체·그림자·효과 패스, 호출당/프레임당 단위, 공유 패스, 질의 위치와 제출 공백 가능성 |
| 계측 비용 | 콜백·래퍼·기록·집계·출력 각각의 측정/제외 범위와 ms. 계측 없는 실행 대비 변화도 별도 제시 |
| 일관성 | 부모/자식 포함 시간 중복 금지, 자체 시간의 합과 루트 시간 확인, 음수·자체>포함 등 불일치 원인/제외 범위 |

기본 함수 표는 `기능/호출 경로 | 호출 수/프레임 | 포함 ms/프레임 | 자체 ms/프레임 | 상위 비중 | 조건·표본 범위`다. 큰 그룹의 미분해 시간을 `기타`로 감추지 않고 정확한 잔여 ms와 추적 한계를 적는다. HUD 구성요소 합계와 공통 배치 제출은 귀속 규칙을 명시해 중복 합산하지 않는다.

CPython 전수 호출은 Python 함수와 인터프리터에 노출된 C 호출을 뜻한다. ctypes 뒤의 드라이버·네이티브 함수 내부, Numba 커널 내부, 다른 스레드까지 추적한 것으로 확대하지 않는다. 해당 범위가 요청에 필요하면 별도 계측하고, 아직 확보하지 못했으면 미완료로 남긴다. 일부 프레임의 전수 호출은 전체 프레임을 추적한 결과가 아니다.

전수 호출 추적은 아래 절의 범위만 다룬다. ctypes·Numba·C 확장 함수의 내부와 드라이버, 네이티브 스레드를 추적한 것으로 확대하지 않는다. 해당 범위가 요청에 필요하면 별도 계측하고, 아직 확보하지 못했으면 미완료로 남긴다. 일부 프레임의 추적은 전체 프레임을 추적한 결과가 아니다.

계측 오류·GPU 세부 분해·요청한 구성요소가 남으면 **부분 완료**다. 도구가 지원하지 않는다는 설명은 한계 보고이며 완료 근거가 아니다. 메모리·이전 로그의 통과/완료 표현을 이번 판정에 사용하지 않는다.

## 전수 호출 추적

하드웨어 벤치마크의 `--full-call-frames`는 `ferrial_drive/diagnostics/exhaustive_trace.py`의 `ExhaustiveTrace`(`sys.monitoring`)를 사용한다. 번호를 생략하면 모든 측정 프레임, 번호를 주면 해당 프레임을 기록한다. 번호는 준비 프레임 이후 1부터 센다. 다른 조절 옵션은 없다. 이름 등록과 잔여 비용 보정은 자동이다.

```powershell
.\.venv-capability-test\Scripts\python.exe tests\hardware_profile_benchmark.py --scenario combat --report-replay <combat-input.json> --enemy-count 1000 --enemy-spacing-m 24 --mute --no-resource-limits --unpaced --full-call-frames
```

- **기록 대상:** Python 함수 호출과, Python 바이트코드에서 직접 부른 모든 호출 가능 객체(C 함수, ctypes, 생성자, ufunc, Numba 디스패처). 추적 중 이벤트를 낸 Python 스레드를 이름별로 나눈다. 주소로 만든 GL 함수는 `[gl] 이름`으로 표시한다.
- **보이지 않는 것:** 연산자·첨자·속성 접근, C 코드가 직접 부르는 C 함수, C 확장·Numba·드라이버 내부, 네이티브 스레드, GPU 실행. 이 시간은 부른 함수의 자체 시간에 남는다. `sys.setprofile`·cProfile은 ctypes·Numba·ufunc 호출을 놓치므로 전수 추적의 근거로 쓰지 않는다.
- **출력(`full-calls/`):** `functions.md`·`functions.csv`(스레드·구간·함수별 전체 행), `paths.csv`(전체 호출 경로), `frames.csv`(구간별 회계), `frame_functions.csv.gz`(프레임별 원자료), `meta.json`. 상위 N개로 자르지 않는다.
- **스레드:** MainThread 외의 시간에는 큐 대기 같은 유휴 시간이 포함된다. 메인 스레드 시간과 더하지 않는다. 추적 구간 전에 시작해 대기하던 C 호출의 반환은 `unmatched_c_returns`에 스레드별로 센다. MainThread에 값이 생기면 원인을 확인한다.
- **회계:** `main_residual_ns = 구간 경과 - 메인 함수 귀속 - 메인 콜백`이며 0이어야 한다. GC 시간은 함수 시간과 겹쳐 따로 기록한다.
- **계측 왜곡:** 콜백을 뺀 뒤에도 호출마다 비용이 남는다. `estimated_residual_ms_per_frame`은 빈 함수로 잰 추정이며 자체 시간에서 빼지 않는다. 실행마다 값이 달라지고 실제 장면의 캐시·드라이버 대기 변화는 반영하지 않는다. 작은 함수를 많이 부르는 경로가 부풀려진다. 순위·호출 수·경로에 사용하고, 비용 크기와 개선폭은 계측 없는 대조 실행으로 확인한다.

## 목적과 범위

게임·유닛 테스트·성능 모니터링에서 필요한 때만 함수와 코드 구간을 측정하고, 개발자와 AI가 병목을 분석할 JSON 로그를 남긴다. 구현은 `ferrial_drive/diagnostics/timing.py`의 `TimingRecorder`이며 Python 3.11 표준 라이브러리만 사용한다. UI·Pico2D·Runner를 import하거나 창·실행 루프를 생성하지 않는다.

기본은 비활성이다. 비활성 `wrap()`은 원함수를 그대로 반환하고, `scope()`는 타이머를 읽지 않는다. 비활성 `benchmark()`는 대상 작업을 실행하지 않으며 `write_json()`도 폴더·파일을 만들지 않는다. 활성 여부는 레코더 생성 시 선택한다.

## 함수·구간 계측

게임이나 테스트의 연결부에서 레코더를 만들고 측정할 호출만 감싼다. 원함수의 반환값과 예외는 유지하며 예외로 끝난 호출도 횟수와 시간에 포함한다.

```python
from ferrial_drive.diagnostics import TimingRecorder

timings = TimingRecorder(enabled=monitoring_enabled, session="combat")
update = timings.wrap(update, name="combat.update")

with timings.scope("combat.step"):
    update(delta_seconds)

# 측정 구간 밖의 명시적인 저장 시점에 호출한다.
timings.write_json("output/performance/combat.json")
```

- 함수 전체는 `wrap(function, name=...)`, 코드 일부는 `scope(name)`로 지정한다. `wrap()`은 동기 함수만 지원한다. 비동기·제너레이터는 함수 호출과 실제 작업 실행 시점이 다르므로 실행할 코드 안에 구간을 직접 지정한다.
- 이름별 호출 수·실패 수·누적/평균/최소/최대 경과 시간을 기록한다. 실패 수는 예외로 끝난 호출 수다. 매 호출의 원시 샘플 배열은 보관하지 않는다. 이름은 `renderer.ring`처럼 고정해서 사용하며 객체 ID·타임스탬프를 이름에 넣지 않는다.
- 스레드가 같은 레코더를 공유해도 집계와 스냅샷을 잠금으로 보호한다. 완료된 호출만 스냅샷에 들어간다. 실행 중인 구간의 부분 시간은 포함하지 않는다.
- 시간은 `perf_counter_ns()` 기반의 **하위 호출·대기를 포함한 경과 시간**이다. 부모 구간은 자식 계측·집계 비용도 포함하므로 중첩된 여러 행의 시간을 합해 프레임 시간으로 해석하지 않는다.
- 계측 자체에도 비용이 있다. 작은 함수의 호출 횟수와 넓은 구간의 누적 시간을 함께 보고, 실제 성능 수치를 비교할 때 계측 조건을 맞춘다.

## 반복 측정

```python
timings.benchmark(
    "operation.warm", operation,
    iterations=1000, repeat=5, warmup=20,
    prepare=reset_sample_state,
)
timings.write_json("output/performance/operation.json")
```

각 회차는 `prepare()` → warmup회 예열 → iterations회 측정 순서다. 준비와 예열은 측정 시간에서 제외한다. `prepare`는 선택 사항이며 상태를 바꾸는 작업을 반복할 때 회차별 초기 상태를 맞추는 용도다. 예열 뒤 상태도 바뀐다는 점을 고려한다. 캐시의 최초 실행을 재려면 예열을 0으로 두고 준비 작업에서 해당 캐시를 비운다. 예열 후의 비용과 최초 실행 비용을 구분한다.

반복 측정에는 래핑 전의 원함수를 전달한다. 계측 래퍼를 씌운 함수를 넘기면 래퍼·집계 비용도 반복 시간에 포함된다.

`timeit.Timer`로 회차별 총시간을 기록한다. `mean_ns_per_call`은 전체 측정 시간/호출 수이며, `median_batch_mean_ns`·`min_batch_mean_ns`·`max_batch_mean_ns`는 회차별 평균 함수당 시간의 요약이다. 개별 호출의 최소·최대 시간을 측정한 값은 아니다. 총 측정 호출 수는 iterations×repeat이며 예열 호출 수는 warmup×repeat다. 반복 회차 결과는 같은 이름으로 다시 측정하면 최신 결과로 교체한다.

반복 측정은 timeit 기본 정책에 따라 측정 루프에서 GC를 비활성화한다. 일반 구간 계측은 GC를 변경하지 않는다. GC 비용이 포함된 실제 실행과 반복 벤치마크를 같은 조건으로 단정하지 않는다. 대상 함수가 실패하면 예외를 전달하며 해당 벤치마크 결과는 저장하지 않는다.

반복 벤치마크는 별도 테스트 실행에서 단일 스레드로 수행한다. 일반 계측의 스레드 안전 집계가 반복 작업의 실행 환경까지 격리해 주는 것은 아니다.

## UI 테스트에 선택적으로 연결

기존 Runner 드롭·직접 실행은 계측 비활성이다. 직접 실행 시에만 다음 옵션을 추가한다.

```text
python tests/sword_movement_test.py --profile
python tests/sword_movement_test.py --profile output/performance/ui-comparison.json --frames 300
```

첫 명령은 UTC 시각이 붙은 `output/performance/ui-...Z.json`을 사용한다. 두 번째처럼 경로를 지정하면 비교할 파일을 정할 수 있다. 상대 경로는 실행한 작업 폴더 기준이다. 기본 실행과 승인된 설정·배치·효과 값은 유지하며 프레임별 계측 호출은 활성 실행에서만 추가한다.

- enter·입력·update·draw, 장면/피해/카운터/HP 갱신, 메뉴·HUD·일시정지·레이더·카운터 그리기, 링·텍스트·글자 측정·텍스처 조회를 집계한다. enter는 렌더러·글꼴 준비 구간이며 프로그램 생성 전 전체 시작 시간을 뜻하지 않는다. 실제 호출된 항목만 로그에 있다. 표시하지 않은 화면의 비용이 0이라고 단정하지 않는다.
- `loop.present`는 화면 표시 호출, `loop.frame_wait`는 프레임 제한을 위한 대기다. 대기가 가장 큰 행으로 나와도 계산 병목으로 해석하지 않는다. `ui.draw`는 화면 표시 호출을 포함하지 않는다.
- 메뉴에서 조작하지 않고 프레임 제한만 걸면 메뉴 위주로 수집된다. 전투 비용을 보려면 HUD에 진입해 피해·카운터·일시정지 등 해당 동작을 수행한다.
- UI 창 종료·테스트 종료·정상 프레임 제한 종료 시 `exit()`에서 저장한다. Runner 재드롭·강제 종료·프로세스 종료에서는 저장을 보장하지 않는다. 수집을 마친 뒤 정상 종료하거나 프레임 제한을 사용한다.

## 로그와 해석

CPU·메모리 제한과 GPU 기능 가드를 함께 사용하는 독립 테스트는 [하한 사양 벤치마크](hardware_profile_benchmark.md)를 따른다. 공통 `TimingRecorder`와 실제 OpenGL 시간 질의를 연결하며 일반 실행의 기본 프레임 제한은 유지한다. 하드웨어 벤치마크는 기존 시간 보고서에 계측 구간의 호출 경로를 보여 주는 `flamegraph.svg`를 함께 저장한다.

JSON의 `schema_version`은 1이다. `session`·UTC 시작/저장 시각·Python 버전·시계 구현/해상도·`measurements`·`benchmarks`를 포함한다. 구간 행은 누적 시간이 큰 순으로 정렬한다. 값은 ns 단위이며, 나노초 단위 기록이 실제 1ns 정확도를 뜻하지 않는다. 시계 해상도도 함께 확인한다.

`time_semantics=inclusive_wall`, `gpu_time_measured=false`를 명시한다. 이 모듈은 Python 측 경과 시간을 기록한다. OpenGL의 GPU 실행시간을 직접 측정하는 기능은 별도다.

측정 호출 안에서는 출력하거나 파일을 쓰지 않는다. `write_json()`을 호출할 때 스냅샷을 만들고 같은 폴더의 임시 파일을 완성한 뒤 대상 파일로 교체한다. 같은 경로는 새 결과로 덮어쓰므로 변경 전후 비교는 파일명을 나눈다. 로그는 기존 제외 규칙에 맞춰 `output/performance/`에 둔다. 레코더는 자동 종료 처리·백그라운드 저장·업로드를 수행하지 않는다. 장기 모니터링은 연결부가 안전한 시점에 스냅샷을 저장한다.

## 예제와 확인 상태

- [게임 없이 실행하는 최소 예제](../../samples/performance_timing/README.md): 정수 데이터로 호출 집계·반복 수·JSON 구조 확인.
- `tests/automated/test_timing.py`: 비활성 무동작, 중첩 시간, 반환/예외 유지, 예열 제외와 반복 수, 비동기 오측정 방지, 스레드 집계, 저장 실패 시 이전 로그 보존 계약을 준비했다.
- 이번 구현에서 자동 검사·예제 실행·UI 실행·성능 실측은 수행하지 않았다. 준비한 검사 파일과 사용법을 실행 성공 결과로 표시하지 않는다.

참고: [Python 3.11 시간 함수](https://docs.python.org/3.11/library/time.html#time.perf_counter_ns), [timeit](https://docs.python.org/3.11/library/timeit.html), [전체 함수 탐색용 cProfile](https://docs.python.org/3.11/library/profile.html).

## 적 수에 따른 교전 비용 비교

교전의 `update.targets`는 생존 적의 기존 표적 레코드와 HUD 좌표를 동기화한다. 적 이동 때는 레코드를 유지하고 생존 구성이나 엔티티 ID가 바뀔 때 표적 목록을 갱신한다. 개별 조회는 해당 동기화 시점의 불변 `SwordTarget`을 필요할 때 만든다. 생성 횟수 계측 실행과 전체 성능 측정은 분리한다.

직접 조작과 느린 프레임 추적 재생에서는 `update_thread_cpu_ms`, `draw_submit_thread_cpu_ms`, `present_thread_cpu_ms`를 같은 구간의 경과 시간과 비교한다. Windows 스레드 시계는 여러 프레임의 평균으로 해석한다. GPU 질의와 CPU 사용 시간을 합산하거나 두 시계의 차이를 특정 드라이버 대기로 단정하지 않는다.

`tests/hardware_profile_benchmark.py --scenario combat`에서 동일한 `--report-replay` 입력을 사용하고 초기 적 수를 100·300·500·1,000기로 바꾼다. 기본 실행과 아래 옵션을 하나씩 비교한다.

- `--enemy-flow-field`는 장애물 없는 전장에서 플레이어 상대 위치를 8m 격자에 대응시켜 먼 적의 추적 방향을 공유한다. 공격 거리와 근거리에서는 기존 연속 좌표 계산을 쓴다. 원거리 궤적 변화로 이후 교전 상태가 달라질 수 있다.
- `--crowd-frame-upload`는 native GL의 원거리 적 그림자와 본체 인스턴스를 프레임당 한 번 업로드하고 기존 가림 순서로 범위를 제출한다. 상세 계측의 `world.crowd_atlas.prepare_instances`에 `frame_upload`가 포함된다. `draw_range`는 제출 범위마다 기록한다.
- 상세 계측의 `draw_breakdown.noop_calls`는 빈 HUD 배치 flush와 같은 렌더 타깃 재요청 횟수를 기록한다. 횟수만으로 절감 가능한 프레임 시간을 산출하지 않는다.

### 교전 CPU 갱신 비교

군집 충돌 격자는 한 번의 `EnemyEncounter.advance`에서 서브스텝끼리 공유한다. 교전 HUD는 위치·표시 경계·구성 변경을 동기화한 뒤 시야 후보와 레이더 좌표를 재사용한다. 현재 체력과 처치 보류 상태는 조회 시점에 확인한다. 사격 전 표적 선택과 이동 후 HUD 갱신은 서로 다른 게임 상태를 읽으므로 두 호출의 비용을 한 프레임 단위로 모은다. 교전 종료 뒤 HUD만 갱신하는 구간은 교전 중 비용과 구분한다.
