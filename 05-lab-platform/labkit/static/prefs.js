// labkit 포털 — 환경 설정 (브라우저마다 localStorage 에). <head> 에서 먼저 읽어 화면이 그려지기 전에 테마를 건다.
"use strict";
const PREF_KEY = "labkit.prefs";
const PREF_DEFAULT = {theme: "dark", accent: "teal", size: "md", density: "normal", landing: "overview",
                      navmin: false, time: "rel", refresh: 5, calm: false, grafana: true};
// 강조색: [다크에서, 글자색] · [라이트에서, 글자색] (라이트는 대비를 위해 한 단계 짙게)
const ACCENTS = {
  teal:   ["청록", ["#21c9aa", "#04221c"], ["#0d9a82", "#ffffff"]],
  blue:   ["파랑", ["#4c95ff", "#ffffff"], ["#2563eb", "#ffffff"]],
  violet: ["보라", ["#8f78ff", "#ffffff"], ["#6a4fe0", "#ffffff"]],
  green:  ["초록", ["#3ddc97", "#062616"], ["#0f8f57", "#ffffff"]],
  amber:  ["주황", ["#ffb547", "#2b1a00"], ["#c26d00", "#ffffff"]],
  pink:   ["분홍", ["#ff6b9a", "#ffffff"], ["#d63a75", "#ffffff"]],
};
const SIZES = {sm: "13px", md: "14px", lg: "15.5px"};
let P = (() => { try { return {...PREF_DEFAULT, ...JSON.parse(localStorage.getItem(PREF_KEY) || "{}")}; } catch (e) { return {...PREF_DEFAULT}; } })();
const sysDark = matchMedia("(prefers-color-scheme: dark)");
const themeNow = () => P.theme === "system" ? (sysDark.matches ? "dark" : "light") : P.theme;
const dark = () => themeNow() === "dark";

function applyPrefs() {
  const h = document.documentElement, t = themeNow();
  h.dataset.theme = t;
  h.dataset.density = P.density;
  h.style.fontSize = SIZES[P.size] || SIZES.md;
  const [bg, ink] = (ACCENTS[P.accent] || ACCENTS.teal)[t === "light" ? 2 : 1];
  h.style.setProperty("--accent", bg);
  h.style.setProperty("--accent-ink", ink);
  h.classList.toggle("navmin", !!P.navmin);
  h.classList.toggle("calm", !!P.calm);
}
function savePrefs(patch) {
  P = {...P, ...patch};
  try { localStorage.setItem(PREF_KEY, JSON.stringify(P)); } catch (e) {}
  applyPrefs();
}
sysDark.addEventListener("change", () => { if (P.theme === "system") applyPrefs(); });
applyPrefs();
