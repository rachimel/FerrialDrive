"""프로젝트 루트를 기준으로 기존 자동화 모듈을 실행한다."""
import argparse
import json
from pathlib import Path
import shutil
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[1]
ROUTES = {
    "setup-env": "automate/setup_env.py",
    "balance-export": "automate/balance_export.py",
    "render-batch": "automate/build_render_batch.py",
    "audio-engine": "automate/build_audio_engine.py",
    "enemy-crowd-atlas": "automate/enemy_crowd_atlas.py",
    "part-sparse-atlas": "automate/part_sparse_atlas.py",
    "part-surface-downsample": "automate/part_surface_downsample.py",
    "part-atlas": "automate/part_atlas.py",
    "part-metadata-cache": "automate/part_metadata_cache.py",
    "player-mesh-optimize": "automate/player_mesh_optimize.py",
    "player-mesh-metadata": "automate/player_mesh_metadata.py",
    "part-gpu-check": "ferrial_drive/diagnostics/part_motion_check.py",
    "hud-theme": "Tools/hud_theme_editor/run.py",
    "adv-background": "Tools/adv_background/build.py",
    "adv-plan": "Tools/adv_background/plan.py",
    "adv-sketch": "Tools/adv_background/sketch.py",
    "adv-loop": "Tools/adv_background/loop.py",
    "sound-import": "automate/sound_import.py",
    "sound-preview": "automate/sound_preview.py",
    "sound-sources": "automate/sound_sources.py",
    "sound-effects": "automate/sound_effects.py",
    "gun-fire-audio": "automate/gun_fire_audio.py",
    "gun-hit-audio": "automate/gun_hit_audio.py",
    "guard-audio": "automate/guard_audio.py",
    "tutorial-demo": "automate/tutorial_demo.py",
    "sound-project": "automate/audacity_project.py",
    "trail-texture": "automate/trail_texture.py",
    "hit-vfx-atlas": "automate/hit_vfx_atlas.py",
    "od-blast-atlas": "automate/od_blast_atlas.py",
    "alpha-textures": "automate/alpha_textures.py",
    "atlas-compact": "automate/atlas_compact.py",
    "texture-compare": "automate/texture_compare.py",
    "asset": "Tools/asset_loader/asset_pipeline.py",
    "mcp": "automate/mcp_client.py",
}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("route", choices=ROUTES)
    parser.add_argument("arguments", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    arguments = args.arguments
    if arguments[:1] == ["--"]:
        arguments = arguments[1:]
    command = [sys.executable, str(ROOT / ROUTES[args.route]), *arguments]
    raise SystemExit(subprocess.call(command, cwd=ROOT))


if __name__ == "__main__":
    main()
