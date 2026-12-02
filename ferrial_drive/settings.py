"""게임 사용자 설정과 원자적 저장. UI·창·에셋 로딩을 소유하지 않는다."""

from dataclasses import asdict, dataclass, fields
import json
import os
from pathlib import Path
import tempfile

from .adv_scene import AdvPreferences


TEXTURE_QUALITY_SCALES = {"high": 1.0, "medium": 0.75, "low": 0.5}
SHADOW_QUALITY_SCALES = {"high": 0.5, "medium": 0.25, "low": 0.125}
DEFAULT_TEXTURE_QUALITY = "low"
UPSCALE_AA_MODES = ("off", "smaa")
DEFAULT_UPSCALE_AA = "smaa"
UI_THEMES = ("steel", "gunmetal", "cyan")
DEFAULT_UI_THEME = "steel"
# 마스터는 나머지 채널 모두에 곱한다. 각 채널의 음량 필드는 `<채널>_volume_percent`다.
AUDIO_CHANNELS = ("master", "music", "effects", "voice", "ambient")
GAME_FPS_LIMITS = (60, 120, 144, 165)
DEFAULT_GAME_FPS_LIMIT = 60
HUMANOID_MOTION_FPS = 60
SCREEN_RESOLUTIONS = ((1280, 720), (1600, 900), (1920, 1080))
EFFECT_PERCENTS = (100, 50, 0)
DEFAULT_SETTINGS_PATH = Path(__file__).resolve().parents[1] / "data/settings/game_settings.json"


@dataclass(frozen=True)
class EffectPreferences:
    """교전 연출의 끄기·제한. 기본값은 제작 연출 그대로다. 비율은 0~100%다."""

    screen_shake_percent: int = 100
    screen_flash_percent: int = 100
    particle_percent: int = 100
    camera_zoom: bool = True
    motion_blur: bool = True
    screen_shade: bool = True
    overdrive_screen: bool = True
    impact_effects: bool = True
    sword_trail: bool = True
    hit_stop: bool = True

    def __post_init__(self):
        for field in fields(self):
            value = getattr(self, field.name)
            if field.name.endswith("_percent"):
                if type(value) is not int or value not in EFFECT_PERCENTS:
                    raise ValueError("연출 비율은 100, 50, 0 중 하나다.")
            elif type(value) is not bool:
                raise ValueError("연출 켬·끔 값은 bool이어야 한다.")

    @classmethod
    def from_document(cls, document):
        if not isinstance(document, dict):
            raise ValueError("연출 설정 형식이 올바르지 않다.")
        try:
            return cls(**document)
        except TypeError as error:
            raise ValueError("연출 설정 형식이 올바르지 않다.") from error


@dataclass(frozen=True)
class GameSettings:
    texture_quality: str = DEFAULT_TEXTURE_QUALITY
    show_key_hints: bool = True
    screen_resolution: tuple[int, int] | None = None
    effects_volume_percent: int = 100
    upscale_aa: str = DEFAULT_UPSCALE_AA
    damage_number_single: bool = False
    language: str = "en"
    adv: AdvPreferences = AdvPreferences()
    fps_limit: int = DEFAULT_GAME_FPS_LIMIT
    vsync: bool = False
    ui_theme: str = DEFAULT_UI_THEME
    master_volume_percent: int = 100
    music_volume_percent: int = 100
    voice_volume_percent: int = 100
    ambient_volume_percent: int = 100
    muted_channels: tuple[str, ...] = ()
    effects: EffectPreferences = EffectPreferences()

    def __post_init__(self):
        if not isinstance(self.effects, EffectPreferences):
            raise ValueError("연출 설정 형식이 올바르지 않다.")
        for channel in AUDIO_CHANNELS:
            if channel == "effects":
                continue
            value = getattr(self, f"{channel}_volume_percent")
            if type(value) is not int or not 0 <= value <= 100:
                raise ValueError(f"{channel} 음량은 0~100의 정수여야 한다.")
        if (type(self.muted_channels) is not tuple or len(set(self.muted_channels)) != len(self.muted_channels)
                or not set(self.muted_channels) <= set(AUDIO_CHANNELS)):
            raise ValueError("음소거 목록은 중복 없는 음향 채널 이름이어야 한다.")
        if self.ui_theme not in UI_THEMES:
            raise ValueError("UI 테마는 steel, gunmetal, cyan 중 하나다.")
        if type(self.fps_limit) is not int or self.fps_limit not in GAME_FPS_LIMITS:
            raise ValueError("게임 FPS 제한은 60, 120, 144, 165 중 하나다.")
        if type(self.vsync) is not bool:
            raise ValueError("수직동기화는 bool이어야 한다.")
        if self.language not in ("en", "ko"):
            raise ValueError("지원 언어는 en 또는 ko다.")
        if not isinstance(self.adv, AdvPreferences):
            raise ValueError("ADV 설정 형식이 올바르지 않다.")
        if type(self.damage_number_single) is not bool:
            raise ValueError("피해 숫자 전체 합산은 bool이어야 한다.")
        if self.texture_quality not in TEXTURE_QUALITY_SCALES:
            raise ValueError("텍스처 품질은 high/medium/low 중 하나다.")
        if type(self.show_key_hints) is not bool:
            raise ValueError("사용키 표시는 bool이어야 한다.")
        if self.screen_resolution is not None and (
                type(self.screen_resolution) is not tuple
                or len(self.screen_resolution) != 2
                or any(type(value) is not int for value in self.screen_resolution)
                or self.screen_resolution not in SCREEN_RESOLUTIONS):
            raise ValueError("화면 해상도는 1280×720, 1600×900, 1920×1080 중 하나다.")
        if type(self.effects_volume_percent) is not int or not 0 <= self.effects_volume_percent <= 100:
            raise ValueError("효과음 음량은 0~100의 정수여야 한다.")
        if self.upscale_aa not in UPSCALE_AA_MODES:
            raise ValueError("확대 안티앨리어싱은 off 또는 smaa여야 한다.")

    def output_scale(self, channel):
        """채널의 음량 값을 빼고 마스터 음량과 음소거만 반영한 0~1 배율."""
        if channel not in AUDIO_CHANNELS:
            raise ValueError(f"알 수 없는 음향 채널: {channel}")
        if "master" in self.muted_channels or channel in self.muted_channels:
            return 0.0
        return self.master_volume_percent / 100

    def channel_gain(self, channel):
        """채널 음량까지 선형으로 곱한 0~1 배율. 효과음은 별도 곡선을 쓰므로 `output_scale`을 쓴다."""
        percent = 100 if channel == "master" else getattr(self, f"{channel}_volume_percent")
        return self.output_scale(channel) * percent / 100

    @property
    def texture_scale(self):
        return TEXTURE_QUALITY_SCALES[self.texture_quality]

    @property
    def shadow_scale(self):
        return SHADOW_QUALITY_SCALES[self.texture_quality]


class GameSettingsStore:
    def __init__(self, path=None):
        self.path = Path(path) if path is not None else DEFAULT_SETTINGS_PATH
        self.adv_defaults = AdvPreferences()

    def _document(self):
        if not self.path.is_file():
            return {"version": 1, "graphics": {}}
        data = json.loads(self.path.read_text(encoding="utf-8-sig"))
        if not isinstance(data, dict) or data.get("version") != 1 or not isinstance(data.get("graphics"), dict):
            raise ValueError("게임 설정 파일의 형식이 올바르지 않다.")
        if "interface" in data and not isinstance(data["interface"], dict):
            raise ValueError("인터페이스 설정 형식이 올바르지 않다.")
        if "audio" in data and not isinstance(data["audio"], dict):
            raise ValueError("사운드 설정 형식이 올바르지 않다.")
        return data

    def load(self):
        data = self._document()
        audio = data.get("audio", {})
        muted = audio.get("muted_channels", [])
        if isinstance(muted, list):
            muted = tuple(muted)
        resolution = data["graphics"].get("screen_resolution")
        if isinstance(resolution, list):
            resolution = tuple(resolution)
        return GameSettings(data["graphics"].get("texture_quality", DEFAULT_TEXTURE_QUALITY),
                            data.get("interface", {}).get("show_key_hints", True), resolution,
                            data.get("audio", {}).get("effects_volume_percent", 100),
                            data["graphics"].get("upscale_aa", DEFAULT_UPSCALE_AA),
                            data.get("interface", {}).get("damage_number_single",
                                data.get("interface", {}).get("ultimate_damage_single", False)),
                            language=data.get("interface", {}).get("language", "en"),
                            adv=AdvPreferences.from_document(data["adv"]) if "adv" in data else self.adv_defaults,
                            fps_limit=data["graphics"].get("fps_limit", DEFAULT_GAME_FPS_LIMIT),
                            vsync=data["graphics"].get("vsync", False),
                            ui_theme=data.get("interface", {}).get("ui_theme", DEFAULT_UI_THEME),
                            muted_channels=muted,
                            effects=EffectPreferences.from_document(data.get("effects", {})),
                            **{f"{channel}_volume_percent": audio.get(f"{channel}_volume_percent", 100)
                               for channel in ("master", "music", "voice", "ambient")})

    def save(self, settings):
        if not isinstance(settings, GameSettings):
            raise TypeError("GameSettings가 필요하다.")
        data = self._document()
        data["graphics"]["texture_quality"] = settings.texture_quality
        data["graphics"]["screen_resolution"] = settings.screen_resolution
        data["graphics"]["fps_limit"] = settings.fps_limit
        data["graphics"]["vsync"] = settings.vsync
        data["graphics"]["upscale_aa"] = settings.upscale_aa
        data.setdefault("interface", {})["show_key_hints"] = settings.show_key_hints
        data["interface"]["damage_number_single"] = settings.damage_number_single
        data["interface"].pop("ultimate_damage_single", None)
        data["interface"]["language"] = settings.language
        data["interface"]["ui_theme"] = settings.ui_theme
        data["adv"] = asdict(settings.adv)
        data["effects"] = asdict(settings.effects)
        audio = data.setdefault("audio", {})
        for channel in AUDIO_CHANNELS:
            audio[f"{channel}_volume_percent"] = getattr(settings, f"{channel}_volume_percent")
        audio["muted_channels"] = list(settings.muted_channels)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=self.path.parent,
                                             prefix="settings-", suffix=".tmp", delete=False) as stream:
                temporary = Path(stream.name)
                json.dump(data, stream, ensure_ascii=False, indent=2)
                stream.write("\n")
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, self.path)
        finally:
            if temporary is not None and temporary.exists():
                temporary.unlink()
