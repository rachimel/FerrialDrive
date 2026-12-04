import unittest

from ferrial_drive.audio.burst_tail import BurstTail
from ferrial_drive.audio.ricochet_gate import RicochetGate


class BurstTailTest(unittest.TestCase):
    def test_tail_plays_once_after_the_burst_stops(self):
        tail = BurstTail(.012)
        self.assertFalse(tail.update(1, .01, .0667))
        self.assertFalse(tail.update(1, .06, .0667))
        self.assertFalse(tail.update(2, .01, .0667))
        self.assertTrue(tail.update(2, .08, .0667))
        self.assertFalse(tail.update(2, .2, .0667))

    def test_shot_frame_never_plays_the_tail(self):
        tail = BurstTail()
        self.assertFalse(tail.update(1, .1, .0667))
        self.assertTrue(tail.update(1, .2, .0667))

    def test_gun_reset_drops_the_pending_tail(self):
        tail = BurstTail()
        tail.update(3, .01, .0667)
        self.assertFalse(tail.update(0, 1e6, .0667))
        self.assertFalse(tail.update(0, 1e6, .0667))

class RicochetGateTest(unittest.TestCase):
    def test_ricochet_comes_at_irregular_shot_counts_within_range(self):
        gate = RicochetGate(5, 11)
        chosen = [shot for shot in range(1, 201) if gate.update(1)]
        gaps = [b - a for a, b in zip([0] + chosen, chosen)]
        self.assertTrue(all(5 <= gap <= 11 for gap in gaps))
        self.assertGreater(len(set(gaps)), 1)

    def test_frames_without_shots_never_play(self):
        gate = RicochetGate(1, 1)
        self.assertTrue(gate.update(1))
        self.assertFalse(gate.update(0))


if __name__ == "__main__":
    unittest.main()
