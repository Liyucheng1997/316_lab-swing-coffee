"""Warp 上的三维自由液面求解器：APIC + 变分固壁 + 鬼流体自由面 + PCG 压力投影。
粒子携带浓度 c（0=底层奶，1=浓缩/抹茶），轻的在上；另有隐式粘性，用于沙冰。"""
import numpy as np
import warp as wp
from common import *

wp.config.quiet = True
wp.init()

NICE = 16


@wp.struct
class G:
    o: wp.vec3
    dx: float
    nx: int
    ny: int
    nz: int


@wp.struct
class Ice:
    n: int
    p: wp.array(dtype=wp.vec3)
    q: wp.array(dtype=wp.quat)
    v: wp.array(dtype=wp.vec3)
    w: wp.array(dtype=wp.vec3)
    h: wp.array(dtype=wp.vec3)


# ------------------------------------------------------------ 固体距离场
@wp.func
def cup_sdf(x: wp.vec3):
    """杯内为正。"""
    if x[2] > 12.4:
        return 1.0
    slope = (4.62 - 3.02) / 12.4
    r = 3.02 + slope * x[2] - 0.075
    dw = (r - wp.sqrt(x[0] * x[0] + x[1] * x[1])) / wp.sqrt(1.0 + slope * slope)
    df = x[2] - 0.42
    f = 0.55
    if dw < f and df < f:
        return f - wp.sqrt((f - dw) * (f - dw) + (f - df) * (f - df))
    return wp.min(dw, df)


@wp.func
def box_sdf(x: wp.vec3, h: wp.vec3):
    r = 0.28
    q = wp.vec3(wp.abs(x[0]) - h[0] + r, wp.abs(x[1]) - h[1] + r, wp.abs(x[2]) - h[2] + r)
    qp = wp.vec3(wp.max(q[0], 0.0), wp.max(q[1], 0.0), wp.max(q[2], 0.0))
    return wp.length(qp) + wp.min(wp.max(q[0], wp.max(q[1], q[2])), 0.0) - r


@wp.func
def ice_sdf(x: wp.vec3, ice: Ice):
    d = float(1.0e3)
    k = int(-1)
    for i in range(ice.n):
        e = x - ice.p[i]
        if wp.length_sq(e) < 9.0:
            s = box_sdf(wp.quat_rotate_inv(ice.q[i], e), ice.h[i])
            if s < d:
                d = s
                k = i
    return wp.vec2(d, float(k))


@wp.kernel
def k_solid(g: G, ice: Ice, sdf: wp.array3d(dtype=float), us: wp.array3d(dtype=wp.vec3)):
    i, j, k = wp.tid()
    x = g.o + g.dx * wp.vec3(float(i) + 0.5, float(j) + 0.5, float(k) + 0.5)
    d = cup_sdf(x)
    di = ice_sdf(x, ice)
    u = wp.vec3()
    if di[0] < d:
        d = di[0]
        b = int(di[1])
        if d < 2.0 * g.dx:
            u = ice.v[b] + wp.cross(ice.w[b], x - ice.p[b])
    sdf[i, j, k] = d
    us[i, j, k] = u


@wp.kernel
def k_node(g: G, ice: Ice, sdn: wp.array3d(dtype=float)):
    i, j, k = wp.tid()
    x = g.o + g.dx * wp.vec3(float(i), float(j), float(k))
    sdn[i, j, k] = wp.min(cup_sdf(x), ice_sdf(x, ice)[0]) - 1.0e-4


@wp.func
def pos(a: float):
    return wp.max(a, 0.0)


@wp.kernel
def k_face(ax: int, s: wp.array3d(dtype=float), A: wp.array3d(dtype=float)):
    """由面的四个角点距离求开口率。"""
    i, j, k = wp.tid()
    A[i, j, k] = 0.0
    if i >= s.shape[0] - 1 or j >= s.shape[1] - 1 or k >= s.shape[2] - 1:
        return
    a = s[i, j, k]
    b = float(0.0)
    c = float(0.0)
    d = float(0.0)
    if ax == 0:
        b = s[i, j + 1, k]; c = s[i, j, k + 1]; d = s[i, j + 1, k + 1]
    elif ax == 1:
        b = s[i + 1, j, k]; c = s[i, j, k + 1]; d = s[i + 1, j, k + 1]
    else:
        b = s[i + 1, j, k]; c = s[i, j + 1, k]; d = s[i + 1, j + 1, k]
    f = (pos(a) + pos(b) + pos(c) + pos(d)) / (wp.abs(a) + wp.abs(b) + wp.abs(c) + wp.abs(d) + 1.0e-9)
    A[i, j, k] = 0.0 if f < 0.05 else f


@wp.func
def samp(f: wp.array3d(dtype=float), p: wp.vec3, nx: int, ny: int, nz: int):
    """p 为格点索引坐标的三线性插值。"""
    x = wp.clamp(p[0], 0.0, float(nx) - 1.001)
    y = wp.clamp(p[1], 0.0, float(ny) - 1.001)
    z = wp.clamp(p[2], 0.0, float(nz) - 1.001)
    i, j, k = int(x), int(y), int(z)
    a, b, c = x - float(i), y - float(j), z - float(k)
    v0 = wp.lerp(wp.lerp(f[i, j, k], f[i + 1, j, k], a), wp.lerp(f[i, j + 1, k], f[i + 1, j + 1, k], a), b)
    v1 = wp.lerp(wp.lerp(f[i, j, k + 1], f[i + 1, j, k + 1], a), wp.lerp(f[i, j + 1, k + 1], f[i + 1, j + 1, k + 1], a), b)
    return wp.lerp(v0, v1, c)


# ------------------------------------------------------------ 粒子 <-> 网格
@wp.func
def axis_off(ax: int):
    if ax == 0:
        return wp.vec3(0.0, 0.5, 0.5)
    if ax == 1:
        return wp.vec3(0.5, 0.0, 0.5)
    return wp.vec3(0.5, 0.5, 0.0)


@wp.kernel
def k_p2g(g: G, ax: int, dt: float, grav: float, beta: float, x: wp.array(dtype=wp.vec3), v: wp.array(dtype=wp.vec3),
          C: wp.array(dtype=wp.mat33), c: wp.array(dtype=float), u: wp.array3d(dtype=float), m: wp.array3d(dtype=float)):
    t = wp.tid()
    q = (x[t] - g.o) / g.dx - axis_off(ax)
    i, j, k = int(wp.floor(q[0])), int(wp.floor(q[1])), int(wp.floor(q[2]))
    if i < 0 or j < 0 or k < 0 or i > g.nx - 2 or j > g.ny - 2 or k > g.nz - 2:
        return
    f = wp.vec3(q[0] - float(i), q[1] - float(j), q[2] - float(k))
    vv = v[t][ax]
    if ax == 2:
        vv = vv - dt * grav * (1.0 - beta * c[t])
    row = C[t][ax]
    for a in range(2):
        for b in range(2):
            for d in range(2):
                w = (1.0 - f[0] if a == 0 else f[0]) * (1.0 - f[1] if b == 0 else f[1]) * (1.0 - f[2] if d == 0 else f[2])
                e = wp.vec3(float(a) - f[0], float(b) - f[1], float(d) - f[2]) * g.dx
                wp.atomic_add(u, i + a, j + b, k + d, w * (vv + wp.dot(row, e)))
                wp.atomic_add(m, i + a, j + b, k + d, w)


@wp.kernel
def k_norm(u: wp.array3d(dtype=float), m: wp.array3d(dtype=float)):
    i, j, k = wp.tid()
    if m[i, j, k] > 1e-6:
        u[i, j, k] = u[i, j, k] / m[i, j, k]
    else:
        u[i, j, k] = 0.0


@wp.kernel
def k_phi(g: G, x: wp.array(dtype=wp.vec3), phi: wp.array3d(dtype=float), cnt: wp.array3d(dtype=float)):
    t = wp.tid()
    q = (x[t] - g.o) / g.dx
    i, j, k = int(q[0]), int(q[1]), int(q[2])
    if i < 1 or j < 1 or k < 1 or i > g.nx - 2 or j > g.ny - 2 or k > g.nz - 2:
        return
    wp.atomic_add(cnt, i, j, k, 1.0)
    for a in range(-1, 2):
        for b in range(-1, 2):
            for d in range(-1, 2):
                e = wp.vec3(float(i + a) + 0.5, float(j + b) + 0.5, float(k + d) + 0.5) - q
                wp.atomic_min(phi, i + a, j + b, k + d, (wp.length(e) - 0.72) * g.dx)


# ------------------------------------------------------------ 压力
@wp.kernel
def k_flag(phi: wp.array3d(dtype=float), s: wp.array3d(dtype=float), flag: wp.array(dtype=int), g: G):
    i, j, k = wp.tid()
    f = 0
    if i > 0 and j > 0 and k > 0 and i < g.nx - 1 and j < g.ny - 1 and k < g.nz - 1:
        m = wp.max(wp.max(wp.max(s[i, j, k], s[i + 1, j, k]), wp.max(s[i, j + 1, k], s[i + 1, j + 1, k])),
                   wp.max(wp.max(s[i, j, k + 1], s[i + 1, j, k + 1]), wp.max(s[i, j + 1, k + 1], s[i + 1, j + 1, k + 1])))
        if phi[i, j, k] < 0.0 and m > 0.0:
            f = 1
    flag[(i * g.ny + j) * g.nz + k] = f


@wp.kernel
def k_list(flag: wp.array(dtype=int), scan: wp.array(dtype=int), cells: wp.array(dtype=int)):
    t = wp.tid()
    if flag[t] == 1:
        cells[scan[t]] = t


@wp.kernel
def k_rows(g: G, dt: float, rest: float, kd: float, cells: wp.array(dtype=int), flag: wp.array(dtype=int), scan: wp.array(dtype=int),
           phi: wp.array3d(dtype=float), sdf: wp.array3d(dtype=float), us: wp.array3d(dtype=wp.vec3), cnt: wp.array3d(dtype=float),
           u: wp.array3d(dtype=float), v: wp.array3d(dtype=float), w: wp.array3d(dtype=float),
           Ax: wp.array3d(dtype=float), Ay: wp.array3d(dtype=float), Az: wp.array3d(dtype=float),
           diag: wp.array(dtype=float), co: wp.array2d(dtype=float), nb: wp.array2d(dtype=int), rhs: wp.array(dtype=float)):
    t = wp.tid()
    id = cells[t]
    k = id % g.nz
    j = (id // g.nz) % g.ny
    i = id // (g.nz * g.ny)
    s = sdf[i, j, k]
    pc = phi[i, j, k]
    inv = 1.0 / g.dx
    div = float(0.0)
    dg = float(0.0)
    for n in range(6):
        ax = n // 2
        sg = (n % 2) * 2 - 1
        a, b, c = i, j, k
        fi, fj, fk = i, j, k
        up = n % 2
        if ax == 0:
            a = i + sg
            fi = i + up
        elif ax == 1:
            b = j + sg
            fj = j + up
        else:
            c = k + sg
            fk = k + up
        A = float(0.0)
        uf = float(0.0)
        if ax == 0:
            uf = u[fi, fj, fk]
            A = Ax[fi, fj, fk]
        elif ax == 1:
            uf = v[fi, fj, fk]
            A = Ay[fi, fj, fk]
        else:
            uf = w[fi, fj, fk]
            A = Az[fi, fj, fk]
        usf = 0.5 * (us[i, j, k][ax] + us[a, b, c][ax])
        div += float(sg) * (A * uf + (1.0 - A) * usf) * inv
        ni = (a * g.ny + b) * g.nz + c
        co[t, n] = 0.0
        nb[t, n] = -1
        if A > 0.0:
            cf = A * dt * inv * inv
            if flag[ni] == 1:
                co[t, n] = cf
                nb[t, n] = scan[ni]
                dg += cf
            else:
                pn = phi[a, b, c]
                if pn >= 0.0:
                    th = wp.clamp(pc / (pc - pn - 1e-9), 0.15, 1.0)
                    dg += cf / th
    # 过密修正：防止体积慢慢塌掉
    vol = wp.clamp(0.62 + 0.5 * s * inv, 0.35, 1.0)
    over = cnt[i, j, k] / (rest * vol) - 1.02
    if over > 0.0:
        div -= kd * wp.min(over, 0.6) / dt
    diag[t] = dg + 0.004 * dt * inv * inv
    rhs[t] = -div
    if dg <= 0.02 * dt * inv * inv:
        rhs[t] = 0.0
        diag[t] = 1.0


@wp.kernel
def k_spmv(diag: wp.array(dtype=float), co: wp.array2d(dtype=float), nb: wp.array2d(dtype=int), p: wp.array(dtype=float), y: wp.array(dtype=float)):
    t = wp.tid()
    r = diag[t] * p[t]
    for n in range(6):
        m = nb[t, n]
        if m >= 0:
            r -= co[t, n] * p[m]
    y[t] = r


@wp.kernel
def k_cg_xr(al: wp.array(dtype=float), be: wp.array(dtype=float), p: wp.array(dtype=float), q: wp.array(dtype=float), diag: wp.array(dtype=float),
            x: wp.array(dtype=float), r: wp.array(dtype=float), z: wp.array(dtype=float)):
    t = wp.tid()
    a = al[0] / wp.max(be[0], 1e-30)
    x[t] += a * p[t]
    r[t] -= a * q[t]
    z[t] = r[t] / diag[t]


@wp.kernel
def k_cg_p(rn: wp.array(dtype=float), ro: wp.array(dtype=float), z: wp.array(dtype=float), p: wp.array(dtype=float)):
    t = wp.tid()
    p[t] = z[t] + rn[0] / wp.max(ro[0], 1e-30) * p[t]


@wp.kernel
def k_gather(cells: wp.array(dtype=int), pg: wp.array(dtype=float), x: wp.array(dtype=float)):
    t = wp.tid()
    x[t] = pg[cells[t]]


@wp.kernel
def k_scatter(cells: wp.array(dtype=int), pg: wp.array(dtype=float), x: wp.array(dtype=float)):
    t = wp.tid()
    pg[cells[t]] = x[t]


@wp.kernel
def k_grad(g: G, ax: int, dt: float, pg: wp.array(dtype=float), flag: wp.array(dtype=int), phi: wp.array3d(dtype=float),
           A: wp.array3d(dtype=float), u: wp.array3d(dtype=float), ok: wp.array3d(dtype=int)):
    i, j, k = wp.tid()
    ok[i, j, k] = 0
    if i < 1 or j < 1 or k < 1 or i > g.nx - 1 or j > g.ny - 1 or k > g.nz - 1:
        return
    a, b, c = i, j, k
    if ax == 0:
        a = i - 1
    elif ax == 1:
        b = j - 1
    else:
        c = k - 1
    if i > g.nx - 1 or j > g.ny - 1 or k > g.nz - 1:
        return
    r = (i * g.ny + j) * g.nz + k
    l = (a * g.ny + b) * g.nz + c
    fr, fl = flag[r], flag[l]
    if fr == 0 and fl == 0:
        return
    if A[i, j, k] <= 0.0:
        return
    pr = float(pg[r])
    pl = float(pg[l])
    if fr == 0:
        pr = 0.0
        pn = phi[i, j, k]
        if pn >= 0.0:
            th = wp.clamp(phi[a, b, c] / (phi[a, b, c] - pn - 1e-9), 0.15, 1.0)
            pr = pl - pl / th
    if fl == 0:
        pl = 0.0
        pn = phi[a, b, c]
        if pn >= 0.0:
            th = wp.clamp(phi[i, j, k] / (phi[i, j, k] - pn - 1e-9), 0.15, 1.0)
            pl = pr - pr / th
    u[i, j, k] -= dt * (pr - pl) / g.dx
    ok[i, j, k] = 1


@wp.kernel
def k_extrap(u: wp.array3d(dtype=float), ok: wp.array3d(dtype=int), u2: wp.array3d(dtype=float), ok2: wp.array3d(dtype=int), nx: int, ny: int, nz: int):
    i, j, k = wp.tid()
    u2[i, j, k] = u[i, j, k]
    ok2[i, j, k] = ok[i, j, k]
    if ok[i, j, k] == 1 or i < 1 or j < 1 or k < 1 or i > nx - 2 or j > ny - 2 or k > nz - 2:
        return
    s = float(0.0)
    n = float(0.0)
    if ok[i - 1, j, k] == 1:
        s += u[i - 1, j, k]; n += 1.0
    if ok[i + 1, j, k] == 1:
        s += u[i + 1, j, k]; n += 1.0
    if ok[i, j - 1, k] == 1:
        s += u[i, j - 1, k]; n += 1.0
    if ok[i, j + 1, k] == 1:
        s += u[i, j + 1, k]; n += 1.0
    if ok[i, j, k - 1] == 1:
        s += u[i, j, k - 1]; n += 1.0
    if ok[i, j, k + 1] == 1:
        s += u[i, j, k + 1]; n += 1.0
    if n > 0.0:
        u2[i, j, k] = s / n
        ok2[i, j, k] = 1


@wp.kernel
def k_visc(g: G, ax: int, a: float, u0: wp.array3d(dtype=float), m: wp.array3d(dtype=float), sdf: wp.array3d(dtype=float),
           u: wp.array3d(dtype=float), u2: wp.array3d(dtype=float)):
    """(1+a·n)u - aΣu = u0 的 Jacobi 迭代；空气侧零应力，固壁无滑移。"""
    i, j, k = wp.tid()
    u2[i, j, k] = u[i, j, k]
    if i < 1 or j < 1 or k < 1 or i > g.nx - 2 or j > g.ny - 2 or k > g.nz - 2 or m[i, j, k] < 1e-6:
        return
    s = float(0.0)
    n = float(0.0)
    for q in range(6):
        sg = (q % 2) * 2 - 1
        x, y, z = i, j, k
        if q // 2 == 0:
            x = i + sg
        elif q // 2 == 1:
            y = j + sg
        else:
            z = k + sg
        if sdf[x, y, z] < 0.0:
            n += 1.0
        elif m[x, y, z] > 1e-6:
            s += u[x, y, z]
            n += 1.0
    u2[i, j, k] = (u0[i, j, k] + a * s) / (1.0 + a * n)


@wp.kernel
def k_g2p(g: G, dt: float, damp: float, drag: float, u: wp.array3d(dtype=float), v: wp.array3d(dtype=float), w: wp.array3d(dtype=float), sdf: wp.array3d(dtype=float),
          us: wp.array3d(dtype=wp.vec3), cnt: wp.array3d(dtype=float), seed: int, x: wp.array(dtype=wp.vec3), vel: wp.array(dtype=wp.vec3), C: wp.array(dtype=wp.mat33)):
    t = wp.tid()
    q = (x[t] - g.o) / g.dx
    if q[0] < 2.0 or q[1] < 2.0 or q[2] < 0.0 or q[0] > float(g.nx) - 3.0 or q[1] > float(g.ny) - 3.0:
        x[t] = wp.vec3(0.0, 0.0, -50.0)
        vel[t] = wp.vec3()
        return
    if q[2] > float(g.nz) - 3.0:
        vel[t] = vel[t] - wp.vec3(0.0, 0.0, dt * 981.0)
        x[t] = x[t] + dt * vel[t]
        return
    vn = wp.vec3()
    r0, r1, r2 = wp.vec3(), wp.vec3(), wp.vec3()
    for ax in range(3):
        p = q - axis_off(ax)
        i, j, k = int(p[0]), int(p[1]), int(p[2])
        f = wp.vec3(p[0] - float(i), p[1] - float(j), p[2] - float(k))
        val = float(0.0)
        gr = wp.vec3()
        for a in range(2):
            for b in range(2):
                for d in range(2):
                    wa = 1.0 - f[0] if a == 0 else f[0]
                    wb = 1.0 - f[1] if b == 0 else f[1]
                    wd = 1.0 - f[2] if d == 0 else f[2]
                    s = float(0.0)
                    if ax == 0:
                        s = u[i + a, j + b, k + d]
                    elif ax == 1:
                        s = v[i + a, j + b, k + d]
                    else:
                        s = w[i + a, j + b, k + d]
                    val += wa * wb * wd * s
                    gr += s * wp.vec3((float(a) * 2.0 - 1.0) * wb * wd, wa * (float(b) * 2.0 - 1.0) * wd, wa * wb * (float(d) * 2.0 - 1.0))
        gr = gr / g.dx * damp
        if ax == 0:
            vn = wp.vec3(val, vn[1], vn[2])
            r0 = gr
        elif ax == 1:
            vn = wp.vec3(vn[0], val, vn[2])
            r1 = gr
        else:
            vn = wp.vec3(vn[0], vn[1], val)
            r2 = gr
    # RK2 平流
    pm = q + 0.5 * dt * vn / g.dx
    v2 = wp.vec3(samp(u, pm - axis_off(0), g.nx + 1, g.ny + 1, g.nz + 1),
                 samp(v, pm - axis_off(1), g.nx + 1, g.ny + 1, g.nz + 1),
                 samp(w, pm - axis_off(2), g.nx + 1, g.ny + 1, g.nz + 1))
    if pm[2] > float(g.nz) - 3.0:
        v2 = vn
    xn = x[t] + dt * v2
    # 过密处把粒子沿密度梯度推开
    ci, cj, ck = int(q[0]), int(q[1]), int(q[2])
    nc = cnt[ci, cj, ck]
    if nc > 22.0:
        gd = wp.vec3(wp.min(cnt[ci + 1, cj, ck], 80.0) - wp.min(cnt[ci - 1, cj, ck], 80.0),
                     wp.min(cnt[ci, cj + 1, ck], 80.0) - wp.min(cnt[ci, cj - 1, ck], 80.0),
                     wp.min(cnt[ci, cj, ck + 1], 80.0) - wp.min(cnt[ci, cj, ck - 1], 80.0))
        rs = wp.rand_init(seed, t)
        jit = wp.vec3(wp.randf(rs) - 0.5, wp.randf(rs) - 0.5, wp.randf(rs) - 0.5)
        amt = wp.min((nc - 22.0) / 22.0, 1.0)
        xn = xn + g.dx * amt * (0.5 * jit - 0.10 * wp.normalize(gd))
    qc = (xn - g.o) / g.dx - wp.vec3(0.5, 0.5, 0.5)
    s = samp(sdf, qc, g.nx, g.ny, g.nz)
    if s < 1.5 * g.dx:
        n = wp.vec3(samp(sdf, qc + wp.vec3(0.5, 0.0, 0.0), g.nx, g.ny, g.nz) - samp(sdf, qc - wp.vec3(0.5, 0.0, 0.0), g.nx, g.ny, g.nz),
                    samp(sdf, qc + wp.vec3(0.0, 0.5, 0.0), g.nx, g.ny, g.nz) - samp(sdf, qc - wp.vec3(0.0, 0.5, 0.0), g.nx, g.ny, g.nz),
                    samp(sdf, qc + wp.vec3(0.0, 0.0, 0.5), g.nx, g.ny, g.nz) - samp(sdf, qc - wp.vec3(0.0, 0.0, 0.5), g.nx, g.ny, g.nz))
        n = wp.normalize(n)
        ii = wp.clamp(int(qc[0] + 0.5), 0, g.nx - 1)
        jj = wp.clamp(int(qc[1] + 0.5), 0, g.ny - 1)
        kk = wp.clamp(int(qc[2] + 0.5), 0, g.nz - 1)
        uw = us[ii, jj, kk]
        if s < 0.12 * g.dx:
            xn = xn + n * (0.12 * g.dx - s)
            vr = wp.dot(vn - uw, n)
            if vr < 0.0:
                vn = vn - n * vr
        # 贴壁拖拽（附着水膜）
        vn = uw + (vn - uw) * wp.exp(-drag * dt)
    if xn[2] < 12.4:
        # 冰块把粒子挤向杯壁时，最后再按解析杯壁夹回来；越过杯口落到杯外的才删除
        rr = wp.sqrt(xn[0] * xn[0] + xn[1] * xn[1])
        rw = 3.02 + (4.62 - 3.02) / 12.4 * wp.max(xn[2], 0.42) - 0.075 - 0.08 * g.dx
        if rr > rw + 0.6:
            xn = wp.vec3(0.0, 0.0, -50.0)
        else:
            if rr > rw:
                xn = wp.vec3(xn[0] * rw / rr, xn[1] * rw / rr, xn[2])
            xn = wp.vec3(xn[0], xn[1], wp.max(xn[2], 0.42 + 0.08 * g.dx))
    x[t] = xn
    vel[t] = vn
    C[t] = wp.matrix_from_rows(r0, r1, r2)


# ------------------------------------------------------------ 浓度扩散（网格往返）
@wp.kernel
def k_c2g(g: G, x: wp.array(dtype=wp.vec3), c: wp.array(dtype=float), s: wp.array3d(dtype=float), m: wp.array3d(dtype=float)):
    t = wp.tid()
    q = (x[t] - g.o) / g.dx - wp.vec3(0.5, 0.5, 0.5)
    i, j, k = int(wp.floor(q[0])), int(wp.floor(q[1])), int(wp.floor(q[2]))
    if i < 0 or j < 0 or k < 0 or i > g.nx - 2 or j > g.ny - 2 or k > g.nz - 2:
        return
    f = wp.vec3(q[0] - float(i), q[1] - float(j), q[2] - float(k))
    for a in range(2):
        for b in range(2):
            for d in range(2):
                w = (1.0 - f[0] if a == 0 else f[0]) * (1.0 - f[1] if b == 0 else f[1]) * (1.0 - f[2] if d == 0 else f[2])
                wp.atomic_add(s, i + a, j + b, k + d, w * c[t])
                wp.atomic_add(m, i + a, j + b, k + d, w)


@wp.kernel
def k_g2c(g: G, rate: float, x: wp.array(dtype=wp.vec3), c: wp.array(dtype=float), s: wp.array3d(dtype=float)):
    t = wp.tid()
    q = (x[t] - g.o) / g.dx - wp.vec3(0.5, 0.5, 0.5)
    if q[2] < 0.0 or q[2] > float(g.nz) - 2.0:
        return
    c[t] = wp.lerp(c[t], samp(s, q, g.nx, g.ny, g.nz), rate)


# ------------------------------------------------------------ 成网
@wp.kernel
def k_mesh_splat(g: G, R: float, x: wp.array(dtype=wp.vec3), c: wp.array(dtype=float), W: wp.array3d(dtype=float), X: wp.array3d(dtype=wp.vec3), S: wp.array3d(dtype=float)):
    t = wp.tid()
    q = (x[t] - g.o) / g.dx - wp.vec3(0.5, 0.5, 0.5)
    i, j, k = int(wp.floor(q[0])), int(wp.floor(q[1])), int(wp.floor(q[2]))
    n = int(wp.ceil(R))
    if i < n or j < n or k < n or i > g.nx - n - 2 or j > g.ny - n - 2 or k > g.nz - n - 2:
        return
    for a in range(1 - n, n + 1):
        for b in range(1 - n, n + 1):
            for d in range(1 - n, n + 1):
                e = wp.vec3(float(i + a), float(j + b), float(k + d)) - q
                r2 = wp.length_sq(e) / (R * R)
                if r2 < 1.0:
                    w = (1.0 - r2) * (1.0 - r2) * (1.0 - r2)
                    wp.atomic_add(W, i + a, j + b, k + d, w)
                    wp.atomic_add(X, i + a, j + b, k + d, -w * e)
                    wp.atomic_add(S, i + a, j + b, k + d, w * c[t])


@wp.kernel
def k_mesh_phi(g: G, r: float, lv: float, gap: float, W: wp.array3d(dtype=float), X: wp.array3d(dtype=wp.vec3), S: wp.array3d(dtype=float), sdf: wp.array3d(dtype=float),
               phi: wp.array3d(dtype=float), ok: wp.array3d(dtype=int), cg: wp.array3d(dtype=float), okc: wp.array3d(dtype=int)):
    i, j, k = wp.tid()
    w = W[i, j, k]
    ok[i, j, k] = 1 if sdf[i, j, k] > 0.35 * g.dx else 0
    # 液面以下、粒子挤不进去的窄缝（冰贴着壁）按有液体处理，留给外插填满
    if w < 0.25 and sdf[i, j, k] < gap * g.dx and g.o[2] + (float(k) + 0.5) * g.dx < lv:
        ok[i, j, k] = 0
    if w > 1e-4:
        phi[i, j, k] = (wp.length(X[i, j, k] / w) - r) * g.dx
        cg[i, j, k] = S[i, j, k] / w
        okc[i, j, k] = 1
    else:
        phi[i, j, k] = 2.0 * g.dx
        cg[i, j, k] = 0.0
        okc[i, j, k] = 0


@wp.kernel
def k_smooth(f: wp.array3d(dtype=float), ok: wp.array3d(dtype=int), amt: float, o: wp.array3d(dtype=float), nx: int, ny: int, nz: int):
    i, j, k = wp.tid()
    o[i, j, k] = f[i, j, k]
    if ok[i, j, k] == 0 or i < 1 or j < 1 or k < 1 or i > nx - 2 or j > ny - 2 or k > nz - 2:
        return
    s = float(0.0)
    n = float(0.0)
    for q in range(6):
        sg = (q % 2) * 2 - 1
        x, y, z = i, j, k
        if q // 2 == 0:
            x = i + sg
        elif q // 2 == 1:
            y = j + sg
        else:
            z = k + sg
        if ok[x, y, z] == 1:
            s += f[x, y, z]
            n += 1.0
    if n > 0.0:
        o[i, j, k] = wp.lerp(f[i, j, k], s / n, amt)


@wp.kernel
def k_carve(g: G, ice: Ice, phi: wp.array3d(dtype=float), o: wp.array3d(dtype=float)):
    """与杯壁、冰块相交：液体略微嵌进玻璃 / 冰，消除缝隙。"""
    i, j, k = wp.tid()
    x = g.o + g.dx * wp.vec3(float(i) + 0.5, float(j) + 0.5, float(k) + 0.5)
    d = cup_sdf(x)
    s = wp.max(phi[i, j, k], -(d + 0.022))
    di = ice_sdf(x, ice)
    s = wp.max(s, -(di[0] + 0.03))
    if x[2] > 12.4 and x[0] * x[0] + x[1] * x[1] > 20.0:
        s = wp.max(s, 0.5 * g.dx)
    o[i, j, k] = s


class Fluid:
    def __init__(self, dx=0.1, top=20.0, beta=0.05, visc=0.0, drag=3.0, kd=0.35, cap=6_000_000):
        self.dx = dx
        g = G()
        nx = int(np.ceil(9.8 / dx)) + 4
        g.nx, g.ny, g.nz = nx, nx, int(np.ceil(top / dx))
        g.o = wp.vec3(-nx * dx / 2, -nx * dx / 2, 0.0)
        g.dx = dx
        self.g = g
        self.beta, self.visc, self.drag, self.kd = beta, visc, drag, kd
        d = (g.nx, g.ny, g.nz)
        self.d = d
        N = int(np.prod(d))
        f = lambda s=d, t=float: wp.zeros(s, dtype=t)
        self.fd = [(d[0] + 1, d[1] + 1, d[2] + 1)] * 3
        self.u = [f(s) for s in self.fd]
        self.u2 = [f(s) for s in self.fd]
        self.u0 = [f(s) for s in self.fd]
        self.m = [f(s) for s in self.fd]
        self.ok = [f(s, int) for s in self.fd]
        self.ok2 = [f(s, int) for s in self.fd]
        self.phi, self.cnt, self.sdf = f(), f(), f()
        self.sdn = f(self.fd[0])
        self.A = [f(q) for q in self.fd]
        self.us = f(d, wp.vec3)
        self.flag, self.scan, self.cells = f(N, int), f(N, int), f(N, int)
        self.pg = f(N)
        M = N // 2
        self.M = M
        self.diag, self.rhs, self.xx, self.r, self.z, self.pp, self.q = [f(M) for _ in range(7)]
        self.co, self.nb = f((M, 6)), f((M, 6), int)
        self.a, self.b, self.c1 = f(1), f(1), f(1)
        self.cap = cap
        self.n = 0
        self.x, self.v = wp.zeros(cap, dtype=wp.vec3), wp.zeros(cap, dtype=wp.vec3)
        self.C, self.c = wp.zeros(cap, dtype=wp.mat33), wp.zeros(cap, dtype=float)
        self.id = wp.zeros(cap, dtype=int)
        self.next_id = 0
        self.t1, self.t2, self.t3, self.t4 = f(), f(), f(), f()
        self.tX = f(d, wp.vec3)
        self.i1, self.i2 = f(d, int), f(d, int)
        self.ice = Ice()
        self.ice.n = 0
        for k, t in (("p", wp.vec3), ("q", wp.quat), ("v", wp.vec3), ("w", wp.vec3), ("h", wp.vec3)):
            setattr(self.ice, k, wp.zeros(NICE, dtype=t))
        self.rng = np.random.default_rng(1)
        self.mc = None
        self.iters = 0
        self.tick = 0

    def set_ice(self, p, q, v, w, h):
        n = len(p)
        self.ice.n = n
        if n:
            for k, a, t in (("p", p, wp.vec3), ("q", q, wp.quat), ("v", v, wp.vec3), ("w", w, wp.vec3), ("h", h, wp.vec3)):
                wp.copy(getattr(self.ice, k), wp.array(np.asarray(a, np.float32), dtype=t), count=n)

    def add(self, x, v, c):
        n = min(len(x), self.cap - self.n)
        if n <= 0:
            return
        s = self.n
        wp.copy(self.x, wp.array(np.asarray(x[:n], np.float32), dtype=wp.vec3), dest_offset=s, count=n)
        wp.copy(self.v, wp.array(np.asarray(v[:n], np.float32), dtype=wp.vec3), dest_offset=s, count=n)
        wp.copy(self.c, wp.array(np.broadcast_to(np.asarray(c, np.float32), (n,)).copy()), dest_offset=s, count=n)
        wp.copy(self.id, wp.array(np.arange(self.next_id, self.next_id + n, dtype=np.int32)), dest_offset=s, count=n)
        self.next_id += n
        self.n += n

    def pour(self, dt, center, radius, vz, c, wob=0.0, t=0.0, rough=0.10):
        """从高处的断面注入；断面轮廓随时间起伏，液流才有真实的筋和扭动。"""
        h = vz * dt
        cnt = np.pi * radius ** 2 * h * 8 / self.dx ** 3
        n = int(cnt) + (self.rng.random() < cnt % 1)
        a = self.rng.random(n) * 2 * np.pi
        shape = 1 + rough * (np.sin(2 * a + 9.1 * t) + 0.7 * np.sin(3 * a - 14.3 * t + 1) + 0.5 * np.sin(23.7 * t) + 0.4 * np.sin(5 * a + 31 * t))
        r = radius * np.sqrt(self.rng.random(n)) * shape
        x = np.stack([center[0] + r * np.cos(a), center[1] + r * np.sin(a), center[2] - self.rng.random(n) * h], 1)
        v = np.zeros((n, 3))
        v[:, 2] = -vz
        v[:, 0] = center[3] + 3.0 * np.sin(17 * t) + 1.8 * np.sin(41 * t + 2)
        v[:, 1] = center[4] + 3.0 * np.cos(19 * t + 1) + 1.8 * np.sin(37 * t)
        v += self.rng.normal(0, wob, v.shape)
        self.add(x, v, c)

    def compact(self):
        """清掉飞出去的粒子。"""
        x = self.x.numpy()[:self.n]
        k = x[:, 2] > -10
        if k.all():
            return
        n = int(k.sum())
        for name, t in (("x", wp.vec3), ("v", wp.vec3), ("C", wp.mat33), ("c", float), ("id", int)):
            arr = getattr(self, name)
            wp.copy(arr, wp.array(arr.numpy()[:self.n][k], dtype=t), count=n)
        self.n = n

    def tracers(self, every):
        """固定的一小撮粒子：香草籽、巧克力碎随液体走。"""
        i = self.id.numpy()[:self.n]
        k = i % every == 7
        return self.x.numpy()[:self.n][k], i[k]

    def dot(self, a, b, n, out):
        wp.utils.array_inner(a, b, out=out, count=n)

    def step(self, dt, maxit=160, tol=2e-3):
        g, d = self.g, self.d
        wp.launch(k_solid, d, [g, self.ice, self.sdf, self.us])
        if self.n == 0:
            return
        wp.launch(k_node, self.fd[0], [g, self.ice, self.sdn])
        for ax in range(3):
            wp.launch(k_face, self.fd[ax], [ax, self.sdn, self.A[ax]])
        for ax in range(3):
            self.u[ax].zero_(); self.m[ax].zero_()
            wp.launch(k_p2g, self.n, [g, ax, dt, 981.0, self.beta, self.x, self.v, self.C, self.c, self.u[ax], self.m[ax]])
            wp.launch(k_norm, self.fd[ax], [self.u[ax], self.m[ax]])
        if self.visc > 0:
            al = self.visc * dt / self.dx ** 2
            for ax in range(3):
                wp.copy(self.u0[ax], self.u[ax])
                for _ in range(24):
                    wp.launch(k_visc, d, [g, ax, al, self.u0[ax], self.m[ax], self.sdf, self.u[ax], self.u2[ax]])
                    self.u[ax], self.u2[ax] = self.u2[ax], self.u[ax]
        self.phi.fill_(3 * self.dx); self.cnt.zero_()
        wp.launch(k_phi, self.n, [g, self.x, self.phi, self.cnt])
        self.t1.zero_(); self.t2.zero_()
        wp.launch(k_c2g, self.n, [g, self.x, self.c, self.t1, self.t2])      # t2 = 平滑密度
        wp.launch(k_flag, d, [self.phi, self.sdn, self.flag, g])
        wp.utils.array_scan(self.flag, self.scan, inclusive=False)
        wp.launch(k_list, self.flag.shape[0], [self.flag, self.scan, self.cells])
        nz = self.flag.shape[0]
        n = int(self.scan[nz - 1:nz].numpy()[0]) + int(self.flag[nz - 1:nz].numpy()[0])
        n = min(n, self.M)
        if n:
            wp.launch(k_rows, n, [g, dt, 8.0, self.kd, self.cells, self.flag, self.scan, self.phi, self.sdf, self.us, self.t2, *self.u, *self.A, self.diag, self.co, self.nb, self.rhs])
            self.solve(n, maxit, tol)
        for ax in range(3):
            wp.launch(k_grad, d, [g, ax, dt, self.pg, self.flag, self.phi, self.A[ax], self.u[ax], self.ok[ax]])
            for _ in range(4):
                wp.launch(k_extrap, self.fd[ax], [self.u[ax], self.ok[ax], self.u2[ax], self.ok2[ax], *self.fd[ax]])
                self.u[ax], self.u2[ax] = self.u2[ax], self.u[ax]
                self.ok[ax], self.ok2[ax] = self.ok2[ax], self.ok[ax]
        wp.launch(k_g2p, self.n, [g, dt, 0.97, self.drag, *self.u, self.sdf, self.us, self.cnt, self.tick, self.x, self.v, self.C])
        self.tick += 1

    def solve(self, n, maxit, tol):
        x, r, z, p, q = self.xx, self.r, self.z, self.pp, self.q
        wp.launch(k_gather, n, [self.cells, self.pg, x])
        wp.launch(k_spmv, n, [self.diag, self.co, self.nb, x, q])
        wp.launch(k_init, n, [self.rhs, q, self.diag, r, z, p])
        self.dot(self.rhs, self.rhs, n, self.c1)
        b2 = float(self.c1.numpy()[0]) + 1e-20
        self.dot(r, z, n, self.a)
        it = 0
        while it < maxit:
            for _ in range(10):
                wp.launch(k_spmv, n, [self.diag, self.co, self.nb, p, q])
                self.dot(p, q, n, self.b)
                wp.launch(k_cg_xr, n, [self.a, self.b, p, q, self.diag, x, r, z])
                self.dot(r, z, n, self.c1)
                wp.launch(k_cg_p, n, [self.c1, self.a, z, p])
                self.a, self.c1 = self.c1, self.a
                it += 1
            self.dot(r, r, n, self.b)
            if float(self.b.numpy()[0]) < tol * tol * b2:
                break
        self.iters = it
        self.pg.zero_()
        wp.launch(k_scatter, n, [self.cells, self.pg, x])

    def diffuse(self, rate):
        self.t1.zero_(); self.t2.zero_()
        wp.launch(k_c2g, self.n, [self.g, self.x, self.c, self.t1, self.t2])
        wp.launch(k_norm, self.d, [self.t1, self.t2])
        wp.launch(k_g2c, self.n, [self.g, rate, self.x, self.c, self.t1])

    def mesh(self, lv=0.0, gap=1.6, R=2.6, r=0.95, smooth=2):
        """返回 (顶点, 三角形, 顶点浓度)。"""
        if self.n == 0:
            return None
        g, d = self.g, self.d
        wp.launch(k_solid, d, [g, self.ice, self.sdf, self.us])
        W, X, S, phi, cg = self.t1, self.tX, self.t2, self.t3, self.t4
        W.zero_(); X.zero_(); S.zero_()
        wp.launch(k_mesh_splat, self.n, [g, R, self.x, self.c, W, X, S])
        wp.launch(k_mesh_phi, d, [g, r, lv, gap, W, X, S, self.sdf, phi, self.i1, cg, self.i2])
        for _ in range(smooth):
            wp.launch(k_smooth, d, [phi, self.i1, 0.6, W, *d])
            phi, W = W, phi
        ok, ok2 = self.i1, wp.zeros(d, dtype=int)
        for _ in range(9):          # 液面延伸进壁内，保证与杯壁严丝合缝
            wp.launch(k_extrap, d, [phi, ok, W, ok2, *d])
            phi, W = W, phi
            ok, ok2 = ok2, ok
        okc, okc2 = self.i2, wp.zeros(d, dtype=int)
        for _ in range(4):
            wp.launch(k_extrap, d, [cg, okc, W, okc2, *d])
            cg, W = W, cg
            okc, okc2 = okc2, okc
        for _ in range(2):
            wp.launch(k_smooth, d, [phi, ok, 0.6, W, *d]); phi, W = W, phi
        for _ in range(2):
            wp.launch(k_smooth, d, [cg, okc, 0.5, W, *d]); cg, W = W, cg
        wp.launch(k_carve, d, [g, self.ice, phi, W])
        if self.mc is None:
            self.mc = wp.MarchingCubes(*d, max_verts=0, max_tris=0) if False else wp.MarchingCubes(*d)
        self.mc.surface(W, 0.0)
        v = self.mc.verts.numpy()
        f = self.mc.indices.numpy().reshape(-1, 3)
        self.t1, self.t3, self.t4 = phi, W, cg
        if len(v) == 0:
            return None
        cv = wp.zeros(len(v), dtype=float)
        wp.launch(k_vc, len(v), [self.mc.verts, cg, *d, cv])
        v = v * self.dx + np.array([g.o[0], g.o[1], g.o[2]]) + 0.5 * self.dx
        # 贴壁顶点投回解析曲面，消掉网格台阶
        rr = np.hypot(v[:, 0], v[:, 1])
        ri = r_in(v[:, 2]) + 0.022
        k = (np.abs(rr - ri) < 0.35 * self.dx) & (v[:, 2] > FLOOR + FILLET) & (v[:, 2] < H - 0.1)
        v[k, :2] *= (ri[k] / rr[k])[:, None]
        return v.astype(np.float32), f.astype(np.int32), cv.numpy()


@wp.kernel
def k_init(b: wp.array(dtype=float), q: wp.array(dtype=float), diag: wp.array(dtype=float), r: wp.array(dtype=float), z: wp.array(dtype=float), p: wp.array(dtype=float)):
    t = wp.tid()
    r[t] = b[t] - q[t]
    z[t] = r[t] / diag[t]
    p[t] = z[t]


@wp.kernel
def k_vc(v: wp.array(dtype=wp.vec3), c: wp.array3d(dtype=float), nx: int, ny: int, nz: int, o: wp.array(dtype=float)):
    t = wp.tid()
    o[t] = samp(c, v[t], nx, ny, nz)
