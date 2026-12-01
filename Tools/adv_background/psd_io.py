"""레이어 목록을 그룹 PSD로 저장하고 다시 열어 대조한다. psd-tools가 필요하다."""
import numpy as np
from PIL import Image

try:
    from psd_tools import PSDImage
    from psd_tools.api.layers import Group, PixelLayer
    from psd_tools.constants import BlendMode
except ImportError as error:                       # 설치 경로는 README의 의존성 절을 따른다
    raise ImportError("psd-tools가 필요하다: Tools/adv_background/requirements.txt") from error

MODES = {"normal": BlendMode.NORMAL, "multiply": BlendMode.MULTIPLY, "screen": BlendMode.SCREEN}


def write_psd(path, layers, flat, size):
    """layers 순서대로 그룹 PSD를 쓰고 병합 이미지(flat)를 직접 기록한다.

    그룹은 통과(PASS_THROUGH)라 곱하기·스크린이 아래 그룹에도 적용된다. 이름이 99로 시작하는 그룹은 숨긴다.
    """
    width, height = size
    psd = PSDImage.new("RGBA", (width, height), color=(0, 0, 0, 0))
    groups = {}
    for group, name, image, blend, visible, _ in layers:
        box = image.getbbox() or (0, 0, 1, 1)
        if group not in groups:
            groups[group] = Group.new(psd, "g")
            groups[group].name = group
            groups[group].blend_mode = BlendMode.PASS_THROUGH
            if group.startswith("99"):
                groups[group].visible = False
        layer = PixelLayer.frompil(image.crop(box), groups[group], name="l", left=box[0], top=box[1])
        layer.name = name
        layer.blend_mode = MODES[blend]
        layer.visible = visible
    psd._background_color = None
    info = psd._record.layer_and_mask_information.layer_info
    info.layer_count = -abs(info.layer_count)        # 병합 이미지의 네 번째 채널을 투명도로 표시
    psd._update_preview = lambda: None                 # 병합 이미지는 아래에서 직접 기록한다(라이브러리 재합성 생략)
    psd.save(path)
    # 편집 프로그램의 첫 화면과 탐색기 미리보기에 쓰이는 병합 이미지를 직접 기록한다.
    stored = PSDImage.open(path)
    stored._record.image_data.set_data([c.tobytes() for c in flat.convert("RGBA").split()], stored._record.header)
    with open(path, "wb") as handle:
        stored._record.write(handle)
    return len(groups)


def verify_psd(path, layers, flat, size, workers, full_check=False):
    """다시 열어 레이어 이름·혼합·표시·화소와 병합 이미지를 대조한 결과(dict)."""
    width, height = size
    again = PSDImage.open(path)
    leaves = [item for item in again.descendants() if not item.is_group()]

    def check_layer(pair):
        layer, (group, name, image, blend, visible, _) = pair
        got = Image.new("RGBA", (width, height))
        if layer.width and layer.height:
            got.paste(layer.topil().convert("RGBA"), (layer.left, layer.top))
        a, b = np.asarray(got).astype(int), np.asarray(image).astype(int)
        m = b[..., 3] > 0
        return int(layer.name != name or layer.blend_mode != MODES[blend] or layer.visible != visible
                   or bool(np.any(a[m] != b[m])) or bool(np.any(a[..., 3] != b[..., 3])))

    flat_rgb = np.asarray(flat).astype(int)

    def diff(image):
        return np.abs(np.asarray(image.convert("RGB")).astype(int) - flat_rgb)

    report = {
        "layers_stored": len(leaves),
        "layers_expected": len(layers),
        "layer_mismatch": sum(workers.map(check_layer, list(zip(leaves, layers)))),
        "merged_preview_max_diff": int(diff(Image.open(path)).max()),
    }
    if full_check:
        forced = diff(again.composite(force=True, apply_icc=False).convert("RGB"))
        report["reader_recomposite"] = {"mean": round(float(forced.mean()), 3),
                                        "p99_9": float(np.percentile(forced, 99.9)), "max": int(forced.max())}
    report["ok"] = (report["layers_stored"] == report["layers_expected"] and report["layer_mismatch"] == 0
                    and report["merged_preview_max_diff"] == 0)
    return report
