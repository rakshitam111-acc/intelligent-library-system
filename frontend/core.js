"use strict";
/* Shared helpers. html`` escapes every value unless it is itself html`` output. */

class Safe { constructor(s) { this.s = s; } toString() { return this.s; } }

const esc = (v) => String(v).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const cell = (v) => v instanceof Safe ? v.s : Array.isArray(v) ? v.map(cell).join("") : v === null || v === undefined || v === false ? "" : esc(v);
const html = (strings, ...values) => new Safe(strings.reduce((out, s, i) => out + s + (i < values.length ? cell(values[i]) : ""), ""));

const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];
const put = (el, content) => { el.innerHTML = cell(content); };
const num = (v) => Number(v).toLocaleString("en-IN", { maximumFractionDigits: 2 });

const store = { token: localStorage.getItem("vidyora.token"), user: JSON.parse(localStorage.getItem("vidyora.user") || "null") };

/* The hosted page (GitHub Pages) has no Python behind it: it reads answers exported from the real backend. */
const HOSTED = Boolean(window.VIDYORA_HOSTED);
const qrSrc = (student, book) => HOSTED ? `data/qr/${student}-${book}.svg` : `/api/walk/${student}/${book}/qr`;
const kitSrc = (kind, id) => HOSTED ? `data/qr/${kind}-${id}.svg` : `/api/kit/${kind}/${id}/qr`;
const cache = {};
const file = (name) => cache[name] ||= fetch(name).then((r) => { if (!r.ok) throw new Error("That result is not in the hosted copy."); return r.json(); });

async function hosted(path, body) {
  const url = new URL(path, "http://x");
  const walked = url.pathname.match(/^\/api\/walk\/(\d+)\/(\d+)$/);
  if (walked) {
    const saved = await file(`data/walk/${walked[1]}-${walked[2]}.json`);
    return { ...saved, relations: saved.relations_by_mode[url.searchParams.get("relation") || "same_department"] };
  }
  if (url.pathname === "/api/library/overview") return file("data/overview.json");
  if (url.pathname === "/api/units/1-logic") return (await file("data/logic.json"))[[body.P, body.Q, body.R, body.S].map(Number).join("")];
  throw new Error("The hosted page is read-only. Run Vidyora on a laptop to do that.");
}

async function api(path, body, method) {
  if (HOSTED) return hosted(path, body);
  const headers = {};
  if (store.token) headers.Authorization = `Bearer ${store.token}`;
  if (body !== undefined) headers["Content-Type"] = "application/json";
  const res = await fetch(path, { method: method || (body !== undefined ? "POST" : "GET"), headers, body: body === undefined ? undefined : JSON.stringify(body) });
  const data = await res.json().catch(() => ({}));
  if (res.status === 401 && store.token) signOut();
  if (!res.ok) {
    const detail = Array.isArray(data.detail) ? data.detail.map((d) => `${d.loc.at(-1)}: ${d.msg}`).join(", ") : data.detail;
    throw new Error(detail || `The server answered ${res.status}.`);
  }
  return data;
}

function signIn(token, user) {
  store.token = token; store.user = user;
  localStorage.setItem("vidyora.token", token);
  localStorage.setItem("vidyora.user", JSON.stringify(user));
}

function signOut() {
  store.token = null; store.user = null;
  localStorage.removeItem("vidyora.token");
  localStorage.removeItem("vidyora.user");
}

let toastTimer;
function toast(message, bad = false) {
  const el = $("#toast");
  el.textContent = message;
  el.className = bad ? "bad" : "";
  el.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { el.hidden = true; }, 5000);
}

const fail = (err) => toast(err.message, true);

/* A small line chart: series = [{name, color, values}] */
function lineChart(series, { xLabel = "", width = 520, height = 190 } = {}) {
  const all = series.flatMap((s) => s.values).filter(Number.isFinite);
  const max = Math.max(...all, 1), min = Math.min(...all, 0);
  const n = Math.max(...series.map((s) => s.values.length));
  const x = (i) => 40 + (i * (width - 56)) / Math.max(1, n - 1);
  const y = (v) => 12 + (1 - (v - min) / (max - min || 1)) * (height - 44);
  return html`<svg class="chart" viewBox="0 0 ${width} ${height}" role="img" aria-label="${series.map((s) => s.name).join(" and ")}">
    ${[min, (min + max) / 2, max].map((v) => html`<line class="grid" x1="40" x2="${width - 16}" y1="${y(v)}" y2="${y(v)}"/><text x="34" y="${y(v) + 4}" text-anchor="end">${v.toLocaleString("en", { notation: "compact", maximumFractionDigits: 1 })}</text>`)}
    ${series.map((s) => html`<polyline fill="none" stroke="${s.color}" stroke-width="2.5" stroke-linejoin="round" points="${s.values.map((v, i) => `${x(i)},${y(v)}`).join(" ")}"/>`)}
    <text x="40" y="${height - 8}">0</text><text x="${width - 16}" y="${height - 8}" text-anchor="end">${n - 1} ${xLabel}</text>
  </svg>
  <div class="key">${series.map((s) => html`<span><i style="background:${s.color}"></i>${s.name}</span>`)}</div>`;
}

const table = (head, rows, current = () => false) => html`<div class="scroll"><table>
  <thead><tr>${head.map((h) => html`<th>${h}</th>`)}</tr></thead>
  <tbody>${rows.map((r, i) => html`<tr class="${current(i) ? "now" : ""}">${r.map((c) => html`<td>${c}</td>`)}</tr>`)}</tbody>
</table></div>`;

const more = (title, content) => html`<details><summary>${title}</summary><div class="more">${content}</div></details>`;
