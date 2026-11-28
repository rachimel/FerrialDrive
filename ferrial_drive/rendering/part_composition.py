"""분리 렌더의 깊이 합성과 보간을 확인하는 CPU 기준 구현. 실시간 성능은 별도다."""


def sample_bilinear(values, points, *, transparent=False):
    import numpy as np
    height, width = values.shape[:2]
    x, y = points[..., 0], points[..., 1]
    valid = (x >= 0) & (y >= 0) & (x <= width - 1) & (y <= height - 1)
    x, y = np.clip(x, 0, width - 1), np.clip(y, 0, height - 1)
    left, top = x.astype(int), y.astype(int)
    right, bottom = np.minimum(left + 1, width - 1), np.minimum(top + 1, height - 1)
    fx, fy = x - left, y - top
    if values.ndim == 3:
        fx, fy = fx[..., None], fy[..., None]
    result = (values[top, left] * (1 - fx) * (1 - fy) + values[top, right] * fx * (1 - fy)
              + values[bottom, left] * (1 - fx) * fy + values[bottom, right] * fx * fy)
    if transparent:
        result[~valid] = 0
    return result


def compose_depth_layers(layers):
    """픽셀마다 깊이를 정렬하고 뒤에서 앞으로 알파 합성한다. 작은 깊이가 앞이다."""
    import numpy as np
    if not layers:
        raise ValueError("합성할 파츠가 필요하다.")
    colors = np.stack([color for color, _ in layers]).astype(np.float32)
    depths = np.stack([depth for _, depth in layers]).astype(np.float32)
    if colors.shape[:-1] != depths.shape or colors.shape[-1] != 4:
        raise ValueError("같은 캔버스의 RGBA와 깊이 배열이 필요하다.")
    depths = np.where(colors[..., 3] > 0, depths, np.inf)
    order = np.argsort(depths, axis=0, kind="stable")
    ordered = np.take_along_axis(colors, order[..., None], axis=0)
    result = np.zeros_like(colors[0])
    for layer in ordered[::-1]:
        alpha = layer[..., 3:4]
        result[..., :3] = layer[..., :3] * alpha + result[..., :3] * (1 - alpha)
        result[..., 3:4] = alpha + result[..., 3:4] * (1 - alpha)
    np.divide(result[..., :3], result[..., 3:4], out=result[..., :3], where=result[..., 3:4] > 0)
    return result


def interpolate_depth_layer(color_a, color_b, forward, backward, depth_a, depth_b, phase):
    """기존 16회 역매핑과 같은 위치에서 색상·깊이를 함께 샘플한다."""
    import numpy as np
    if not 0 <= phase <= 1:
        raise ValueError("보간률은 0~1이어야 한다.")
    if phase == 0:
        return color_a.copy(), depth_a.copy()
    if phase == 1:
        return color_b.copy(), depth_b.copy()
    height, width = color_a.shape[:2]
    yy, xx = np.mgrid[:height, :width]
    grid = np.stack((xx, yy), axis=-1).astype(np.float32)
    a, b = grid.copy(), grid.copy()
    for _ in range(16):
        a = (a + grid - phase * sample_bilinear(forward, a)) * .5
        b = (b + grid - (1 - phase) * sample_bilinear(backward, b)) * .5
    sampled, distances = [], []
    for color, depth, points in ((color_a, depth_a, a), (color_b, depth_b, b)):
        premultiplied = color.copy()
        premultiplied[..., :3] *= color[..., 3:4]
        sampled.append(sample_bilinear(premultiplied, points, transparent=True))
        valid = np.isfinite(depth) & (color[..., 3] > 0)
        weight = sample_bilinear(valid.astype(np.float32), points, transparent=True)
        total = sample_bilinear(np.where(valid, depth, 0), points, transparent=True)
        distances.append(np.divide(total, weight, out=np.zeros_like(total), where=weight > 0))
    result = sampled[0] * (1 - phase) + sampled[1] * phase
    wa, wb = sampled[0][..., 3] * (1 - phase), sampled[1][..., 3] * phase
    depth = np.divide(distances[0] * wa + distances[1] * wb, wa + wb,
                      out=np.full_like(wa, np.inf), where=wa + wb > 0)
    np.divide(result[..., :3], result[..., 3:4], out=result[..., :3], where=result[..., 3:4] > 0)
    return result, depth
