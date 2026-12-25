# Swing Coffee ☕

咖啡点单动画网站：选一款咖啡，看它在透明冷杯里做出来 —— 落冰、注奶、注入浓缩、晕染分层、盖盖出品。

画面不是手绘动画，而是 GPU 流体模拟加路径追踪渲染出来的短片。网页本身是纯静态的 HTML / CSS / JavaScript，没有任何依赖，手机上也能流畅播放。

## 运行

直接用浏览器打开 `index.html`，或起一个静态服务：

```bash
python -m http.server 4316
```

然后访问 <http://localhost:4316>。

## 四款饮品

| 饮品 | 制作流程 |
| --- | --- |
| Vanilla silk · 香草丝绒拿铁 | 落冰 → 注奶（香草籽随奶流动）→ 浓缩 → 晕染 → 盖平盖 |
| Choco chips · 巧克力碎冰沙 | 挂壁酱 → 注入沙冰 → 裱奶油 → 撒巧克力碎 → 盖拱盖 |
| Caramel cloud · 焦糖云朵玛奇朵 | 挤焦糖酱 → 落冰 → 注奶 → 浓缩 → 晕染 → 盖平盖 |
| Matcha mist · 抹茶轻雾拿铁 | 落冰 → 注奶 → 抹茶 → 晕染 → 筛抹茶粉 → 盖平盖 |

## 结构

- `index.html` / `style.css` / `app.js` — 页面、选单与播放流程
- `assets/` — 每款四个文件：成片 `.mp4`、首帧 `-start.webp`、末帧 `-done.webp`、菜单图 `-card.webp`
- `studio/` — 出片用的源代码（改画面才需要）
- `design/` — 早期设计稿

## 重新出片

需要 NVIDIA 显卡、Python 3.13 和 ffmpeg：

```bash
cd studio
python -m venv .venv
.venv/Scripts/pip install -r requirements.txt
.venv/Scripts/python build.py            # 全部；或 build.py vanilla 只做一款
```

| 文件 | 内容 |
| --- | --- |
| `common.py` | 杯子尺寸、每款的配方：时间轴、注入量、流速、浮力、粘度 |
| `fluid.py` | 三维自由液面求解器（Warp）：奶和浓缩按浓度混合，与冰块、杯壁相互作用 |
| `ice.py` | 冰块刚体与浮力（MuJoCo） |
| `film.py` | 挂壁酱的薄膜流动 |
| `stage.py` | 布景、灯光、相机、杯子、盖子和材质（Blender Cycles） |
| `render.py` | 逐帧组装：液体、冰、奶油、巧克力碎、冷凝水珠、落盖 |
| `cards.py` / `build.py` | 菜单图 / 一键出片 |

中间缓存约 4 GB，默认放在 `studio/cache`，可用环境变量 `SWING_CACHE` 改位置。
