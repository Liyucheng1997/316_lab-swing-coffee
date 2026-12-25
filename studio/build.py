"""一键出片：python build.py [饮品 ...]
  1. 流体模拟（每款约 2–3 分钟）  2. 逐帧渲染（可中断续跑）  3. 编码到 ../assets
环境变量 SWING_CACHE 指定缓存目录（四款约 4 GB），默认 studio/cache。"""
import subprocess, sys
from common import *

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "..", "assets")
DX, WIDTH, SPP = "0.09", "720", "32"


def run(*a):
    subprocess.run([str(x) for x in a], check=True, cwd=HERE)


def ff(*a):
    run("ffmpeg", "-v", "error", "-y", *a)


def encode(d):
    os.makedirs(OUT, exist_ok=True)
    fr, n = f"{CACHE}/frames/{d}_%04d.png", int(DRINKS[d]["T"]["end"] * FPS)
    ff("-framerate", FPS, "-i", fr, "-frames:v", n, "-vf", "scale=720:-2:flags=lanczos:out_color_matrix=bt709:out_range=tv,format=yuv420p", "-c:v", "libx264",
       "-preset", "veryslow", "-tune", "film", "-crf", 19, "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
       "-movflags", "+faststart", f"{OUT}/{d}.mp4")
    # 首尾静帧从成片里取，和视频颜色完全一致，切换时不跳
    ff("-i", f"{OUT}/{d}.mp4", "-frames:v", 1, "-c:v", "libwebp", "-quality", 90, f"{OUT}/{d}-start.webp")
    ff("-sseof", "-0.2", "-i", f"{OUT}/{d}.mp4", "-update", 1, f"{CACHE}/{d}-last.png")
    ff("-i", f"{CACHE}/{d}-last.png", "-c:v", "libwebp", "-quality", 92, f"{OUT}/{d}-done.webp")
    ff("-i", f"{CACHE}/{d}-card.png", "-vf", "crop=500:800:80:20,scale=330:528:flags=lanczos", "-c:v", "libwebp", "-quality", 90, f"{OUT}/{d}-card.webp")


if __name__ == "__main__":
    a = sys.argv[1:]
    only = "--encode" in a
    for d in [x for x in a if x in DRINKS] or list(DRINKS):
        if not only:
            run(sys.executable, "sim.py", d, DX)
            run(sys.executable, "render.py", d, f"{CACHE}/frames", f"0:{int(DRINKS[d]['T']['end'] * FPS)}", WIDTH, SPP, "--resume")
            run(sys.executable, "cards.py", d, f"{CACHE}/{d}-card.png")
        encode(d)
