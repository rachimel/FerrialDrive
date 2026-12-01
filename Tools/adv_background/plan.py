"""scene.json의 plan(계획서)을 검사하고 사용자 승인용 plan.md로 출력한다.

python Tools/adv_background/plan.py --scene 경로/scene.json [--out plan.md]
계획서가 승인되기 전에는 패스 작업을 시작하지 않는다(사용자 게이트 1).
"""
import argparse
import json
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from Tools.adv_background.scene import load_scene  # noqa: E402

REQUIREMENTS = ROOT / "docs" / "ai-asset-pipeline" / "art_style_requirements.md"
PLAN_REQUIRED = ("purpose", "screen_role", "references", "focus", "sun", "elements", "pass_plan", "terms")
ELEMENT_REQUIRED = ("id", "kind", "box", "body", "material", "reason")
CONDITIONS = ("파손", "건물 입면", "실외 건물", "불·연기", "인물")
DEFAULT_BUDGET = 10


def required_checklist(conditions, path=REQUIREMENTS):
    """요구사항 문서의 필수 목록에서 공통 + 선택한 조건부 항목. [(id, 한 줄, 적용)]"""
    text = path.read_text(encoding="utf-8")
    start = text.find("### 필수")
    end = text.find("\n### ", start + 1)
    section = text[start:end] if start >= 0 else ""
    rows = re.findall(r"^\| ([A-Z]\d+a?) \| ([^|]+?) \| ([^|]+?) \|$", section, re.M)
    selected = []
    for item_id, line, scope in rows:
        if scope.startswith("공통") or (scope.startswith("조건부") and any(c in scope for c in conditions)):
            selected.append((item_id, line, scope))
    if not selected:
        raise ValueError(f"필수 목록을 읽지 못했다: {path}")
    return selected


def validate(config):
    """계획서의 빠진 항목·연결 오류 목록. 비어 있으면 승인 요청 가능."""
    plan = config.get("plan")
    if not plan:
        return ["plan 항목이 없다"]
    problems = [f"plan.{key}가 없다" for key in PLAN_REQUIRED if not plan.get(key)]
    elements = plan.get("elements", [])
    ids = [e.get("id") for e in elements]
    if len(ids) != len(set(ids)):
        problems.append("요소 id가 중복된다")
    for element in elements:
        missing = [key for key in ELEMENT_REQUIRED if not element.get(key)]
        if missing:
            problems.append(f"요소 {element.get('id', '?')}: {', '.join(missing)} 없음")
        box = element.get("box", [])
        if len(box) != 6 or box[0] >= box[1] or box[2] >= box[3] or box[4] >= box[5]:
            problems.append(f"요소 {element.get('id', '?')}: box는 [s0, s1, l0, l1, h0, h1](m, 각 쌍 작은 값 먼저)")
        for other in element.get("connects", []):
            if other not in ids:
                problems.append(f"요소 {element.get('id')}: 연결 대상 {other}가 요소 목록에 없다")
    if plan.get("focus") and plan["focus"] not in ids:
        problems.append(f"focus {plan['focus']}가 요소 목록에 없다")
    pass_ids = [p["id"] for p in config.get("passes", [])]
    planned = set()
    for item in plan.get("pass_plan", []):
        if item.get("pass") not in pass_ids:
            problems.append(f"pass_plan: {item.get('pass')}가 passes에 없다")
        planned.add(item.get("pass"))
        if not item.get("criteria"):
            problems.append(f"pass_plan {item.get('pass')}: 합격 기준(criteria)이 없다")
        for key in ("covers", "must_not_cover"):
            for element_id in item.get(key, []):
                if element_id not in ids:
                    problems.append(f"pass_plan {item.get('pass')}: {key}의 {element_id}가 요소 목록에 없다")
    for pass_id in pass_ids:
        if pass_id not in planned:
            problems.append(f"패스 {pass_id}의 pass_plan이 없다")
    covered = {element_id for item in plan.get("pass_plan", []) for element_id in item.get("covers", [])}
    for element_id in ids:
        if element_id not in covered:
            problems.append(f"요소 {element_id}를 그리는 패스가 없다(pass_plan.covers)")
    sun = plan.get("sun", {})
    if sun and not (0 < sun.get("elevation_deg", 0) < 90 and "azimuth_deg" in sun):
        problems.append("sun은 azimuth_deg와 0~90 사이 elevation_deg가 필요하다")
    for condition in plan.get("conditions", []):
        if condition not in CONDITIONS:
            problems.append(f"알 수 없는 조건부 범주 {condition}: {', '.join(CONDITIONS)}")
    budget = plan.get("budget_versions", DEFAULT_BUDGET)
    if not isinstance(budget, int) or not 1 <= budget <= DEFAULT_BUDGET:
        problems.append(f"budget_versions는 1~{DEFAULT_BUDGET} 정수(사용자 결정 10판 이내)")
    return problems


def render(config, problems):
    """사용자에게 보여줄 계획서 Markdown."""
    plan, cam = config.get("plan", {}), config["camera"]
    lines = [f"# 배경 계획서: {config['scene_id']} (v{config['version']})", ""]
    if problems:
        lines += ["> **검사 미통과:** 승인 요청 전에 아래를 채운다.", ""] + [f"> - {p}" for p in problems] + [""]
    role = plan.get("screen_role", {})
    lines += ["## 1. 목적·화면 역할", "", plan.get("purpose", "(없음)"), "",
              f"- 표시 구간: {role.get('beats', '(없음)')}",
              f"- 대화창·효과 아래에서 읽혀야 할 것: {', '.join(role.get('must_read', [])) or '(없음)'}",
              f"- 출력: {cam.get('output_width', cam['base_size'][0])}px 가로(FHD 기준), 예산 {plan.get('budget_versions', DEFAULT_BUDGET)}판", ""]
    lines += ["## 2. 레퍼런스", "", "| ID | 종류 | 출처 | 사용 조건 | 가져올 것 | 가져오지 않을 것 |", "|---|---|---|---|---|---|"]
    for ref in plan.get("references", []):
        lines.append(f"| {ref.get('id', '')} | {ref.get('kind', '')} | {ref.get('source', '')} | {ref.get('usage', '')} "
                     f"| {ref.get('takes', '')} | {ref.get('not_take', '')} |")
    sun = plan.get("sun", {})
    lines += ["", "## 3. 구도·카메라·조명", "",
              f"- 눈높이 {cam['eye_m']}m, 초점 {cam['focal_px']}px(기준 화면), 중심 {cam['center_px']}, 방향 {cam['yaw']}",
              f"- 주 시선 대상: `{plan.get('focus', '(없음)')}`",
              f"- 해: 방위 {sun.get('azimuth_deg', '?')}°(0=길 안쪽 +s, 90=오른쪽 +l), 고도 {sun.get('elevation_deg', '?')}°. {sun.get('note', '')}",
              f"- 색: {plan.get('palette', '쿨톤 바탕 + 따뜻한 조명 대비(요구사항 C8)')}", ""]
    lines += ["## 4. 요소", "", "| ID | 종류 | 범위 s·l·h (m) | 붙는 몸체 | 재질 | 존재 이유 | 연결 |", "|---|---|---|---|---|---|---|"]
    for e in plan.get("elements", []):
        box = e.get("box", [])
        span = (f"s {box[0]}~{box[1]}, l {box[2]}~{box[3]}, h {box[4]}~{box[5]}" if len(box) == 6 else "?")
        lines.append(f"| {e.get('id', '')} | {e.get('kind', '')} | {span} | {e.get('body', '')} | {e.get('material', '')} "
                     f"| {e.get('reason', '')} | {', '.join(e.get('connects', []))} |")
    lines += ["", "## 5. 패스 순서와 합격 기준", ""]
    for item in plan.get("pass_plan", []):
        lines.append(f"- **{item.get('pass')}**: 대상 {', '.join(item.get('covers', [])) or '-'}"
                     f"; 덮으면 안 되는 것 {', '.join(item.get('must_not_cover', [])) or '-'}")
        lines += [f"  - {c}" for c in item.get("criteria", [])]
    lines += ["", "## 6. 필수 체크리스트(실제 표시 크기에서 판정)", ""]
    try:
        for item_id, text, scope in required_checklist(plan.get("conditions", [])):
            lines.append(f"- [ ] {item_id} {text} ({scope})")
    except (OSError, ValueError) as error:
        lines.append(f"- 요구사항 문서를 읽지 못했다: {error}")
    for item in plan.get("scene_checks", []):
        lines.append(f"- [ ] {item.get('id')} {item.get('text')} (이 씬 고유)")
    lines += ["", "## 7. 용어 정의", ""] + [f"- **{k}**: {v}" for k, v in plan.get("terms", {}).items()]
    lines += ["", "## 8. 실시간 효과로 넘길 것", ""] + ([f"- {x}" for x in plan.get("effects_realtime", [])] or ["- 없음"])
    lines += ["", "## 9. 미정·확인 필요", ""] + ([f"- {x}" for x in plan.get("open_questions", [])] or ["- 없음"])
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--scene", required=True, type=Path)
    parser.add_argument("--out", type=Path, help="plan.md 경로(기본: scene.json 옆 plan.md)")
    args = parser.parse_args()
    config = load_scene(args.scene)
    problems = validate(config)
    out = args.out or config["_root"] / "plan.md"
    out.write_text(render(config, problems), encoding="utf-8")
    print(json.dumps({"plan": str(out), "ok": not problems, "problems": problems}, ensure_ascii=False, indent=2))
    sys.exit(0 if not problems else 1)


if __name__ == "__main__":
    main()
