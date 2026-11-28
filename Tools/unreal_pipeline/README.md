# Unreal 새 리그와 애니메이션 조작

Blender에서 리그 없는 형상을 받아 Unreal에서 새 리그와 동작을 만든다. 플레이어는 `runtime_mesh_export`로 SkeletalMesh와 AnimSequence를 glTF로 내보낸다. 적과 2D 에셋은 프리렌더 출력 후 파츠를 패킹한다. [게임용 출력 규약](../../docs/ai-asset-pipeline/unreal_pipeline.md) · [전체 동작 재생 검수](../../docs/ai-asset-pipeline/animation_workflow.md)

자동화 진입점·필수 실행 파일·런타임·요청과 보존 입력은 [automate](../../automate/README.md)에서 관리한다. `automate/unreal/`의 형상 인계·새 골격/웨이트·FK 제어점을 최소 도형으로 확인한다. 실제 메카의 새 리그·KeyPose·시각적 품질과 기존 출력 연결은 별도 완료 조건이다.

새 작업본을 여는 법과 제어점 선택·회전·이동·키 저장은 [Unreal 메카 편집 안내](../../docs/tool-usage/unreal_animation_editing.md)를 따른다.
