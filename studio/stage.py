"""布景：台面、墙、窗光、相机、杯子、盖子与全部材质。"""
import math
import os
import bpy
import numpy as np
from mathutils import Vector
from common import *


# ---------------------------------------------------------------- 小工具
def reset(w, h, samples):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    import addon_utils
    addon_utils.enable("cycles")
    p = bpy.context.preferences.addons["cycles"].preferences
    p.compute_device_type = "OPTIX"
    p.get_devices()
    for d in p.devices:
        d.use = d.type == "OPTIX"
    s = bpy.context.scene
    s.render.engine = "CYCLES"
    c = s.cycles
    c.device = "GPU"
    c.samples = samples
    c.use_adaptive_sampling = True
    c.adaptive_threshold = 0.012
    c.use_denoising = True
    c.denoiser = "OPENIMAGEDENOISE"
    c.denoising_use_gpu = True
    c.max_bounces = 18
    c.transmission_bounces = 16
    c.transparent_max_bounces = 24
    c.glossy_bounces = 8
    c.diffuse_bounces = 4
    c.caustics_reflective = False
    c.caustics_refractive = False
    c.sample_clamp_indirect = 6
    c.blur_glossy = 0.4
    s.render.use_persistent_data = True
    s.render.resolution_x, s.render.resolution_y = w, h
    s.render.fps = FPS
    s.view_settings.view_transform = "AgX"
    s.view_settings.look = "AgX - Medium High Contrast"
    s.view_settings.exposure = 0.0
    return s


class NT:
    """精简的节点搭建器。"""

    def __init__(self, name):
        self.mat = bpy.data.materials.new(name)
        self.mat.use_nodes = True
        self.t = self.mat.node_tree
        self.t.nodes.clear()
        self.out = self.t.nodes.new("ShaderNodeOutputMaterial")

    def n(self, kind, _props=None, **inputs):
        nd = self.t.nodes.new("ShaderNode" + kind)
        for k, v in (_props or {}).items():
            setattr(nd, k, v)
        for k, v in inputs.items():
            self.set(nd, k.replace("_", " "), v)
        return nd

    def set(self, nd, key, v):
        sock = nd.inputs[int(key[1:])] if key[0] == "i" and key[1:].isdigit() else nd.inputs[key]
        if isinstance(v, bpy.types.Node):
            v = v.outputs[0]
        if isinstance(v, bpy.types.NodeSocket):
            self.t.links.new(v, sock)
        else:
            sock.default_value = v

    def math(self, op, a, b=0.0, c=0.0, clamp=False):
        return self.n("Math", dict(operation=op, use_clamp=clamp), i0=a, i1=b, i2=c)

    def ramp(self, fac, stops, interp="LINEAR"):
        nd = self.n("ValToRGB", i0=fac)
        cr = nd.color_ramp
        cr.interpolation = interp
        while len(cr.elements) < len(stops):
            cr.elements.new(0.5)
        for e, (pos, col) in zip(cr.elements, stops):
            e.position = pos
            e.color = (*col, 1) if len(col) == 3 else col
        return nd

    def surface(self, sh):
        self.t.links.new(sh.outputs[0], self.out.inputs["Surface"])
        return self.mat


def srgb(h):
    """'#rrggbb' -> 线性 RGB"""
    v = [int(h[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    return tuple(x / 12.92 if x <= 0.04045 else ((x + 0.055) / 1.055) ** 2.4 for x in v)


def mesh_obj(name, verts, faces, mat=None, smooth=True):
    me = bpy.data.meshes.new(name)
    me.from_pydata([tuple(v) for v in verts], [], [tuple(f) for f in faces])
    me.update()
    ob = bpy.data.objects.new(name, me)
    bpy.context.scene.collection.objects.link(ob)
    if mat:
        me.materials.append(mat)
    if smooth:
        me.shade_smooth()
    return ob


def fast_mesh(name, v, f, mat=None, smooth=True):
    """numpy 三角网格快速入场。"""
    me = bpy.data.meshes.new(name)
    me.vertices.add(len(v))
    me.vertices.foreach_set("co", np.asarray(v, np.float32).ravel())
    me.loops.add(len(f) * 3)
    me.loops.foreach_set("vertex_index", np.asarray(f, np.int32).ravel())
    me.polygons.add(len(f))
    me.polygons.foreach_set("loop_start", np.arange(0, len(f) * 3, 3, dtype=np.int32))
    me.polygons.foreach_set("use_smooth", np.full(len(f), smooth))
    me.update(calc_edges=True)
    ob = bpy.data.objects.new(name, me)
    bpy.context.scene.collection.objects.link(ob)
    if mat:
        me.materials.append(mat)
    return ob


def lathe(name, prof, mat, seg=192, closed=True):
    """旋转成型；prof = [(r, z)...]，closed 时首尾相接成实体。"""
    prof = np.asarray(prof, float)
    a = np.linspace(0, 2 * np.pi, seg, endpoint=False)
    n = len(prof)
    v = np.stack([np.outer(prof[:, 0], np.cos(a)), np.outer(prof[:, 0], np.sin(a)),
                  np.repeat(prof[:, 1][:, None], seg, 1)], -1).reshape(-1, 3)
    f = []
    for i in range(n if closed else n - 1):
        j = (i + 1) % n
        for k in range(seg):
            l = (k + 1) % seg
            f.append((i * seg + k, i * seg + l, j * seg + l, j * seg + k))
    ob = mesh_obj(name, v, f, mat)
    import bmesh
    bm = bmesh.new()
    bm.from_mesh(ob.data)
    bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=1e-5)
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    for fc in bm.faces:
        fc.smooth = True
    bm.to_mesh(ob.data)
    bm.free()
    return ob


def round_profile(pts, rad, steps=6):
    """把折线剖面的每个角倒圆。rad 可为逐点列表。"""
    pts = [np.array(p, float) for p in pts]
    n = len(pts)
    out = []
    for i, p in enumerate(pts):
        r = rad[i] if isinstance(rad, (list, tuple)) else rad
        if r <= 0:
            out.append(p)
            continue
        a, b = pts[(i - 1) % n] - p, pts[(i + 1) % n] - p
        la, lb = np.linalg.norm(a), np.linalg.norm(b)
        d = min(r, la * 0.45, lb * 0.45)
        s, e = p + a / la * d, p + b / lb * d
        for t in np.linspace(0, 1, steps):
            out.append((1 - t) ** 2 * s + 2 * t * (1 - t) * p + t * t * e)
    return out


# ---------------------------------------------------------------- 材质
def mat_clear(name, tint=(1, 1, 1), ior=1.49, rough=0.0, bump=0.0, bump_scale=1.2, shadow=(0.93, 0.93, 0.93)):
    """透明材质；阴影光线直接穿过，避免 Cycles 里玻璃投死黑影。"""
    m = NT(name)
    g = m.n("BsdfGlass", Color=(*tint, 1), Roughness=rough, IOR=ior)
    if bump:
        co = m.n("TexCoord")
        no = m.n("TexNoise", Vector=co.outputs["Object"], Scale=bump_scale, Detail=2.0)
        m.set(g, "Normal", m.n("Bump", Height=no, Strength=bump, Distance=0.05))
    tr = m.n("BsdfTransparent", Color=(*shadow, 1))
    lp = m.n("LightPath")
    # 漫反射光线同样放行，否则杯内液体收不到环境光、发灰
    k = m.math("MAXIMUM", lp.outputs["Is Shadow Ray"], lp.outputs["Is Diffuse Ray"])
    return m.surface(m.n("MixShader", i0=k, i1=g, i2=tr))


def mat_stone():
    """洞石台面：横向层理 + 小孔 + 半哑光。"""
    m = NT("stone")
    co = m.n("TexCoord").outputs["Object"]
    mp = m.n("Mapping", Vector=co, Rotation=(0, 0, 0.22), Scale=(0.05, 0.42, 0.42))
    wob = m.n("TexNoise", Vector=co, Scale=0.09, Detail=3.0)
    add = m.n("VectorMath", dict(operation="MULTIPLY_ADD"), i0=wob.outputs["Color"], i1=(0.5, 1.6, 0), i2=mp)
    band = m.n("TexNoise", Vector=add, Scale=1.5, Detail=9.0, Roughness=0.62)
    fine = m.n("TexNoise", Vector=co, Scale=3.2, Detail=8.0, Roughness=0.7)
    col = m.ramp(band, [(0.28, srgb("#b79c79")), (0.44, srgb("#d3bd9d")), (0.56, srgb("#e2d2b8")), (0.74, srgb("#ecdfca"))])
    mot = m.ramp(fine, [(0.3, (0.8, 0.77, 0.73)), (0.65, (1, 1, 1))])
    mix = m.n("Mix", dict(data_type="RGBA", blend_type="MULTIPLY"))
    mix.inputs[0].default_value = 0.6
    m.t.links.new(col.outputs[0], mix.inputs[6])
    m.t.links.new(mot.outputs[0], mix.inputs[7])
    # 孔洞：沿层理拉长
    pm = m.n("Mapping", Vector=co, Rotation=(0, 0, 0.22), Scale=(0.9, 2.6, 2.6))
    pit = m.n("TexNoise", Vector=pm, Scale=1.6, Detail=6.0, Roughness=0.65)
    pit_m = m.ramp(pit, [(0.30, (0, 0, 0)), (0.37, (1, 1, 1))])
    dark = m.n("Mix", dict(data_type="RGBA", blend_type="MULTIPLY"))
    dark.inputs[0].default_value = 1
    m.t.links.new(mix.outputs[2], dark.inputs[6])
    m.t.links.new(m.ramp(pit_m, [(0, (0.55, 0.46, 0.36)), (1, (1, 1, 1))]).outputs[0], dark.inputs[7])
    b1 = m.n("Bump", Height=pit_m, Strength=0.5, Distance=0.08)
    b2 = m.n("Bump", Height=fine, Strength=0.08, Distance=0.03, Normal=b1)
    ro = m.n("MapRange", Value=fine, To_Min=0.26, To_Max=0.42)
    return m.surface(m.n("BsdfPrincipled", Base_Color=dark.outputs[2], Roughness=ro, Normal=b2, IOR=1.5))


def mat_wall():
    """手抹灰泥墙。"""
    m = NT("wall")
    co = m.n("TexCoord").outputs["Object"]
    a = m.n("TexNoise", Vector=co, Scale=0.10, Detail=8.0, Roughness=0.6, Distortion=0.8)
    b = m.n("TexNoise", Vector=co, Scale=0.9, Detail=8.0, Roughness=0.65)
    col = m.ramp(a, [(0.3, srgb("#cbb596")), (0.7, srgb("#dfceb4"))])
    b1 = m.n("Bump", Height=a, Strength=0.6, Distance=0.8)
    b2 = m.n("Bump", Height=b, Strength=0.35, Distance=0.12, Normal=b1)
    return m.surface(m.n("BsdfPrincipled", Base_Color=col, Roughness=0.85, Normal=b2))


# ---------------------------------------------------------------- 杯与盖
def cup_profile():
    """外底内凹 → 外壁 → 杯口卷边 → 内壁 → 内底，闭合剖面。"""
    p = [(0, 0.30), (R0 - 0.62, 0.30), (R0 - 0.50, 0.0), (R0 - 0.10, 0.0)]
    rad = [0, 0.12, 0.06, 0.06]
    p.append((r_out(0.22), 0.22)); rad.append(0.12)
    # 杯身中上部一道叠杯台阶
    for z, dr in ((10.55, 0), (10.68, 0.045), (H - 0.12, 0.045)):
        p.append((r_out(z) + dr, z)); rad.append(0.08)
    out = [tuple(q) for q in round_profile(p, rad)][5:]
    out = [(0, 0.30)] + out
    # 卷边：一段圆环截面
    rr = 0.155
    cx, cz = float(r_out(H)) + 0.12, H
    for a in np.linspace(-125, 175, 22):
        t = math.radians(a)
        out.append((cx + rr * math.cos(t), cz + rr * math.sin(t)))
    for z in (H - 0.12, 10.70, 10.55):
        out.append((float(r_in(z)) + (0.045 if z > 10.6 else 0), z))
    for z in np.linspace(10.0, FLOOR + FILLET, 14):
        out.append((float(r_in(z)), z))
    for t in np.linspace(0, 1, 9)[1:]:
        z = FLOOR + FILLET * (1 - math.sin(t * math.pi / 2))
        out.append((float(r_in(max(z, FLOOR + 1e-6))), z))
    out.append((0, FLOOR))
    return out


def build_cup():
    m = mat_clear("pet", tint=(0.985, 0.99, 0.985), ior=1.5, bump=0.05, bump_scale=0.55)
    return lathe("cup", cup_profile(), m)


def build_flat_lid():
    """透明平盖：卡口裙边、环形加强筋、直饮口。盖口内沿 z=H。"""
    m = mat_clear("lid", tint=(0.985, 0.985, 0.985), ior=1.5, rough=0.02, bump=0.08, bump_scale=0.8)
    R = float(r_out(H)) + 0.30
    t = 0.06
    top = [(0.0, H + 0.62), (0.9, H + 0.62), (1.0, H + 0.70), (1.25, H + 0.70), (1.35, H + 0.62),
           (3.25, H + 0.62), (3.45, H + 0.86), (4.15, H + 0.86), (4.33, H + 0.26), (R, H + 0.24), (R + 0.03, H - 0.30), (R + 0.12, H - 0.36)]
    top = [tuple(q) for q in round_profile(top + [(0, H - 0.36)], 0.09)][5:-6]
    top = [(0.0, H + 0.62)] + top
    under = [(max(r - t * 0.8, 0), z - t) for r, z in top[::-1]]
    under[-1] = (0, H + 0.62 - t)
    lid = lathe("flat_lid", top + under, m)
    # 直饮口：深色小椭圆孔 + 凸缘
    import bmesh
    ring = bpy.data.meshes.new("sip")
    bm = bmesh.new()
    n, k = 48, 10
    vs = []
    for i in range(n):
        a = 2 * math.pi * i / n
        for j in range(k):
            b = 2 * math.pi * j / k
            r = 0.05 * math.cos(b)
            vs.append(bm.verts.new(((0.62 + r) * math.cos(a), (0.22 + r) * math.sin(a) - 3.8, H + 0.87 + 0.05 * math.sin(b))))
    for i in range(n):
        for j in range(k):
            bm.faces.new((vs[i * k + j], vs[((i + 1) % n) * k + j], vs[((i + 1) % n) * k + (j + 1) % k], vs[i * k + (j + 1) % k]))
    bm.to_mesh(ring); bm.free(); ring.shade_smooth(); ring.materials.append(m)
    o = bpy.data.objects.new("sip", ring)
    bpy.context.scene.collection.objects.link(o)
    o.parent = lid
    return lid


def build_dome_lid():
    m = mat_clear("dome", tint=(0.985, 0.985, 0.985), ior=1.5, bump=0.05, bump_scale=0.6)
    R = float(r_out(H)) + 0.30
    t = 0.06
    D, hole = 4.25, 1.05
    top = [(hole, H + 0.35 + D)]
    a0 = math.asin(hole / 4.45)
    for a in np.linspace(a0, math.pi / 2, 26):
        top.append((4.45 * math.sin(a), H + 0.35 + D * math.cos(a) / math.cos(a0)))
    top += [(4.50, H + 0.26), (R, H + 0.24), (R + 0.03, H - 0.30), (R + 0.12, H - 0.36)]
    c = np.array([0, H + 0.2])
    under = []
    for r, z in top[::-1]:
        d = np.array([r, z]) - c
        d /= np.linalg.norm(d)
        under.append((r - d[0] * t, z - d[1] * t))
    return lathe("dome_lid", top + under, m)


# ---------------------------------------------------------------- 布景
def build_set():
    s = bpy.context.scene
    stone, wall = mat_stone(), mat_wall()
    top = mesh_obj("counter", [(-90, -45, 0), (90, -45, 0), (90, 26, 0), (-90, 26, 0)], [(0, 1, 2, 3)], stone, False)
    mesh_obj("wall", [(-160, 0, -90), (160, 0, -90), (160, 0, 90), (-160, 0, 90)], [(0, 1, 2, 3)], wall, False).location = (0, 40, 20)
    # 台面后沿
    mesh_obj("edge", [(-90, 26, 0), (90, 26, 0), (90, 26, -5), (-90, 26, -5)], [(0, 1, 2, 3)], stone, False)

    # 环境：Blender 自带 CC0 室内 HDRI，只负责补光和反射
    w = bpy.data.worlds.new("w")
    s.world = w
    w.use_nodes = True
    t = w.node_tree
    t.nodes.clear()
    env = t.nodes.new("ShaderNodeTexEnvironment")
    env.image = bpy.data.images.load(os.path.join(bpy.utils.resource_path("LOCAL"), "datafiles/studiolights/world/interior.exr"))
    mp = t.nodes.new("ShaderNodeMapping")
    mp.inputs["Rotation"].default_value = (0, 0, math.radians(120))
    tc = t.nodes.new("ShaderNodeTexCoord")
    bg = t.nodes.new("ShaderNodeBackground")
    bg.inputs[1].default_value = 0.40
    out = t.nodes.new("ShaderNodeOutputWorld")
    t.links.new(tc.outputs["Generated"], mp.inputs[0])
    t.links.new(mp.outputs[0], env.inputs[0])
    t.links.new(env.outputs[0], bg.inputs[0])
    t.links.new(bg.outputs[0], out.inputs[0])

    # 阳光：从左后上方斜射，穿过窗棂和枝叶
    sun = bpy.data.lights.new("sun", "SUN")
    sun.energy = 8.5
    sun.angle = math.radians(1.1)
    sun.color = (1.0, 0.86, 0.68)
    so = bpy.data.objects.new("sun", sun)
    s.collection.objects.link(so)
    d = Vector((0.62, 0.50, -0.60)).normalized()     # 光的行进方向
    so.rotation_euler = d.to_track_quat("-Z", "Y").to_euler()
    build_gobo(d)

    # 左侧大窗：柔光 + 杯壁上的长条高光；右侧弱补光
    def area(name, loc, target, size, power, color):
        l = bpy.data.lights.new(name, "AREA")
        l.shape = "RECTANGLE"
        l.size, l.size_y = size
        l.energy = power
        l.color = color
        o = bpy.data.objects.new(name, l)
        o.location = loc
        o.rotation_euler = (Vector(target) - Vector(loc)).to_track_quat("-Z", "Y").to_euler()
        s.collection.objects.link(o)
        return o
    area("window", (-46, -16, 26), (0, 0, 7), (14, 46), 11000, (1.0, 0.95, 0.88))
    area("rim", (38, 18, 24), (0, 0, 8), (7, 34), 5200, (1.0, 0.93, 0.84))
    area("top", (0, -8, 52), (0, 0, 8), (30, 30), 1500, (1, 0.97, 0.93))


def build_gobo(d):
    """挡在太阳前的窗棂和树叶剪影，相机看不见。"""
    m = NT("black")
    mt = m.surface(m.n("BsdfDiffuse", Color=(0, 0, 0, 1)))
    c = Vector((0, 0, 8)) - d * 120
    q = d.to_track_quat("-Z", "Y")
    X, Y = q @ Vector((1, 0, 0)), q @ Vector((0, 1, 0))
    v, f = [], []

    def quad(x0, x1, y0, y1):
        i = len(v)
        for x, y in ((x0, y0), (x1, y0), (x1, y1), (x0, y1)):
            v.append(c + X * x + Y * y)
        f.append((i, i + 1, i + 2, i + 3))
    big = 400
    quad(-big, -30, -big, big); quad(27, big, -big, big)
    quad(-30, 27, 34, big); quad(-30, 27, -big, -46)
    quad(-9.5, -6.5, -46, 34)
    quad(-30, 27, 13.5, 15.5)
    rng = np.random.default_rng(4)
    for _ in range(110):     # 叶片
        x, y = rng.uniform(-34, 30), rng.uniform(-40, 40)
        if -8 < x < 13 and -14 < y < 12:
            continue
        a, L, W = rng.uniform(0, 6.28), rng.uniform(3, 6), rng.uniform(0.7, 1.5)
        e, n = Vector((math.cos(a), math.sin(a))), Vector((-math.sin(a), math.cos(a)))
        i = len(v)
        for s_, w_ in ((-.5, 0), (-.2, .8), (.15, .8), (.5, 0), (.15, -.8), (-.2, -.8)):
            p = Vector((x, y)) + e * s_ * L + n * w_ * W
            v.append(c - d * rng.uniform(0, 25) + X * p.x + Y * p.y)
        f.append(tuple(range(i, i + 6)))
    o = mesh_obj("gobo", v, f, mt, False)
    o.visible_camera = o.visible_glossy = o.visible_transmission = o.visible_diffuse = False


def build_camera():
    s = bpy.context.scene
    cam = bpy.data.cameras.new("cam")
    cam.sensor_fit = "VERTICAL"
    cam.sensor_height = 36
    cam.lens = 78
    co = bpy.data.objects.new("cam", cam)
    s.collection.objects.link(co)
    s.camera = co
    tgt = Vector((0, 0, 5.2))
    pitch = math.radians(13)
    dist = 62
    co.location = tgt + Vector((0, -math.cos(pitch), math.sin(pitch))) * dist
    co.rotation_euler = (tgt - co.location).to_track_quat("-Z", "Y").to_euler()
    cam.dof.use_dof = True
    cam.dof.focus_distance = dist - 4.0
    cam.dof.aperture_fstop = 0.055   # 单位是厘米当米用，等效 f/5.6
    return co
