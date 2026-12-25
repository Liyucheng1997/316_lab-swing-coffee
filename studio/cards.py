"""python cards.py <饮品> <输出png>：透明底的菜单图（用成片最后一帧的模型）。"""
import sys
from render import *

S = Shot(sys.argv[1], 540, 160)
S.frame(int(S.T["end"] * FPS) - 1)
s = S.s
s.render.film_transparent = True
s.cycles.film_transparent_glass = True
s.cycles.film_transparent_roughness = 0.1
for o in bpy.data.objects:
    if o.name in ("wall", "edge", "counter"):      # 仍参与照明，只是不入画
        o.visible_camera = o.visible_transmission = False
cam = s.camera.data
cam.dof.use_dof = False
s.render.resolution_x, s.render.resolution_y = 660, 940
cam.lens = 104
s.camera.location.z += 2.0
s.render.image_settings.file_format = "PNG"
s.render.image_settings.color_mode = "RGBA"
S.render(sys.argv[2])
