"""ADV가 읽을 수 있는 Windows 설치 글꼴의 파일과 얼굴 번호."""

import os
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace


@dataclass(frozen=True)
class FontFace:
    path: Path
    index: int = 0

    def open(self, pico, size):
        return pico.TTF_OpenFontIndex(os.fsdecode(self.path).encode("utf-8"), size, self.index)


@dataclass(frozen=True)
class DialogueFont:
    label: str
    regular: FontFace
    bold: FontFace | None


class DialogueFonts:
    def __init__(self, renderer, bundled):
        self.renderer = renderer
        self.catalog = dict(bundled)
        self.system_loaded = False
        self.loaded_roles = set()
        self.font = "suite"
        self.size = 40

    def font_choices(self):
        if not self.system_loaded:
            self.catalog.update(installed_dialogue_fonts(self.renderer.pico))
            self.system_loaded = True
        return tuple((key, font.label) for key, font in self.catalog.items())

    @staticmethod
    def _role(role, font, size):
        return f"adv_{role}:{font}:{size}"

    def select(self, font, size):
        if font.startswith("windows:"):
            self.font_choices()
        if font not in self.catalog:
            raise OSError("설치 글꼴을 찾을 수 없다.")
        specs = {}
        for key in dict.fromkeys((font, "suite")):
            family = self.catalog[key]
            specs[self._role("body", key, size)] = family.regular, size
            specs[self._role("speaker", key, size)] = family.bold or family.regular, round(size * 0.7)

        pico, fonts = self.renderer.pico, self.renderer.fonts
        opened = {}
        try:
            for role, (face, points) in specs.items():
                if role not in fonts:
                    pointer = face.open(pico, points)
                    if not pointer:
                        raise OSError(f"ADV 글꼴 열기 실패: {self.catalog[font].label}")
                    opened[role] = SimpleNamespace(font=pointer)
        except OSError:
            for value in opened.values():
                pico.TTF_CloseFont(value.font)
            raise
        for role in self.loaded_roles - specs.keys():
            pico.TTF_CloseFont(fonts.pop(role).font)
        fonts.update(opened)
        self.loaded_roles = set(specs)
        self.font, self.size = font, size

    def _supports(self, role, text):
        pico = self.renderer.pico
        font = self.renderer.fonts[role].font
        has_glyph = getattr(pico, "TTF_GlyphIsProvided32", None)
        if has_glyph is not None:
            return all(ch.isspace() or has_glyph(font, ord(ch)) for ch in set(text))
        return all(ch.isspace() or ord(ch) <= 0xFFFF and pico.TTF_GlyphIsProvided(font, ord(ch))
                   for ch in set(text))

    def body_role(self, text):
        role = self._role("body", self.font, self.size)
        if self.font != "suite" and not self._supports(role, text):
            return self._role("body", "suite", self.size)
        return role

    def speaker_role(self, name):
        role = self._role("speaker", self.font, self.size)
        if self.font != "suite" and not self._supports(role, name):
            return self._role("speaker", "suite", self.size), False
        return role, self.catalog[self.font].bold is None


def _windows_font_paths():
    if os.name != "nt":
        return ()
    import winreg

    key_path = r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Fonts"
    system_dir = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
    user_dir = Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "Windows" / "Fonts"
    paths = {}
    for hive, font_dir in ((winreg.HKEY_LOCAL_MACHINE, system_dir), (winreg.HKEY_CURRENT_USER, user_dir)):
        try:
            with winreg.OpenKey(hive, key_path) as key:
                count = winreg.QueryInfoKey(key)[1]
                for index in range(count):
                    _, value, kind = winreg.EnumValue(key, index)
                    if kind not in (winreg.REG_SZ, winreg.REG_EXPAND_SZ):
                        continue
                    path = font_dir / os.path.expandvars(value)
                    if path.suffix.lower() in {".ttf", ".otf", ".ttc", ".otc"}:
                        paths[os.path.normcase(path)] = path
        except OSError:
            continue
    return paths.values()


def installed_dialogue_fonts(pico):
    """TTF와 OTF 계열을 읽어 글꼴당 기본 얼굴과 Bold 얼굴을 찾는다."""
    families = {}
    for path in _windows_font_paths():
        first = FontFace(path).open(pico, 18)
        if not first:
            continue
        try:
            count = pico.TTF_FontFaces(first)
            for index in range(count):
                face = FontFace(path, index)
                font = first if index == 0 else face.open(pico, 18)
                if not font:
                    continue
                try:
                    name = (pico.TTF_FontFaceFamilyName(font) or b"").decode("utf-8", errors="replace").strip()
                    style = (pico.TTF_FontFaceStyleName(font) or b"").decode("utf-8", errors="replace").lower()
                    if name:
                        _, candidates = families.setdefault(name.casefold(), (name, []))
                        candidates.append((style, face))
                finally:
                    if index != 0:
                        pico.TTF_CloseFont(font)
        finally:
            pico.TTF_CloseFont(first)

    result = {}
    for key, (name, candidates) in sorted(families.items()):
        regular = min(candidates, key=lambda entry: (
            any(s in entry[0] for s in ("italic", "oblique")),
            not any(s in entry[0] for s in ("regular", "normal", "roman", "book")),
            "bold" in entry[0], entry[0],
        ))[1]
        bold_faces = [(style, face) for style, face in candidates
                      if "bold" in style and "italic" not in style and "oblique" not in style]
        bold = min(bold_faces, key=lambda entry: (entry[0] != "bold", len(entry[0])))[1] if bold_faces else None
        result[f"windows:{key}"] = DialogueFont(name, regular, bold)
    return result
