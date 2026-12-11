"use strict";
/* The two 3D pictures: the library floor (Unit 5) and the loss bowl (Unit 6). Plain projection, no libraries. */

const still = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
const view = { floorTurn: -0.18, bowlTurn: 0.7, route: [], rooms: {}, ball: 0 };

/* turn a ground point (x, z) and lift it by h */
function project(x, z, h, turn, tilt) {
  const rx = x * Math.cos(turn) - z * Math.sin(turn);
  const rz = x * Math.sin(turn) + z * Math.cos(turn);
  return { x: rx, y: rz * tilt - h, depth: rz };
}

/* drag left and right to turn; a real drag must not count as a click */
function turnable(el, key, redraw) {
  el.addEventListener("pointerdown", (down) => {
    const from = view[key];
    let moved = false;
    const move = (e) => {
      if (Math.abs(e.clientX - down.clientX) > 4) moved = true;
      if (moved) { view[key] = from + (e.clientX - down.clientX) / 160; redraw(); }
    };
    const up = () => {
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", up);
      window.removeEventListener("pointercancel", up);
      if (moved) el.addEventListener("click", (e) => e.stopPropagation(), { capture: true, once: true });
      setTimeout(() => { moved = false; });
    };
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", up);
    window.addEventListener("pointercancel", up);
  });
}

/* ---------- the floor ---------- */

const key = (a, b) => [a, b].sort().join("-");
const at = (p) => `${(p.x + 380).toFixed(1)},${(p.y + 190).toFixed(1)}`;

function roomLabel(node) {
  return node.label.split(": ").pop().replace(" (Bridge Leaf)", "").replace("Central Circulation Desk", "Desk");
}

function floorPlan() {
  const g = walk.data.graphs, net = g.undirected_network, { target } = g.path_and_distances;
  const source = walk.from || g.path_and_distances.source;
  const open = net.edges.filter(([a, b]) => !walk.closed.has(key(a, b)));
  const parent = reach(net.nodes, open, source);
  const route = [];
  for (let u = target; u in parent && u !== null; u = parent[u]) route.unshift(u);
  const lost = net.nodes.filter((n) => !(n.id in parent));
  const name = (id) => roomLabel(net.nodes.find((n) => n.id === id));
  view.route = route;
  view.reached = parent;

  put($("#floor"), html`
    <p class="say">${target in parent ? `${route.map(name).join(", then ")}. ${route.length - 1} corridor${route.length === 2 ? "" : "s"}.` : `The way to ${g.wing} is cut off.`}</p>
    <svg class="floor" viewBox="0 0 760 380" role="group" aria-label="3D floor plan of the library"><g id="scene"></g><g class="walker" id="walker" hidden><ellipse rx="11" ry="5"/><circle r="9"/></g></svg>
    <p class="note">Drag to turn the building. Click a corridor to close it. ${lost.length ? `Cut off now: ${lost.map((n) => roomLabel(n)).join(", ")}.` : "Every room can still be reached."}
      Ringed rooms are cut-points; dotted corridors are bridges.</p>
    ${walk.closed.size > 0 && html`<button data-act="reopen">Open all corridors</button>`}
    ${walk.from && html`<button data-act="desk">Start from the desk again</button>`}`);
  turnable($("#floor svg"), "floorTurn", drawFloor);
  drawFloor();
}

function drawFloor() {
  const scene = $("#scene");
  if (!scene) return;
  const g = walk.data.graphs, net = g.undirected_network, { source, target } = g.path_and_distances;
  const start = walk.from || source;
  const turn = view.floorTurn, tilt = 0.62;
  const ground = Object.fromEntries(net.nodes.map((n) => [n.id, { x: (n.x - 365) * 1.12, z: (n.y - 165) * 1.3 }]));
  view.rooms = Object.fromEntries(Object.entries(ground).map(([id, p]) => [id, project(p.x, p.z, 4, turn, tilt)]));
  const onRoute = new Set(view.route.slice(1).map((v, i) => key(view.route[i], v)));
  const bridges = new Set(g.biconnectivity.bridges.map(([a, b]) => key(a, b)));

  const corridors = net.edges.map(([a, b]) => {
    const k = key(a, b), shut = walk.closed.has(k), p = view.rooms[a], q = view.rooms[b];
    const line = (cls) => html`<line class="${cls}" x1="${p.x + 380}" y1="${p.y + 190}" x2="${q.x + 380}" y2="${q.y + 190}"/>`;
    return html`<g class="way ${shut ? "shut" : onRoute.has(k) ? "route" : ""} ${bridges.has(k) ? "bridge" : ""}" data-edge="${k}" tabindex="0" role="button" aria-label="Corridor ${a} to ${b}, ${shut ? "closed" : "open"}">${line("hit")}${line("path")}</g>`;
  });

  // rooms are eight sided pillars, drawn far to near
  const rooms = [...net.nodes].sort((a, b) => view.rooms[a.id].depth - view.rooms[b.id].depth).map((n) => {
    const c = ground[n.id], tall = n.id === start ? 38 : n.id === target ? 52 : 28, radius = 27;
    const corners = Array.from({ length: 8 }, (_, i) => {
      const t = (i / 8) * 2 * Math.PI;
      const x = c.x + radius * Math.cos(t), z = c.z + radius * Math.sin(t);
      return { low: project(x, z, 0, turn, tilt), high: project(x, z, tall, turn, tilt) };
    });
    const sides = corners.map((a, i) => [a, corners[(i + 1) % 8]])
      .sort((p, q) => (p[0].low.depth + p[1].low.depth) - (q[0].low.depth + q[1].low.depth))
      .map(([a, b]) => html`<polygon class="side" points="${at(a.low)} ${at(b.low)} ${at(b.high)} ${at(a.high)}"/>`);
    const top = project(c.x, c.z, tall, turn, tilt), foot = view.rooms[n.id];
    const state = [n.id === start && "desk", n.id === target && "goal", !(n.id in view.reached) && "lost"].filter(Boolean).join(" ");
    return html`<g class="room ${state}">${sides}<polygon class="top" points="${corners.map((p) => at(p.high)).join(" ")}"/>
      ${g.biconnectivity.cut_points.includes(n.id) && html`<ellipse class="halo" cx="${top.x + 380}" cy="${top.y + 190}" rx="19" ry="12"/>`}
      <text class="id" x="${top.x + 380}" y="${top.y + 195}">${n.id}</text>
      <text x="${foot.x + 380}" y="${foot.y + 190 + 36}">${roomLabel(n)}</text></g>`;
  });
  put(scene, [corridors, rooms]);
}

/* a reader walking from the desk to the shelf */
function stepWalker(time) {
  const walker = $("#walker");
  if (!walker || view.route.length < 2 || still) { walker?.setAttribute("hidden", ""); return; }
  const legs = view.route.length - 1;
  const t = ((time / 900) % (legs + 1));          // one extra beat resting at the shelf
  const leg = Math.min(legs - 1, Math.floor(t)), part = Math.min(1, t - leg);
  const a = view.rooms[view.route[leg]], b = view.rooms[view.route[leg + 1]];
  if (!a || !b) return;
  const x = a.x + (b.x - a.x) * part + 380, y = a.y + (b.y - a.y) * part + 190;
  const hop = Math.abs(Math.sin(part * Math.PI * 3)) * 9;
  walker.removeAttribute("hidden");
  walker.querySelector("ellipse").setAttribute("transform", `translate(${x},${y})`);
  walker.querySelector("circle").setAttribute("transform", `translate(${x},${y - 12 - hop})`);
}

/* ---------- the loss bowl ---------- */

function startBowl() {
  const canvas = $("#bowl");
  view.ball = performance.now();
  turnable(canvas, "bowlTurn", () => drawBowl(performance.now()));
  drawBowl(still ? Infinity : performance.now());
}

function drawBowl(time) {
  const canvas = $("#bowl");
  if (!canvas || !walk.data) return;
  const o = walk.data.optimization, { a, b, c, x0, y0 } = o.coefficients;
  const run = o.gradient_descent_experiments[walk.rate];
  const span = Math.max(x0, y0) * 1.1;
  const loss = (dx, dy) => a * dx * dx + b * dy * dy + c * dx * dy;
  const peak = loss(span, span);
  const turn = view.bowlTurn, ctx = canvas.getContext("2d");
  const point = (dx, dy, lift = 0) => {
    const h = (Math.min(loss(dx, dy), peak) / peak) * 300 + lift;
    const p = project((dx / span) * 250, (-dy / span) * 250, h, turn, 0.48);
    return [p.x + canvas.width / 2, p.y + canvas.height * 0.68, p.depth];
  };
  ctx.clearRect(0, 0, canvas.width, canvas.height);

  const n = 18, step = (2 * span) / n, tiles = [];
  for (let i = 0; i < n; i++) {
    for (let j = 0; j < n; j++) {
      const dx = -span + i * step, dy = -span + j * step;
      const corners = [point(dx, dy), point(dx + step, dy), point(dx + step, dy + step), point(dx, dy + step)];
      tiles.push({ corners, depth: corners.reduce((s, p) => s + p[2], 0), high: Math.min(1, loss(dx + step / 2, dy + step / 2) / peak) });
    }
  }
  tiles.sort((p, q) => p.depth - q.depth).forEach(({ corners, high }) => {
    ctx.beginPath();
    corners.forEach(([x, y], k) => (k ? ctx.lineTo(x, y) : ctx.moveTo(x, y)));
    ctx.closePath();
    ctx.fillStyle = `hsl(${140 + high * 75} 30% ${80 + high * 9}% / .86)`;
    ctx.strokeStyle = "rgb(120 145 135 / .35)";
    ctx.fill();
    ctx.stroke();
  });

  // the path so far and the ball on it; stops once it leaves the bowl
  const path = [];
  for (const p of run.trajectory) {
    if (Math.abs(p.x - x0) > span || Math.abs(p.y - y0) > span) break;
    path.push([p.x - x0, p.y - y0]);
  }
  // an infinite time means "no animation": show where the ball ends up
  const t = Number.isFinite(time) ? Math.min(path.length - 1, ((time - view.ball) / 280) % (path.length + 6)) : path.length - 1;
  const k = Math.max(0, Math.floor(t)), part = Math.max(0, t - k);
  const from = path[k], to = path[Math.min(k + 1, path.length - 1)];
  const here = [from[0] + (to[0] - from[0]) * part, from[1] + (to[1] - from[1]) * part];
  ctx.beginPath();
  [...path.slice(0, k + 1), here].forEach(([dx, dy], i) => {
    const [x, y] = point(dx, dy, 6);
    i ? ctx.lineTo(x, y) : ctx.moveTo(x, y);
  });
  ctx.strokeStyle = "#5d7fa6";
  ctx.lineWidth = 4;
  ctx.stroke();
  ctx.lineWidth = 1;
  const [x, y] = point(here[0], here[1], 14);
  const shine = ctx.createRadialGradient(x - 4, y - 5, 2, x, y, 15);
  shine.addColorStop(0, "#fbf0cf");
  shine.addColorStop(1, "#b9924a");
  ctx.fillStyle = shine;
  ctx.beginPath();
  ctx.arc(x, y, 14, 0, 2 * Math.PI);
  ctx.fill();
}

/* one animation loop, which only draws what is on screen */
const onScreen = (el) => { if (!el) return false; const r = el.getBoundingClientRect(); return r.bottom > 0 && r.top < window.innerHeight && r.height > 0; };
function frame(time) {
  if (onScreen($("#floor"))) stepWalker(time);
  if (!still && onScreen($("#bowl"))) drawBowl(time);
  requestAnimationFrame(frame);
}
requestAnimationFrame(frame);
