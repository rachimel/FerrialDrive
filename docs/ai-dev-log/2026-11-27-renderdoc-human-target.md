# RenderDoc 인간형 색상 타깃 재사용 조사

- **기록 ID:** `FDLOG-20261127-renderdoc-human-target`
- 검증 중 확인 시각: 2026-11-27 22:04:49 KST. 작성 날짜: 2026-11-27 KST.
- 출처: 현재 대화 `01a21c9a-8333-7a11-9108-fe7333c0269c`, 현행 소스, `output/performance/renderdoc_20261127/`.
- 사용자 발언 정확한 시각 미확인: [[FDLOG_MISSING_TIME:FDLOG-20261127-renderdoc-human-target:U1-U3]]. 검색: “RenderDoc 써서 드라이버 원인”, “Core로 바꿨던거”, “CMD로 다시”.

## 1. 사용자가 제안한 것

- **U1:** 앞선 78픽셀 조사에 이어 RenderDoc으로 드라이버 원인을 조사한다.
- **U2:** Core로 바꾼 것으로 기억한다며 현재 프로필을 확인했다.
- **U3:** 통계 팝업 해결 후 명령줄로 다시 실행한다. computer-use 중단 후 명령줄 사용을 명시했다.

## 2. 사용자 제안 중 AI가 수용한 것

- 본편 실제 컨텍스트, 주입·캡처, 독립 Core 재현, RDC 재생을 구분했다.
- U3 후 `qrenderdoc --python`은 종료 코드 0, OpenFile/OpenCapture Success로 실행됐다. GUI 없이 이벤트별 색상·깊이를 추출했다. 앞선 실패를 CLI 자체 문제로 판단할 근거가 부족했음을 정정한다. 팝업이 단독 원인이었는지는 격리하지 않았다.

## 3. AI가 제안한 것

- **구현상 판단:** 본편 프레임 600의 정점·인덱스·재질·본·uniform·텍스처를 내보내 Core에서 재현했다. 본편 Core 전환은 아니다.
- 실제 4배치(16/16/16/11개), 976×976 RGBA8·D24 타깃 사용. 셰이더는 Core 문법, 같은 bicubic 식은 시트 전체에 적용했다. 게임 화면의 영역·합성 상태 전체 복제는 아니다. 텍스처 레벨 0을 내보내 mip을 재생성했다.
- flush 위치와 합성 draw 생략을 대조했다. 최적화의 성능·화면 승인으로 취급하지 않는다.

## 4. AI가 제안한 것 중 사용자가 수용한 것

- U1 조사와 U3 명령줄 실행이 요청됐다. 본편 Core 전환·flush 기본 적용·드라이버 교체는 수행하지 않았다.

## 5. 반영 후 발견한 문제

- **I1:** `native_gl.py:_create_window`는 Compatibility, 실제 mask 2. 확인한 해당 파일 Git 이력도 Compatibility였다. 별도 Core 재현은 mask 1. 예전 별도 Core 실험/native_gl 전환을 본편 Core 전환 완료로 확대하지 않는다.
- **I2:** RenderDoc 1.44 주입 후 본편 600/601프레임 자동/명시적 핸들 시도가 모두 시작 실패, RDC 0개. 전체 교전 캡처 성공이 아니다. 공식 지원은 Core, Compatibility는 제한적 시도다. 실패 원인을 프로필 하나로 확정하지 않았다.
- **I3:** Intel Graphics `32.0.101.8860`, GL 4.3 Core에서도 깊이 1.0 위치에 불투명 색상이 남았다. Compatibility 전용 현상이 아니다.
- **I4:** 캡처 당시 잔상 179개가 RDC 재생에서는 중간 읽기 유무와 무관하게 0개. 원본 잔상은 모두 투명해졌다. 전체 RGBA 차이는 16,384픽셀, 알파 차이는 181픽셀로 다른 RGB 차이도 있다. 재생 전체 화면이 동일하거나 정상이라고 단정하지 않는다.

## 6. 사용자 해결 제안과 실제 해결 과정

- U1: 독립 Core `core_capture/human_capture.rdc` 확보·명령줄 재생 성공. XML 총 427개 chunk 중 프레임 구간은 내부 컨텍스트 1개와 API 레코드 304개. clear 8회, 본체 draw 4회, bicubic draw 4회 등을 순서·인자와 함께 `api_calls.json`에 저장했다.
- 이는 **RenderDoc이 기록한 독립 재현 API 스트림**이다. 생략된 조회 호출, Python/C 전체 호출, 전체 교전/HUD 전수 추적의 완료 근거가 아니다. XML duration은 원래 CPU/GPU 비용으로 사용하지 않는다.
- 색상 clear EID 13/88/163/238 직후 RGBA 모두 0. 본체 draw EID 59/134/209/284 뒤 잔상 모두 0. 새 replay controller에서 마지막 draw만 읽어도 0.
- U2: 본편 mask 2와 별도 재현 mask 1을 로그에 남겼다. U3: 팝업 해결 뒤 명령줄 재생 2회 성공, `inspection_cmd`, `inspection_final`의 JSON·원시 타깃 보존.

## 7. AI 해결 제안과 실제 해결 과정

| 독립 재현 조건 | 마지막 타깃 잔상 픽셀 수 |
| --- | --- |
| 기본, RenderDoc 없음 | 71 / 443 / 101 |
| 색상 clear 뒤 flush | 0 / 0 / 0 |
| 깊이·색상 clear 앞 flush | 0 / 0 |
| 본체 draw 뒤 flush | 573 / 0 |
| bicubic draw·최종 blit 생략 | 0 / 0 |
| RenderDoc 캡처 중 | 179 |
| RDC 이벤트별 읽기 / 마지막 draw만 읽기 | 0 / 0 |

- **확인 범위:** `색상 렌더 → 합성에서 텍스처 읽기 → 동일 타깃 clear/재사용`의 제출 경계에 민감하다. 단순 clear 누락이나 Compatibility만의 문제라는 설명과 맞지 않는다. draw 뒤 flush는 안정적인 제거 근거가 없다.
- **가설:** Intel 드라이버의 타깃 전환·clear·텍스처 소비 사이 처리를 우선 의심한다. fast-clear, 캐시 무효화, 내부 배치 중 정확한 원인은 미확정. flush/합성 생략은 스케줄·부하도 바꾼다. 다른 GPU·드라이버 비교와 공급업체 분석 미수행.
- XML의 `GL_INVALID_ENUM in IsEnabled` 16개는 발생 주체 미확정. 앱 코드에는 glIsEnabled가 없고 RenderDoc 없는 실행도 잔상을 재현한다. 앱 오류나 잔상 원인으로 단정하지 않는다. replay GetDebugMessages는 빈 목록.
- **계측 비용:** 입력 내보내기 46.1114ms, 성공 캡처 Start/End 합계 113.4372ms, 마지막 이벤트 오프라인 분석 약 1,981.14ms. 서로 다른 실행이므로 합산하지 않는다. 후킹·추가 GPU 작업·최종 readback까지 포함한 총 오버헤드는 미측정. 모두 원래 CPU/GPU 성능에서 제외하며 4.81ms나 FPS 개선을 주장하지 않는다.
- 진단 모듈만 추가/보완. 기본 렌더 경로·프로필·드라이버 유지. 원래 화면 78픽셀과 독립 시트 잔상을 같은 집합으로 취급하지 않는다.
- 산출물: `analysis.json`, `api_calls.json`, `core_capture/events.xml`, RDC, 실행별 result/색상/깊이, 두 inspection 디렉터리. 실패 출력 보존. 에셋 업로드·커밋 없음.
- 참고: [RenderDoc OpenGL 공식 지원 범위](https://github.com/baldurk/renderdoc/blob/v1.x/docs/behind_scenes/opengl_support.rst).
- 검증: 새 진단 모듈 4개 py_compile 및 관련 추적 문서 git diff --check 통과. 독립 Core 실제 실행·RDC 재생 검증과 구분한다. 전체 게임 회귀/다른 GPU 검증은 미수행.
