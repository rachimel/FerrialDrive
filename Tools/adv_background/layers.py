"""레이어 목록과 합성. 레이어는 (group, name, image, blend, visible, obj) 튜플이다."""
from concurrent.futures import ThreadPoolExecutor
import os

import numpy as np
from PIL import Image, ImageDraw

from .canvas import Canvas

BLENDS = ("normal", "multiply", "screen")


class Workers:
    """서로 영향이 없는 계산(축소, 가로 띠 합성, 저장 뒤 대조)만 맡기는 스레드 묶음.

    도형 그리기·난수·조명처럼 순서에 의존하는 일은 호출하는 쪽의 메인 스레드에서 한다.
    """

    def __init__(self, threads=None):
        if threads is None:
            threads = min(8, os.cpu_count() or 1)
        self.threads = max(1, int(threads))
        self.pool = ThreadPoolExecutor(self.threads) if self.threads > 1 else None

    def map(self, function, items):
        """순서를 지켜 결과를 돌려준다. 스레드가 1이면 차례로 실행한다."""
        return list(self.pool.map(function, items)) if self.pool else [function(item) for item in items]

    def close(self):
        if self.pool:
            self.pool.shutdown()
            self.pool = None


class LayerStack:
    """그리는 순서대로 쌓는 레이어 목록. layers는 공개 list이며 순서가 곧 PSD 순서다."""

    def __init__(self, width, height, workers=None):
        self.width, self.height = width, height
        self.workers = workers or Workers(1)
        self.layers = []
        self._boxes = {}

    def add(self, group, name, image, blend="normal", visible=True, obj=None):
        """group은 PSD 그룹 이름, obj는 조명 계산에 쓰는 물체 소유자 ID(없으면 None)."""
        if blend not in BLENDS:
            raise ValueError(f"지원하지 않는 혼합 방식: {blend}")
        if isinstance(image, Canvas):
            image = image.done()
        self.layers.append((group, name, image, blend, visible, obj))

    def done_all(self, *sources):
        """Canvas나 supersample 크기 이미지를 동시에 출력 크기로 줄인다. 넘긴 뒤에는 원본을 고치지 않는다."""
        size = (self.width, self.height)
        return self.workers.map(
            lambda c: c.resize(size, Image.LANCZOS) if isinstance(c, Image.Image) else c.done(), sources)

    def alpha_box(self, image):
        """레이어 이미지의 알파 범위(캐시)."""
        key = id(image)
        found = self._boxes.get(key)
        if found is None or found[0] is not image:
            found = (image, image.getchannel("A").getbbox())
            self._boxes[key] = found
        return found[1]

    def blend_stack(self, selected):
        """[(image, blend)]를 검은 바탕에 차례로 얹은 float32 RGB. 띠를 나눠도 화소마다의 계산과 순서는 같다."""
        width, height = self.width, self.height
        base = np.zeros((height, width, 3), np.float32)
        for image, _ in selected:                                   # 범위 캐시는 메인에서 채운다
            self.alpha_box(image)
        edges = np.linspace(0, height, (self.workers.threads if self.workers.pool else 1) + 1).astype(int)

        def band(limits):
            top, bottom = limits
            for image, blend in selected:
                box = self.alpha_box(image)
                if box is None:
                    continue
                x0, y0, x1, y1 = box
                y0, y1 = max(y0, top), min(y1, bottom)
                if y1 <= y0:
                    continue
                a = np.asarray(image.crop((x0, y0, x1, y1)), np.float32) / 255
                rgb, alpha = a[..., :3], a[..., 3:]
                region = base[y0:y1, x0:x1]
                mixed = region * rgb if blend == "multiply" else 1 - (1 - region) * (1 - rgb) if blend == "screen" else rgb
                base[y0:y1, x0:x1] = region * (1 - alpha) + mixed * alpha

        self.workers.map(band, list(zip(edges[:-1], edges[1:])))
        return base

    def composite(self, allow=None):
        """보이는 레이어(allow(group, name)가 참인 것)의 병합 RGB 이미지."""
        selected = [(image, blend) for group, name, image, blend, visible, _ in self.layers
                    if visible and (allow is None or allow(group, name))]
        base = self.blend_stack(selected)
        return Image.fromarray((base * 255 + .5).astype(np.uint8))

    def tint(self, color, alpha):
        """단색 RGB에 0~1 알파 지도를 씌운 레이어 이미지."""
        a = (np.clip(alpha, 0, 1) * 255 + .5).astype(np.uint8)
        return Image.fromarray(np.dstack([np.full((self.height, self.width), c, np.uint8) for c in color] + [a]))

    def guides_last(self):
        """숨긴 가이드 그룹(이름이 99로 시작)을 맨 위로 옮긴다."""
        self.layers.sort(key=lambda layer: layer[0].startswith("99"))

    def stage_sheet(self, stages, cell=(832, 468)):
        """[(라벨, allow(group, name))] 단계별 합성을 2열 비교판으로 만든다."""
        cw, ch = cell
        rows = (len(stages) + 1) // 2
        sheet = Image.new("RGB", (cw * 2 + 6, rows * (ch + 20)), "white")
        for i, (label, allow) in enumerate(stages):
            x, y = (i % 2) * (cw + 6), (i // 2) * (ch + 20)
            ImageDraw.Draw(sheet).text((x + 4, y + 3), label, fill="black")
            sheet.paste(self.composite(allow).resize(cell, Image.LANCZOS), (x, y + 18))
        return sheet
