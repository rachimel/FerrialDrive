# 데이터 배치

최상위는 역할별로 나눈다. 게임이 읽는 것은 `runtime/`·`settings/`, 제작 원본은 `source/`, 아직 채택하지 않은 작업물은 `candidates/`다.

| 경로 | 역할 | 용도 |
| --- | --- | --- |
| `source/models/` | 원본 | Blender 모델 원본, 재질·텍스처와 기준 레지스트리 |
| `source/portrait_editor/` | 원본 | 초상화 제작 입력·리그·보존할 내보내기 |
| `source/rose_live2d/` | 원본 | 로제 Live2D 제작 버전별 작업물 |
| `source/audio/` | 원본 | 오디오 수집 원본·편집 프로젝트·수정본 |
| `source/adv/` | 원본 | ADV 배경 이미지 출처 기록·무료 후보 |
| `source/textures/` | 원본 | 공개 텍스처 소스(`ambientcg`)와 생성 텍스처 |
| `source/images/`, `source/ui/` | 원본 | VFX·UI 원본 이미지 |
| `runtime/catalog/` | 게임 | 파츠·메카·프리렌더 에셋 카탈로그 |
| `runtime/player_mesh/` | 게임 | 플레이어 glTF·LOD·재질 텍스처·메시 카탈로그 |
| `runtime/enemy_mesh/` | 게임 | 적 3D 메시(소형 `small_r28` 등) |
| `runtime/part_motion/` | 게임 | 적 파츠 모션 아틀라스 |
| `runtime/frame_interpolation/` | 게임 | 보간 카탈로그·기준 프레임·모션 벡터 |
| `runtime/animations/` | 게임 | 검 궤적·총구·접지 좌표와 표시 기준 |
| `runtime/textures/` | 게임 | 압축 아틀라스·품질별 묶음 자리. 현재 비어 있다 |
| `runtime/images/` | 게임 | UI·VFX·렌더링용 이미지 |
| `runtime/effects/` | 게임 | 게임 효과의 보존 입력(검 궤적 등) |
| `runtime/audio/` | 게임 | 게임용 음원·음원 bank |
| `runtime/adv/` | 게임 | ADV 오프닝 배경 아트 |
| `runtime/tutorial_demos/` | 게임 | 튜토리얼 데모 영상 팝업(프레임 격자 `.jpg`+`.json`). `automate/run.py tutorial-demo`가 생성 |
| `settings/` | 게임 | 게임 설정 |
| `local/adv/` | 로컬 상태 | ADV 세이브·읽음 기록·표시 설정. 실행 중 생성되며 제작 데이터가 아니다 |
| `candidates/` | 후보 | 채택 전 작업·검토물. 아래 규칙 참고 |
| `references/` | 참고 | `characters/`(캐릭터), `back_weapon/`(등 무기), `hud_ui/`(HUD 시안), `training_map/`(훈련 맵) |
| `fonts/` | 공용 | 공용 폰트·출처·이용 조건 |
| `experiments/migrations/` | 이력 | 과거 이관 기록·스크립트 보관본 |

ADV 대사·씬 스크립트는 `data/`가 아니라 [`game/scenes/`](../game/scenes/)에 있다(`campaign.json`이 씬 순서를 정한다). 형식은 [본편 ADV 스크립트](../docs/tutorial/README.md)를 따른다.

## 규칙

- `candidates/`는 채택 전 폴더만 둔다. 게임·샘플이 읽게 되면 `runtime/`으로 옮기고 경로를 고친다. 채택하지 않고 대체된 것은 지운다.
- 코드·샘플·카탈로그가 `candidates/`를 필수 입력으로 읽지 않는다. 모델 제작·Unreal 작업본(`Tools/*/workspace/`, `automate/workspace/`)의 JSON은 후보 폴더를 입력으로 참조하므로 옮기거나 지우기 전에 참조를 확인한다.
- 날짜·버전이 붙은 하위 폴더도 다른 카탈로그가 참조할 수 있다. 이름만으로 삭제하거나 최신 폴더 하나만 남기지 않는다.
- 삭제 전에는 정션·심볼릭 링크가 없는지 확인한다. 링크 안의 원본이 함께 지워질 수 있다.
- JSON의 경로 기준은 해당 모듈의 규약을 따른다. 문서 상대 경로와 프로젝트 루트 상대 경로를 구분한다.
- 압축 비교에서 만든 결과라도 현재 게임이 읽는 묶음은 `runtime/textures/`에서 관리한다. 재생성 가능한 일시 출력·캐시·검증 결과는 `output/`에 둔다.
- 툴의 새 편집 작업본·설정은 `Tools/<tool_name>/workspace/` 규칙을 따른다. 기존 제작 데이터의 경로는 해당 툴의 경로 모듈에서 관리한다.
- `experiments/migrations/`의 과거 경로는 이력이다. 보관 스크립트를 현재 제작 명령으로 실행하지 않는다.
- AI 생성 에셋은 공개 저장소에 포함하지 않는다. 이 안내와 명시적으로 허용된 폰트만 Git 추적 대상이다.
