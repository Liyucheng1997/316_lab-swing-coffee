"""python render.py <饮品> <输出目录> <帧列表 a,b,c 或 起:止[:步]> [宽] [采样]"""
import sys, time
import bpy
import numpy as np
from mathutils import Matrix, Quaternion
from stage import *

RAMPS = {
    "espresso": [(0.0, "#f3e7d2"), (0.05, "#e3cdac"), (0.14, "#cba87e"), (0.30, "#9f7249"), (0.50, "#6a4022"), (0.74, "#3a1d0d"), (1.0, "#1e0d06")],
    "matcha": [(0.0, "#f4ebd9"), (0.06, "#e4e1c4"), (0.18, "#c6ca9d"), (0.38, "#9caa69"), (0.65, "#70853d"), (1.0, "#4f6526")],
    "choco": [(0.0, "#5a3119"), (1.0, "#3b1c0c")],
}


def mat_liquid(ramp):
    m = NT("liquid")
    c = m.n("Attribute", dict(attribute_name="c")).outputs["Fac"]
    col = m.ramp(c, [(p, srgb(h)) for p, h in RAMPS[ramp]])
    geo = m.n("NewGeometry")
    # 液面上的细泡沫：只在朝上的面出现
    up = m.n("SeparateXYZ", i0=geo.outputs["Normal"]).outputs[2]
    upm = m.n("MapRange", Value=up, From_Min=0.55, From_Max=0.9)
    vor = m.n("TexVoronoi", dict(feature="F1"), Vector=geo.outputs["Position"], Scale=11.0, Randomness=1.0)
    cell = m.math("SUBTRACT", 1.0, m.math("MULTIPLY", vor.outputs["Distance"], 1.6), clamp=True)
    patch = m.ramp(m.n("TexNoise", Vector=geo.outputs["Position"], Scale=0.7, Detail=4.0), [(0.46, (0, 0, 0)), (0.62, (1, 1, 1))])
    foam = m.math("MULTIPLY", upm, patch)
    b = m.n("Bump", Height=m.math("MULTIPLY", cell, foam), Strength=0.35, Distance=0.05)
    crema = m.n("Mix", dict(data_type="RGBA"))
    m.t.links.new(m.math("MULTIPLY", foam, 0.55).outputs[0], crema.inputs[0])
    m.t.links.new(col.outputs[0], crema.inputs[6])
    light = m.n("MixRGB", dict(blend_type="MIX"), Fac=0.45, Color1=col.outputs[0], Color2=(*srgb("#d9ac74"), 1))
    m.t.links.new(light.outputs[0], crema.inputs[7])
    ro = m.math("ADD", 0.07, m.math("MULTIPLY", foam, 0.25))
    p = m.n("BsdfPrincipled", Base_Color=crema.outputs[2], Roughness=ro, IOR=1.34, Normal=b)
    sw = m.n("MapRange", Value=c, From_Min=0.0, From_Max=0.6, To_Min=1.0, To_Max=0.25)
    m.set(p, "Subsurface Weight", sw)
    m.set(p, "Subsurface Radius", (0.42, 0.26, 0.15))
    m.set(p, "Subsurface Scale", 0.55)
    return m.surface(p)


def ice_mesh(h, seed):
    """圆角方块 + 融化起伏 + 一面凹窝。"""
    n = 22
    rng = np.random.default_rng(seed)
    g = np.linspace(-1, 1, n)
    V, F = [], []
    for ax in range(3):
        for sg in (-1, 1):
            a, b = np.meshgrid(g, g, indexing="ij")
            p = np.zeros((n, n, 3))
            p[..., ax], p[..., (ax + 1) % 3], p[..., (ax + 2) % 3] = sg, a, b
            base = len(V) * n * n
            V.append(p.reshape(-1, 3))
            for i in range(n - 1):
                for j in range(n - 1):
                    q = [base + i * n + j, base + (i + 1) * n + j, base + (i + 1) * n + j + 1, base + i * n + j + 1]
                    F.append(q if sg > 0 else q[::-1])
    p = np.concatenate(V) * h
    r = 0.28
    core = np.clip(p, -(h - r), h - r)
    d = p - core
    L = np.linalg.norm(d, axis=1, keepdims=True)
    nrm = d / np.maximum(L, 1e-9)
    p = core + nrm * r
    # 低频起伏
    w = sum(a * np.sin(p @ k + s) for a, k, s in ((rng.uniform(.012, .025), rng.normal(0, 2.2, 3), rng.uniform(0, 6)) for _ in range(7)))
    dim = 0.10 * np.exp(-((p[:, 0] / h[0]) ** 2 + (p[:, 1] / h[1]) ** 2) * 2.2) * (p[:, 2] > 0.6 * h[2])
    p = p + nrm * (w[:, None] - 0.035)
    p[:, 2] -= dim
    return p, F


def mat_ice():
    m = NT("ice")
    co = m.n("TexCoord").outputs["Object"]
    a = m.n("TexNoise", Vector=co, Scale=1.6, Detail=3.0)
    b = m.n("Bump", Height=a, Strength=0.25, Distance=0.10)
    g = m.n("BsdfGlass", Color=(0.985, 0.995, 1, 1), Roughness=0.02, IOR=1.31, Normal=b)
    tr = m.n("BsdfTransparent", Color=(0.9, 0.92, 0.93, 1))
    lp = m.n("LightPath")
    k = m.math("MAXIMUM", lp.outputs["Is Shadow Ray"], lp.outputs["Is Diffuse Ray"])
    return m.surface(m.n("MixShader", i0=k, i1=g, i2=tr))


def mat_frost():
    """冰芯的白色气泡雾。"""
    m = NT("frost")
    d = m.n("BsdfDiffuse", Color=(0.93, 0.96, 1, 1))
    t = m.n("BsdfTransparent")
    return m.surface(m.n("MixShader", i0=0.55, i1=t, i2=d))


def bubble_cluster(h, seed):
    """冰芯：从中心向外拉丝的细小气泡，合成一个网格。"""
    rng = np.random.default_rng(seed + 99)
    ico = np.array([[0, 0, 1], [1, 0, 0], [0, 1, 0], [-1, 0, 0], [0, -1, 0], [0, 0, -1]], float)
    fc = np.array([[0, 1, 2], [0, 2, 3], [0, 3, 4], [0, 4, 1], [5, 2, 1], [5, 3, 2], [5, 4, 3], [5, 1, 4]])
    V, F = [], []
    # 冰从外往里冻，气泡集中在偏心的冰芯，细丝大致同向
    ctr = rng.uniform(-.18, .18, 3) * h
    ax = rng.normal(0, 1, 3)
    for i in range(520):
        d = rng.normal(0, 1, 3)
        d /= np.linalg.norm(d)
        t = rng.random() ** 0.6 * 0.50
        r = rng.uniform(0.004, 0.013)
        a = ico * r
        s = ax + rng.normal(0, .5, 3)
        s /= np.linalg.norm(s)
        if rng.random() < 0.35:
            a = a + np.outer(a @ s, s) * rng.uniform(2, 9)
        V.append(a + ctr + d * h * t)
        F.append(fc + 6 * i)
    return np.concatenate(V), np.concatenate(F)


def mat_sauce(kind):
    m = NT("sauce")
    h = m.n("Attribute", dict(attribute_name="h")).outputs["Fac"]
    if kind == "caramel":
        col = m.ramp(h, [(0.02, srgb("#d58a35")), (0.07, srgb("#b85f17")), (0.16, srgb("#7d3a0b"))])
        rad = (0.30, 0.10, 0.03)
    else:
        col = m.ramp(h, [(0.02, srgb("#4a2412")), (0.08, srgb("#25100a")), (0.16, srgb("#150804"))])
        rad = (0.08, 0.04, 0.02)
    p = m.n("BsdfPrincipled", Base_Color=col, Roughness=0.12, IOR=1.46)
    m.set(p, "Subsurface Weight", 0.6)
    m.set(p, "Subsurface Radius", rad)
    m.set(p, "Subsurface Scale", 0.5)
    thin = m.n("MapRange", Value=h, From_Min=0.008, From_Max=0.060, To_Min=0.0, To_Max=1.0)
    return m.surface(m.n("MixShader", i0=thin, i1=m.n("BsdfTransparent", Color=(1, 1, 1, 1)), i2=p))


def film_mesh(h, mat):
    """厚度场 → 贴在内壁上的薄壳（外侧贴玻璃，内侧鼓起）。"""
    import film
    nt, nz = h.shape
    h = h.astype(np.float32)
    ct, st = np.cos(film.TH)[:, None], np.sin(film.TH)[:, None]
    R = r_in(np.maximum(film.Z, FLOOR + 0.02))[None]
    Z = np.broadcast_to(film.Z[None], h.shape)
    outer = np.stack([(R + 0.036) * ct, (R + 0.036) * st, Z], -1).reshape(-1, 3)
    inner = np.stack([(R - h + 0.004) * ct, (R - h + 0.004) * st, Z], -1).reshape(-1, 3)
    idx = np.arange(nt * nz).reshape(nt, nz)
    a, b = idx[:, :-1], np.roll(idx, -1, 0)[:, :-1]
    c, d = np.roll(idx, -1, 0)[:, 1:], idx[:, 1:]
    H4 = np.maximum(np.maximum(h.ravel()[a], h.ravel()[b]), np.maximum(h.ravel()[c], h.ravel()[d])) > 0.008
    a, b, c, d = a[H4], b[H4], c[H4], d[H4]
    fo = np.concatenate([np.stack([a, b, c], 1), np.stack([a, c, d], 1)])
    n = nt * nz
    F = np.concatenate([fo, fo[:, ::-1] + n])
    V = np.concatenate([outer, inner])
    used, inv = np.unique(F, return_inverse=True)
    if len(used) == 0:
        return None
    o = fast_mesh("film", V[used], inv.reshape(-1, 3), mat)
    o.data.attributes.new("h", "FLOAT", "POINT").data.foreach_set("value", np.concatenate([h.ravel(), h.ravel()])[used])
    return o


# ---------------------------------------------------------------- 奶油裱花
CREAM = dict(z0=10.75, r0=2.75, turns=3.35, top=15.3)


def cream_path(u):
    """u∈[0,1] → 中心点、管半径"""
    u = np.asarray(u, float)
    a = np.pi * 0.62 + 2 * np.pi * CREAM["turns"] * (1 - (1 - u) ** 1.28)
    r = CREAM["r0"] * (1 - u) ** 0.72
    z = CREAM["z0"] + (CREAM["top"] - CREAM["z0"]) * u ** 1.18
    rad = 1.42 - 0.72 * u
    tail = np.clip((u - 0.84) / 0.16, 0, 1)
    rad = rad * (1 - tail ** 1.3 * 0.95)
    z = z + 0.55 * tail ** 2
    return np.stack([r * np.cos(a), r * np.sin(a), z], -1), rad


def cream_mesh(prog, mat):
    """星形嘴挤出的奶油条，prog 为已挤出比例；末端收圆。"""
    if prog <= 0.004:
        return None
    N, M = max(int(620 * prog), 12), 112
    u = np.linspace(0, prog, N)
    c, rad = cream_path(u)
    t = np.gradient(c, axis=0)
    t /= np.linalg.norm(t, axis=1)[:, None]
    up = np.array([0, 0, 1.0])
    s = np.cross(t, up); s /= np.linalg.norm(s, axis=1)[:, None]
    w = np.cross(s, t)
    ds = np.linalg.norm(c - c[-1], axis=1)
    if prog < 0.999:
        rad = rad * np.sqrt(np.clip(1 - np.clip(1 - ds / (rad * 0.9), 0, 1) ** 2, 0.0004, 1))
    rad0 = np.clip(np.arange(N) / 14, 0, 1)
    rad = rad * np.sqrt(np.clip(1 - (1 - rad0) ** 2, 0.0004, 1))
    a = np.linspace(0, 2 * np.pi, M, endpoint=False)
    tw = u[:, None] * 5.0
    lob = 1 + 0.115 * np.cos(8 * (a[None] + tw)) - 0.025 * np.cos(16 * (a[None] + tw))
    # 细小的撕裂纹与起伏
    n = 0.012 * np.sin(u[:, None] * 310 + 3 * a[None]) + 0.016 * np.sin(u[:, None] * 121 - 2 * a[None] + 1) + 0.010 * np.sin(u[:, None] * 640 + 5 * a[None])
    R = rad[:, None] * (lob + n)
    P = c[:, None] + s[:, None] * (R * np.cos(a))[..., None] + w[:, None] * (R * 0.86 * np.sin(a))[..., None]
    i = np.arange(N * M).reshape(N, M)
    A, B, C, D = i[:-1], i[1:], np.roll(i, -1, 1)[1:], np.roll(i, -1, 1)[:-1]
    F = np.concatenate([np.stack([A, D, C], -1).reshape(-1, 3), np.stack([A, C, B], -1).reshape(-1, 3)])
    V = P.reshape(-1, 3)
    # 收在杯内
    z = V[:, 2]
    r = np.hypot(V[:, 0], V[:, 1])
    lim = np.where(z < H, r_in(np.minimum(z, H)) + 0.02, 4.25 * np.sqrt(np.clip(1 - ((z - H - 0.2) / 4.4) ** 2, 0.05, 1)))
    k = np.minimum(1, lim / np.maximum(r, 1e-6))
    V[:, :2] *= k[:, None]
    return fast_mesh("cream", V, F, mat)


def mat_cream():
    m = NT("cream")
    co = m.n("NewGeometry").outputs["Position"]
    n1 = m.n("TexNoise", Vector=co, Scale=6.0, Detail=6.0, Roughness=0.7)
    b = m.n("Bump", Height=n1, Strength=0.18, Distance=0.05)
    p = m.n("BsdfPrincipled", Base_Color=(*srgb("#f8f0e2"), 1), Roughness=0.42, IOR=1.38, Normal=b)
    m.set(p, "Subsurface Weight", 1.0)
    m.set(p, "Subsurface Radius", (0.5, 0.34, 0.22))
    m.set(p, "Subsurface Scale", 0.4)
    return m.surface(p)


def build_nozzle():
    """不锈钢星形裱花嘴，跟着奶油走。"""
    m = NT("steel")
    mt = m.surface(m.n("BsdfPrincipled", Base_Color=(0.72, 0.70, 0.67, 1), Metallic=1.0, Roughness=0.20))
    N = 128
    prof = [(0.42, 0.0), (0.46, 0.0), (0.62, 1.2), (0.78, 2.6), (1.02, 2.62), (1.02, 3.2), (0.86, 3.25), (0.86, 14), (0.7, 14), (0.55, 1.2), (0.42, 0.02)]
    a = np.linspace(0, 2 * np.pi, N, endpoint=False)
    V = []
    for r, z in prof:
        k = 0.16 * np.clip(1 - z / 1.2, 0, 1)
        rr = r * (1 + k * np.cos(8 * a))
        V.append(np.stack([rr * np.cos(a), rr * np.sin(a), np.full(N, z)], 1))
    F = [(i * N + j, i * N + (j + 1) % N, (i + 1) * N + (j + 1) % N, (i + 1) * N + j) for i in range(len(prof) - 1) for j in range(N)]
    return mesh_obj("nozzle", np.concatenate(V), F, mt)


# ---------------------------------------------------------------- 小颗粒
def merge(vs, fs):
    n = np.cumsum([0] + [len(v) for v in vs[:-1]])
    return np.concatenate(vs), np.concatenate([f + k for f, k in zip(fs, n)])


BOXF = np.array([[0, 2, 1], [1, 2, 3], [4, 5, 6], [5, 7, 6], [0, 1, 4], [1, 5, 4], [2, 6, 3], [3, 6, 7], [0, 4, 2], [2, 4, 6], [1, 3, 5], [3, 7, 5]])
BOXV = np.array([[x, y, z] for x in (-1, 1) for y in (-1, 1) for z in (-1, 1)], float)


def rot(q):
    w, x, y, z = q / np.linalg.norm(q)
    return np.array([[1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)], [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)], [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]])


class Chips:
    """巧克力碎：抛洒下落，碰到奶油后嵌住。"""

    def __init__(self, seed=8, n=150):
        rng = np.random.default_rng(seed)
        from mathutils.bvhtree import BVHTree
        tmp = cream_mesh(1.0, None)
        me = tmp.data
        bvh = BVHTree.FromPolygons([v.co[:] for v in me.vertices], [p.vertices[:] for p in me.polygons])
        bpy.data.objects.remove(tmp); bpy.data.meshes.remove(me)
        self.c = []
        while len(self.c) < n:
            r, a = 3.7 * np.sqrt(rng.random()), rng.uniform(0, 2 * np.pi)
            x, y = r * np.cos(a), r * np.sin(a)
            hit = bvh.ray_cast(Vector((x, y, 30)), Vector((0, 0, -1)))
            if hit[0] is None or hit[0].z < H - 0.6:
                continue
            s = np.array([rng.uniform(.10, .26), rng.uniform(.05, .11), rng.uniform(.015, .04)]) * rng.choice([1, 1, 1.35, .6])
            v = BOXV * s * (1 + rng.uniform(-.35, .35, (8, 3)))
            v[:, 2] += 0.12 * (v[:, 0] / s[0]) ** 2 * s[0]      # 刨花的弯
            nz = np.array(hit[1])
            q = np.array([1 + nz[2], -nz[1], nz[0], 0]) + np.array([0, 0, 0, rng.uniform(-2, 2)])
            self.c.append(dict(p=np.array(hit[0]) + nz * 0.012, v=v, q=q + rng.normal(0, .18, 4), t=rng.uniform(0, 0.95) ** 1.0,
                               w=rng.normal(0, 9, 3), d=rng.normal(0, 7, 2)))

    def mesh(self, t, mat):
        vs, fs = [], []
        for c in self.c:
            u = t - c["t"]
            tf = 0.17        # 从画面上沿落到奶油
            if u < 0:
                continue
            k = min(u / tf, 1)
            rem = tf * (1 - k)
            z = c["p"][2] + rem * 150 + 0.5 * 981 * (tf ** 2 - (tf - rem) ** 2) * (rem > 0)
            R = rot(c["q"] + np.r_[0, c["w"] * rem * 1.5])
            vs.append(c["v"] @ R.T + [c["p"][0] + c["d"][0] * rem, c["p"][1] + c["d"][1] * rem, z])
            fs.append(BOXF)
        if not vs:
            return None
        return fast_mesh("chips", *merge(vs, fs), mat, False)


def mat_simple(name, col, rough=0.4, sss=0.0):
    m = NT(name)
    p = m.n("BsdfPrincipled", Base_Color=(*srgb(col), 1), Roughness=rough)
    if sss:
        m.set(p, "Subsurface Weight", sss)
        m.set(p, "Subsurface Radius", (0.1, 0.06, 0.03))
    return m.surface(p)


ICO = None


def specks_mesh(P, r, mat, name="specks", flat=1.0):
    """把一批点实体化成小颗粒。"""
    t = np.array([[0, 0, 1], [1, 0, 0], [0, 1, 0], [-1, 0, 0], [0, -1, 0], [0, 0, -1]], float)
    f = np.array([[0, 1, 2], [0, 2, 3], [0, 3, 4], [0, 4, 1], [5, 2, 1], [5, 3, 2], [5, 4, 3], [5, 1, 4]])
    r = np.broadcast_to(r, (len(P),))
    V = (P[:, None] + t[None] * r[:, None, None]).reshape(-1, 3)
    F = (f[None] + np.arange(len(P))[:, None, None] * 6).reshape(-1, 3)
    return fast_mesh(name, V, F, mat)


# ---------------------------------------------------------------- 冷凝水珠
class Dew:
    """三层：细雾（密而小）、不规则水滴、少数顺着杯壁拉长的流珠。"""

    def __init__(self, seed=21, n=15000):
        rng = np.random.default_rng(seed)
        nb = 420
        z = np.r_[rng.uniform(0.6, 10.2, nb), rng.uniform(0.4, 10.4, n)]
        a = rng.uniform(0, 2 * np.pi, nb + n)
        r = np.r_[0.034 + 0.030 * rng.pareto(3.2, nb), 0.0075 + 0.0065 * rng.pareto(2.8, n)]
        r[:nb] = np.minimum(r[:nb], 0.095)
        r[nb:] = np.minimum(r[nb:], 0.034)
        ln = np.where(np.arange(nb + n) < nb, 1 + 0.9 * rng.random(nb + n) ** 3, rng.uniform(.95, 1.2, nb + n))
        run = np.arange(nb + n) < 16                     # 流珠
        ln[run] = rng.uniform(3.0, 7.0, 16); r[run] = rng.uniform(.042, .06, 16)
        X = np.stack([a * r_out(z), z], 1)
        # 大滴先占位，周围的小滴被它吃掉，留出一圈干净
        from scipy.spatial import cKDTree
        o = np.argsort(-r * np.sqrt(ln)); z, a, r, ln, X = z[o], a[o], r[o], ln[o], X[o]
        ok = np.ones(len(r), bool)
        tree = cKDTree(X)
        for i in range(len(r)):
            if not ok[i]:
                continue
            for j in tree.query_ball_point(X[i], r[i] * ln[i] + 0.1):
                if j > i and ok[j]:
                    d = X[j] - X[i]
                    if (d[0] / (r[i] + r[j]) / 1.08) ** 2 + (d[1] / (r[i] * ln[i] + r[j]) / 1.08) ** 2 < 1:
                        ok[j] = False
        self.z, self.a, self.r, self.ln = z[ok], a[ok], r[ok], ln[ok]
        n = ok.sum()
        self.t = rng.uniform(0, 1, n)
        self.ph = rng.uniform(0, 6.283, (n, 3))
        self.am = rng.uniform(0.03, 0.11, (n, 3)) * np.array([1, .8, .5])
        m, k = 16, 5
        V, F = [[0, 0, 1.0]], []
        for i in range(1, k + 1):
            p = i / k * np.pi / 2
            for j in range(m):
                q = 2 * np.pi * j / m
                V.append([np.sin(p) * np.cos(q), np.sin(p) * np.sin(q), np.cos(p) ** 0.8 if i < k else 0])
        for j in range(m):
            F.append([0, 1 + j, 1 + (j + 1) % m])
        for i in range(k - 1):
            for j in range(m):
                a0, b0 = 1 + i * m + j, 1 + i * m + (j + 1) % m
                F += [[a0, a0 + m, b0], [b0, a0 + m, b0 + m]]
        b = len(V); V.append([0, 0, 0])
        for j in range(m):
            F.append([b, 1 + (k - 1) * m + (j + 1) % m, 1 + (k - 1) * m + j])
        self.V, self.F = np.array(V), np.array(F)
        self.ang = np.arctan2(self.V[:, 1], self.V[:, 0])
        self.m = mat_clear("water", tint=(1, 1, 1), ior=1.333, shadow=(0.97, 0.97, 0.97))

    def mesh(self, prog, level):
        """prog 0→1 生长；只结在液面以下。"""
        g = np.clip((prog * 1.7 - self.t * 0.7), 0, 1) ** 0.6 * np.clip((level + 0.15 - self.z) / 0.8, 0, 1)
        k = g * self.r > 0.004
        if not k.any():
            return None
        r, z, a, ln = (g * self.r)[k], self.z[k], self.a[k], (1 + (self.ln - 1) * g)[k]
        n = np.stack([np.cos(a), np.sin(a), np.full_like(a, -(R1 - R0) / H)], 1)
        n /= np.linalg.norm(n, axis=1)[:, None]
        tx = np.stack([-np.sin(a), np.cos(a), np.zeros_like(a)], 1)
        ty = np.cross(n, tx)
        c = np.stack([r_out(z) * np.cos(a), r_out(z) * np.sin(a), z], 1) + n * 0.0012
        w = 1 + sum(self.am[k, i:i + 1] * np.sin((i + 2) * self.ang[None] + self.ph[k, i:i + 1]) for i in range(3))
        x = self.V[None, :, 0] * w * r[:, None]
        yy = self.V[None, :, 1] * w
        # 长滴：上细下圆
        y = yy * (r * ln)[:, None]
        x = x * np.where(ln[:, None] > 1.5, 1 - 0.45 * np.clip(yy, 0, 1), 1)
        h = self.V[None, :, 2] * r[:, None] * 0.40 * np.where(ln[:, None] > 1.5, 1 - 0.5 * np.clip(yy, -.2, 1), 1)
        V = c[:, None] + x[..., None] * tx[:, None] + y[..., None] * ty[:, None] + h[..., None] * n[:, None]
        F = self.F[None] + np.arange(len(r))[:, None, None] * len(self.V)
        return fast_mesh("dew", V.reshape(-1, 3), F.reshape(-1, 3), self.m)


def build_print(col="#2b1a10"):
    """杯身丝印：白墨标志，贴着外壁弯曲。"""
    m = NT("ink")
    d = m.n("BsdfPrincipled", Base_Color=(*srgb(col), 1), Roughness=0.38, IOR=1.18)
    mt = m.surface(d)
    fd = os.path.join(os.environ.get("WINDIR", "C:/Windows"), "Fonts")
    obs = []

    def text(s, size, z, font, space):
        c = bpy.data.curves.new("t", "FONT")
        c.body = s
        c.font = bpy.data.fonts.load(os.path.join(fd, font))
        c.size = size
        c.space_character = space
        c.align_x, c.align_y = "CENTER", "CENTER"
        c.resolution_u = 8
        o = bpy.data.objects.new("t", c)
        bpy.context.scene.collection.objects.link(o)
        dg = bpy.context.evaluated_depsgraph_get()
        me = bpy.data.meshes.new_from_object(o.evaluated_get(dg))
        bpy.data.objects.remove(o)
        import bmesh
        bm = bmesh.new(); bm.from_mesh(me)
        for _ in range(3):
            bmesh.ops.subdivide_edges(bm, edges=[e for e in bm.edges if e.calc_length() > 0.12], cuts=1)
        bmesh.ops.triangulate(bm, faces=bm.faces)
        for v in bm.verts:
            zz = z + v.co.y
            r = float(r_out(zz)) + 0.003
            a = -math.pi / 2 + v.co.x / r
            v.co = (r * math.cos(a), r * math.sin(a), zz)
        bm.to_mesh(me); bm.free()
        me.materials.clear(); me.materials.append(mt)
        p = bpy.data.objects.new("print", me)
        bpy.context.scene.collection.objects.link(p)
        obs.append(p)
    text("Swing", 1.45, 3.75, "georgiai.ttf", 1.0)
    text("COFFEE", 0.34, 2.72, "georgia.ttf", 1.5)
    return obs


ease_in = lambda x: x * x


class Shot:
    def __init__(self, name, w, samples):
        self.name, self.D = name, DRINKS[name]
        self.T = self.D["T"]
        self.s = reset(w, w * 16 // 9, samples)
        build_set(); build_camera()
        self.s.render.use_motion_blur = True
        self.s.render.motion_blur_shutter = 0.45
        bpy.context.preferences.edit.keyframe_new_interpolation_type = "LINEAR"
        self.cup = build_cup()
        build_print("#f3eee4" if name == "choco" else "#2b1a10")
        self.liq = mat_liquid(self.D["ramp"])
        self.ice_m, self.frost_m = mat_ice(), mat_frost()
        self.ice, self.tmp = {}, []
        self.dew = Dew()
        self.nsim = int(self.T["sim_end"] * FPS)
        self.film_m = mat_sauce(self.D["sauce"]) if self.D["sauce"] else None
        self.speck_m = mat_simple("speck", "#2a170c", 0.5)
        self.blend = self.D["kind"] == "blended"
        self.lid = build_dome_lid() if self.blend else build_flat_lid()
        if self.blend:
            # 奶油坐在沙冰最终的液面上
            CREAM["z0"] = float(np.load(f"{CACHE}/{name}/mesh_{self.nsim - 1:04d}.npz")["lv"]) + 0.85
            self.cream_m, self.chip_m = mat_cream(), mat_simple("chip", "#3a1d10", 0.34)
            self.nozzle = build_nozzle()
            self.chips = Chips()
        if self.D.get("powder"):
            self.pow_m = mat_simple("powder", "#6f8f34", 0.9)

    def put(self, o):
        if o:
            self.tmp.append(o)
        return o

    def frame(self, fr):
        t = fr / FPS
        T = self.T
        for o in self.tmp:
            me = o.data
            bpy.data.objects.remove(o); bpy.data.meshes.remove(me)
        self.tmp = []
        z = np.load(f"{CACHE}/{self.name}/mesh_{min(fr, self.nsim - 1):04d}.npz")
        lvl = float(z["lv"])
        if len(z["v"]):
            o = self.put(fast_mesh("liquid", z["v"], z["f"], self.liq))
            o.data.attributes.new("c", "FLOAT", "POINT").data.foreach_set("value", z["c"].astype(np.float32))
        for i, p, q, h in zip(z["iid"], z["ip"], z["iq"], z["ih"]):
            if i not in self.ice:
                self.ice[i] = self.make_ice(int(i), h)
        # 冰块和盖子带运动模糊：前一帧 / 当前 / 后一帧三个关键帧
        near = [self.ice_state(fr + d) for d in (-1, 0, 1)]
        for i, o in self.ice.items():
            if i not in near[1]:
                continue
            o.animation_data_clear()
            for u, st in enumerate(near):
                p, q = st.get(i, near[1][i])
                if q @ near[1][i][1] < 0:
                    q = -q
                o.location = p
                o.rotation_quaternion = (q[3], q[0], q[1], q[2])
                o.keyframe_insert("location", frame=u)
                o.keyframe_insert("rotation_quaternion", frame=u)
        for i, o in self.ice.items():
            vis = i in z["iid"]
            o.hide_render = not vis
            o.children[0].hide_render = not vis
        if self.film_m and fr > 0 and z["film"].size:      # 第 0 帧留作空杯
            self.put(film_mesh(z["film"], self.film_m))
        if len(z["tx"]):
            P, ID = z["tx"], z["ti"]
            r = np.hypot(P[:, 0], P[:, 1])
            ri = r_in(P[:, 2])
            k = (ri - r < 0.10) & (P[:, 2] < lvl) & (P[:, 2] > 0.8)
            P = P[k].copy(); rr = np.random.default_rng(1).random(1 << 16)[ID[k] % 65536]
            P[:, :2] *= ((ri[k] + 0.016) / r[k])[:, None]
            if len(P):
                self.put(specks_mesh(P, (0.018 + 0.03 * rr ** 2) if not self.blend else (0.025 + 0.075 * rr ** 2), self.speck_m))
        # 冷凝：注液后逐渐结露
        first = self.D["pours"][0][0]
        prog = np.clip((t - first - 1.0) / (T["end"] - first - 1.6), 0, 1)
        if prog > 0:
            self.put(self.dew.mesh(prog, lvl))
        if self.D.get("powder"):
            self.powder(t, z)
        if self.blend:
            p = np.clip((t - T["cream"]) / (T["cream_end"] - T["cream"]), 0, 1)
            self.put(cream_mesh(p, self.cream_m))
            self.put(self.chips.mesh(t - T["chips"], self.chip_m))
            c, rad = cream_path(min(p, 0.9))
            c = np.array(c)
            lift = 0.0
            if t < T["cream"]:
                lift = 14 * min((T["cream"] - t) / 0.35, 1) ** 2
            if p > 0.9:
                lift = 90 * max(t - (T["cream"] + 0.9 * (T["cream_end"] - T["cream"])), 0) ** 2
            self.nozzle.location = (c[0], c[1], c[2] + 0.35 * float(rad) + lift)
            self.nozzle.hide_render = lift > 12
        self.lid.animation_data_clear()
        for u in (0, 2, 1):
            self.set_lid(t + (u - 1) / FPS)
            self.lid.keyframe_insert("location", frame=u)
            self.lid.keyframe_insert("rotation_euler", frame=u)
        self.s.frame_set(1)

    def ice_state(self, fr):
        z = np.load(f"{CACHE}/{self.name}/mesh_{min(max(fr, 0), self.nsim - 1):04d}.npz")
        return {int(i): (p, q) for i, p, q in zip(z["iid"], z["ip"], z["iq"])}

    def make_ice(self, i, h):
        import bmesh
        v, f = ice_mesh(h, i)
        o = mesh_obj(f"ice{i}", v, f, self.ice_m)
        bm = bmesh.new(); bm.from_mesh(o.data)
        bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=1e-4)
        bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
        bm.to_mesh(o.data); bm.free()
        fast_mesh(f"bub{i}", *bubble_cluster(h, i), self.frost_m).parent = o
        o.rotation_mode = "QUATERNION"
        return o

    def set_lid(self, t):
        """落盖：下落、先一侧着口、压平。"""
        u = t - self.T["lid"]
        L = self.lid
        vis = u > 0
        L.hide_render = not vis
        for c in L.children:
            c.hide_render = not vis
        if not vis:
            return
        fall = 0.42
        if u < fall:
            k = u / fall
            zz, tilt = 11.5 * (1 - k ** 1.7), 0.17
        elif u < fall + 0.22:
            k = (u - fall) / 0.22
            zz, tilt = 0.0, 0.17 * (1 - ease_in(k))
        else:
            zz, tilt = 0.0, 0.0
        R = float(r_out(H)) + 0.2
        # 绕左侧杯口倾斜
        L.rotation_euler = (0, -tilt, 0)
        L.location = (0, 0, zz)
        piv = Vector((-R, 0, H))
        M = Matrix.Rotation(-tilt, 4, "Y")
        L.location = Vector((0, 0, zz)) + piv - M @ piv

    def powder(self, t, z):
        """抹茶粉：过筛飘落，沾在液面和冰上。"""
        t0 = self.T["lid"] - 1.35
        if t < t0 or not len(z["v"]):
            return
        if not hasattr(self, "pw"):
            rng = np.random.default_rng(4)
            n = 5200
            r, a = np.abs(rng.normal(0, 1.7, n)), rng.uniform(0, 6.283, n)
            ok = r < 3.9
            self.pw = np.stack([r * np.cos(a), r * np.sin(a)], 1)[ok], rng.uniform(0, 0.8, n)[ok], rng.uniform(0.010, 0.026, n)[ok], rng.uniform(0.25, 0.4, n)[ok]
            self.pz = None
        xy, s, r, dur = self.pw
        if self.pz is None or t < t0 + 1.4:
            v, nrm = z["v"], None
            from scipy.spatial import cKDTree
            top = v[(v[:, 2] > float(z["lv"]) - 1.2) & (v[:, 2] < H)]
            for i, p, q, h in zip(z["iid"], z["ip"], z["iq"], z["ih"]):
                iv, _ = ice_mesh(h, int(i))
                qx, qy, qz, qw = q
                iv = iv @ rot(np.array([qw, qx, qy, qz])).T + p
                top = np.concatenate([top, iv[iv[:, 2] > float(z["lv"]) - 0.4]])
            d, i = cKDTree(top[:, :2]).query(xy, k=10)
            self.pz = np.where(d < 0.16, top[i, 2], -9).max(1)
        u = (t - t0 - s) / dur
        k = (u > 0) & (self.pz > 0)
        zz = self.pz + np.clip(1 - u, 0, 1) * 8.5
        P = np.c_[xy, zz][k]
        if len(P):
            self.put(specks_mesh(P, r[k], self.pow_m, "powder"))

    def render(self, path):
        self.s.render.filepath = path
        bpy.ops.render.render(write_still=True)


if __name__ == "__main__":
    name, out, fr = sys.argv[1:4]
    w = int(sys.argv[4]) if len(sys.argv) > 4 else 540
    sp = int(sys.argv[5]) if len(sys.argv) > 5 else 64
    frames = [int(x) for x in fr.split(",")] if ":" not in fr else list(range(*[int(x) for x in fr.split(":")]))
    S = Shot(name, w, sp)
    os.makedirs(out, exist_ok=True)
    for f in frames:
        t = time.time()
        if "--resume" in sys.argv and os.path.exists(f"{out}/{name}_{f:04d}.png"):
            continue
        S.frame(f)
        S.render(f"{out}/{name}_{f:04d}.png")
        print(f"RENDER {f} {time.time()-t:.1f}s", flush=True)
