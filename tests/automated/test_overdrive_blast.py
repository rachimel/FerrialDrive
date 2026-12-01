"""Overdrive 에너지 폭발의 발생 규칙, 직격 효과 절제, 렌더러의 표시·해제를 확인한다.

시각 품질은 검사하지 않는다.
"""

from ctypes import Structure, c_ubyte
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np
from PIL import Image

from ferrial_drive.assets.overdrive_blast import BLAST_ATLAS_NAME, CELL_PIXELS, FRAME_COUNT, VARIANT_COUNT
from ferrial_drive.combat.camera import LookAheadCamera
from ferrial_drive.combat.geometry import Vec2
from ferrial_drive.combat.gun_contact import GunContactEffects
from ferrial_drive.combat.hit_shockwaves import HitShockwaves
from ferrial_drive.combat.metal_debris import MetalDebris
from ferrial_drive.combat.overdrive_blast import (BLAST_SPACING_SECONDS, OVERDRIVE_BLAST_SECONDS,
                                                  OverdriveBlastSpawner)
from ferrial_drive.rendering import pico_overdrive_blast, pico_sword_burst
from ferrial_drive.rendering.canvas import PicoCanvas
from ferrial_drive.rendering.pico_overdrive_blast import PicoOverdriveBlast
from ferrial_drive.ui.pico_renderer import PicoRenderer


class OverdriveBlastRuleTests(unittest.TestCase):
    def test_blasts_keep_spacing_and_every_third_one_is_heavy(self):
        spawner = OverdriveBlastSpawner()
        # 초당 30발이 맞아도 간격이 찬 명중만 폭발이 된다.
        spawned = [spawner.spawn((100, 100), index / 30) for index in range(60)]
        blasts = [blast for blast in spawned if blast is not None]
        self.assertTrue(all(b.created_seconds - a.created_seconds >= BLAST_SPACING_SECONDS
                            for a, b in zip(blasts, blasts[1:])))
        self.assertEqual([blast.heavy for blast in blasts[:6]], [False, False, True] * 2)
        smallest_heavy = min(blast.size for blast in blasts if blast.heavy)
        self.assertGreater(smallest_heavy, max(blast.size for blast in blasts if not blast.heavy))
        spawner.reset()
        again = spawner.spawn((100, 100), 0)
        self.assertEqual(again, blasts[0])

    def test_only_overdrive_hits_make_blasts_and_restrain_direct_effects(self):
        contact = GunContactEffects({"sparks_per_hit": 10})
        contact.emit(Vec2(50, 50), Vec2(1, 0), "metal", seed=3)
        self.assertEqual((len(contact.blasts), len(contact.sparks)), (0, 10))
        self.assertFalse(contact.hits[-1].overdrive)
        contact.reset()
        for _ in range(12):
            contact.emit(Vec2(50, 50), Vec2(1, 0), "metal", seed=3, overdrive=True)
        self.assertEqual((len(contact.blasts), len(contact.sparks)), (1, 36))
        self.assertTrue(all(hit.overdrive and not hit.pops and len(hit.ricochets) <= 2
                            and len(hit.shower) <= (10 if hit.accent else 3) for hit in contact.hits))
        self.assertFalse(contact.explosions)
        # 금속이 아닌 표적에도 폭발은 난다.
        contact.reset()
        contact.emit(Vec2(), Vec2(1, 0), "generic", overdrive=True)
        self.assertEqual((len(contact.blasts), len(contact.sparks)), (1, 0))
        contact.update(OVERDRIVE_BLAST_SECONDS - .01)
        self.assertTrue(contact.blasts)
        contact.update(.02)
        self.assertFalse(contact.blasts)

    def test_overdrive_gun_debris_appears_once_per_stride_and_sword_debris_is_unchanged(self):
        debris = MetalDebris()
        counts = []
        for _ in range(9):
            before = len(debris.pieces)
            debris.spawn((0, 0), (1, 0), "gun", 0, overdrive=True)
            counts.append(len(debris.pieces) > before)
        self.assertEqual(counts, [False, False, True] * 3)
        before = len(debris.pieces)
        debris.spawn((0, 0), (1, 0), "sword", 0, overdrive=True)
        self.assertEqual(len(debris.pieces) - before, debris.sword_count)
        debris.reset()
        debris.spawn((0, 0), (1, 0), "gun", 0)
        self.assertTrue(debris.pieces)


class OverdriveBlastRenderTests(unittest.TestCase):
    def frames(self, atlas_directory):
        with patch.dict(os.environ, SDL_VIDEODRIVER="dummy"), PicoCanvas(256, 256, "Overdrive 폭발") as canvas:
            renderer = PicoRenderer({}, {})
            draw = PicoOverdriveBlast(renderer, atlas_directory=atlas_directory)
            try:
                p = canvas.pico
                camera = LookAheadCamera(256, 256)
                camera.reset((128, 128))
                pixels = (c_ubyte * (256 * 256 * 4))()
                contact = GunContactEffects()
                contact.emit(Vec2(128, 128), Vec2(1, 0), "metal", overdrive=True)
                contact.update(.06)
                vertices = draw.vertices
                renderer.clear("#101820")
                draw.draw(camera, contact)
                self.assertIs(draw.vertices, vertices)
                self.assertEqual(p.SDL_RenderReadPixels(p.renderer, None, p.SDL_PIXELFORMAT_RGBA32,
                                                       pixels, 256 * 4), 0)
                lit = sum(pixels[i] > 60 for i in range(0, len(pixels), 4))
                submits, textured = draw.stats["submits"], draw.texture is not None
                contact.update(OVERDRIVE_BLAST_SECONDS)
                draw.draw(camera, contact)
                self.assertEqual(draw.stats, dict(blasts=0, submits=0))
                return lit, submits, textured
            finally:
                draw.close()
                draw.close()
                renderer.close()

    def test_missing_atlas_keeps_geometry_layers_and_atlas_adds_two_textured_layers(self):
        with self.assertWarns(RuntimeWarning):
            bare_lit, bare_submits, textured = self.frames(Path("missing-atlas-directory"))
        self.assertFalse(textured)
        self.assertGreater(bare_lit, 100)
        with tempfile.TemporaryDirectory() as temporary:
            size = (CELL_PIXELS * FRAME_COUNT, CELL_PIXELS * VARIANT_COUNT)
            Image.new("RGBA", size, (255, 80, 120, 128)).save(Path(temporary) / f"{BLAST_ATLAS_NAME}.png")
            lit, submits, textured = self.frames(Path(temporary))
        self.assertTrue(textured)
        self.assertEqual(submits, bare_submits + len(pico_overdrive_blast.TEXTURED_LAYERS))
        self.assertGreater(lit, bare_lit)

    def test_blast_vertices_stay_inside_each_layer_range_for_every_age(self):
        spawner = OverdriveBlastSpawner()
        blasts = [spawner.spawn((100, 100), index * BLAST_SPACING_SECONDS * 2) for index in range(6)]
        limits = np.array(pico_overdrive_blast.LAYER_VERTICES)
        starts = np.cumsum((0, *limits[:-1]))
        for age in np.linspace(0, OVERDRIVE_BLAST_SECONDS - 1e-6, 40):
            for blast in blasts:
                rows = np.zeros((1, pico_overdrive_blast.ROW_VALUES))
                pico_overdrive_blast.pack_blast(rows[0], blast, float(age))
                vertices = np.zeros(limits.sum(), dtype=pico_overdrive_blast.VERTEX_DTYPE)
                cursor = starts.copy()
                pico_overdrive_blast._fill_blasts(
                    vertices, cursor, rows, np.array((0., 0., 1.)), np.array(pico_overdrive_blast.BLADES),
                    np.array(pico_overdrive_blast.BLADE_PASSES),
                    np.array(pico_overdrive_blast.EDGE_PROFILE, dtype=float),
                    np.array(pico_overdrive_blast.HOT_PROFILE, dtype=float),
                    np.array(pico_overdrive_blast.HALO_GLOWS))
                self.assertTrue((cursor - starts <= limits).all(), (age, blast.heavy, cursor - starts))


class SwordSweepBufferTests(unittest.TestCase):
    def test_sweep_bursts_fit_the_buffer_although_slash_counts_are_smaller(self):
        effects = HitShockwaves()
        for index in range(8):
            effects.emit((0, 0), source="sword", sweep=index % 2 == 0, heavy=index < 3)
        burst = object.__new__(pico_sword_burst.PicoSwordBurst)
        burst.renderer = SimpleNamespace(pico=SimpleNamespace(SDL_Vertex=_Vertex))
        burst.capacity = 0
        burst._reserve(8)
        limits = np.array(pico_sword_burst.LAYER_VERTICES) * burst.capacity
        view = np.array((0., 0., 1.))
        colors = np.array(pico_sword_burst.STREAK_COLORS, dtype=np.uint8)
        profile = np.array(pico_sword_burst.BAND_PROFILE, dtype=np.float64)
        for age in (0., .01, .02, .05, .09, .12, .2, .35):
            cursor = burst.starts.copy()
            for item in effects.sword_bursts.items:
                strength = item.strength
                header = np.array((*item.origin, item.along, item.cut, age, item.size, strength.seam_scale,
                                   strength.flash_scale, strength.flash_opacity))
                pico_sword_burst._fill_burst(burst.packed, cursor, view, header,
                                             *pico_sword_burst.pack_burst(item), colors, profile)
            self.assertTrue((cursor - burst.starts <= limits).all(), (age, cursor - burst.starts, limits))


class _Vertex(Structure):
    _fields_ = (("data", c_ubyte * 20),)


if __name__ == "__main__":
    unittest.main()
