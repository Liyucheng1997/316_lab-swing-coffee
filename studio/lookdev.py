import sys, time, bpy
from stage import *
out, lid = sys.argv[1], sys.argv[2]
s = reset(540, 960, 96)
build_set(); build_camera(); build_cup()
if lid == "flat": build_flat_lid()
if lid == "dome": build_dome_lid()
s.render.filepath = out
t = time.time(); bpy.ops.render.render(write_still=True); print("RENDER", time.time() - t)
