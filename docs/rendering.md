# FDrive 공통 실행부·렌더링

본편·에셋 도구·독립 테스트는 같은 Pico2D/OpenGL 기반을 사용한다. 모듈을 import하는 것만으로 Pico2D를 불러오거나 창을 열지 않는다.

| 모듈 | 책임 |
| --- | --- |
| `ferrial_drive.runtime` | 프로그램 생명주기·입력 전달·초 단위 시간·표시 루프·프레임 제한·선택적 계측 |
| `ferrial_drive.rendering.canvas` | Pico2D 캔버스 생성/종료·OpenGL 요청·드라이버 정보 |
| `ferrial_drive.rendering.gl_program` | GLSL 컴파일·링크·uniform 위치와 프로그램 수명 |
| `ferrial_drive.rendering.gl_pass` | Pico2D와 공유하는 GL 드로우 상태·텍스처 사각형 제출 |
| `ferrial_drive.rendering.bicubic` | 4×4 Bicubic 필터·렌더러별 공유 |
| `ferrial_drive.assets` | 에셋 검증·공유·핫 로드·스프라이트 표시 |
| `ferrial_drive.ui.pico_renderer` | 공통 글자·도형·텍스처 표현 |
| `ferrial_drive.ui.hud_renderer` | 전투 HUD 투영·필터·텍스트 아틀라스 |

공통 실행부는 `Tools`·테스트·특정 게임 장면을 참조하지 않는다. 본편 진입점 `main.py`와 첫 훈련 교전은 `game/`의 애플리케이션을 연결한다.

## 플레이어 메시와 적 아틀라스

인간형 적의 인스턴스 그림자는 위치·본 웨이트·광원 투영·타일 클립만 계산하는 깊이 전용 프로그램을 사용한다. 이 배치는 모든 그룹을 표시하며 본체와 같은 스킨 행렬·깊이 형식·해상도를 유지한다. 재사용하는 인간형 색상 시트는 clear 뒤 `glFlush`로 제출해 이전 배치의 색이 남는 현상을 방지한다. 완료 대기인 `glFinish`를 프레임 루프에 추가하지 않는다. [검증과 프레임 시간](ai-dev-log/2026-11-27-human-depth-frame-fix.md).

본편과 훈련장은 Unreal에서 내보낸 플레이어 glTF 스킨 메시·동작을 `native_gl`에서 직접 렌더링한다. 적은 아틀라스로 표시한다. 플레이어의 지면·자체 그림자는 본체와 동일한 스킨 포즈의 광원 깊이에서 계산한다. 미사일은 메시로 그린다. 검 잔상은 생성 시 메시 포즈와 PBR 출력을 아틀라스 셀에 기록하고 수명 동안 같은 셀을 합성한다. 검날·총구·접지와 동작 시간은 프리렌더 프레임 경로를 포함하지 않는 전투 메타데이터에서 읽는다.

CPU가 평가한 상·하체와 무장의 본 행렬을 올리고 GPU가 스키닝한다. 전신·백웨폰·아킴보의 정점, 인덱스와 재질 배열을 공유해 본체를 한 번 제출한다. 그림자 투영과 반투명 합성은 별도 패스를 사용한다. 낮음·보통·높음의 메시 텍스처는 256²·256²·512², 광원 깊이 맵은 192²·320²·512²다. 본체 확대에는 Bicubic을 사용한다.

직접 OpenGL 교전에서 그래픽 설정의 **월드 안티앨리어싱**이 `SMAA`이면 지면·기체·그림자·월드 이펙트와 모션 블러를 합성한 뒤 화면 해상도에서 SMAA 1×를 한 번 실행한다. 에지 검출·가중치 계산·이웃 픽셀 혼합의 세 GPU 패스가 한 번씩 실행된다. HUD와 HUD 앞의 흡수 오브는 그 뒤에 그린다. `끔`은 월드 타깃과 세 패스를 우회한다. 두 설정에서 기체 확대용 Bicubic과 에셋은 공유한다.

통합 VBO는 정점의 위치·노멀·UV·웨이트를 원래 float32로 저장하고 관절·재질·가시성 그룹 번호를 16비트 정수로 저장한다. 65,536정점 이하의 통합 메시에는 16비트 요소 인덱스를 쓴다. 모든 키에서 값이 같은 동작 트랙은 한 키만 메모리에 보관한다. 역바인드 행렬은 필요한 바이트만 소유한다.

직접 OpenGL 창에는 색상 합성용 버퍼를 요청한다. 본체 깊이와 그림자는 각 패스가 생성하는 FBO에 보관한다. [저장 형식·캔버스 대조](ai-dev-log/2026-11-23-render-memory-candidates.md)

검·총·칼집·아킴보·백웨폰의 가시성은 같은 메시의 그룹 마스크로 결정한다. 로드아웃 상태가 기본값이며 고정 입력 검증에서는 `{"frame": 20, "player_mesh_groups": {"sword": false, "back_weapon": false}}`처럼 바꿀 수 있다. 본체·그림자·잔상은 같은 그룹 설정을 사용한다.

검 잔상 캐시는 4×2셀, 최대 8개의 활성 잔상을 보관한다. 셀 크기는 메시 출력 크기이며 현재 456×456에서 RGBA 6.65MB를 사용한다. 무장 단계·그룹 가시성·에너지 색이 바뀌면 해당 잔상을 다시 렌더링하고, 재시작 때 항목을 비우며 창 종료 때 텍스처를 해제한다. 투명도와 밝기 변화는 합성 시 적용한다. 교전 HUD의 백웨폰·카운터·빈 슬롯 이미지는 시작할 때 GPU 텍스처까지 준비한다.

본편과 훈련장은 `samples/sword_movement/movement_config.json`을 공유한다. `upper_lower.runtime_mesh`는 `data/runtime/player_mesh/r01/catalog.json`, `upper_lower.mesh_gameplay`는 `data/runtime/player_mesh/gameplay_r02/`를 가리킨다. 메시 카탈로그는 `version: 1`, `meshes`(전신 `player`, 양손 무장 `akimbo`, 백웨폰 `back`, 투사체 `missile`의 glTF 배열), `motions`(게임 동작과 glTF 경로)로 구성한다. 같은 배열의 골격·바인드 행렬은 일치해야 하며 호출 가능한 동작은 시작 때 검증한다.

`upper_lower.mesh_render_scale`(기본 1.5, 1~4)은 플레이어 메시를 그리는 대상 해상도만 키운다. 대상 크기·기준점·미터당 픽셀을 함께 키우고 화면 확대 배율을 그만큼 줄여 표시 위치·크기와 앵커 투영은 유지한다. 1.5는 기본 줌에서 화면 픽셀과 거의 같고, 줌·카메라 펀치가 커지면 다시 확대된다. 적 메시에는 적용하지 않는다. 그리기 CPU 시간은 녹화 실행에서 배율 1~2 사이 차이가 없었고 GPU 비용은 측정 전이다.

### 적 아틀라스·탄환 제출

적 군집 아틀라스는 로딩 때 타일 UV를 저장한다. 근거리 파츠의 텍스처 단위·크기와 PBR 환경 uniform은 셰이더 프로그램별로 마지막 값을 재사용하고, 실제 텍스처 바인딩은 매 패스의 바인딩 관리자에서 처리한다.

기본 교전 카메라에서 적 탄환 24발 이상을 그릴 때는 시뮬레이션의 발사 순서 인덱스를 사용해 탄두·꼬리를 함께 투영한다. 화면 경계 3px 판정과 탄환별 선→탄두 합성 순서를 유지한다. 상세 계측의 `world.enemies.projectile_projection`은 이 경로의 좌표 준비와 가시 판정 시간이다.

### 적 처치 연출

교전에서 적이 사망 처리를 시작하면 `EnemyEncounter.defeat_events`에 ID가 쌓인다. `EncounterApplication`은 마지막 명중 원인(`note_kill_cause`: 검·총·Break 피니셔, 방향, 베인 선, 콤보 마지막 타 여부)으로 `kill_effects.py`의 연출을 고른다.

- 검 처치 `cut`: 베인 선 섬광, 위아래로 벌어지며 식는 단면, 단면 불꽃, 검 방향 금속 파편.
- 콤보 마지막 타 처치 `delayed`: 몸에 금이 번진 뒤 `delay_seconds` 뒤 폭발.
- 총·원인 없음 `blast`: 즉시 폭발과 파편, 바닥 그을음.
- `large_kinds` 기종·Break 처치 `heavy`: 파편과 먼지, `bounce_seconds`마다 착지 먼지와 흔들림, 잔해 연기.

몸체는 기존 사망 동작(스프라이트·파츠·크라우드 아틀라스·인간형 메시)을 그대로 쓰고 덧그린다. 몸을 실제로 두 쪽으로 가르는 절단은 네 렌더 경로를 모두 바꿔야 해서 적용하지 않았다(사용자 결정). 폭발·파편·먼지는 기존 `gun_contact`·`hit_shockwaves.debris`·`action_effects`에 사건으로 넘기고, 그을음은 적보다 먼저, 단면·금·연기는 월드 효과를 모두 그린 뒤 `renderer.triangles`로 그린다. 수치는 `movement_config.json`의 `kill_effects`다. 작은 적도 읽히도록 반경에 `min_size_pixels` 하한과 `size_scale` 배율을 둔다.

기본 실행은 원본 형상의 메시를 사용한다. 저폴리 후보는 `python main.py --mesh-catalog data/runtime/player_mesh/lod_r02_256/catalog.json --mesh-texture-size 256 --mute` 또는 `tests/part_composition_test.py`에서 확인한다. 게임 에셋 없이 실행하는 `--demo`는 공개 도형을 사용한다. [제작 절차](ai-asset-pipeline/unreal_pipeline.md#플레이어-gltf-출력과-연결) · [비교 기록](ai-dev-log/2026-11-23-player-mesh-lod.md)

## 검 Trail 정점 생성

훈련장의 기본 Trail은 `compute_sword_trail.ComputeSwordTrail`을 사용한다. CPU는 실제 궤적·판정과 표시 구간 분류를 유지하고, 작은 제어점 배열만 전송한다. GPU Compute가 곡선 보간·띠 정점·UV·색/알파를 생성하고 같은 SSBO를 vertex shader에서 바로 읽어 Instancing으로 표시한다. 런타임에서 정점을 CPU로 다시 읽지 않는다.

훈련장 설정의 `sword_effects.trail_render_subdivisions`는 CPU·Compute의 일반 곡선 표시를 구간당 2등분한다. 검 접촉과 피격 베임선은 240Hz 검날 표본을 계속 쓰고, 찌르기 윤곽은 기존 표시 경로를 사용한다. 설정값이 없는 경우 표시 분할은 3이다.

생성 다음의 shader storage 접근은 `glMemoryBarrier(GL_SHADER_STORAGE_BARRIER_BIT)`로 연결한다. 검사에서만 사용하는 CPU readback에는 별도 buffer update barrier를 사용한다. 메모리 가시성은 [Khronos 공식 설명](https://wikis.khronos.org/opengl/GLAPI/glMemoryBarrier)을 따른다.

OpenGL 4.3 기능이 없는 경로는 CPU 표시로 돌아간다. Compute 컴파일·실행 오류를 정상 CPU 성공으로 숨기지 않는다. CPU 기준 구현은 `PicoSwordEffects(..., trail_backend="cpu")`, 훈련장 설정은 `sword_effects.trail_renderer`로 선택한다. 기본 프로그램은 Compute를 요청하며 첫 Trail 표시 때 프로그램을 준비한다.

검 궤적·충돌·타격당 중복 명중 방지는 CPU 전투 모듈의 책임이다. GPU 정점과 CPU 원본의 좌표·UV·알파 및 실제 화면은 별도 검사한다. 실측과 미검증 범위는 [최신 기록](ai-dev-log/2026-11-15-compute-trail-shadow-quality.md)을 따른다.

## 미사일 연기 띠

`PicoMissileEffects`는 OpenGL 4.3 이상이고 정점 셰이더에서 SSBO를 읽을 수 있으면 `ComputeMissileSmoke`를 기본으로 사용한다. CPU는 비행·충돌·연기 제어점의 상태를 갱신한다. Compute Shader는 연기 띠의 폭, 방향, 투명도와 반복 UV의 경계를 계산한다. 정점 셰이더가 출력 SSBO를 직접 읽어 한 번에 그린다. 출력은 CPU로 읽어 오지 않는다.

셰이더와 일반 6발 분량의 버퍼는 로딩에서 준비한다. Compute 쓰기와 그리기 읽기 사이에는 SSBO 메모리 배리어를 둔다. SDL에 돌아가기 전에 뷰포트·프로그램·텍스처·SSBO 바인딩을 복원한다. 지원 기능이 없으면 기존 SDL 메시를 그리며, CPU 대조는 `PicoMissileEffects(..., smoke_backend="cpu")`로 선택한다. 폭발 불꽃과 연기는 기존 폭발 렌더러가 그린다. [전후 검증](ai-dev-log/2026-11-23-missile-smoke-compute.md) · [OpenGL 4.3 사양](https://registry.khronos.org/OpenGL/specs/gl/glspec43.core.pdf)

## 효과 도형 제출

띠·리본 효과는 `PicoRenderer.triangles`로, 연결 선분은 `polyline`으로 제출한다(규칙은 [그래픽스 가이드라인](graphics_guidelines.md#렌더-상태와-제출)). 이전의 가로줄 채우기는 `native_gl`의 선 끝점 규칙 때문에 줄 오른쪽 끝 픽셀이 빠졌다. 그래서 현재 경로에서는 얇은 띠가 더 이어지고 가장자리 1px가 다르다. 전후 대조는 `tests/rendering/compare_action_effects.py`로 `output/visual_compare/w6_action_effects/`에 만들며, 비교 기준 구현은 `tests/automated/legacy_action_effects.py`다.

## 본편 연결

일반적인 실행은 `ferrial_drive.runtime.run_application(program, width=..., height=..., title=...)`을 호출한다. `program`은 다음 규약을 제공한다.

| 항목 | 역할 |
| --- | --- |
| `running` | 실행 중인 bool. 종료할 때 False로 바꾼다. |
| `enter()` | 열린 캔버스에서 게임 장면·에셋·UI 자원 준비 |
| `handle_event(event)` | 입력 처리. Esc 등 게임별 입력은 프로그램에서 결정 |
| `update(delta_seconds)` | 초 단위 경과 시간으로 갱신 |
| `draw()` | 화면 지우기와 장면/UI 그리기 |
| `exit()` | 에셋 관리자·폰트·텍스처 해제. 부분 초기화 실패에도 호출 가능해야 함 |

기본은 OpenGL·60FPS 제한·VSync 꺼짐이다. `frames_per_second`, `vsync`, 검증용 `frame_limit`를 실행 인자로 지정한다. VSync는 창 생성 시 요청하는 값이다. `renderer_info(pico).vsync_flag`는 SDL이 보고한 플래그이며 실제 표시 타이밍 측정을 대신하지 않는다. 근거: [SDL 렌더러 정보](https://wiki.libsdl.org/SDL2/SDL_RendererInfo). 본편 설정 UI·저장·실행 중 VSync 변경 기능은 별도다.

`accept_text = True`이면 UTF-8 입력·IME 조합·반복 키를 전달한다. `render_driver` 속성으로 기본 OpenGL 요청을 바꿀 수 있다. `None`이면 SDL이 선택한다. 실제 드라이버가 OpenGL이 아니면 에셋 Bicubic은 Linear로 대체된다. GLSL 컴파일 실패는 오류로 보고한다.

SDL 종료 입력은 루프가 처리한다. 시작·입력·갱신·그리기와 단계 계측에서 예외가 발생해도 `exit()` 다음에 캔버스를 닫는다. 본편은 ADV·음악·HUD·배경 정리 중 하나가 실패해도 나머지 자원과 교전 자원의 종료를 시도한다. 한 프로세스에서 창과 캔버스 하나만 사용하며 멀티 윈도우 구조가 아니다. 게임 그리기와 GPU 업로드는 메인 스레드(이 문서의 렌더 스레드)가 맡는다. 예외로 `native_gl`의 교전 로딩화면은 자원을 공유하지 않는 두 번째 GL 컨텍스트의 스레드가 같은 창에 그리고, 그동안 메인은 화면에 그리지 않는다. [교전 로딩화면](unit-tests/loading_boot.md#렌더-스레드) Live2D 인물은 메인 스레드에서 본편과 텍스처를 공유하는 호환 프로필 컨텍스트에 그린다. [다중 GL 컨텍스트](graphics_guidelines.md#다중-gl-컨텍스트) 경과 시간 전달은 가변 주기이며 고정 주기 게임 시뮬레이션은 아직 포함하지 않는다.

## 별도 루프와 자원 수명

자체 게임 루프가 필요하면 `with PicoCanvas(width, height, title) as canvas:`를 사용한다. `canvas.pico`에서 기존 Pico2D/SDL API를 사용하고 `canvas.present()`로 표시한다. `canvas.info`는 실제 드라이버 이름과 SDL이 보고한 가속·VSync 플래그·렌더 타깃 지원 정보다.

본편의 타이틀·교전, 이동 훈련·전투 테스트와 하드웨어 벤치마크의 기본 렌더러는 `native_gl`이다. 창·입력·이미지 해석·오디오는 Pico2D와 SDL을 사용한다. 텍스처·렌더 타깃·뷰포트·클립·블렌드와 화면 표시는 FDrive의 OpenGL 코드가 관리하며 SDL 렌더러 생성과 큐 제출은 생략한다. OpenGL 4.3 Core 프로필이 필요하다. 비교용 SDL `opengl` 렌더러는 호환 프로필이며 런타임 메시를 쓰는 교전은 지원하지 않는다. 비교용 `--render-driver opengl`과 SDL dummy 자동 검사 경로를 지원한다. 독립 도구의 `PicoCanvas()` 기본 드라이버는 `opengl`이다. [그림자·성능 비교](ai-dev-log/2026-11-23-native-gl-direct-optimization.md)

본편 ADV는 타이틀·교전과 같은 렌더러(기본 `native_gl`)에서 실행한다. ADV가 쓰는 SDL 텍스처·복사·사각형 호출은 `PicoNativeGl`이 같은 이름으로 대신하며, 배경 Bicubic 샘플러는 `#version 330 core` 셰이더라 그대로 쓴다. 장면 사이에 창과 렌더러를 다시 만들지 않는다. 다른 드라이버로 시작한 세션만 `GameRenderSession`이 교전 드라이버로 되돌린다. 타이틀 복귀 때 교전 메모리 정리로 앱을 다시 띄우는 경로는 같은 창을 재사용한다. 독립 ADV는 SDL `opengl`에서 실행한다. 확인 검사는 `python -m unittest discover -s tests/rendering -p test_game_render_handoff.py -q`이며, ADV 렌더 검사 3개(`test_adv_scene_backdrop_render`, `test_adv_tv_effect_render`, `test_game_adv_pause_render`)는 두 렌더러에서 각각 실행한다.

직접 경로에서 연속 바닥 타일은 순서를 유지한 채 한 번 제출한다. 공통 셰이더 패스는 직접 경로가 설정한 상태를 재사용하고, 별도 GL 패스에서 이어지는 경계는 실제 상태를 확인한다. 아틀라스 텍스처는 빈 RGBA 저장소를 만들지 않고 원래 채널 및 압축 형식으로 올린다.

훈련장 바닥은 보이는 열과 행의 반올림한 경계로 타일 정점을 채운 뒤 한 번 제출한다. 격자선과 미터 눈금은 직접 OpenGL의 단위 배율·알파 합성 조건에서 전용 512×512 아틀라스로 함께 제출한다. 눈금마다 문자열과 색을 재사용한다. 일반 정점 제출과 VBO 모두에 적용된다. [교전 검증](ai-dev-log/2026-11-23-ground-grid-batch.md)

직접 OpenGL의 HUD 배율·이동은 뷰포트와 배율을 함께 적용한다. 같은 타깃과 투영 크기에서 뷰포트 원점이나 클립이 변하면 기본 VAO의 정점 속성 설정을 유지한다. 타깃 전환과 외부 셰이더 진입 시에는 제출을 마치고 상태를 복원한다.

플레이어의 3D 포즈는 표시 프레임마다 샘플링하고 같은 프레임의 본체·그림자가 본 팔레트를 공유한다. 인간형 적은 전투 시간의 1/60초 구간마다 표시 포즈를 갱신한다. 샘플 사이에는 본 팔레트를 재사용하고 표시 프레임마다 현재 월드 좌표·카메라·줌을 화면 배치에 적용한다. 색상 패스는 메시 타깃의 고유 크기를 프로그램에 전달한다. 인간형의 사망 반응은 교전 종료 뒤 별도의 표시 경과 시간으로 진행한다.

직접 렌더러는 월드와 HUD의 일반 정점·인덱스를 항상 VBO로 제출한다. 최대 512KiB씩 모아 2MiB VBO의 새 범위에 한 번에 올린다. 렌더 타깃·클립·텍스처 변경과 직접 셰이더 패스 사이에서 기존 그리기 순서를 보존한다. 범위를 모두 쓰면 저장소를 교체한다. 단일 제출이 512KiB를 넘으면 앞선 묶음을 먼저 제출하고 원본 정점을 VBO에 바로 올린다. 클라이언트 배열 경로와 `FDRIVE_NATIVE_VERTEX_SUBMISSION`은 제거했다. [성능·그림자 비교](ai-dev-log/2026-11-23-native-vbo-stream.md)

생성 순서는 **캔버스 → 에셋 관리자·UI → 장면**이다. 종료는 **장면·에셋 관리자·폰트/텍스처 → 캔버스** 순서다. 렌더러가 닫힌 뒤 GPU 자원을 그리거나 해제하지 않는다. `run_application()`의 `exit()`는 이 순서를 보장하는 연결 지점이다. 캔버스가 게임의 에셋 관리자를 대신 소유하지는 않는다.

`native_gl`의 HUD는 Pico2D와 같은 이름의 `SDL_RenderGeometry`·`SDL_RenderDrawLine` 등을 호출하지만, 활성 캔버스에서는 FDrive의 직접 OpenGL 구현으로 연결된다. 함수 이름이나 호출 횟수만으로 실제 SDL 렌더러 사용량을 판단하지 않는다.

OpenGL 요청을 위해 바꾼 SDL 드라이버 힌트는 초기화 후 원래 값으로 돌린다. 생성에 실패한 경우 소프트웨어 렌더러를 시도하며 SDL dummy는 OpenGL을 요청하지 않는다. 적용 여부는 요청값 대신 실제 드라이버와 `resource.filtering`으로 확인한다. Pico2D 라이브러리 원본은 수정하지 않는다.

## 스프라이트와 SDL UI 합성

`PicoAssetBackend`·`PicoSprite`는 같은 `rendering.bicubic` 구현을 사용한다. 샤프닝은 프리렌더 패킹 단계이고 Bicubic은 화면 표시 단계다. 프레임별 경계·알파 처리를 유지한다.

여러 에셋은 `with resource.render_batch():` 안에서 연속으로 그릴 수 있다. 이 문맥은 GL 상태 변경과 복원을 묶는다. GPU 인스턴싱이나 여러 스프라이트를 한 번의 GPU 그리기 명령으로 합치는 기능은 아니다. 문맥 안에서 SDL UI 그리기·뷰포트/배율·렌더 타깃 변경을 섞지 않는다. 배치가 끝난 뒤 기존 SDL 도형·글자·HUD를 그린다.

공통 실행부는 `runtime`, 렌더링은 `rendering`을 사용한다.

## 독립 PBR 파츠 아틀라스

근거리 적의 PBR 파츠와 독립 파츠 시험은 `part_motion_gpu` 카탈로그에서 모션·방향 별칭, 프레임별 타일 좌표와 흐름 범위, 깊이·노멀·발광·재질·코팅을 읽는다.

| 구성 요소 | 책임 |
| --- | --- |
| `PartMotionCatalog` | 방향 레코드와 코팅 해석. 모션 별칭은 파싱 결과를 공유한다. |
| `PartAtlasResidency` | 방향과 GPU 페이지 참조 수명, 디코드 작업자, 선행 요청과 축출. |
| `AtlasTextureCache`·`PartPageCache` | 디코드 결과의 GL 전송. 텍스처 적재는 자체 바인딩 구간을 사용한다. |
| `PartPainter` | 파츠 보간·깊이·PBR 채널의 GLSL 조합과 제출. |
| `PicoPartMotion` | 활성 포즈 선택과 파츠·그림자·확대 호출 순서. |

Combat v1.5는 소형·중형 적의 지면 사영을 해당 동작·방향의 박스 프록시로 계산한다. 그림자 포즈는 아틀라스의 표본 주기를 따르며, 같은 기종·동작·방향·프레임의 그림자 형상과 깊이 패스를 공유한다. 배경 위에 적 지면 그림자를 먼저 제출한 뒤 적 본체를 발 위치 순으로 그린다. 훈련장 그림자 토글은 플레이어와 적에 적용한다.

아틀라스 워커는 크기에 관계없이 페이지의 파일 읽기·무결성 검사·디코드를 처리한다. 렌더 스레드는 완료된 작업을 확인해 최대 4회·6MiB의 프레임 예산 안에서 업로드한다. 이보다 큰 단일 페이지는 첫 업로드로 허용한다. 압축 적 카탈로그의 근거리 PBR 페이지가 준비되는 동안에는 같은 기종·동작·방향의 군집 포즈를 표시한다. [적 카탈로그와 적재 제한](tool-usage/atlas_memory_options.md#적의-방향별-아틀라스-제한)

독립 PBR 방향 메타데이터를 준비할 때 페이지의 정규화된 경로와 SHA-256을 캐시 키로 확정한다. 전투 중에는 방향 워커가 이 키를 준비하고, 페이지 디코드·상주 조회·GL 업로드가 같은 키를 사용한다.

### 후속 적재·제출 정책

| 단계 | 목표 구조 | 확인할 결과 |
| --- | --- | --- |
| 전투 중 적 적재 | 방향과 상태 전이를 기준으로 다음 페이지를 준비한다. 개별 업로드가 길 경우 페이로드 분할을 검토한다. | 근거리 진입·록온·이동/공격 상태 변경의 대체 포즈 표시 시간과 프레임 지연을 확인한다. |
| 적 제출 | 프레임별 타일 정보와 인스턴스별 위치·재생 위상·효과를 분리한다. 겹침 순서를 보존할 수 있는 범위에서 같은 프로그램과 페이지를 쓰는 적의 상태 변경을 묶는다. 확대용 중간 타깃의 공유를 비교한다. | 적 30기 전투에서 타깃 설정·flush 횟수, CPU 제출·GPU 시간 및 픽셀 차이를 비교한다. |

적재 스케줄러는 현재 요청 중 상주한 방향과 기본 자세를 축출에서 보호한다. 품질이나 장면 전환에서 이전 작업의 결과는 새 캐시에 이어 붙이지 않는다. 상세 Flame Graph의 `atlas.stream.ready_uploads`는 렌더 스레드에서 완료 확인·축출·GPU 업로드에 걸린 시간을 포함한다.

플레이어 아틀라스의 과거 적재·그림자 검증은 전환 전 개발 기록에서 확인한다. [방향별 적재 계측](ai-dev-log/2026-11-20-combat-frame-bottlenecks.md) · [백웨폰 선적재](ai-dev-log/2026-11-22-back-deploy-preload.md) · [메시 전환 후 교전 메모리](ai-dev-log/2026-11-23-combat-memory-after-player-mesh.md)

셰이더 프로그램을 공유할 경우 GL 컨텍스트와 실제 셰이더 변형을 공유 키에 포함한다. 진입 계측에서 컴파일·링크·uniform 조회를 분리해 방향 보간 및 PBR 합성 프로그램의 첫 생성 비용을 확인한다.

## 파츠 픽셀별 깊이 순서

색 합성은 픽셀별 파츠 번호를 깊이 오름차순으로 정렬한다. 16개까지 삽입 정렬, 그보다 많으면 반복형 퀵소트를 사용한다. 깊이가 같으면 입력 파츠 순서를 유지한다. 현행 카탈로그는 최대 13파츠다.

## 근거리 적 시트의 GL 상태

교전 로딩의 첫 단계에서 적의 묶음 본체·그림자, 시트 확대, 군집 Compute, 인간형 인스턴스의 프로그램 바이너리를 준비하고 로딩 화면에 `셰이더 준비 중 N/M`(M은 준비 묶음 수)을 표시한다. 본편은 타이틀이 아니라 교전 로딩 화면에서 실행한다. 창의 첫 프로그램부터 캐시를 쓰도록 캐시는 로딩 화면보다 먼저 켠다. 적 아틀라스와 인간형 메시를 설치한 뒤에는 처음 필요할 때 만들던 객체(군집 Compute 프레임, 인간형 인스턴스의 본체·그림자 자원, HUD 방향성 블러 샘플러)를 만들고, 교전 중 적 에셋 품질을 교체한 직후에도 같은 준비를 호출한다. **교전 갱신이 시작된 뒤에는 셰이더 프로그램을 만들지 않는 것이 기준이다.** 새 효과를 추가할 때 그리기 중 처음 생성하는 객체는 로딩 준비에 함께 넣는다. 컴파일 결과는 `output/shader_cache/`에 저장하고 같은 소스·GPU·드라이버의 다음 실행에서 재사용한다. 소스나 GL 드라이버 식별자가 바뀌거나 저장된 바이너리가 손상되면 해당 항목을 새로 만든다. 바이너리 형식을 제공하지 않는 컨텍스트는 기존 GLSL 경로를 사용한다. 적 그림자 텍스처 시트는 묶음이 처음 필요할 때 할당한다.

교전 뷰의 `EnemyUpscaleScratch`는 기종 간에 `EnemyGlSheet`, 네이티브 확대 입력과 필터를 공유한다. 직접 OpenGL 교전에서 근거리 PBR 시트는 같은 GL 구간에서 Bicubic으로 확대해 월드에 합성한다. SDL OpenGL 대조 경로는 SDL 타깃 전환으로 시트를 확대하며 개별 시트 SMAA를 지원한다.

상태 관리자는 각 시트의 SDL 경계에서 상태를 확보하고 복구한다. 한 구간에서는 프로그램, FBO, 뷰포트, 블렌드와 텍스처 유닛의 바인딩을 기억한다. 크기가 바뀐 타깃의 FBO만 교체한다. 최종 출력 시트는 기종별로 보관해서 SDL의 발 위치 순 합성에 사용한다. [그래픽스 작업 가이드라인](graphics_guidelines.md)

## 독립 실행·검증

### 지면 효과 배치

`PicoGroundEffects`의 기본 `backend="batched"`는 로딩 중 원본 PNG 시트를 공통 RGBA 아틀라스로 조립한다. 원본 파일은 수정하지 않는다. 파티클별 위치·회전·반전·색·수명·가림 수치는 재사용 CPU 버퍼에 채워 한 번 업로드하고 `GroundEffectBatch`가 인스턴싱한다. 현재 공통 아틀라스에서는 파티클 수와 관계없이 비어 있지 않은 레이어마다 한 번 제출한다. 기체 앞·뒤 레이어는 각각 제출하며 입자 순서는 정렬하지 않는다. 연기 알파·마찰 cutout·Trail 음영 계산은 개별 경로와 공통 GLSL 본문을 사용한다.

버퍼와 데이터 텍스처는 용량이 늘어날 때만 확장하며 매 호출 재생성하지 않는다. texture unit 1·unpack/PBO·clip·scale·render target 상태를 복원하고 기존 Pico2D/SDL 그리기와 합성한다. `backend="individual"`은 대조용으로 보존하며 원본 개별 텍스처는 이 경로를 처음 쓸 때만 불러온다. 기본 실행은 공통 아틀라스만 GPU에 보관한다. 개별/배치 대조 실행은 두 텍스처 세트를 함께 보유하므로 메모리 비교 결과로 사용하지 않는다.

`tests/automated/test_ground_effect_batch.py`는 원본 게임 에셋 없는 최소 패턴으로 순서·버퍼 재사용을 검사한다. `FDRIVE_GPU_TESTS=1`로 실행하면 회전·반전·앞뒤 가림·스케일·클리핑·렌더 타깃의 개별/배치 픽셀 비교와 GL 상태·실패 복구를 검사한다. 실기 UHD 630 성능 검증과 구분한다. 자동 대조 명령은 [하드웨어 벤치마크 안내](tool-usage/hardware_profile_benchmark.md)를 따른다.

```text
python -m unittest tests.automated.test_rendering_runtime -q
```

표시 확인은 `tests/asset_loader_test.py`의 공개 도형 샘플 또는 `tests/sword_movement_test.py --demo`로 수행한다.

실제 GPU 검사는 `FDRIVE_GPU_TESTS=1`을 지정하고 `python -m unittest tests.automated.test_asset_bicubic_gpu -q`로 실행한다. Windows에서는 숨긴 실제 OpenGL 창을 사용한다. 자동 검사는 import 부작용·자원 종료 순서·예외 정리·재시작·힌트 복원과 Bicubic 픽셀/클립/SDL 합성을 구분한다. 대상 내장 그래픽 기기의 FHD 165FPS·수백 기·이펙트·HUD 동시 성능은 별도 실측 대상이다.
## 군집 선별과 포즈 계산

계층·Compute 군집 렌더의 기본 경로는 `arrays`다. 선별·정렬·재생 자세·패킹을 C++에서 배열로 처리한다. `FDRIVE_CROWD_BACKEND=python|cpp|arrays`로 직접 지정할 수 있고 `python`은 대조·계측용, `cpp`는 기존 행 구성에 C++ 패커를 쓰는 경로다. 실행 전에 `python automate/run.py render-batch`로 현재 Python용 확장 모듈을 빌드한다. 적 라벨 표시·deferred·64기 미만·다른 카메라/투영은 arrays에서도 기존 행 구성과 C++ 패커를 쓴다. C++은 재사용 CPU 저장소를 소유하며 기존 Python 패스가 GL 버퍼·프로그램·컨텍스트의 생성과 해제를 담당한다. 셰이더, 타일 선택, 가림 순서와 전투 규칙은 공통 경로를 사용한다.

환경 변수를 지정하지 않은 실행은 확장이 없거나 오래됐을 때, Python GL 인자 가드·`FDRIVE_GPU_STAGE_PROBE`·`FDRIVE_DRAW_API_PROBE`를 쓸 때 `python`으로 대체하고 사유를 표준 오류에 한 번 출력한다. 벤치마크의 `--gpu-passes`도 `python`으로 측정한다. 보고서의 `crowd_backend`와 `crowd_backend_reason`에 실제 경로와 사유를 남긴다. 직접 지정한 `cpp`·`arrays`는 대체하지 않고 불러오기 실패와 GL 가드 동시 사용을 오류로 알린다. 단계 계측 환경 변수와 직접 지정을 함께 쓰면 C++가 `_dispatch`를 거치지 않아 내부 단계가 기록되지 않으므로 함께 쓰지 않는다. 외곽 GPU 시간과 Python 호출 추적은 가능하지만 C++·드라이버 내부 함수 분해를 뜻하지 않는다. [수치 시연](../samples/native_crowd_batch/README.md)

교전 렌더러는 Numba 군집 저장소가 있는 64기 이상 장면에서 연속 레코드의 위치·생존·사망 연출 시간을 배열로 검사한다. 화면 경계의 최종 투영과 발밑 깊이 정렬은 개별 경로와 같다. HUD는 현재 카메라와 플레이어 중심 시야 양쪽에 걸치는 표적을 매 갱신 시점의 좌표로 선별한다.

교전과 훈련장의 `enemy_type_layers` 설정은 근거리 → 원거리 → 인간형 순서를 적용한다. 각 유형에서 발밑 깊이로 정렬한 본체를 먼저 그리고 총구 섬광·근접 궤적·발사한 탄환을 그린다. 유형이 겹치는 픽셀은 뒤쪽 패스가 위에 합성된다.

Combat Test의 `crowd_compute` 설정은 직접 OpenGL의 군집 아틀라스에 적용한다. CPU가 넘긴 근거리·원거리 아틀라스 후보에서 가시 행과 포즈 타일을 구하고, 순서대로 압축한 인스턴스와 간접 그리기 명령을 GPU에 작성한다. Compute 뒤의 SSBO·간접 명령 barrier로 그리기에 필요한 가시성을 확보하고, `glFlush`로 작업을 넘긴다. 그림자와 본체는 같은 컨텍스트에서 CPU 완료 대기나 되읽기 없이 제출한다. 근접·록온으로 선택된 상세 PBR 파츠는 기존 패스를 사용한다. 유형 안에서 연속된 아틀라스 본체를 묶고 공격 이펙트를 본체 뒤에 그린다. [비교 실행과 계측](tool-usage/hardware_profile_benchmark.md#combat-test-연결과-보고서)

군집 입력은 기체마다 한 행을 작성한다. 그림자 패스는 발밑 깊이로 정렬한 인덱스로 본체의 위치·스케일·시각을 읽고, 포즈별 그림자 타일이나 대체 스케일을 적용한다. 입력 두 범위와 출력 버퍼를 한 GL 바인딩 구간에서 준비한다.

### 인간형 런타임 메시

`humanoid_runtime_mesh`는 `data/runtime/enemy_mesh/shock_bot_r02_10k/catalog.json`을 가리킨다. 직접 OpenGL에서 삼각형 10,012개의 메시와 이동·근접·사격·피격·격파·Knockdown glTF를 읽는다. `material_texture_size`는 재질 텍스처 업로드 크기를 256×256으로 고정한다. Clip의 실제 끝 시간과 Unreal에서 정한 공격 구간을 사용한다. 이동 방향은 연속 각도로 평가한다. 키 사이의 이동·스케일은 선형, 회전은 쿼터니언 구면 보간을 사용한다. 동작 전환은 최대 80ms 동안 직전 자세에서 새 동작으로 보간한다. 총구는 오른팔 발광부의 본 로컬 좌표를 사용하고, 지면 그림자는 본체와 같은 자세의 메시에서 구한다.

`humanoid_mesh_instanced`는 기종별 합성에서 인간형이 두 기 이상일 때 스킨 메시와 광원 깊이 인스턴싱을 사용한다. 직접 OpenGL의 월드 SMAA 경로는 최대 64기의 골격 행렬을 한 버퍼에 올려 `glDrawElementsInstanced`로 색상·광원 깊이를 각각 그린다. 확대 타일이 GPU 텍스처 크기 한도를 넘는 경우와 개별 확대 대조 경로는 8기씩 묶는다. 기체별 타일에 깊이와 클립을 분리하고 Bicubic으로 확대해 발밑 순서로 월드에 합성한다. 그림자 합성도 인스턴스 쿼드를 사용한다. 한 기체와 기종을 섞어 깊이 정렬하는 모드는 개별 경로를 사용한다.

프레임 안에서 같은 포즈가 같은 순서로 들어간 본체·그림자 묶음은 업로드한 골격 행렬 버퍼를 공유한다. 다음 프레임에 다시 작성하며, 프레임별 재사용 묶음은 최대 32개까지 보관한다.

화면에 들어온 인간형의 포즈는 동작별로 모아 각 기체의 재생 시각과 전환 가중치로 보간한다. 관절 계층 행렬은 Numba가 있으면 로딩 중 준비한 수치 커널에서 계산하고, 사용할 수 없으면 NumPy 경로를 쓴다. 스킨 팔레트를 여러 기체에 대해 한 번에 계산하고 각 결과를 해당 기체의 본체·그림자·총구 위치에 사용한다.

새 동작은 Unreal의 같은 Skeleton으로 제작한 뒤 `runtime_mesh_export`로 출력하고 메시와 상대 참조 파일을 런타임 패키지에 둔다. 카탈로그의 `motions`와 교전 상태의 연결을 갱신한다. 공격 동작 교체 시 `attack_cuts_seconds`를 새 동작의 준비·공격·회수 경계에 맞춘다. 로컬 메시 패키지를 불러올 수 없는 환경에는 스프라이트 호환 경로가 있다.

플레이어는 같은 깊이의 관절을 묶어 부모 월드 행렬과 곱한다. 본체·무장·잔상은 각자 요청한 클립 시각과 방향을 사용한다. 지면 입자 표현은 설정의 발생량·수명·상한을 적용하고 동일한 인스턴스 순서로 제출한다.

### 소형 적 3D 메시

훈련(`game/training_encounter.json`)과 Combat Test(`samples/combat_test_v1_5/encounter.json`)의 `rendering.small_runtime_mesh`가 있으면 소형(`kind: small`) 적을 신 디자인 r28의 3D 인스턴스 메시로 그린다. 직접 OpenGL이 아니거나 로컬 데이터(`data/runtime/enemy_mesh/small_r28/blockout.json`)가 없으면 기존 소형 아틀라스를 쓴다.

- 부품 하체(`part_mesh`): `{"lower": npz, "textures": {"basecolor", "normal", "energy"}, 선택 "energy_color"}`가 있고 npz가 있으면 하체를 Meshy 원형에서 만든 텍스처 강체 부품 메시(로컬 `data/runtime/enemy_mesh/small_v2/`, 하체 2,020삼각형, 원형 대비 0.75배)로 바꾼다. 블록아웃은 역할별 상체만 주고, 상체는 새 몸체 윗면 높이로 올린다. `uppers`(`{역할: {"mesh": npz, "textures": {…}}}`)에 든 역할은 블록아웃 상체 대신 부품 상체(전부 상체 본, 런타임 좌표 그대로)를 모든 폴리 수 후보·그림자에 공통으로 쓴다. 현재 돌격(`upper_assault.npz`, 142삼각형, 1024 텍스처)과 원거리(`upper_ranged.npz`, 890삼각형, 2048로 굽고 1024로 줄인 텍스처, 가려진 면은 지워 열린 메시)가 있다. 텍스처 세트(하체, 역할별 상체)는 같은 유닛 1~3을 쓰고 역할 범위를 그리기 직전에 바꿔 묶는다. 벤치·검수 도구는 `--part-mesh` 폴더의 `upper_<역할>.npz`·`upper_<역할>_<종류>.png`를 자동으로 읽는다. npz는 `Tools/blender_pipeline/export_rigid_parts.py`가 관절 분리 blend에서 만든다(위치·면 법선·UV·접선·본·재질과 다리 피봇). 하체는 네 번째 재질(`TEXTURED`)로 기본색(sRGB)·접선 공간 노멀·Energy 마스크를 텍스처 유닛 1~3에서 읽고, Energy는 `energy_color`로 빛난다. 정점 형식은 블록아웃도 같은 14 float(위치·법선·본/재질·UV·접선)다. 파일이 없으면 블록아웃 하체로 돌아간다.
- 부품 하체의 포즈 표: `part_mesh`의 `pose_table`·`walk_types`·`death_types`(로컬 `small_v2/`)가 있으면 새 하체 골격으로 Unreal에서 구운 표를 그대로 쓴다(`automate/small_enemy_motion.py --target small_v2`, `small_enemy_pose_bake.py --target small_v2`). 없으면 r28 Unreal 클립을 `retarget_pose_table`로 새 관절 위치에 옮겨 쓴다. 리타깃은 몸체·회전대·상체의 부모 기준 회전을 유지하고 회전 중심만 바꾸며, 넓적다리·정강이는 원래 관절 축 둘레 각도를 새 축에 다시 적용한다. 다리 길이가 달라 걷기에서 앞발이 지면 아래로 최대 약 0.2m 들어간다.

- 설정: `blockout`(블록아웃 매니페스트), `pose_table`(Unreal 클립을 구운 npz, 없으면 절차 초안), `display_scale`(모델 m → 화면 배율, 현재 0.78 = 현행 아틀라스의 약 1.6배), `detail`(1 중간 폴리 수), `stride_m`(걷기 한 주기 이동 거리), 선택 `attack_clips`(공격 단계 → 클립 구간 비율)·`material_pbr`·`transition_seconds`.
- 사망 클립: `death_types`(포즈 표 옆 `death_types.json`)가 처치 연출 유형(`kill_effects.choose_style`의 cut·blast·delayed·heavy) → 사망 클립을 정한다. 앱이 쓰러진 순간의 유형을 적 ID별로 `death_styles`에 두고 교전 뷰가 메시 뷰에 넘긴다. 처치 연출이 꺼져도 유지한다. 유형을 모르거나 대응표가 없으면 `default_clip`이다. 사망 유지 시간은 가장 긴 사망 클립 길이다.
- 걷기 클립: `walk_types`(포즈 표 옆 `walk_types.json`)가 역할 → 걷기 클립(walk·walk_ranged·walk_guardian·walk_buffer)과 클립별 모델 보폭을 정한다. 위상은 이동 거리 ÷ 보폭이라 재생 속도가 실제 이동 속도에 비례한다. `stride_m`은 기본 `walk` 한 주기의 게임 거리이고 다른 걷기는 모델 보폭 비율로 늘이거나 줄인다. 대응표가 없으면 모든 역할이 `walk`다. 원본 정의는 `automate/small_enemy_walk_types.json`이다.
- 형상: 강체 파츠 14본(몸체·다리 4×회전대/넓적다리/정강이·상체). 공유 하체 1회 + 역할별 상체 4회 인스턴스 제출. 역할은 프로필 `role`, 없으면 원거리 공격 유무로 ranged/assault 상체.
- 동작: 포즈 표(프레임×본 mat4)를 SSBO로 두고 컴퓨트가 기체×본 행렬(이전·현재 클립 4샘플 80ms 전환·yaw·배율·피격 기울기)을 프레임당 한 번 만든다. 재생 규칙은 소형 아틀라스와 같은 상태 판정(`combat/small_mesh_view.py`).
- 그리기: 렌더러의 논리·픽셀 뷰포트로 투영하고, 현재 타깃이 텍스처면 후보 깊이 버퍼를 붙여 직접 그린다(월드 SMAA 전). 기본 화면이면 레이어에 그려 합성한다. 뒷면 컬링, 정점 공유. 조명은 플레이어 `lighting.json`의 key 광원·환경·노출 PBR이고, 지면 그림자는 같은 광원 방향으로 사영한 대리 형상의 반해상도 마스크(깊이 조기 기각)다.
- 교전 연결: 교전 뷰와 군집 배열 경로에서 small을 메시 행으로 빼고 종류 층 순서(근거리 → 원거리 → 인간형)에서 그림자·본체를 한 번씩 그린다. 피격 점멸은 행에 넣는다. 총구·공격 효과·라벨은 행마다 처리하고, 록온 상자는 몸통 중심 기준 화면 범위, 근접 예고는 실제 머리 높이를 쓴다.
- 판정: 표시 크기에 맞춰 소형의 `radius_m` 2.4·`hit_radius_pixels` 38을 `combat_balance.csv`에서 관리한다. 비교·성능 근거는 [소형 적 3D 비교](small_enemy_3d_feasibility.md).
