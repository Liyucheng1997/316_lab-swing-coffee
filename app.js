/* 四款饮品。画面由 studio/ 里的流体模拟 + 路径追踪渲染生成：
   assets/<id>.mp4        制作过程成片
   assets/<id>-start.webp 成片第一帧（空杯）
   assets/<id>-done.webp  成片最后一帧（出品）
   assets/<id>-card.webp  菜单上的透明底杯子 */
const DRINKS = [
  { id: "vanilla", name: "Vanilla silk", zh: "香草丝绒拿铁" },
  { id: "choco", name: "Choco chips", zh: "巧克力碎冰沙" },
  { id: "caramel", name: "Caramel cloud", zh: "焦糖云朵玛奇朵" },
  { id: "matcha", name: "Matcha mist", zh: "抹茶轻雾拿铁" },
];

const $ = (id) => document.getElementById(id);
const stage = $("stage"), film = $("film"), sheet = $("sheet"), carousel = $("carousel");
const drinkName = $("drinkName"), spinBtn = $("spinBtn"), pillBtn = $("pillBtn");
const reduceMotion = matchMedia("(prefers-reduced-motion: reduce)");

/* ================= 搭建成片层与菜单 ================= */
const shots = DRINKS.map((d) => {
  const el = document.createElement("div");
  el.className = "shot";
  el.innerHTML = `
    <img class="start" src="assets/${d.id}-start.webp" alt="">
    <video muted playsinline preload="none" src="assets/${d.id}.mp4"></video>
    <img class="done" src="assets/${d.id}-done.webp" alt="" loading="lazy">`;
  film.appendChild(el);
  return { el, video: el.querySelector("video") };
});

DRINKS.forEach((d, i) => {
  const btn = document.createElement("button");
  btn.className = "card";
  btn.setAttribute("aria-label", `${d.name} ${d.zh}`);
  btn.innerHTML = `<img src="assets/${d.id}-card.webp" alt="" width="330" height="528" draggable="false">`;
  btn.addEventListener("click", () => select(i, true));
  carousel.appendChild(btn);
});
const cards = [...carousel.children];

/* ================= 选择 ================= */
let selected = -1;
function select(i, scroll) {
  if (i !== selected) {
    selected = i;
    cards.forEach((c, j) => {
      c.classList.toggle("selected", j === i);
      c.setAttribute("aria-pressed", j === i);
    });
    shots.forEach((s, j) => s.el.classList.toggle("on", j === i));
    drinkName.textContent = `${DRINKS[i].name} · ${DRINKS[i].zh}`;
    shots[i].video.preload = "auto";      // 选中即预载，点下去不用等
  }
  if (scroll) center(i, "smooth");
}
function center(i, behavior) {
  const c = cards[i];
  carousel.scrollTo({ left: c.offsetLeft + c.offsetWidth / 2 - carousel.clientWidth / 2, behavior });
}

let scrollTimer;
carousel.addEventListener("scroll", () => {
  clearTimeout(scrollTimer);
  scrollTimer = setTimeout(() => {
    const mid = carousel.scrollLeft + carousel.clientWidth / 2;
    const dist = cards.map((c) => Math.abs(c.offsetLeft + c.offsetWidth / 2 - mid));
    select(dist.indexOf(Math.min(...dist)), false);
  }, 90);
});

/* ================= 状态：idle → pouring → done → idle ================= */
function setState(s) {
  stage.dataset.state = s;
  sheet.inert = s !== "idle";
  pillBtn.inert = s !== "done";
}

async function spin() {
  if (stage.dataset.state !== "idle") return;
  const { el, video } = shots[selected];
  pillBtn.textContent = DRINKS[selected].name;
  setState("pouring");
  if (reduceMotion.matches) return finish(el);
  try {
    video.currentTime = 0;
    await video.play();
    el.classList.add("playing");
  } catch {
    finish(el);                            // 放不了视频时直接给成品图
  }
}
function finish(el) {
  if (stage.dataset.state !== "pouring") return;
  el.classList.add("finished");
  setState("done");
}
shots.forEach(({ el, video }) => {
  video.addEventListener("ended", () => finish(el));
  video.addEventListener("error", () => finish(el));
});

function restart() {
  const { el, video } = shots[selected];
  setState("idle");
  el.classList.remove("playing", "finished");
  setTimeout(() => { if (stage.dataset.state === "idle") video.pause(); }, 700);
}

spinBtn.addEventListener("click", spin);
pillBtn.addEventListener("click", restart);

select(0, false);
requestAnimationFrame(() => center(0, "instant"));
addEventListener("resize", () => center(selected, "instant"));
