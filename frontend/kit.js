"use strict";
/* The physical side: a printable kit of QR codes, and what a phone shows after scanning one. */

function remember(kind, id) {
  walk[kind] = id;
  localStorage.setItem(`vidyora.${kind}`, id);
}

function showScan({ kind, id }) {
  const box = $("#scanned"), s = theStudent(), b = theBook(), [label, tone] = VERDICT[walk.data.logic.verdict];
  const g = walk.data.graphs, rooms = g.undirected_network.nodes;
  const room = rooms.find((n) => n.id === id);
  const known = kind === "room" ? room : kind === "card" ? s.id === Number(id) : b.id === Number(id);
  let content;
  if (!known) {
    content = html`<h2>That code is not in this library</h2><p>Print a fresh kit and scan again.</p>`;
  } else if (kind === "card") {
    content = html`<h2>Card read: ${s.name}</h2><p>${s.usn}. Now scan a book tag.</p>`;
  } else if (kind === "tag") {
    const why = walk.data.logic.reasons;
    content = html`<h2>${b.title}</h2><p>For ${s.name}</p><div class="stamp ${tone}">${label}</div>
      <p>${why.length ? `Because ${why.join("; ")}.` : "All four conditions hold."}</p>
      <div class="row"><button data-jump="#s1">See why</button><button data-jump="#slip">See the slip</button></div>`;
  } else {
    const parent = reach(rooms, g.undirected_network.edges, id), way = [];
    for (let u = g.path_and_distances.target; u in parent && u !== null; u = parent[u]) way.unshift(u);
    const name = (r) => roomLabel(rooms.find((n) => n.id === r));
    content = html`<h2>You are here: ${roomLabel(room)}</h2>
      <p>${way.length > 1 ? `For ${b.title}, walk to ${way.slice(1).map(name).join(", then ")}. ${way.length - 1} corridor${way.length === 2 ? "" : "s"}.` : `${b.title} is on the shelves of this room.`}</p>
      <div class="row"><button data-jump="#floor">Show it on the map</button></div>`;
  }
  put(box, content);
  box.hidden = false;
}

async function renderKit() {
  const lib = await api("/api/library/overview");
  const rooms = (await api(`/api/walk/${lib.students[0].id}/${lib.books[0].id}`)).graphs.undirected_network.nodes;
  const sheet = (kind, items) => html`<div class="kit">${items.map(([id, title, sub]) => html`<figure>
    <img src="${kitSrc(kind, id)}" alt="QR code for ${title}" width="140" height="140"><b>${title}</b><span>${sub}</span></figure>`)}</div>`;

  put($("#view-kit"), html`
    <div class="kit-help">
      <h1>The QR kit</h1>
      <p class="lede">Print this page and cut along the dashed lines. Scan with the normal phone camera: a student card first, then a book tag. Stick the room signs around the classroom.</p>
      <p><button class="primary" data-print>Print the kit</button></p>
    </div>
    <h2>Student cards</h2>${sheet("card", lib.students.map((s) => [s.id, s.name, `${s.usn}. Scan me first.`]))}
    <h2>Book tags</h2>${sheet("tag", lib.books.map((b) => [b.id, b.title, b.author]))}
    <h2>Room signs</h2>${sheet("room", rooms.map((n) => [n.id, `Room ${n.id}`, roomLabel(n)]))}`);
}

document.addEventListener("click", (e) => {
  const t = e.target.closest("[data-jump], [data-print]");
  if (!t) return;
  if (t.dataset.jump) $(t.dataset.jump).scrollIntoView();
  else window.print();
});
