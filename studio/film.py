"""挂壁酱：杯内壁上的薄膜流。沿壁面 h_t + d/ds(k h^3) = 0，厚处流得快，自然挂出长短不一的泪痕。"""
import numpy as np
from common import *

NT, NZ = 720, 480
DZ = H / (NZ - 1)
Z = np.arange(NZ) * DZ
TH = np.arange(NT) / NT * 2 * np.pi


def simulate(kind, nfr, seed=0):
    """返回 (nfr, NT, NZ) float16 厚度（厘米）。"""
    rng = np.random.default_rng(seed)
    k = 60.0 if kind == "caramel" else 52.0
    h = np.zeros((NT, NZ), np.float32)
    out = np.zeros((nfr, NT, NZ), np.float16)
    sub = 8
    dt = 1 / FPS / sub
    Tpour = 1.35
    turns = 1.25
    T, ZZ = np.meshgrid(TH, Z, indexing="ij")
    R = r_in(np.maximum(Z, 1.2))[None]
    ph = rng.uniform(0, 6, 6)

    def path(t):
        u = t / Tpour
        a = -np.pi / 2 - 0.9 + 2 * np.pi * turns * u
        z = 7.7 + 2.3 * np.sin(8.4 * a + ph[0]) * (1 + 0.25 * np.sin(2.3 * a + ph[1])) + 0.5 * np.sin(3.1 * a + ph[4])
        return a, z, 0.115 * (1 + 0.40 * np.sin(7.3 * a + ph[2]) + 0.30 * np.sin(17 * a + ph[3]))
    for f in range(nfr):
        for s in range(sub):
            t = (f + s / sub) / FPS
            if t < Tpour:
                for q in range(14):      # 沿路径细分落料
                    a, z, w = path(t + dt * q / 14)
                    da = (T - a + np.pi) % (2 * np.pi) - np.pi
                    j0, j1 = np.searchsorted(Z, [z - 0.5, z + 0.5])
                    d2 = (da[:, j0:j1] * R[:, j0:j1]) ** 2 + (ZZ[:, j0:j1] - z) ** 2
                    h[:, j0:j1] = np.maximum(h[:, j0:j1], (w * 1.25) * np.sqrt(np.clip(1 - d2 / 0.14 ** 2, 0, 1)))
            v = k * h * h
            fl = np.minimum(v * h, 0.45 * h * DZ / dt)      # 向下通量，迎风
            h[:, :-1] += dt / DZ * fl[:, 1:]
            h[:, 1:] -= dt / DZ * fl[:, 1:]
            if s % 2 == 0:              # 表面张力：轻微抹圆
                m = h > 0.008
                l = (np.roll(h, 1, 0) + np.roll(h, -1, 0) + np.roll(h, 1, 1) + np.roll(h, -1, 1)) / 4 - h
                h += np.where(m, 0.05, 0.02) * l * (h > 0.004)
        h[:, Z < FLOOR + 0.25] = np.minimum(h[:, Z < FLOOR + 0.25], 0.08)
        out[f] = h
    return out


if __name__ == "__main__":
    import sys, time
    t = time.time()
    a = simulate(sys.argv[1], int(sys.argv[2]), 2)
    print(a.max(), time.time() - t)
    from PIL import Image
    Image.fromarray((np.clip(a[[15, 45, -1]].astype(float) / 0.16, 0, 1) * 255).astype(np.uint8).transpose(0, 2, 1)[:, ::-1].reshape(-1, NT)).save(sys.argv[3])
