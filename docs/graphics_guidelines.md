# 그래픽스 작업 가이드라인

Ferrial Drive의 렌더링, 셰이더, GPU 자원, 아틀라스, 화면 합성 작업에 적용한다. 기존 품질·실행 조건과 작업의 검증 기준을 코드 수정 전에 확인한다. [렌더링 현행 명세](rendering.md) · [아틀라스 메모리 옵션](tool-usage/atlas_memory_options.md)

## 렌더 상태와 제출

- 명중 섬광처럼 같은 아틀라스 영역을 여러 위치에 가산 합성하는 효과는 `FlashQuadInstances`를 재사용한다. 효과 소유자가 아틀라스와 패스를 한 번 만들고 종료 시 해제한다. 같은 타일·수명·시작/종료 반경을 쓰는 연속 효과를 묶고 각 섬광의 월드 위치, 각도(라디안), 경과 시간(초), RGB, 강도를 전달한다. 지연 중인 섬광은 음수 경과 시간으로 표현한다. 호출 전 기존 렌더 배치를 비우며 타일 UV는 반 텍셀 안쪽을 사용한다. [공유 구현](../ferrial_drive/rendering/flash_quad_instances.py) · [필살기 연결 예](../ferrial_drive/rendering/pico_ultimate_effects.py)
  - 쿼드 네 꼭짓점과 회전·팽창·감쇠는 셰이더에서 계산한다. 효과 수가 배치 한도를 넘으면 표시 순서를 유지해 나누어 제출한다. 새 효과에 다른 수명 곡선이 필요하면 공통 패스에 표현 파라미터를 추가한다. 호환 경로와 비교할 때 화면과 중간 타깃에서 지연·겹침·방향·색·알파를 확인한다.
- 큰 광선·고리·원반 효과는 `PicoRenderer.effect_shape`로 도형 하나를 한 번에 그린다. `filled_triangle`·`ring`은 가로줄마다, `circle`은 둘레만큼의 선분마다 Python에서 그리기를 호출하므로 수명 동안 커지는 효과에 쓰지 않는다. 도형 원본은 [effect_shapes.py](../ferrial_drive/rendering/effect_shapes.py)이고 로딩에서 준비한다.
- 띠·리본처럼 삼각형으로 이루어진 효과는 `PicoRenderer.triangles`로 효과 하나의 삼각형을 입력 순서대로 `SDL_RenderGeometry` 한 번에 제출한다. 연결된 선분과 `circle_outline`(둘레)은 `polyline`(`SDL_RenderDrawLines`)으로 긋는다. 블렌드 모드는 렌더러의 현재 상태를 따른다. [가로줄 채우기와의 차이·대조 도구](rendering.md#효과-도형-제출)
- `directional_blur`는 중첩될 수 있다. 중첩 깊이마다 별도 대상을 쓰며, 하나를 함께 쓰면 안쪽 블러가 바깥에 먼저 그린 월드를 지운다. 화면을 꽉 채우는 월드 레이어는 `zoom_center`를 넘겨 불투명하게 합성한다. 레이어의 알파를 그대로 합성하면 덜 채워진 곳에 이전 프레임이 비쳐 겹겹이 쌓인다. 회귀 검사는 `tests/rendering/test_directional_blur.py`다.

### 상태 소유와 제출 순서

- GL 상태는 같은 렌더러와 컨텍스트 안에서 관리한다. SDL↔GL 경계에서 SDL 큐를 비우고, GL이 수정하는 상태를 확보한다. GL 구간 중에는 상태 소유자를 하나로 두고, 프로그램·타깃·뷰포트·블렌드·텍스처는 그 구간의 기록으로 접근한다. SDL 또는 별도 코드에 제어권을 넘길 때 수정한 상태를 복원하고 기록을 무효화한다. 예외 경로에도 같은 규칙을 적용한다. [SDL_RenderFlush](https://wiki.libsdl.org/SDL2/SDL_RenderFlush)
- 같은 상태의 재설정과 핫 패스의 반복 조회를 줄인다. 상태 캐시를 우회하는 GL 호출이나 SDL 타깃 변경은 소유자가 볼 수 있는 경계에서 처리한다. 기종과 기능이 같은 계약을 따르거나 동일 형식의 임시 자원을 사용하면 소유자와 자원을 공유한다.
- 한 번의 제출로 묶을 수 있는 연속 작업을 찾되, 겹침·깊이·클립·알파·가산 블렌드 순서를 보존한다. 효과나 필터가 요구하는 정밀도를 지킨다.

### 알파·색 공간 규약

- 텍스처의 알파 형식을 자원마다 명시한다. 모션·파츠 아틀라스는 프리멀티플라이 RGBA이며 manifest의 `color_alpha_mode`로 기록한다. `TexturedQuadPass.draw`는 straight가 기본이고 프리멀티플라이 원본은 `premultiplied=True`로 넘긴다. 보간·축소·Bicubic 등 주변 픽셀을 섞는 연산은 프리멀티플라이 값에서 수행한다. 블렌드 계수는 원본 형식에 맞춘다(straight `SRC_ALPHA`, 프리멀티플라이 `ONE`).
- 기본 프레임버퍼와 렌더 타깃은 sRGB로 인코딩된 8비트 값을 담으며 `GL_FRAMEBUFFER_SRGB`를 쓰지 않는다. 조명·PBR은 셰이더에서 `srgbToLinear`로 바꾼 뒤 계산하고 `linearToSrgb`로 되돌려 쓴다. 하드웨어 디코드가 필요한 텍스처만 `GL_SRGB8_ALPHA8`로 올린다(런타임 메시 base color). 알파 블렌드와 가산 합성은 sRGB 값 공간에서 일어나므로 선형 공간 결과와 같다고 가정하지 않는다.

## GPU 자원과 호환성

- 교전 중에는 셰이더 프로그램을 만들지 않는다. 프로그램을 가진 객체는 로딩에서 만들고, 지연 생성이 필요하면 `EncounterView.prepare_combat_objects`나 렌더러의 준비 메서드에 연결한다. [렌더링 현행 명세](rendering.md)
- 프레임 루프의 할당, 셰이더 컴파일, 업로드와 읽기 되돌림을 구분해 조사한다. 반복 자원은 수명과 메모리 상한을 정해 재사용한다. GPU가 읽고 있는 저장소에 다시 쓰는 경로는 fence·버퍼 수명과 함께 확인한다. 동기 대기는 실제 타임라인에서 구간과 원인을 확인한다. [Buffer Storage](https://registry.khronos.org/OpenGL/extensions/ARB/ARB_buffer_storage.txt)
- 배열·배치·인스턴싱은 실제 채널 형식, 샘플러 한도, 패딩과 상주량까지 계산한다. OpenGL 기능을 도입할 때 활성 컨텍스트의 버전·지원 기능을 확인하고, 기존 지원 프로필의 경로와 실패 시 자원 정리를 검증한다.

### 컴퓨트 셰이더와 메모리 배리어

- `glDispatchCompute`가 쓴 결과는 **소비하는 방식에 맞는 비트**의 `glMemoryBarrier` 뒤에 읽는다. 셰이더의 SSBO 읽기는 `GL_SHADER_STORAGE_BARRIER_BIT`, 간접 그리기·dispatch 인자는 `GL_COMMAND_BARRIER_BIT`, `glGetBufferSubData`·복사·`glClearBufferData`는 `GL_BUFFER_UPDATE_BARRIER_BIT`, 정점 속성으로 읽으면 `GL_VERTEX_ATTRIB_ARRAY_BARRIER_BIT`다. 비트가 빠져도 이 PC에서 정상으로 보일 수 있으므로 화면 확인을 근거로 생략하지 않는다. [glMemoryBarrier](https://wikis.khronos.org/opengl/GLAPI/glMemoryBarrier)
- 이전 프레임의 그리기가 읽던 버퍼에 다음 Compute가 다시 쓰면 쓰기 전에 배리어를 둔다(`ComputeMissileSmoke`·`ComputeParticles`의 재사용 지점).
- 배리어 비트는 숫자 리터럴 대신 이름 있는 상수(`GL.GL_SHADER_STORAGE_BARRIER_BIT` 또는 모듈 상수)로 쓴다.
- 런타임 프레임 루프에서 동기식 읽기 되돌림을 하지 않는다. 검증용 readback은 `snapshot`처럼 별도 메서드로 분리하고, 프레임 중 결과가 필요하면 fence를 단 수령 버퍼를 다음 프레임 이후에 읽는다.
- SSBO 바인딩 번호 범위는 아래 [Core 프로필 규칙](#core-프로필-규칙)의 경계를 따른다.

### 다중 GL 컨텍스트

- 본편 컨텍스트 밖에서 GL을 호출하는 경로는 두 가지다. 새 경로를 추가하면 여기와 [렌더링 명세](rendering.md#본편-연결)에 등록한다.
  - [교전 로딩화면](unit-tests/loading_boot.md#렌더-스레드): 별도 스레드, 자원을 공유하지 않는 컨텍스트, 원시 함수 포인터를 쓴다. 도는 동안 메인은 화면에 그리지 않는다. 추적·프로필 도구는 이 스레드를 계측하지 않는다.
  - [Live2D 인물](../ferrial_drive/rendering/live2d_portrait.py): 메인 스레드에서 본편과 **텍스처를 공유하는 호환 프로필** 컨텍스트를 쓴다. Cubism 렌더러가 Core 컨텍스트에서 동작하지 않기 때문이다. 한 번에 하나만 연다.
- 공유 컨텍스트로 전환하기 전에 `flush_sdl_renderer`로 본편 제출을 끝낸다. 전환은 `MakeCurrent` 스코프로 감싸 예외에도 이전 컨텍스트로 돌아간다. 생성 때 바꾼 `SDL_GL_SHARE_WITH_CURRENT_CONTEXT`·프로필 속성은 바로 되돌린다.
- 텍스처·버퍼는 공유되지만 FBO·VAO 같은 컨테이너 객체는 공유되지 않는다. 이런 객체는 그것을 쓰는 컨텍스트 안에서 만들고 지운다.
- 공유 텍스처를 다른 컨텍스트에서 샘플링하려면 쓰는 쪽에서 `glFenceSync` 뒤 `glFlush`하고, 읽는 쪽에서 `glWaitSync`한 뒤 fence를 지운다. 읽기 전 CPU 대기(`glClientWaitSync`·`glFinish`)는 쓰지 않는다.
- GL 상태는 컨텍스트마다 따로 있다. 보조 컨텍스트의 상태 변경은 본편 상태 캐시를 무효화하지 않으며, 반대로 본편 패스 규약도 보조 컨텍스트에는 적용되지 않는다. 종료 때는 보조 컨텍스트 안에서 자원을 지운 뒤 컨텍스트를 지운다.

## 검증과 전수 조사

- PyOpenGL의 호출별 오류 검사는 게임·직접 실행 테스트·벤치마크에서 끄고 자동 검사에서만 켠다. PyOpenGL을 쓰는 렌더링을 바꾸면 `FDRIVE_GPU_TESTS=1`의 실제 GPU 검사를 켠 상태(기본)로 실행한다. 창 실행에서 화면 이상이 보이면 `FDRIVE_GL_ERROR_CHECK=1`로 다시 실행해 GL 오류를 확인한다. 자원을 새로 만드는 로딩 경로에는 생성 직후 `raise_if_gl_error` 확인을 둔다. [설정](tool-usage/performance_timing.md)
- 화면 유지가 목표면 같은 입력에서 대상 타깃의 RGBA와 최종 합성 화면을 대조한다. 리사이즈, 클립, 타깃 전환 등 변경의 영향을 받는 경계를 포함한다. 동일 조건 재실행에도 차이가 있으면 대조군을 추가해 위치·픽셀 수·최대 채널 차이로 기록한다.
- ADV·타이틀·HUD처럼 두 렌더러에서 도는 공통 경로를 바꾸면 `native_gl`과 `--render-driver opengl`의 같은 장면 캡처를 대조하고 최대 채널 차이를 기록한다. 한쪽만 확인했으면 다른 쪽을 미검증으로 남긴다. 기존 검사는 [본편 연결](rendering.md#별도-루프와-자원-수명)의 ADV 렌더 검사 3개다.
- 성능은 느린 실제 경로에 효과를 유지한 채 추적한다. 전후 입력·해상도·품질·제한 조건을 맞추고, 기본 성능 반복 실행과 상세 계측을 구분한다. 함수별 CPU 시간·호출 수, GPU 패스 시간, 프레임 P99·FPS와 해당하는 경우 메모리·업로드를 기록한다. 병목은 기능·함수·발생 조건·시간을 명시하고, 가설은 실측과 구분한다. [성능 계측 사용법](tool-usage/performance_timing.md)
- 전수 조사에서는 게임·프레임워크·도구·테스트·셰이더의 범위를 기록한다. 수정 대상으로 판정한 파일마다 호출 위치, 실제 실행 조건, 위반 근거, 수정안과 확인 방법을 남긴다. 공통 구조로 고칠 항목과 성능 계측이 필요한 후보를 전체 파일을 기준으로 논의한다.

## Core 프로필 규칙

`native_gl`은 OpenGL 4.3 Core 프로필 컨텍스트를 만든다. 본편 ADV도 `native_gl`에서 실행한다. 독립 ADV와 `--render-driver opengl`은 SDL의 호환 프로필 렌더러를 쓰며, 공통 렌더 코드는 두 컨텍스트에서 동작해야 한다.

- 즉시 모드, 고정 행렬·고정 배열, `GL_QUADS`, 속성 스택을 `native_gl` 경로에 추가하지 않는다. `glPushAttrib`와 `GL_TEXTURE_2D` 활성화 전환은 `fdrive_native_gl`이 없는 SDL 경로에서만 쓴다.
- `native_gl`의 셰이더 패스는 `NativeGlRenderer.shader_pass`로 감싼다(`SdlOpenGLPass.batch`와 `EnemyGlSheet.frame`이 사용한다). 패스 경계에서는 상태를 조회하지 않고 [고정 계약과 렌더러 값](world_render_restructure.md#0단계-감사-결과)으로 되돌린다. 서로 다른 객체의 패스 중첩은 오류다. 패스 종료가 되돌리는 항목은 프로그램, 유닛 0의 2D 바인딩, 블렌드 식, 색 마스크, 깊이·컬링 끔, 뷰포트, 시저다. 그 밖의 계약 상태(VAO·버퍼·SSBO·다른 텍스처 유닛·깊이 함수 등)와 직접 바꾼 FBO는 **바꾼 코드가 패스 안에서 되돌린다.** 블렌드 사용·계수와 clear 색은 이전 값에 기대지 말고 쓰기 전에 설정한다.
- `native_gl`의 메시 그리기는 패스 안에서 `NativeGlRenderer.mesh_state`(`_mesh_bindings`)를 연다. 런타임 메시는 직접 OpenGL 전용이다. SSBO 바인딩 0·1, VAO, 그리기 FBO, 텍스처 유닛 0~3, 깊이·컬링·폴리곤 오프셋 설정을 조회 없이 계약값으로 되돌린다. 메시 패스가 이 범위 밖의 상태를 바꾸면 `mesh_state`의 범위를 함께 넓힌다.
- 런타임 메시(`PicoRuntimeMesh`: 플레이어·인간형 적 기체별·인스턴스 타일)의 색 패스는 뒷면 컬링을 켠다(`_begin_target(cull=True)`). 정점 셰이더의 `.xzy` 교환이 거울 변환이라 앞면은 `GL_CW`다. 그림자 깊이 패스는 켜지 않는다. 되돌리기는 `mesh_state` 계약(컬링 끔·`GL_CCW`)이 맡는다. 새 메시 패스는 감는 방향을 반대 방향 대조(틀린 방향이면 크게 달라짐)와 컬링 끔 대조로 확인한다.
- 패스 안의 지역 저장·복원은 `SdlOpenGLPass.outer_binding`·`outer_storage_binding`으로 되돌릴 값을 얻는다. native는 `gl_pass.NATIVE_OUTER_BINDINGS`의 감사한 값, SDL과 표에 없는 이름은 조회다. 바깥 지역 스코프가 같은 대상을 바인딩한 채 부르는 곳에서는 쓰지 않고 `integer`로 조회한다(`AtlasTextureBindings.apply`, `InstancedQuads.upload_rows`의 텍스처). 표에 이름이나 호출처를 추가할 때는 실제 값을 대조한다.
- `native_gl`의 픽셀 unpack 설정은 업로드 범위 밖에서 GL 기본값(정렬 4, 나머지 0)이고 unpack 버퍼는 0이다. 바꾼 코드는 그 범위에서 되돌린다. `ComputeParticles`(SSBO 0~6)는 군집 경로의 SSBO 바인딩(6번 이후) 안에서 열지 않는다.
- 군집 SSBO·간접 버퍼 바인딩, 그림자 `depth_pass`, 로딩·드문 업로드는 계속 조회한다.
- `native_gl`은 컨텍스트 생성 때 기본 VAO를 바인딩한다. VAO를 바꾼 코드는 `0`이 아니라 `NativeGlRenderer.default_vao` 또는 조회해 둔 이전 값으로 복원한다. 기본 그리기 중 프로그램이나 VAO를 바꾼 코드는 `_end_draw`로 상태를 다시 준비하게 한다.
- 캔버스 좌표로 그리는 셰이더는 `NativeGlRenderer._projection`을 uniform으로 받는다.
- GLSL은 `#version 330 core` 또는 `430 core`로 쓰고 바이트 문자열에는 ASCII만 쓴다. 일부 드라이버는 `330 core`에서 금지된 `gl_FragColor`도 컴파일하므로(개발 PC의 Intel 드라이버에서 확인) 컴파일 성공을 규격 준수의 근거로 삼지 않는다.
- 확장 지원을 확장 문자열 한 번으로 조회하지 않는다. PyOpenGL이 확장 함수로 분류하는 호출(`glTexStorage2D`·`glTexStorage3D` 등)은 처음 해석할 때 Core에서 금지된 조회를 하므로 `bind_gl`로 바인딩한다.
- SDL 함수를 대신하는 native 함수에 출력 인자를 넘길 때는 `byref`를 쓴다. `SDL_GetRenderDrawBlendMode`에 값이 0인 `c_int`를 그대로 넘기면 빈 포인터로 판단해 저장을 건너뛰고, 복원 단계가 블렌드를 끈다.
- 컨텍스트 변경 검증은 디버그 출력 콜백의 오류 수로 확인한다. 실행이 끝난 것만으로 통과로 보지 않는다.
