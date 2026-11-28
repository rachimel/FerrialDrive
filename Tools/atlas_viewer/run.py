"""플레이어 파츠 아틀라스 뷰어."""

import argparse
from collections import defaultdict
import json
from pathlib import Path
import sys
import tkinter as tk
from tkinter import filedialog, ttk

from PIL import Image, ImageTk


ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from ferrial_drive.rendering.texture_codecs import KtxDecoder, find_ktx_library, unpack_payload
from Tools.theme_reference import load_theme


FIELDS = {"컬러": "color", "에너지 마스크": "energy", "깊이": "depth", "모션 벡터": "vector"}
PRESETS = ROOT / "data/runtime/part_motion"
PLAYER_LAYOUTS = (
    ("파츠별 공유 · 보수 기준", "player_part_shared_r02"),
    ("프레임 crop · 모션 우선", "player_part_paged_r03"),
    ("프레임 crop · 방향 우선", "player_part_paged_direction_r02"),
    ("이전 파츠별 · 모션 우선", "player_part_paged_r02"),
    ("기존 Oodle 묶음", "player_full_30_rg8_oodle_r01"),
    ("기존 RG8 묶음", "player_full_30_rg8_packed_r01"),
    ("기존 원본 묶음", "player_full_30_r01"),
)


def player_catalogs():
    paths = {label: PRESETS / variant / "high/catalog.json" for label, variant in PLAYER_LAYOUTS}
    return {label: path for label, path in paths.items() if path.is_file()}


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


class AtlasCatalog:
    def __init__(self, path):
        self.path = path.resolve()
        data = read_json(self.path)
        if data.get("type") != "part_motion_gpu" or data.get("version") != 1 or not data.get("motions"):
            raise ValueError("플레이어 파츠 아틀라스 catalog.json을 선택해야 한다.")
        self.motions = data["motions"]
        self.alpha_mode = data.get("color_alpha_mode")
        self.layout = data.get("part_pages", {})
        self.manifests = {}
        self.page_sources = defaultdict(dict)
        self.part_pages = defaultdict(dict)
        for motion, directions in self.motions.items():
            for direction, relative in directions.items():
                manifest = (self.path.parent / relative).resolve()
                if manifest in self.manifests:
                    continue
                atlas = self.manifests[manifest] = read_json(manifest)
                for field, pages in atlas["pages"].items():
                    for index, page in enumerate(pages):
                        file = (manifest.parent / page["file"]).resolve()
                        self.page_sources[field, file, page.get("offset", 0)][manifest, index] = (motion, direction)
                        if part := page.get("part"):
                            self.part_pages[part, field][file, page["offset"]] = page

    def manifest(self, motion, direction):
        path = (self.path.parent / self.motions[motion][direction]).resolve()
        return path, self.manifests[path]

    def tile_references(self, field, file, selected, motion, direction, *, offset=0):
        references = defaultdict(list)
        fields = ("forward", "backward") if field == "vector" else (field,)
        sources = self.page_sources[field, file, offset]
        for (manifest, page), owner in sources.items():
            atlas = self.manifests[manifest]
            label, angle = (motion, direction) if (manifest, page) == selected else owner
            for part, data in atlas["clip"]["parts"].items():
                for frame_index, frame in enumerate(data["frames"]):
                    for key in fields:
                        tile = atlas["frames"][field][frame[key]]
                        if tile["page"] != page:
                            continue
                        suffix = f" · {key}" if field == "vector" else ""
                        references[tuple(tile["rect"])].append(
                            ((manifest, page) == selected, f"{label} / d{angle} / {part} / 프레임 {frame_index}{suffix}")
                        )
        return references


def decode_page(path, page, field, alpha_mode):
    codec = page["codec"]
    size = (page["width"], page["height"])
    ktx = KtxDecoder(find_ktx_library()) if codec == "ktx2_uastc" else None
    if "offset" in page:
        with path.open("rb") as stream:
            stream.seek(page["offset"])
            source = stream.read(page["length"])
    else:
        source = path.read_bytes()
    pixels, compressed = unpack_payload(codec, source, *size, ktx=ktx)
    if compressed:
        image = Image.frombytes("RGBA", size, pixels, "bcn", (7, "BC7"))
    elif codec == "rg8_zlib":
        image = Image.merge("RGB", (Image.frombytes("L", size, pixels[0::2]),
                                    Image.frombytes("L", size, pixels[1::2]), Image.new("L", size, 128)))
    else:
        mode = {"a8_zlib": "L", "rgb8_zlib": "RGB", "rgba_zlib": "RGBA"}[codec]
        image = Image.frombytes(mode, size, pixels)
    if field == "depth":
        depth = image.getchannel("R")
        image = Image.merge("RGBA", (depth, depth, depth, image.getchannel("A")))
    if field == "color" and alpha_mode == "premultiplied":
        image = Image.frombytes("RGBa", size, image.tobytes()).convert("RGBA")
    return image, len(pixels)


class AtlasViewer:
    def __init__(self, root):
        self.root = root
        self.catalog = self.image = self.photo = self.resize_job = None
        self.tiles = {}
        self.available_pages = []
        self.selected_tile = None
        theme = load_theme()
        self.colors = colors = theme["colors"]
        spacing = theme["spacing"]
        root.title("FDrive 파츠 아틀라스 뷰어")
        root.geometry("1210x840")
        root.minsize(840, 550)
        root.configure(background=colors["background"])
        style = ttk.Style(root)
        style.theme_use("clam")
        style.configure("TFrame", background=colors["background"])
        style.configure("TLabel", background=colors["background"], foreground=colors["text"])
        style.configure("TCheckbutton", background=colors["background"], foreground=colors["text"])
        style.map("TCheckbutton", background=[("active", colors["selected"])])
        style.configure("TButton", background=colors["button"], foreground=colors["button_text"])
        style.map("TButton", background=[("active", colors["button_hover"])])
        style.configure("TCombobox", arrowsize=15)
        style.map("TCombobox", fieldbackground=[("readonly", colors["input"])],
                  foreground=[("readonly", colors["text"])], selectbackground=[("readonly", colors["selected"])])
        root.option_add("*TCombobox*Listbox.background", colors["input"])
        root.option_add("*TCombobox*Listbox.foreground", colors["text"])

        panel = ttk.Frame(root, padding=spacing["outer"])
        panel.pack(fill="both", expand=True)
        header = ttk.Frame(panel)
        header.pack(fill="x", pady=(0, spacing["panel_gap"]))
        ttk.Button(header, text="카탈로그 열기", command=self.open_catalog).pack(side="left")
        self.presets = player_catalogs()
        self.preset = ttk.Combobox(header, state="readonly", values=tuple(self.presets), width=25)
        self.preset.pack(side="left", padx=spacing["padding"])
        self.preset.bind("<<ComboboxSelected>>", lambda _event: self.set_catalog(self.presets[self.preset.get()]))
        self.path_text = tk.StringVar()
        ttk.Label(header, textvariable=self.path_text).pack(side="left")
        toolbar = ttk.Frame(panel)
        toolbar.pack(fill="x", pady=(0, spacing["panel_gap"]))
        self.motion = self.selector(toolbar, "모션", 25, self.change_motion)
        self.direction = self.selector(toolbar, "방향", 5, self.change_direction)
        self.part = self.selector(toolbar, "파츠", 13, self.change_direction, ("현재 모션",))
        self.field = self.selector(toolbar, "채널", 13, self.change_direction, tuple(FIELDS))
        self.page = self.selector(toolbar, "페이지", 5, self.load_page)
        self.zoom = self.selector(toolbar, "확대", 6, self.redraw, ("맞춤", "50%", "100%"))
        self.borders = tk.BooleanVar(value=True)
        ttk.Checkbutton(toolbar, text="타일 경계", variable=self.borders, command=self.redraw).pack(side="left")

        status = ttk.Frame(panel)
        status.pack(side="bottom", fill="x", pady=(spacing["padding"], 0))
        self.stats = tk.StringVar(value="아틀라스 카탈로그를 선택한다.")
        self.selection = tk.StringVar()
        ttk.Label(status, textvariable=self.stats).pack(anchor="w")
        ttk.Label(status, textvariable=self.selection, wraplength=775).pack(anchor="w")
        viewport = ttk.Frame(panel)
        viewport.pack(fill="both", expand=True)
        viewport.columnconfigure(0, weight=1)
        viewport.rowconfigure(0, weight=1)
        self.canvas = tk.Canvas(viewport, background=colors["panel_surface"], highlightthickness=0)
        self.canvas.grid(row=0, column=0, sticky="nsew")
        horizontal = ttk.Scrollbar(viewport, orient="horizontal", command=self.canvas.xview)
        vertical = ttk.Scrollbar(viewport, orient="vertical", command=self.canvas.yview)
        horizontal.grid(row=1, column=0, sticky="ew")
        vertical.grid(row=0, column=1, sticky="ns")
        self.canvas.configure(xscrollcommand=horizontal.set, yscrollcommand=vertical.set)
        self.canvas.bind("<Configure>", self.schedule_redraw)
        self.canvas.bind("<Button-1>", self.pick_tile)
        self.canvas.bind("<MouseWheel>", lambda event: self.canvas.yview_scroll(-event.delta // 120, "units"))
        self.canvas.bind("<Shift-MouseWheel>", lambda event: self.canvas.xview_scroll(-event.delta // 120, "units"))

    def selector(self, parent, label, width, callback, values=()):
        ttk.Label(parent, text=label).pack(side="left", padx=(0, 4))
        control = ttk.Combobox(parent, state="readonly", width=width, values=values)
        control.pack(side="left", padx=(0, 12))
        control.bind("<<ComboboxSelected>>", lambda _event: callback())
        if values:
            control.current(0)
        return control

    def open_catalog(self):
        path = filedialog.askopenfilename(parent=self.root, title="아틀라스 카탈로그 선택",
                                          initialdir=self.catalog.path.parent if self.catalog else ROOT,
                                          filetypes=[("아틀라스 카탈로그", "*.json")])
        if path:
            self.set_catalog(Path(path))

    def set_catalog(self, path):
        try:
            self.catalog = AtlasCatalog(path)
        except (OSError, ValueError, KeyError) as error:
            previous = " · 이전 페이지 표시 중" if self.catalog is not None else ""
            self.stats.set(f"카탈로그 열기 실패{previous} · {path.name} · {error}")
            return
        preset = next((label for label, preset_path in self.presets.items()
                       if preset_path == self.catalog.path), "")
        self.preset.set(preset)
        layout = self.catalog.layout
        order = {"part_motion_direction": "모션 우선", "part_direction_motion": "방향 우선",
                 "part_shared": "모션 간 공유"}.get(layout.get("layout"))
        label = preset or (f"파츠별 · {order}" if order else self.catalog.path.name)
        self.root.title(f"FDrive 파츠 아틀라스 뷰어 · {label}")
        self.path_text.set(str(self.catalog.path.relative_to(ROOT)) if self.catalog.path.is_relative_to(ROOT) else self.catalog.path.name)
        current = self.motion.get()
        self.motion.configure(values=list(self.catalog.motions))
        default = "run_loop" if layout.get("geometry_crop") == "frame" else "combo_02"
        self.motion.set(next((motion for motion in (current, default) if motion in self.catalog.motions),
                             next(iter(self.catalog.motions))))
        parts = sorted({part for part, _ in self.catalog.part_pages})
        self.part.configure(values=("현재 모션", *parts))
        self.part.set("body" if "body" in parts else "현재 모션")
        self.change_motion()

    def change_motion(self):
        angles = sorted(self.catalog.motions[self.motion.get()], key=int)
        current = self.direction.get()
        self.direction.configure(values=angles)
        self.direction.set(current if current in angles else angles[0])
        self.change_direction()

    def change_direction(self):
        if not self.catalog:
            return
        selected = self.page.current()
        previous = self.available_pages[selected][:2] if 0 <= selected < len(self.available_pages) else None
        manifest, atlas = self.catalog.manifest(self.motion.get(), self.direction.get())
        field = FIELDS[self.field.get()]
        active = {((manifest.parent / page["file"]).resolve(), page.get("offset", 0)): (index, page)
                  for index, page in enumerate(atlas["pages"][field])}
        part = self.part.get()
        if part == "현재 모션":
            self.available_pages = [(key[0], page, index) for key, (index, page) in active.items()]
        else:
            pages = self.catalog.part_pages[part, field]
            self.available_pages = [(key[0], page, active[key][0] if key in active else None)
                                    for key, page in sorted(pages.items())]
        self.page.configure(values=tuple(str(i + 1) for i in range(len(self.available_pages))))
        if not self.available_pages:
            self.page.set("")
            self.image = None
            self.selection.set("")
            self.stats.set("이 채널에는 저장된 페이지가 없다.")
            self.redraw()
            return
        default = next((i for i, (_, _, index) in enumerate(self.available_pages) if index is not None), 0)
        selected = next((i for i, entry in enumerate(self.available_pages) if entry[:2] == previous), default)
        self.page.current(selected)
        self.load_page()

    def load_page(self):
        motion, direction = self.motion.get(), self.direction.get()
        manifest, _ = self.catalog.manifest(motion, direction)
        field, page_index = FIELDS[self.field.get()], self.page.current()
        path, page, manifest_index = self.available_pages[page_index]
        self.selection.set("")
        self.selected_tile = None
        self.image = None
        try:
            self.image, texture_bytes = decode_page(path, page, field, self.catalog.alpha_mode)
            self.tiles = self.catalog.tile_references(field, path, (manifest, manifest_index), motion, direction,
                                                      offset=page.get("offset", 0))
            width, height = self.image.size
            used = sum(w * h for _, _, w, h in self.tiles)
            disk_bytes = page["length"] if "length" in page else path.stat().st_size
            owner = f"{page['part']}  ·  " if "part" in page else ""
            self.stats.set(f"{owner}페이지 {page_index + 1}/{len(self.available_pages)}  ·  {width} × {height} px  ·  "
                           f"{page['codec']}  ·  타일 {len(self.tiles)}개  ·  "
                           f"타일 면적 {used / (width * height):.1%}  ·  "
                           f"압축 {disk_bytes / 1024:,.1f} KiB  ·  텍스처 {texture_bytes / 1024:,.1f} KiB")
            self.selection.set("타일을 클릭하면 파츠·프레임과 원본 페이지 좌표를 확인할 수 있다.")
        except (OSError, RuntimeError, ValueError) as error:
            self.image = None
            self.stats.set(f"페이지 표시 오류 · {error}")
        self.canvas.xview_moveto(0)
        self.canvas.yview_moveto(0)
        self.redraw()

    def schedule_redraw(self, _event):
        if self.resize_job is not None:
            self.root.after_cancel(self.resize_job)
        self.resize_job = self.root.after(100, self.finish_resize)

    def finish_resize(self):
        self.resize_job = None
        if self.zoom.get() == "맞춤":
            self.redraw()

    def redraw(self):
        self.canvas.delete("all")
        self.photo = None
        if self.image is None:
            return
        width, height = self.image.size
        zoom = self.zoom.get()
        if zoom == "맞춤":
            scale = min(1, self.canvas.winfo_width() / width, self.canvas.winfo_height() / height)
        else:
            scale = int(zoom[:-1]) / 100
        size = (max(1, round(width * scale)), max(1, round(height * scale)))
        self.scale = (size[0] / width, size[1] / height)
        view = self.image if size == self.image.size else self.image.resize(size, Image.Resampling.LANCZOS)
        self.photo = ImageTk.PhotoImage(view)
        self.canvas.create_image(0, 0, anchor="nw", image=self.photo)
        self.canvas.configure(scrollregion=(0, 0, *size))
        if self.borders.get():
            for rect, references in self.tiles.items():
                role = "accent" if any(active for active, _ in references) else "disabled"
                self.outline(rect, self.colors[role], 1)
        if self.selected_tile is not None:
            self.outline(self.selected_tile, self.colors["warning"], 2)

    def outline(self, rect, color, width):
        x, y, w, h = rect
        sx, sy = self.scale
        self.canvas.create_rectangle(x * sx, y * sy, (x + w) * sx, (y + h) * sy, outline=color, width=width)

    def pick_tile(self, event):
        if self.image is None:
            return
        x = self.canvas.canvasx(event.x) / self.scale[0]
        y = self.canvas.canvasy(event.y) / self.scale[1]
        self.selected_tile = next((rect for rect in self.tiles
                                   if rect[0] <= x < rect[0] + rect[2] and rect[1] <= y < rect[1] + rect[3]), None)
        if self.selected_tile is None:
            self.selection.set(f"x {int(x)}, y {int(y)} · 타일 외부")
        else:
            x, y, w, h = self.selected_tile
            refs = sorted(self.tiles[self.selected_tile], key=lambda item: not item[0])
            labels = "  |  ".join(label for _, label in refs[:3])
            more = f"  외 {len(refs) - 3}개 참조" if len(refs) > 3 else ""
            self.selection.set(f"x {x}, y {y} · {w} × {h} px  |  {labels}{more}")
        self.redraw()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("catalog", nargs="?", type=Path, help="플레이어 파츠 아틀라스 catalog.json")
    args = parser.parse_args()
    catalog = args.catalog or next(iter(player_catalogs().values()), None)
    root = tk.Tk()
    viewer = AtlasViewer(root)
    if catalog is not None:
        viewer.set_catalog(catalog)
    root.mainloop()


if __name__ == "__main__":
    main()
