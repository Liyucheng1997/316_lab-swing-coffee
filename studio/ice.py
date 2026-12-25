"""冰块刚体：MuJoCo 接触 + 由流体给出的浮力与拖拽。"""
import mujoco
import numpy as np
from common import *


class IceSim:
    def __init__(self, n, seed, dt):
        rng = np.random.default_rng(seed)
        self.h = np.stack([rng.uniform(1.08, 1.26, n) for _ in range(3)], 1)
        walls = []
        K = 40
        tilt = np.arctan((R1 - R0) / H)
        for i in range(K):
            a = 2 * np.pi * i / K
            zc = 9.0                                     # 墙板延伸到杯口以上，冰块不会弹出去
            r = float(r_out(zc)) - WALL + 0.5 / np.cos(tilt)
            # 局部 x 轴朝外，绕切向倾斜
            q1 = np.array([np.cos(a / 2), 0, 0, np.sin(a / 2)])
            q2 = np.array([np.cos(tilt / 2), 0, np.sin(tilt / 2), 0])
            q = np.zeros(4)
            mujoco.mju_mulQuat(q, q1, q2)
            walls.append(f'<geom type="box" size="0.5 0.6 10" pos="{r*np.cos(a)} {r*np.sin(a)} {zc}" quat="{q[0]} {q[1]} {q[2]} {q[3]}"/>')
        bodies = []
        self.t0 = np.sort(rng.uniform(0, 1, n)) * 0
        for i in range(n):
            h = self.h[i]
            m = 8 * h.prod() * 0.917
            # 先停在画面上方排队，按时间放下
            bodies.append(f'<body name="b{i}" pos="0 0 {40+i*5}"><freejoint/><geom type="box" size="{h[0]-.1} {h[1]-.1} {h[2]-.1}" margin="0" mass="{m}"/></body>')
        xml = f'''<mujoco><option timestep="{dt}" gravity="0 0 -981" integrator="implicitfast" cone="elliptic" iterations="60"/>
        <default><geom friction="0.12 0.001 0.001" solref="0.006 0.75" solimp="0.9 0.98 0.02"/></default>
        <worldbody><geom type="plane" size="20 20 1" pos="0 0 {FLOOR-0.1}"/>{"".join(walls)}{"".join(bodies)}</worldbody></mujoco>'''
        # 盒子缩了 0.1，墙也内收 0.1，等效于圆角
        xml = xml.replace('size="0.5 0.6 10"', 'size="0.5 0.6 10"')
        self.m = mujoco.MjModel.from_xml_string(xml)
        for g in range(1, K + 1):
            p = self.m.geom_pos[g]
            r = np.hypot(p[0], p[1])
            p[:2] *= (r + 0.0) / r
        self.d = mujoco.MjData(self.m)
        self.n = n
        self.rng = rng
        s = np.linspace(-0.8, 0.8, 5)
        self.pts = np.stack(np.meshgrid(s, s, s, indexing="ij"), -1).reshape(-1, 3)
        self.released = np.zeros(n, bool)
        self.spin = rng.normal(0, 7, (n, 3))
        self.q0 = rng.normal(0, 1, (n, 4))
        self.q0 /= np.linalg.norm(self.q0, axis=1)[:, None]

    def release(self, i, x, y, z, vz=-90):
        q = self.d.qpos[7 * i:7 * i + 7]
        q[:3] = x, y, z
        q[3:] = self.q0[i]
        v = self.d.qvel[6 * i:6 * i + 6]
        v[:3] = 0, 0, vz
        v[3:] = self.spin[i]
        self.released[i] = True

    def forces(self, level):
        """level(xyz)->(wet 0/1)。每点贡献 1/125 体积的排水。"""
        self.f = np.zeros((self.n, 6))
        self.wet = np.zeros(self.n)
        R = self.d.xmat[1:].reshape(-1, 3, 3)
        P = self.d.xpos[1:]
        w = np.einsum("nij,nkj->nki", R, self.pts[None] * self.h[:, None])
        wet = level((w + P[:, None]).reshape(-1, 3)).reshape(self.n, -1)
        V = 8 * self.h.prod(1) / self.pts.shape[0]
        fz = wet * V[:, None] * 981.0
        self.wet = wet.mean(1)
        self.f[:, 2] = fz.sum(1)
        self.f[:, 3] = (w[:, :, 1] * fz).sum(1)
        self.f[:, 4] = -(w[:, :, 0] * fz).sum(1)

    def step(self, k):
        d = self.d
        for _ in range(k):
            for i in range(self.n):
                if not self.released[i]:
                    d.qpos[7 * i:7 * i + 3] = 0, 0, 40 + 5 * i
                    d.qvel[6 * i:6 * i + 6] = 0
            v = d.qvel.reshape(-1, 6)
            m = 8 * self.h.prod(1) * 0.917
            dr = self.wet[:, None] * m[:, None]
            f = self.f.copy()
            f[:, :3] -= dr * 14.0 * v[:, :3]
            R = d.xmat[1:].reshape(-1, 3, 3)
            f[:, 3:] -= dr * 14.0 * np.einsum("nij,nj->ni", R, v[:, 3:])
            d.xfrc_applied[1:] = f
            mujoco.mj_step(self.m, d)

    def state(self):
        k = self.released
        R = self.d.xmat[1:].reshape(-1, 3, 3)
        v = self.d.qvel.reshape(-1, 6)
        q = self.d.xquat[1:][:, [1, 2, 3, 0]]
        return self.d.xpos[1:][k].copy(), q[k].copy(), v[k, :3].copy(), np.einsum("nij,nj->ni", R, v[:, 3:])[k], self.h[k]
