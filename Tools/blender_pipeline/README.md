# Blender 모델링·검사·렌더 파이프라인

Blender에서 제작한 형상·UV·재질을 Unreal로 인계한다. Unreal에서 새 리그와 동작을 작성한 뒤 플레이어는 glTF, 적과 2D 에셋은 프리렌더 파츠를 출력한다. [제작·인계](../../docs/ai-asset-pipeline/unreal_pipeline.md)

형상·UV·재질 제작은 [디자인·제작 규칙](../../docs/ai-asset-pipeline/mech_design_rules.md)과 [모델 제작 흐름](../../docs/ai-asset-pipeline/model_workflow.md)을 따른다. [기본 도형 샘플](../../samples/model_pipeline/README.md)은 실제 메카나 게임 없이 실행한다.

## 현행 역할

- 모델링·UV·재질: `model_pipeline.py`, `model_operations.py`, `model_primitives.py`, `model_geometry.py`.
- 부위 형상·재질·장착 형상·식별 매핑: `model_design.py`, `model_design_schema.py`, `export_model_registry.py`.
- 독립 검사: `check_model_geometry.py`, `check_model_uv.py`, `check_model_images.py`, `check_model_collisions.py`.
- 모델 외형 검토: `model_pipeline.py`의 `review`, `model_review.py`.
- 모델 파일 의존성 검사 `inspect_model_dependencies.py`.
- 기존 표정 리그 전용: `host.py`, `mcp_client.py`, `build_portrait.py`. 메카의 현행 리깅과 구분한다.
