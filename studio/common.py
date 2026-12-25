"""杯子几何、饮品配置：模拟和渲染共用。单位：厘米，z 轴向上，台面 z=0。"""
import os
import numpy as np

CACHE = os.environ.get("SWING_CACHE", os.path.join(os.path.dirname(os.path.abspath(__file__)), "cache"))
FPS = 30

# ---- 16oz PET 冷饮杯 ----
H = 12.4            # 杯口高度
R0, R1 = 3.02, 4.62  # 外壁底部 / 顶部半径
WALL = 0.075
FLOOR = 0.42        # 内底高度（外底内凹）
FILLET = 0.55       # 内壁底部圆角


def r_out(z):
    return R0 + (R1 - R0) * np.asarray(z) / H


def r_in(z):
    """内壁半径，含底部圆角；z<FLOOR 时为 0。"""
    z = np.asarray(z, dtype=float)
    r = r_out(z) - WALL
    k = np.clip((FLOOR + FILLET - z) / FILLET, 0, 1)
    return np.where(z < FLOOR, 0.0, r - FILLET * (1 - np.sqrt(np.clip(1 - k * k, 0, 1))))


# ---- 饮品 ----
# c = 0 底层（奶 / 沙冰），c = 1 顶层（浓缩 / 抹茶）
# T：时间轴（秒）；pours：(起, 止, 毫升, 浓度, 出口流速, (x, y, 摆幅x, 摆幅y, 角频率))
def _layered(t0, c_ml=84, beta=0.62, v_top=100):
    """落冰 → 注奶 → 浓缩 / 抹茶 → 晕染 → 落盖"""
    return dict(
        T=dict(ice=t0, sim_end=t0 + 8.6, lid=t0 + 8.55, end=t0 + 10.2),
        pours=[(t0 + 1.75, t0 + 4.05, 172, 0.0, 150, (0.35, -1.1, 0.30, 0.25, 2.1)),
               (t0 + 4.65, t0 + 6.95, c_ml, 1.0, v_top, (-0.55, -1.0, 0.55, 0.35, 2.6))],
        beta=beta, diff=0.03)


DRINKS = {
    "vanilla": dict(kind="layered", ramp="espresso", sauce=None, seed=3, tracer=lambda dx: int(0.9 / dx ** 3), **_layered(0.0)),
    "caramel": dict(kind="layered", ramp="espresso", sauce="caramel", seed=11, **_layered(1.75, 80)),
    "matcha": dict(kind="layered", ramp="matcha", sauce=None, seed=7, powder=True, **_layered(0.0, 92, 0.35, 120)),
    "choco": dict(kind="blended", ramp="choco", sauce="choco", seed=5, visc=9.0, kd=1.0, diff=0.02, tracer=lambda dx: int(0.35 / dx ** 3),
                  T=dict(sim_end=5.6, cream=5.3, cream_end=7.3, chips=7.35, lid=8.7, end=10.4),
                  pours=[(1.7, 4.7, 415, 0.5, 90, (0.1, -0.5, 0.9, 0.7, 5.5))]),
}
