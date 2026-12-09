# Ferrial Drive 문서

현재 기준은 최신 사용자 지시 → `AGENTS.md` → PRE-PRD·현행 개별 명세에서 확인한다. 날짜가 있는 개발 기록·과거 보고서·보관 도구는 당시 상태의 근거이며 현재 제작 방법이나 품질 승인으로 재사용하지 않는다.

Blender에서 만든 형상은 Unreal에서 새로 리깅하고 애니메이션을 작성한다. 플레이어는 Unreal에서 출력한 glTF 스킨 메시·동작과 전투 메타데이터를 Pico2D/OpenGL에서 직접 사용한다. 적과 2D 에셋은 Unreal 프리렌더를 용도에 맞게 아틀라스로 패킹한다. [제작·인계 조건](ai-asset-pipeline/unreal_pipeline.md) · [자동화 경로](../automate/README.md)

## 기획

- [전투 테스트](../samples/combat_test_v1_5/README.md): 다수 적 교전 실행과 조작
- [본편 ADV 스크립트](tutorial/README.md): 캠페인 씬 목록·대본 형식·맵 훈련 필드
- [튜토리얼 맵](unit-tests/tutorial_map.md): 맵 구성·맵 훈련과 종합 평가(SCENE 04)와 남은 작업
- [교전 로딩화면](unit-tests/loading_boot.md): 중앙선 부팅 연출·렌더 스레드 구조와 확인 상태
- [독립 ADV Unit Test](unit-tests/adv_scene.md): 프롤로그 재생 조작과 검증 범위
- [초기 1대1 전투 기록](unit-tests/combat_prototype.md): 도형 기체 교전 구현과 과거 검증 범위
- [검 이동 Unit Test](unit-tests/sword_movement.md): 실제 검 장착 기체·1km 흙바닥·눈금·달리기/대시/부스트·그림자
- [적 로스터 설계](enemy_roster.md): 적 진영 디자인 축·소형 4역할 규칙 초안·확정 실루엣·미정 사항
- [소형 적 3D 메시 타당성 비교](small_enemy_3d_feasibility.md): 아틀라스 대비 3D 인스턴스 메시 후보의 화면·메모리·프레임 시간 비교, 판단 대기
- [사전 PRD v0.1](Ferrial_Drive_PRE_PRD_v0.1.md): 현재 게임 설계·훈련 데모 범위·검토안·미정 사항
- 메카·군사 기술 세계관: 로컬 전용 `docs/private/`에서 관리한다. 공개 저장소에는 포함하지 않는다.
- 후속 서사 기획: 로컬 전용으로 관리하며 Git 추적·공개 대상에서 제외한다.
- [UI Unit Test 명세](unit-tests/ui_unit_test.md): 이동·UI 훈련장의 검증 범위와 미정 사항
- [상세 기획서 PPT](presentation/기획서.pptx): 기존 29쪽 초안. 이후 결정은 PRE-PRD와 개별 명세를 따른다.

## 발표

- [3차 발표 HTML](presentation/Ferrial_Drive_3rd_Presentation.html): [발표 서버](../Tools/presentation_server/README.md)로 연다 · [대본](presentation/Ferrial_Drive_3rd_Script.md)
- [발표자료 PPT](presentation/발표자료.pptx): 기존 10쪽 공개본. AI 콘셉트 이미지는 제외

## 현재 도구

- [AI 작업 컨텍스트 관리](tool-usage/ai_context.md): 현재 기준·과거 근거 구분, 최소 작업 정보와 메모리 영향 비교

- [FDrive 공통 실행부·렌더링](rendering.md): 본편/도구/독립 테스트의 OpenGL 캔버스·Bicubic·입력/표시 루프·자원 수명
- [월드·HUD 렌더 구조 재검토 설계안](world_render_restructure.md): 검토안. Intel 측정 근거, 단계·판정 기준·미정 항목
- [FDrive 에셋 로더](../Tools/asset_loader/README.md): 2D 파츠·애니메이션 조립·미리보기·등록·디버그 핫 로드·공통 자원 관리
- [대화 기록](../Tools/conversation_log_viewer/README.md): 읽기용 Markdown·누락 설명·Codex 원문 검색·한국 시각·범위 가져오기·저장/취소
- [Codex 원문 근거 작성](tool-usage/conversation_log_evidence.md): 대화/발언 식별·짧은 인용·회고와 원문 확인 구분
- [Theme Reference](theme_reference.md): 도구 공통 색상·글꼴·간격·선의 역할
- [독립 Unit Test 실행기](../Tools/unit_test_runner/README.md): `.py` 선택·별도 프로세스 실행·종료·오류 표시
- [공통 성능 계측](tool-usage/performance_timing.md): 게임·테스트의 선택적 구간/함수 측정·반복 벤치마크·JSON 로그
- [표정 스튜디오 및 AI 영역 지정](tool-usage/portrait_editor.md)
- [Blender 모델링·기존 출력](ai-asset-pipeline/blender_pipeline.md)
- [Unreal 제작과 게임용 메시·아틀라스 인계](ai-asset-pipeline/unreal_pipeline.md)
- [Unreal 조작 도구](../Tools/unreal_pipeline/README.md): FK 편집·동작 검토와 작업본
- [Unreal 메카 제어점 편집](tool-usage/unreal_animation_editing.md): 새 리그 열기·본 선택·이동/회전·키 저장·표시 설정
- [자동화 경로](../automate/README.md): 실행 진입점·필수 파일·런타임·보존 입력
- [툴 시연용 테스트 데이터 기준](tool-usage/tool_demo_data.md): 게임과 독립된 최소 샘플과 시연 완료 조건
- [저장 경로 안내](tool-usage/storage_layout.md): 보존 데이터와 재생성 가능한 출력 구분
- [제거 후보 목록](tool-usage/cleanup_candidates.md): 용량·중복 조사 결과, 사용자 판단 전 삭제 보류

## 개발 기록

- [AI 개발 로그](ai-dev-log/README.md): 프로젝트 대화의 주요 결정, 변경 이유와 작업 상태

## 아트 제작

메카의 조형 기준은 [메카 디자인·제작 규칙](ai-asset-pipeline/mech_design_rules.md), 실행 절차는 [모델 제작 흐름](ai-asset-pipeline/model_workflow.md)에서 관리한다. 신 플레이어 기체는 [부위별 제작 절차](ai-asset-pipeline/mech_part_workflow.md)의 순서와 비교 시트 판정을 따른다.

캐릭터 일러스트의 현재 흐름은 **JANIMA로 레퍼런스 이미지 생성 → GPT로 디테일 보정**이다. 메카에는 적용하지 않는다.
AI 생성 이미지·모델과 가공 에셋은 로컬에 보관한다.

- [이미지 제작 파이프라인](ai-asset-pipeline/image_pipeline.md): 현행 제작 흐름과 이전 LoRA 자료의 경계
- [애니메이션 제작 흐름](ai-asset-pipeline/animation_workflow.md): Unreal 짧은 동작 초안·전체 재생 검수·수정
- [메시 토폴로지 규칙](ai-asset-pipeline/topology_rules.md): 면 4각 이하·평판 최소 면·곡면 경계 분리·원통 뚜껑, 외부 자료 요약, 자동 검사
- [신 기체 리토폴로지·UV·베이크 계획](ai-asset-pipeline/new_player_retopo_plan.md): 초안, 사용자 결정 대기
- [메카 동작 검토](tool-usage/mech_keypose_catalog.md): 관절·가림·모션 출력 검토
- [이미지 보정 체크리스트](ai-asset-pipeline/image_correction_checklist.md): 손·발·겹침·비율·조명 확인에 재사용하는 품질 기준
- [ADV 배경 그림체 요구사항](ai-asset-pipeline/art_style_requirements.md): 필수·권장·여유 등급, 배경 1개당 10판 예산 · [SCENE 00 과정 분석](ai-asset-pipeline/adv_background_scene00_review.md) · [공통 코어](../Tools/adv_background/README.md) · [건물 무료 모듈 조립 절차](ai-asset-pipeline/adv_background_module_assembly.md)(시험 단계)
- [로제 프롬프트 기록](ai-asset-pipeline/rose_art_prompts.md): 현재 기준 레퍼런스와 생성·편집 이력

## 시험 및 개선 기록

과거 시험 기록은 로컬 `docs/report-archive/`에 보관하며 Git 업로드에서는 제외한다.
시험 기록의 실행 스크립트와 일부 산출물은 정리되어 현재 구성과 다를 수 있다.
현재 실행 방법은 위 도구 문서를 기준으로 한다. 도구가 참조하는 로컬 에셋은 저장소에 포함하지 않는다.
