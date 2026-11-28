"""적 아틀라스의 본체·그림자 묶음 프로그램을 앱 진입 전에 준비한다."""

from ferrial_drive.json_io import read_json
from ferrial_drive.settings import UPSCALE_AA_MODES

from .enemy_part_batch import EnemyUpscaleScratch, enemy_part_painter_options
from .enemy_shadow_batch import create_shadow_batch_sampler
from .part_motion_catalog import PartMotionCatalog
from .part_painter import PartPainter


def prepare_enemy_batch_shaders(pico, catalog_path, *, humanoid, crowd):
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
    for variant in options.values():
        try:
            PartPainter(pico, **variant).close()
        except RuntimeError:
            # 실제 묶음 경로도 이 환경에서는 개별 그리기로 이어진다.
            pass
    if shadows:
        try:
            create_shadow_batch_sampler(pico).close()
        except RuntimeError:
            pass
    native = getattr(pico, "fdrive_native_gl", None) is not None
    if native and crowd and pico.fdrive_program_cache.version >= (4, 3):
        from .crowd_compute_frame import VERTEX, create_crowd_compute_program
        from .crowd_instance_frame import create_crowd_draw_program

        create_crowd_draw_program(pico).close()
        create_crowd_draw_program(pico, VERTEX).close()
        create_crowd_compute_program(pico).close()
    if native and humanoid:
        from .runtime_mesh_instances import create_instance_compositor, create_instance_ground

        create_instance_compositor(pico).close()
        create_instance_ground(pico).close()
    if upscale or humanoid:
        scratch = EnemyUpscaleScratch(pico)
        try:
            for mode in UPSCALE_AA_MODES:
                scratch.get_upscaler(mode)
        finally:
            scratch.close()
