"""적 아틀라스의 본체·그림자 묶음 프로그램을 교전 로딩에서 준비한다."""

from ferrial_drive.json_io import read_json
from ferrial_drive.settings import UPSCALE_AA_MODES

from .enemy_part_batch import EnemyUpscaleScratch, enemy_part_painter_options
from .enemy_shadow_batch import create_shadow_batch_sampler
from .part_motion_catalog import PartMotionCatalog
from .part_painter import PartPainter


def prepare_enemy_batch_shaders(pico, catalog_path, *, humanoid, crowd, progress=None):
    """progress(done, total)은 각 묶음을 준비하기 전과 모두 끝낸 뒤에 호출한다."""
    steps = _preparation_steps(pico, catalog_path, humanoid=humanoid, crowd=crowd)
    for done, step in enumerate(steps):
        if progress is not None:
            progress(done, len(steps))
        step()
    if progress is not None:
        progress(len(steps), len(steps))


def _preparation_steps(pico, catalog_path, *, humanoid, crowd):
    paths = set()
    if catalog_path is not None:
        profiles = read_json(catalog_path)["profiles"]
        paths = {catalog_path.parent / value for kind, spec in profiles.items()
                 if kind != "humanoid" or not humanoid for value in spec["qualities"].values()}
    options = {}
    shadows = upscale = False
    for path in sorted(paths):
        if not path.is_file():
            continue
        catalog = PartMotionCatalog(path)
        shadows |= catalog.surface
        if catalog.pbr and catalog.surface and not catalog.paged:
            variant = enemy_part_painter_options(catalog)
            options[tuple(variant.items())] = variant
            upscale |= catalog.data.get("upscale_filter") == "bounded_bicubic"
    steps = []

    def optional(create):
        def step():
            try:
                create().close()
            except RuntimeError:
                # 실제 묶음 경로도 이 환경에서는 개별 그리기로 이어진다.
                pass

        return step

    def required(create):
        return lambda: create().close()

    for variant in options.values():
        steps.append(optional(lambda variant=variant: PartPainter(pico, **variant)))
    if shadows:
        steps.append(optional(lambda: create_shadow_batch_sampler(pico)))
    native = getattr(pico, "fdrive_native_gl", None) is not None
    if native and crowd and pico.fdrive_program_cache.version >= (4, 3):
        from .crowd_compute_frame import VERTEX, create_crowd_compute_program
        from .crowd_instance_frame import create_crowd_draw_program

        steps.append(required(lambda: create_crowd_draw_program(pico)))
        steps.append(required(lambda: create_crowd_draw_program(pico, VERTEX)))
        steps.append(required(lambda: create_crowd_compute_program(pico)))
    if native and humanoid:
        from .runtime_mesh_instances import create_instance_compositor, create_instance_ground

        steps.append(required(lambda: create_instance_compositor(pico)))
        steps.append(required(lambda: create_instance_ground(pico)))
    if upscale or humanoid:
        def prepare_upscaler(mode):
            scratch = EnemyUpscaleScratch(pico)
            try:
                scratch.get_upscaler(mode)
            finally:
                scratch.close()

        steps.extend(lambda mode=mode: prepare_upscaler(mode) for mode in UPSCALE_AA_MODES)
    return steps
