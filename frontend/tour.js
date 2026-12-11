"use strict";
/* "Show me around": eight short cards in everyday words, one per station. The full working (from explain.js)
   stays hidden until someone asks for it. */

const tour = { at: -1, detail: false };

const click = (sel) => $(sel)?.dispatchEvent(new MouseEvent("click", { bubbles: true }));

/* One per station: the topic, what it is like for a programmer, the words to say, and the answer right now. */
const STOPS = [
  {
    topic: "Logic", like: "an if statement", light: "#s1 .switches",
    say: "A student gets the book only if the card is fine, a copy is there, there is no fine and nobody is waiting.",
    now: () => walk.data.logic.reasons.length ? `Not now, because ${walk.data.logic.reasons[0]}.` : "All four are fine, so issue the book.",
    label: "Take the copy away", run: () => $("#s1 [data-prop=Q]").click(),
  },
  {
    topic: "Counting", like: "counting without a long loop", light: "#s2 .say",
    say: "We count how many different sets of books this student can still take.",
    now: () => `${num(walk.data.counting.arrangements_and_selections.combinations.result)} different sets.`,
  },
  {
    topic: "Relations and functions", like: "a lookup in a dictionary", light: "#s3 .chain",
    say: "We connect things. The student leads to a card, and the card leads to a department.",
    now: () => walk.data.relations.this_request.student_chain.join(", then "),
  },
  {
    topic: "Recurrence", like: "a loop that uses the last value", light: "#s4 .weeks",
    say: "We guess next week's copies from this week's copies, then repeat.",
    now: () => `About ${num(walk.data.recurrence.shelf.table[1].iterative)} copies on the shelf next week.`,
  },
  {
    topic: "Graph theory", like: "a map app", light: "#floor svg",
    say: "Rooms are dots and corridors are lines. We find the shortest way to the book.",
    now: () => `Go ${walk.data.graphs.path_and_distances.shortest_path.join(", then ")}.`,
    label: "Close a corridor",
    run: () => { walk.closed.has("C-D") ? walk.closed.delete("C-D") : walk.closed.add("C-D"); floorPlan(); },
  },
  {
    topic: "Optimisation", like: "how AI learns", light: "#bowl",
    say: "We guess how many copies to buy, check how wrong the guess is, and improve it again and again.",
    now: () => `With the budget, buy ${Math.floor(walk.data.optimization.lagrange_multipliers.optimal_x)} more of this book.`,
    label: "Take too big a step", run: () => click(`#s6 [data-rate="${walk.rate === 3 ? 1 : 3}"]`),
  },
];

/* the eight cards, rebuilt each time because the answers follow the chosen student and book */
function cards() {
  const intro = {
    stop: -1, title: "One student, one book", light: "#students",
    body: () => html`<p class="big">${theStudent().name} wants <em>${theBook().title}</em>. Our app answers six simple questions about it, using maths.</p>`,
  };
  const stations = STOPS.map((stop, i) => ({
    stop: i, title: stop.topic, light: stop.light, run: stop.run, label: stop.label, lesson: LESSONS[i],
    body: () => html`
      <p class="where">Think of it as ${stop.like}</p>
      <p class="big">${stop.say}</p>
      <p class="now">${stop.now()}</p>`,
  }));
  const end = {
    stop: 6, title: "That is the whole project", light: "#recap table",
    body: () => html`<p class="big">Can they take it, what else can they take, how is it connected, will it be there, where is it, and should we buy more.</p>`,
  };
  return [intro, ...stations, end];
}

function light(selector) {
  $$(".lit-up").forEach((el) => el.classList.remove("lit-up"));
  const el = selector && $(selector);
  if (!el) return;
  el.classList.add("lit-up");
  const wide = window.innerWidth >= 1100;
  el.scrollIntoView({ behavior: still ? "auto" : "smooth", block: wide ? "center" : "start" });
}

/* put the page back the way it was after "try it" */
function restore(stop) {
  if (stop === 0) renderGate();
  if (stop === 4 && walk.closed.size) { walk.closed.clear(); floorPlan(); }
  if (stop === 5 && walk.rate !== 1) { walk.rate = 1; contour(); }
}

function showStep(i) {
  const list = cards(), card = list[i], before = list[tour.at];
  if (before && before.stop !== card?.stop) { restore(before.stop); tour.detail = false; }
  tour.at = card ? i : -1;
  const el = $("#tour");
  document.body.classList.toggle("touring", Boolean(card));
  el.hidden = !card;
  if (!card) { light(null); return; }
  drawCard(card, list.length);
  light(card.light);
}

function drawCard(card, total) {
  const l = card.lesson;
  put($("#tour"), html`
    <div class="steps">${STOPS.map((_, n) => html`<i class="${n <= card.stop ? "done" : ""}"></i>`)}</div>
    <h2>${card.title}</h2>
    ${card.body()}
    ${l && tour.detail && html`<div class="detail"><p>${l.idea}</p><ol>${l.steps().map((s) => html`<li>${s}</li>`)}</ol><pre><code>${l.code}</code></pre></div>`}
    <div class="row">
      <button class="primary" data-tour="next">${tour.at === total - 1 ? "Finish" : "Next"}</button>
      <button data-tour="back" ${tour.at === 0 ? "disabled" : ""}>Back</button>
      ${card.run && html`<button data-tour="run">${card.label}</button>`}
      ${l && html`<button data-tour="detail">${tour.detail ? "Less" : "More detail"}</button>`}
      <button data-tour="end">Close</button>
    </div>`);
}

document.addEventListener("click", (e) => {
  const t = e.target.closest("[data-tour]");
  if (!t || !walk.data) return;
  const what = t.dataset.tour;
  if (what === "start") { walk.from = null; walk.rate = 1; $("#scanned").hidden = true; floorPlan(); contour(); showStep(0); }
  else if (what === "next") showStep(tour.at + 1);
  else if (what === "back") showStep(tour.at - 1);
  else if (what === "end") showStep(-1);
  else if (what === "detail") { tour.detail = !tour.detail; drawCard(cards()[tour.at], cards().length); }
  else {
    const card = cards()[tour.at];
    card.run();
    setTimeout(() => { if (tour.at >= 0) light(card.light); }, 700);   // the picture was redrawn
  }
});

document.addEventListener("keydown", (e) => {
  if (tour.at < 0 || e.target.matches("input, select, textarea")) return;
  if (e.key === "ArrowRight") { e.preventDefault(); showStep(tour.at + 1); }
  if (e.key === "ArrowLeft" && tour.at > 0) { e.preventDefault(); showStep(tour.at - 1); }
  if (e.key === "Escape") showStep(-1);
});

window.addEventListener("hashchange", () => { if (tour.at >= 0) showStep(-1); });
