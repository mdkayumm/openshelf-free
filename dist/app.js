"use strict";
const resultsEl = document.getElementById("results");
const statusEl = document.getElementById("status");
const qEl = document.getElementById("q");
const commercialEl = document.getElementById("commercialOnly");
let activeType = "all";
let lang = "en";

const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));

function licenseBadge(license) {
  const l = String(license || "").toLowerCase();
  if (l.includes("cc0") || l.includes("publicdomain") || l.includes("pdm")) return ["PUBLIC DOMAIN / CC0", ""];
  if (l === "by" || l.includes("by/") || l.includes("/by")) return ["CC BY · CREDIT REQUIRED", ""];
  if (l.includes("by-sa")) return ["CC BY-SA · CREDIT + SHARE ALIKE", ""];
  if (l.includes("by-nc")) return ["NON-COMMERCIAL ONLY", "warn"];
  if (l) return [("LICENSE: " + l).toUpperCase(), ""];
  return ["CHECK SOURCE LICENSE", "warn"];
}

function card(item) {
  const [badge, cls] = licenseBadge(item.license);
  const media = item.thumb
    ? `<img loading="lazy" src="${esc(item.thumb)}" alt="">`
    : `<div class="noimg">${item.icon}</div>`;
  const player = item.audio ? `<audio controls preload="none" src="${esc(item.audio)}"></audio>` : "";
  const attribution = item.attribution || `${item.title} — ${item.creator || "Unknown creator"} · Source: ${item.source} · License: ${badge} · ${item.url}`;
  return `<article class="card">${media}<div class="body">
    <span class="badge ${cls}">${esc(item.kind)} · ${esc(badge)}</span>
    <h3>${esc(item.title)}</h3>
    <p class="meta">${esc(item.creator || "")}${item.year ? " · " + esc(item.year) : ""}<br>Source: ${esc(item.source)}</p>
    ${player}
    <div class="actions">
      <a class="open" href="${esc(item.url)}" target="_blank" rel="noopener">Open source</a>
      <button class="copy" type="button" data-copy="${esc(attribution)}">Copy credit</button>
    </div></div></article>`;
}

async function fetchJson(url) {
  const r = await fetch(url);
  if (!r.ok) throw new Error("HTTP " + r.status);
  return r.json();
}

async function searchOpenverse(q, kind) {
  const type = kind === "image" ? "images" : "audio";
  const params = new URLSearchParams({ q, page_size: "12" });
  if (commercialEl.checked) params.set("license_type", "commercial");
  const j = await fetchJson(`https://api.openverse.org/v1/${type}/?${params}`);
  return (j.results || []).map((x) => ({
    kind: kind === "image" ? "Image" : "Audio",
    icon: kind === "image" ? "🖼️" : "🎵",
    title: x.title || "Untitled",
    creator: x.creator || "",
    license: x.license || "",
    source: "Openverse" + (x.source ? " / " + x.source : ""),
    url: x.foreign_landing_url || x.url,
    thumb: kind === "image" ? (x.thumbnail || x.url) : "",
    audio: kind === "audio" ? x.url : "",
    attribution: x.attribution || "",
  }));
}

async function searchFilms(q) {
  const query = `collection:feature_films AND (${q})`;
  const params = new URLSearchParams({ q: query, rows: "12", page: "1", output: "json" });
  ["identifier", "title", "year", "creator", "licenseurl"].forEach((f) => params.append("fl[]", f));
  const j = await fetchJson(`https://archive.org/advancedsearch.php?${params}`);
  return ((j.response || {}).docs || []).map((x) => ({
    kind: "Film",
    icon: "🎬",
    title: x.title || x.identifier,
    creator: Array.isArray(x.creator) ? x.creator.join(", ") : (x.creator || ""),
    year: x.year || "",
    license: x.licenseurl || "",
    source: "Internet Archive",
    url: `https://archive.org/details/${x.identifier}`,
    thumb: `https://archive.org/services/img/${x.identifier}`,
  }));
}

async function searchBooks(q) {
  // LibriVox recordings via Internet Archive (its search API allows browser calls).
  const query = `collection:librivoxaudio AND (${q})`;
  const params = new URLSearchParams({ q: query, rows: "12", page: "1", output: "json" });
  ["identifier", "title", "creator", "licenseurl"].forEach((f) => params.append("fl[]", f));
  const j = await fetchJson(`https://archive.org/advancedsearch.php?${params}`);
  return ((j.response || {}).docs || []).map((x) => ({
    kind: "Audiobook",
    icon: "📚",
    title: x.title || x.identifier,
    creator: Array.isArray(x.creator) ? x.creator.join(", ") : (x.creator || ""),
    license: x.licenseurl || "publicdomain",
    source: "LibriVox / Internet Archive",
    url: `https://archive.org/details/${x.identifier}`,
    thumb: `https://archive.org/services/img/${x.identifier}`,
  }));
}

async function runSearch(q) {
  q = (q || "").trim() || "classic";
  statusEl.textContent = lang === "bn" ? "খোঁজা হচ্ছে…" : "Searching free sources…";
  resultsEl.innerHTML = "";
  const jobs = [];
  if (activeType === "all" || activeType === "film") jobs.push(["Films", searchFilms(q)]);
  if (activeType === "all" || activeType === "image") jobs.push(["Images", searchOpenverse(q, "image")]);
  if (activeType === "all" || activeType === "audio") jobs.push(["Audio", searchOpenverse(q, "audio")]);
  if (activeType === "all" || activeType === "book") jobs.push(["Books", searchBooks(q)]);
  const settled = await Promise.allSettled(jobs.map((j) => j[1]));
  const items = [];
  const failed = [];
  settled.forEach((r, i) => {
    if (r.status === "fulfilled") items.push(...r.value);
    else failed.push(jobs[i][0]);
  });
  resultsEl.innerHTML = items.map(card).join("");
  statusEl.textContent = items.length
    ? `${items.length} results for “${q}”${failed.length ? " · Could not load: " + failed.join(", ") : ""}`
    : "No results. Try another word.";
}

document.getElementById("search").addEventListener("submit", (e) => {
  e.preventDefault();
  runSearch(qEl.value);
});
document.querySelectorAll(".tab").forEach((b) => b.addEventListener("click", () => {
  document.querySelectorAll(".tab").forEach((x) => x.classList.remove("active"));
  b.classList.add("active");
  activeType = b.dataset.type;
  runSearch(qEl.value);
}));
document.querySelectorAll(".chip").forEach((b) => b.addEventListener("click", () => {
  qEl.value = b.dataset.q;
  runSearch(b.dataset.q);
  window.scrollTo({ top: 0, behavior: "smooth" });
}));
resultsEl.addEventListener("click", async (e) => {
  const btn = e.target.closest("[data-copy]");
  if (!btn) return;
  try {
    await navigator.clipboard.writeText(btn.dataset.copy);
    btn.textContent = "Copied ✓";
    setTimeout(() => (btn.textContent = "Copy credit"), 1600);
  } catch {
    btn.textContent = "Copy failed";
  }
});
document.getElementById("langToggle").addEventListener("click", (e) => {
  lang = lang === "en" ? "bn" : "en";
  document.documentElement.lang = lang;
  document.querySelectorAll("[data-en]").forEach((el) => (el.textContent = el.dataset[lang]));
  e.target.textContent = lang === "en" ? "বাংলা" : "English";
});

runSearch("classic");

fetch("catalog.json").then(r => r.json()).then(items => {
  const el = document.getElementById("latest");
  if (!el || !items.length) return;
  el.innerHTML = items.slice(-24).reverse().map(i => card({
    kind: {film:"Film",music:"Music",image:"Image",book:"Audiobook"}[i.kind] || i.kind,
    icon: "🌍", title: i.title, creator: i.creator, year: i.year,
    license: i.license, source: i.source, url: "item/" + i.slug + ".html",
    thumb: i.thumb, attribution: i.attribution || ""
  })).join("");
}).catch(() => {});
