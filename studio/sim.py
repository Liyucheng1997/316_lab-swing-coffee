"""python sim.py <饮品> [dx] [秒数上限]  →  cache/<饮品>/mesh_####.npz"""
import json
import sys, time
import numpy as np
import warp as wp
from common import *
from fluid import Fluid
from ice import IceSim
import film

name = sys.argv[1]
dx = float(sys.argv[2]) if len(sys.argv) > 2 else 0.1
tmax = float(sys.argv[3]) if len(sys.argv) > 3 else 99
D = DRINKS[name]
T = D["T"]
out = f"{CACHE}/{name}"
os.makedirs(out, exist_ok=True)
blended = D["kind"] == "blended"
SUB = max(12, int(round(1.4 / dx)))
dt = 1 / FPS / SUB
ZS = 20.0          # 出液口高度（画面上沿之外）
NI = 0 if blended else 14
F = Fluid(dx, top=ZS + 0.6, beta=D.get("beta", 0), visc=D.get("visc", 0), drag=2.0, kd=D.get("kd", 0.35), cap=int(520 / dx ** 3 * 8))
I = IceSim(max(NI, 1), D["seed"], dt / 2)
drop = T.get("ice", 0) + 0.05 + np.arange(I.n) * 0.105
nfr = int(min(T["sim_end"], tmax) * FPS)
films = film.simulate(D["sauce"], nfr, D["seed"]) if D["sauce"] else None


def ramp(t, a, b, r=0.18):
    return float(np.clip((t - a) / r, 0, 1) * np.clip((b - t) / r, 0, 1))


lv = 0.0
t0 = time.time()
for fr in range(nfr):
    for s in range(SUB):
        t = (fr + s / SUB) / FPS
        if s == 0 and F.n:          # 液位：非固体截面过半是液体的最高一层
            solid = F.sdf.numpy() < 0
            fill = ((F.phi.numpy() < 0) & ~solid).sum((0, 1)) / np.maximum((~solid).sum((0, 1)), 1)
            zc = (np.arange(F.d[2]) + 0.5) * dx
            k = (fill > 0.5) & (zc < H)
            lv += 0.5 * ((zc[np.nonzero(k)[0].max()] + dx / 2 if k.any() else 0.0) - lv)
        if NI:
            for i in range(I.n):
                if not I.released[i] and t >= drop[i]:
                    a = i * 2.4
                    I.release(i, 1.6 * np.cos(a), 1.6 * np.sin(a), 18.5)
            if s == 0:
                I.forces(lambda p: p[:, 2] < lv)
            I.step(2)
            F.set_ice(*I.state())
        for a, b, Q, c, V0, (x0, y0, ax, ay, w) in D["pours"]:
            k = ramp(t, a, b)
            if k > 0.02:
                q = Q / (b - a - 0.18) * k
                F.pour(dt, (x0 + ax * np.sin(w * (t - a)), y0 + ay * np.cos(w * 0.8 * (t - a)), ZS, 0, 0),
                       np.sqrt(q / V0 / np.pi), V0, c, wob=0.6, t=t, rough=0.05 if blended else 0.10)
        F.step(dt)
    if F.n:
        F.diffuse(D.get("diff", 0.08))
        F.compact()
    m = F.mesh(lv - 0.45, 99.0 if blended else 1.6) if F.n else None
    tr = F.tracers(D["tracer"](dx)) if D.get("tracer") and F.n else (np.zeros((0, 3), np.float32), np.zeros(0, int))
    p, q, *_ = I.state()
    rel = I.released if NI else np.zeros(I.n, bool)
    np.savez(f"{out}/mesh_{fr:04d}.npz", v=m[0] if m else np.zeros((0, 3), np.float32), f=m[1] if m else np.zeros((0, 3), np.int32),
             c=m[2].astype(np.float16) if m else np.zeros(0, np.float16), ip=p, iq=q, ih=I.h[rel], iid=np.nonzero(rel)[0], lv=lv,
             tx=tr[0], ti=tr[1], film=films[fr] if films is not None else np.zeros((0, 0), np.float16))
    if fr % 30 == 0:
        print(f"{fr}/{nfr} n={F.n} it={F.iters} lv={lv:.2f} v={len(m[0]) if m else 0} {time.time()-t0:.0f}s", flush=True)
print("DONE", time.time() - t0)
