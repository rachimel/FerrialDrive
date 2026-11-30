"""실행 중인 게임 설정과 품질 변경 시 자원 교체 트랜잭션을 소유한다.

창·렌더러·자원 생성은 하지 않는다. 교체할 자원은 호출자가 교체기로 등록한다.
"""

from contextlib import ExitStack, contextmanager


def asset_quality(settings):
    """텍스처를 다시 만들어야 하는 품질 성분만 비교용으로 꺼낸다."""
    return settings.texture_quality, settings.upscale_aa


class SettingsSession:
    """현재 설정·저장소·효과음 음량 곡선과 품질 교체기를 묶는다.

    교체기는 ``reloader(settings, quality_changed)`` 형태의 contextmanager 팩토리다.
    준비 단계에서 후보를 만들고 ``commit`` 함수를 yield한다. 저장이 실패하면 commit은 불리지 않고
    교체기가 자신의 후보를 정리한다. 등록 순서대로 준비·commit하고 정리는 역순으로 한다.
    """

    def __init__(self, store, audio_settings=None, *, world_assets=None):
        self.store = store
        self.current = store.load()
        self.audio_settings = audio_settings or {}
        # 실제 적용 품질(예: 월드 SMAA가 켜지면 확대 AA는 끔)은 렌더 상태를 아는 호출자가 정한다.
        self.world_assets = world_assets or (lambda settings: settings)
        self.reloaders = []

    def add_reloader(self, reloader):
        self.reloaders.append(reloader)
        return reloader

    def effects_volume(self, settings):
        """0~100% 슬라이더를 25% 지점 이득과 최대 이득 사이의 두 직선으로 변환한다."""
        maximum = self.audio_settings.get("volume", 0.4)
        quarter = self.audio_settings.get("volume_at_25_percent", maximum / 2)
        position = settings.effects_volume_percent
        if position <= 25:
            gain = quarter * (position / 25)
        else:
            gain = quarter + (maximum - quarter) * ((position - 25) / 75)
        return gain * settings.output_scale("effects")

    def quality_changed(self, settings):
        return asset_quality(self.world_assets(settings)) != asset_quality(self.world_assets(self.current))

    @contextmanager
    def prepare(self, settings):
        """후보 자원을 먼저 준비하고 저장 성공 때만 commit으로 교체한다."""
        changed = self.quality_changed(settings)
        with ExitStack() as stack:
            commits = [stack.enter_context(reloader(settings, changed)) for reloader in self.reloaders]

            def commit():
                for apply in commits:
                    apply()
                self.current = settings

            yield commit
