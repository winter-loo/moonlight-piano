import unittest

import numpy as np

from tools.acoustics.supported_board import BOARD, candidate_pack, modes, shapes, surface_pressure


class SupportedBoardTests(unittest.TestCase):
    def test_pack_projection_uses_the_same_modes_as_the_surface(self):
        base = "instrument_id=dev\nunchanged=true\nboard_mode=original\n"
        lines = candidate_pack(base, 32).splitlines()
        self.assertIn("unchanged=true", lines)
        packed = np.array([[float(value) for value in line.split("=")[1].split(",")]
                           for line in lines if line.startswith("board_mode=")])
        m,n,f = modes(32)
        np.testing.assert_allclose(packed[:,0],f)
        self.assertTrue((np.diff(f) >= 0).all())
        np.testing.assert_allclose(packed[:,2], BOARD.density*BOARD.thickness*BOARD.length_x*BOARD.length_y/4)
        np.testing.assert_allclose(packed[:,5:].T, shapes(m,n,np.linspace(.08,.92,88),np.linspace(.34,.59,88)),atol=1e-14)

    def test_central_receiver_exchanges_channels_for_symmetric_and_antisymmetric_modes(self):
        m,n,_ = modes(12)
        for parity in (1,0):
            i = np.flatnonzero((m % 2 == parity) & (n % 2 == 1))[0]
            speed = np.zeros((512,12))
            speed[20:,i] = 1.
            pcm = surface_pressure(speed,48000,(0.,0.,.5),"spaced-omni",(16,20))
            self.assertGreater(np.max(abs(pcm[:,0])),1.)
            np.testing.assert_allclose(pcm[:,0], (1 if parity else -1)*pcm[:,1], atol=1e-10)
            self.assertFalse(pcm[:20+int(.5*48000/343)].any())
