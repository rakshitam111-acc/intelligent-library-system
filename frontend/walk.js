"use strict";
/* The walk: pick a student and a book, then read what each of the six units says about that request. */

const walk = {
  lib: null,
  data: null,
  student: Number(localStorage.getItem("vidyora.student")) || 1,
  book: Number(localStorage.getItem("vidyora.book")) || 3,
  relation: "same_department",
  rate: 1,
  closed: new Set(),
  from: null,      // a scanned room sign: start the floor walk there
};

const STATIONS = ["At the gate", "At the shelf", "In the card catalogue", "In the almanac", "On the floor", "At the purchase desk"];
const SPINE = { "CAT-GEN": "#c9d3c2", "CAT-DM": "#b9cbe0", "CAT-ALG": "#c3d9cc", "CAT-AI": "#d9c9e0", "CAT-OPT": "#ead9ae", "CAT-NET": "#bfdadd", "CAT-ARC": "#e0c8c4" };

const theStudent = () => walk.lib.students.find((s) => s.id === walk.student);
const theBook = () => walk.lib.books.find((b) => b.id === walk.book);
const bookById = (id) => walk.lib.books.find((b) => b.id === id);
const short = (title) => title.length > 30 ? `${title.slice(0, 28).trim()}…` : title;

async function loadWalk() {
  walk.lib = await api("/api/library/overview");
  if (!theStudent()) walk.student = walk.lib.students[0].id;
  if (!theBook()) walk.book = walk.lib.books[0].id;
  const firstTime = !$("#shelf button");
  renderPickers();
  if (firstTime) { $("#shelf").classList.add("arriving"); setTimeout(() => $("#shelf").classList.remove("arriving"), 1500); }
  await runWalk();
}

let walkSeq = 0;
async function runWalk() {
  const seq = ++walkSeq;
  const data = await api(`/api/walk/${walk.student}/${walk.book}?relation=${walk.relation}`);
  if (seq !== walkSeq) return;
  walk.data = data;
  walk.closed.clear();
  renderSlip();
  [renderGate, renderShelf, renderCatalogue, renderAlmanac, renderFloor, renderPurchase, renderRecap].forEach((draw) => draw());
}

/* ---------- choosing ---------- */

function renderPickers() {
  put($("#students"), walk.lib.students.map((s) => {
    const note = !s.is_eligible ? "card blocked" : s.has_overdue ? `${s.overdue_days} days overdue` : `${s.active_borrowed} of ${s.borrow_limit} books out`;
    return html`<button role="radio" aria-checked="${s.id === walk.student}" data-student="${s.id}" class="${s.is_eligible && !s.has_overdue ? "" : "flag"}"><b>${s.name}</b><span>${note}</span></button>`;
  }));
  put($("#shelf"), walk.lib.books.map((b, i) => html`<button role="radio" aria-checked="${b.id === walk.book}" data-book="${b.id}"
      style="--spine:${SPINE[b.category_code] || "#d5d9d3"};--tall:${215 + Math.min(b.total_copies, 6) * 12 + (b.title.length % 3) * 8}px;--i:${i}"
      title="${b.title}, ${b.author}. ${b.available_copies} of ${b.total_copies} on the shelf.">
      <span class="book">
        <span class="face front">
          <span class="name">${b.title.split(/:| \(| Vol\./)[0]}</span>
          <span class="copies" aria-label="${b.available_copies} of ${b.total_copies} on the shelf">${Array.from({ length: Math.min(b.total_copies, 8) }, (_, n) => html`<i class="${n < b.available_copies ? "in" : ""}"></i>`)}</span>
        </span>
        <span class="face cover" aria-hidden="true"><b>${b.title}</b><small>${b.author}</small></span>
        <span class="face lid" aria-hidden="true"></span>
      </span>
    </button>`));
}

function choose(kind, id) {
  walk[kind] = id;
  localStorage.setItem(`vidyora.${kind}`, id);
  $$(`[data-${kind}]`).forEach((el) => el.setAttribute("aria-checked", Number(el.dataset[kind]) === id));
  runWalk().catch(fail);
}

/* ---------- the borrow slip ---------- */

const VERDICT = { ISSUE: ["Issue it", "ok"], RESERVE: ["Join the queue", "wait"], QUEUED: ["Already queued", "wait"], REFUSE: ["Not today", "no"] };

function findings() {
  const d = walk.data;
  const c = d.counting.arrangements_and_selections;
  const week = d.recurrence.shelf.table[1].iterative;
  const path = d.graphs.path_and_distances;
  const buy = d.optimization.lagrange_multipliers;
  return [
    d.logic.reasons.length ? d.logic.reasons[0] : "all four conditions hold",
    d.counting.slots_left ? `${num(c.combinations.result)} possible bags of ${c.r_select}` : "bag is already full",
    `chain of ${d.relations.this_request.category_chain.length} in the category order`,
    `about ${num(week)} on the shelf next week`,
    path.shortest_distance ? `${path.shortest_distance} corridor${path.shortest_distance > 1 ? "s" : ""} from the desk` : "right at the desk",
    `buy ${Math.floor(buy.optimal_x)} more of this title`,
  ];
}

function renderSlip() {
  const s = theStudent(), b = theBook(), [label, tone] = VERDICT[walk.data.logic.verdict];
  const today = new Date().toLocaleDateString("en-IN", { day: "numeric", month: "short", year: "numeric" });
  put($("#slip"), html`
    <div class="slip-head"><span>Borrow slip</span><span>${today}</span></div>
    <p class="who"><b>${s.name}</b>${s.usn}, ${s.department}, semester ${s.semester}</p>
    <p class="who"><b>${b.title}</b>${b.author}</p>
    <div class="stamp ${tone}">${label}</div>
    <ol>${findings().map((f, i) => html`<li><button data-go="s${i + 1}"><span>${STATIONS[i]}</span><em>${f}</em></button></li>`)}</ol>
    <figure class="qr"><img src="${qrSrc(s.id, b.id)}" alt="QR code for this walk" width="96" height="96" onerror="this.parentElement.hidden=true"><figcaption>Scan to open this walk on a phone</figcaption></figure>
    <div class="slip-actions">
      ${!HOSTED && walk.data.logic.verdict === "ISSUE" && html`<button class="primary" data-act="issue">Issue this book</button>`}
      ${!HOSTED && walk.data.logic.verdict === "RESERVE" && html`<button class="primary" data-act="reserve">Reserve a copy</button>`}
      <button data-act="print">Print slip</button>
    </div>`);
}

async function act(kind) {
  if (kind === "print") return window.print();
  const res = await api(`/api/library/${kind}`, { student_id: walk.student, book_id: walk.book });
  toast(res.message, !res.success);
  await loadWalk();
}

const heading = (n, title, unit) => html`<header><span class="n">${n}</span><div><h2>${title}</h2><p>Unit ${n}: ${unit}</p></div></header>${explain(n)}`;

/* ---------- 1. logic ---------- */

function renderGate(whatIf) {
  const l = whatIf || walk.data.logic;
  const { P, Q, R, S } = l.inputs;
  const gray = [[false, false], [false, true], [true, true], [true, false]];
  const bits = (v) => v.map(Number).join("");
  const row = (p, q, r, s) => l.truth_table.find((t) => t.P === p && t.Q === q && t.R === r && t.S === s);
  const props = [["P", "Card is valid and has room", P], ["Q", "A copy is on the shelf", Q], ["R", "Overdue or fine pending", R], ["S", "Someone is ahead in the queue", S]];

  put($("#s1"), html`
    ${heading(1, "At the gate: can they take it?", "mathematical logic")}
    <p class="say">${whatIf ? "You are trying a what-if. The slip still shows the real record." : l.reasons.length ? `Held back: ${l.reasons.join("; ")}.` : "Nothing stands in the way."}</p>
    <div class="split">
      <div class="switches">
        ${props.map(([k, text, v]) => html`<label><input type="checkbox" data-prop="${k}" ${v ? "checked" : ""}><b>${k}</b><span>${text}</span></label>`)}
        ${whatIf && html`<button data-act="real">Back to the real record</button>`}
      </div>
      <figure>
        <div class="kmap" role="img" aria-label="Karnaugh map of the decision for all sixteen combinations of P, Q, R and S">
          <span class="corner">PQ \\ RS</span>${gray.map((c) => html`<span class="axis">${bits(c)}</span>`)}
          ${gray.map((r) => html`<span class="axis">${bits(r)}</span>${gray.map((c) => {
            const t = row(r[0], r[1], c[0], c[1]);
            return html`<span class="k ${{ ISSUE: "ok", RESERVE: "wait", DENY: "no" }[t.decision]} ${t.is_current ? "here" : ""}">${t.decision === "DENY" ? "no" : t.decision.toLowerCase()}</span>`;
          })}`)}
        </div>
        <figcaption>All 16 cases. The ring marks this one. Only 1 of 16 allows an issue: P ∧ Q ∧ ¬R ∧ ¬S.</figcaption>
      </figure>
    </div>
    <h3>Proof for this case</h3>
    <ol class="proof">${l.inference_steps.map((s) => html`<li><code>${s.formula}</code><span>${s.rule}: ${s.value}</span></li>`)}</ol>
    ${more("Simplifying the rule with laws of logic", table(["Expression", "Law used", "Value"], l.simplification_chain.map((s) => [s.expression, s.law, s.result ? "true" : "false"])))}
    ${more("Rules of inference on this case", table(["Rule", "Form", "Result"], l.rules_of_inference_summary.map((s) => [s.rule, s.schema, s.outcome])))}
    ${more("Full truth table and equivalence check", html`<p>The raw rule and the simplified rule ${l.equivalence_tautology_verified ? "agree in all 16 rows, so they are equivalent" : "differ"}.</p>
      ${table(["P", "Q", "R", "S", "Raw", "Simplified", "Decision"], l.truth_table.map((t) => [...[t.P, t.Q, t.R, t.S, t.raw_expr, t.simplified_expr].map((v) => v ? "T" : "F"), t.decision.toLowerCase()]), (i) => l.truth_table[i].is_current)}`)}
  `);
}

async function whatIf() {
  const body = { action: "ISSUE" };
  $$("#s1 [data-prop]").forEach((el) => { body[el.dataset.prop] = el.checked; });
  renderGate(await api("/api/units/1-logic", body));
}

/* ---------- 2. counting ---------- */

function renderShelf() {
  const c = walk.data.counting, a = c.arrangements_and_selections, f = c.fundamental_counting;
  const rep = c.combinations_with_repetition, bin = c.binomial_theorem, ind = c.mathematical_induction;
  const first = theStudent().name.split(" ")[0];
  const peak = Math.max(...bin.terms.map((t) => t.value));

  put($("#s2"), html`
    ${heading(2, "At the shelf: what else could go in the bag?", "counting, induction and well ordering")}
    <p class="say">${c.slots_left
      ? html`${first} has room for ${c.slots_left} more. From ${a.n_books} titles on the shelf that makes <strong>${num(a.combinations.result)}</strong> different bags of ${a.r_select}, or <strong>${num(a.permutations.result)}</strong> if the reading order matters.`
      : html`${first} has no room left, so there is exactly <strong>1</strong> possible bag: the empty one.`}</p>
    ${c.sample_bundles.length > 0 && html`<div class="bags">${c.sample_bundles.map((bag) => html`<ul>${bag.map((id) => html`<li style="--spine:${SPINE[bookById(id).category_code] || "#d5d9d3"}">${short(bookById(id).title)}</li>`)}</ul>`)}</div>
      <p class="note">${a.combinations.result > 6 ? "Six of them, listed in order. " : "All of them. "}${a.combinations.formula}</p>`}
    <div class="pair">
      <div><h3>One book from any category</h3><p class="fig">${num(f.sum_rule.result)}</p><p class="note">Sum rule: ${f.sum_rule.formula}</p></div>
      <div><h3>One book from every category</h3><p class="fig">${num(f.product_rule.result)}</p><p class="note">Product rule: ${f.product_rule.formula}</p></div>
      <div><h3>Splitting its ${rep.r_copies} copies over 3 counters</h3><p class="fig">${num(rep.result)}</p><p class="note">Repetition allowed: ${rep.formula}. ${num(rep.positive_allocation_result)} if no counter is left empty.</p></div>
    </div>
    <h3>If each copy is returned late with chance 0.2</h3>
    <div class="bars">${bin.terms.map((t) => html`<div><span>${(t.value * 100).toFixed(1)}%</span><i style="height:${Math.max(2, (t.value / peak) * 90)}px"></i><b>${t.k}</b></div>`)}</div>
    <p class="note">Number of late copies out of ${bin.n}, from the Binomial Theorem. The terms add to ${bin.expansion_sum}.</p>
    <h3>Induction: every new title doubles the possible bags</h3>
    <div class="dominoes">${ind.verification_table.map((r) => html`<span class="${r.verified ? "" : "bad"}"><b>${r.n}</b>${num(r.rhs)}</span>`)}</div>
    <p class="note">True for 0 books: there is 1 bag, the empty one. If k books give 2ᵏ bags, a new book is either left out or put in each of them, so k + 1 books give 2 × 2ᵏ = 2ᵏ⁺¹.</p>
    ${more("Well ordering: who has been overdue the shortest time?", html`<p>${c.well_ordering_principle.proof_argument}</p>`)}
  `);
}

/* ---------- 3. relations ---------- */

function hasse(nodes, edges, lit) {
  const tiers = [...new Set(nodes.map((n) => n.tier))].sort((x, y) => x - y);
  const height = tiers.length * 62 + 10;
  const at = {};
  tiers.forEach((tier, row) => {
    const level = nodes.filter((n) => n.tier === tier);
    level.forEach((n, i) => { at[n.code] = [((i + 1) * 300) / (level.length + 1), height - 36 - row * 62]; });
  });
  return html`<svg class="hasse" viewBox="0 0 300 ${height}" role="img" aria-label="Hasse diagram">
    ${edges.map((e) => html`<line class="${lit.includes(e.from) && lit.includes(e.to) ? "lit" : ""}" x1="${at[e.from][0]}" y1="${at[e.from][1]}" x2="${at[e.to][0]}" y2="${at[e.to][1]}"/>`)}
    ${nodes.map((n) => html`<g class="${lit.includes(n.code) ? "lit" : ""}"><rect x="${at[n.code][0] - 48}" y="${at[n.code][1] - 14}" width="96" height="28" rx="14"/><text x="${at[n.code][0]}" y="${at[n.code][1] + 4}">${n.code.replace("CAT-", "")}</text><title>${n.name}</title></g>`)}
  </svg>`;
}

function renderCatalogue() {
  const r = walk.data.relations, req = r.this_request, m = r.relation_matrix_analysis, f = r.functions_analysis, pig = r.pigeonhole_principle;
  const me = theStudent().usn, row = m.labels.indexOf(me);
  const modes = { same_department: "same department as", same_semester: "same semester as", senior_or_equal: "junior to or is", borrow_limit_leq: "lower borrow limit than or is" };
  const arrow = (names, values) => html`<div class="chain">${values.map((v, i) => html`${i > 0 && html`<i>${names[i - 1]}</i>`}<span>${v}</span>`)}</div>`;
  const yes = (v) => v ? "yes" : "no";

  put($("#s3"), html`
    ${heading(3, "In the card catalogue: how is everything related?", "relations and functions")}
    <p class="say">Two functions in a row take ${theStudent().name.split(" ")[0]} to a department, and two more take the book to a wing.</p>
    ${arrow(["f", "g"], req.student_chain)}
    ${arrow(["h", "k"], req.book_chain)}
    ${table(["Function", "One to one", "Onto", "Has an inverse"], [f.f_student_to_card, f.g_card_to_dept, f.h_book_to_category].map((x) => [x.definition, yes(x.injective), yes(x.surjective), yes(x.invertible)]))}
    <p class="note">f has an inverse, so card ${req.student_chain[1]} leads straight back to ${req.student_chain[0]}.</p>

    <h3>Pigeon-hole: ${pig.pigeons_N} students want ${pig.holes_M} cop${pig.holes_M === 1 ? "y" : "ies"}</h3>
    <p>${pig.collision_guaranteed
      ? `Some copy has to serve at least ${pig.min_guaranteed_in_one_hole} of them, so somebody waits.`
      : "There are enough copies for each of them to get their own."}</p>

    <h3>Who is related to whom</h3>
    <p class="inline">Relation: x has the <select data-relation aria-label="Relation">${Object.entries(modes).map(([k, v]) => html`<option value="${k}" ${k === m.mode ? "selected" : ""}>${v}</option>`)}</select> y</p>
    <div class="split">
      <figure>
        <div class="matrix" style="--n:${m.labels.length}" role="img" aria-label="Zero-one matrix of the relation">
          ${m.matrix.map((line, i) => line.map((v, j) => html`<span class="${v ? "one" : ""} ${i === row || j === row ? "mine" : ""}" title="${m.names[i]} and ${m.names[j]}">${v}</span>`))}
        </div>
        <figcaption>Zero-one matrix. The shaded row and column are ${me}.</figcaption>
      </figure>
      <ul class="ticks">
        ${["reflexive", "symmetric", "antisymmetric", "transitive"].map((p) => html`<li class="${m.properties[p] ? "on" : ""}">${p}: ${yes(m.properties[p])}</li>`)}
        <li><b>${m.properties.is_equivalence_relation ? "An equivalence relation" : m.properties.is_partial_order ? "A partial order" : "Neither an equivalence nor a partial order"}</b></li>
      </ul>
    </div>
    ${m.partitions.length > 0 && html`<div class="drawers">${m.partitions.map((p) => html`<div class="${p.members.some((x) => x.usn === me) ? "open" : ""}"><b>${p.partition_key}</b>${p.members.map((x) => html`<span>${x.name}</span>`)}</div>`)}</div>`}
    <div class="split">
      <figure>${hasse(r.hasse_diagram.nodes, r.hasse_diagram.covering_edges, req.category_chain)}<figcaption>Hasse diagram of categories. The path leads up to this book's category.</figcaption></figure>
      <figure>${hasse(r.priority_hasse_diagram.nodes, r.priority_hasse_diagram.covering_edges, [theBook().priority_level])}<figcaption>Priority levels, a total order. This book is marked ${theBook().priority_level}.</figcaption></figure>
    </div>
    ${more("Cartesian products and the borrowing relation", html`<p>Students × books has ${r.cartesian_products.S_cross_B_size} possible pairs. ${r.cartesian_products.borrowing_relation_R_pairs.length} of them are in the borrowing relation. This pair is ${req.already_borrowed_pair ? "already one of them" : "not one of them yet"}.</p>
      ${table(["Student", "Book", "Status"], r.cartesian_products.borrowing_relation_R_pairs.map((p) => [p.student_name, p.book_title, p.status.toLowerCase()]))}`)}
  `);
}

/* ---------- 4. recurrence ---------- */

function renderAlmanac() {
  const r = walk.data.recurrence, a = r.assumptions;
  const seq = (x) => x.table.map((t) => t.iterative);
  put($("#s4"), html`
    ${heading(4, "In the almanac: will a copy be there next week?", "recurrence relations")}
    <p class="say">The shelf count for this book settles near <strong>${num(r.settles_at)}</strong> of ${a.total_copies} copies.</p>
    <div class="weeks">${r.shelf.table.map((t) => html`<div><span class="stack">${Array.from({ length: a.total_copies }, (_, i) => {
      const fill = Math.max(0, Math.min(1, t.iterative - i));
      return html`<i style="--fill:${(fill * 100).toFixed(0)}%"></i>`;
    })}</span><b>${num(t.iterative)}</b><small>${t.period === 0 ? "today" : `week ${t.period}`}</small></div>`)}</div>
    <p><code>${r.shelf.recurrence}</code></p>
    <p>Solved: <code>${r.shelf.closed_form_solution}</code></p>
    <p class="note">Assumed: ${a.weekly_return_rate * 100}% of copies out come back each week, and ${num(a.weekly_take_up * 100)}% of the copies on the shelf are taken (from its demand score).</p>
    <h3>Interest in this book, second order</h3>
    ${lineChart([{ name: "usual interest (two different roots)", color: "#6d8fb5", values: seq(r.interest) }, { name: "after a new edition (repeated root)", color: "#b5895f", values: seq(r.fading) }], { xLabel: "weeks" })}
    ${table(["", "Usual", "New edition"], [
      ["Characteristic equation", r.interest.characteristic_equation, r.fading.characteristic_equation],
      ["Closed form", r.interest.closed_form_solution, r.fading.closed_form_solution],
    ])}
    ${more("Week by week: iteration against the closed form", table(["Week", "Shelf (iterated)", "Shelf (formula)", "Usual", "New edition"], r.shelf.table.map((t, i) => [t.period, num(t.iterative), num(t.closed_form), num(r.interest.table[i].iterative), num(r.fading.table[i].iterative)])))}
    ${more("Searching the catalogue by halving", html`<p><code>${r.search.recurrence}</code> gives <code>${r.search.closed_form}</code>. Finding one copy among ${r.search.catalog_size} takes ${r.search.exact_comparisons} comparisons.</p>`)}
  `);
}

/* ---------- 5. graphs ---------- */

function reach(nodes, edges, from) {
  const parent = { [from]: null }, queue = [from];
  while (queue.length) {
    const u = queue.shift();
    for (const [a, b] of edges) {
      const v = a === u ? b : b === u ? a : null;
      if (v && !(v in parent)) { parent[v] = u; queue.push(v); }
    }
  }
  return parent;
}

function renderFloor() {
  const g = walk.data.graphs, net = g.undirected_network, bi = g.biconnectivity, huff = g.huffman_prefix_codes;
  const dir = g.directed_recommendation_graph, sc = g.self_complementary_analysis, path = g.path_and_distances;
  const pairs = (edges) => edges.length ? edges.map((e) => `${e.from} to ${e.to}`).join(", ") : "none";

  put($("#s5"), html`
    ${heading(5, "On the floor: how do we reach it?", "graph theory")}
    <div id="floor"></div>
    <div class="pair">
      <div><h3>Blocks</h3><ul>${bi.blocks.map((b) => html`<li>${b.id}: ${b.vertices.join(", ")}</li>`)}</ul></div>
      <div><h3>Block graph</h3><p>${pairs(bi.block_graph.edges)}</p><h3>Cut-point graph</h3><p>${pairs(bi.cut_point_graph.edges)}</p></div>
      <div><h3>Degrees</h3><p>${net.degree_sequence.join(", ")}</p><p class="note">They add to ${net.handshaking_lemma.sum_of_degrees}, twice the ${net.edge_count} corridors.</p></div>
    </div>
    <h3>The shelf label as a prefix code</h3>
    <div class="barcode" aria-label="Huffman bit stream of the ISBN">${[...huff.encoded_bitstream].map((bit) => html`<i class="${bit === "1" ? "one" : ""}"></i>`)}</div>
    <p>ISBN ${huff.input_message} takes <strong>${huff.huffman_total_bits} bits</strong> instead of ${huff.ascii_8bit_total_bits} in plain 8-bit text, and decodes back ${huff.roundtrip_verified ? "exactly" : "wrongly"}.</p>
    ${more("Huffman code table", table(["Symbol", "Times", "Code"], huff.code_table.map((c) => [c.symbol, c.frequency, c.code])))}
    ${more("Walk, distances and subgraph", html`<p>A walk may repeat rooms: ${path.sample_walk.join(" ")}. A path may not: ${path.shortest_path.join(" ")}. The graph is ${net.is_connected ? "connected" : "not connected"}.</p>
      <p>Subgraph on the route: rooms ${path.shortest_path.join(", ")} with ${Math.max(0, path.shortest_path.length - 1)} corridors.</p>
      ${table(["", ...path.distance_matrix_labels], path.distance_matrix.map((r, i) => [path.distance_matrix_labels[i], ...r]))}`)}
    ${more("Directed graph of what to read next", html`<p>From general computing to the archive: ${dir.directed_path_gen_to_arc.join(", then ").replaceAll("CAT-", "")}.</p>
      ${table(["Category", "Arrows in", "Arrows out"], dir.degrees.map((d) => [d.node.replace("CAT-", ""), d.in_degree, d.out_degree]))}`)}
    ${more("Self-complementary graph", html`<p>The path ${sc.vertices.join(", ")} has edges ${sc.edges.map((e) => e.join("")).join(", ")}. Its complement has ${sc.complement_edges.map((e) => e.join("")).join(", ")}. ${sc.is_self_complementary ? "The two have the same shape, so the graph is self-complementary." : sc.reason}</p>`)}
  `);
  floorPlan();
}

/* ---------- 6. optimisation ---------- */

function contour() {
  const o = walk.data.optimization, { a, b, c, x0, y0 } = o.coefficients;
  const run = o.gradient_descent_experiments[walk.rate];
  const span = Math.max(x0, y0) * 1.25;
  const W = 420, H = 320;
  const px = (v) => W / 2 + ((v - x0) / span) * (H / 2);
  const py = (v) => H / 2 - ((v - y0) / span) * (H / 2);
  // level set of a dx² + b dy² + c dx dy = k, drawn in polar form
  const ring = (k) => Array.from({ length: 73 }, (_, i) => {
    const t = (i / 72) * 2 * Math.PI, cos = Math.cos(t), sin = Math.sin(t);
    const r = Math.sqrt(k / (a * cos * cos + b * sin * sin + c * cos * sin));
    return `${px(x0 + r * cos)},${py(y0 + r * sin)}`;
  }).join(" ");
  const start = a * x0 * x0 + b * y0 * y0 + c * x0 * y0;

  put($("#descent"), html`
    <div class="choices" role="radiogroup" aria-label="Learning rate">${o.gradient_descent_experiments.map((e, i) => html`<button role="radio" aria-checked="${i === walk.rate}" data-rate="${i}">rate ${e.learning_rate}</button>`)}</div>
    <div class="split">
      <figure>
        <canvas id="bowl" width="840" height="640" aria-label="The loss as a bowl, with a ball rolling down it. Drag to turn."></canvas>
        <figcaption>The same loss in 3D. Drag to turn the bowl.</figcaption>
      </figure>
      <figure>
        <svg class="contour" viewBox="0 0 ${W} ${H}" role="img" aria-label="Contours of the loss with the gradient descent path">
          ${[1, 0.65, 0.4, 0.22, 0.1, 0.03].map((f) => html`<polygon points="${ring(start * f)}"/>`)}
          <polyline points="${run.trajectory.map((p) => `${px(p.x)},${py(p.y)}`).join(" ")}"/>
          ${run.trajectory.slice(0, 20).map((p) => html`<circle cx="${px(p.x)}" cy="${py(p.y)}" r="2.6"/>`)}
          <circle class="start" cx="${px(0)}" cy="${py(0)}" r="6"/><circle class="end" cx="${px(x0)}" cy="${py(y0)}" r="6"/>
          <text x="${px(0) + 10}" y="${py(0) + 4}">buy nothing</text><text x="${px(x0) + 10}" y="${py(y0) - 8}">best (${num(x0)}, ${num(y0)})</text>
        </svg>
        <figcaption>Across: extra copies of this book. Up: extra copies of its partner.</figcaption>
      </figure>
    </div>
    <div class="split">
      <div>
        <p class="fig">${{ CONVERGED: "reaches the best point", SLOW_CONVERGENCE: "too slow", DIVERGING: "overshoots and drifts away", DIVERGED: "blows up" }[run.status]}</p>
        <p>After ${run.iterations_recorded} steps it is at (${num(run.final_x)}, ${num(run.final_y)}) with loss ${num(run.final_loss)}.</p>
      </div>
      <div>${lineChart([{ name: "loss at each step", color: "#6d8fb5", values: run.trajectory.map((p) => p.loss) }], { width: 320, height: 150, xLabel: "steps" })}</div>
    </div>`);
  startBowl();
}

function budgetPlot() {
  const o = walk.data.optimization, l = o.lagrange_multipliers, q = o.assumptions;
  const alpha = Number(l.objective.match(/x\^([\d.]+)/)[1]), beta = Number(l.objective.match(/y\^([\d.]+)/)[1]);
  const maxX = q.budget / q.price_this, maxY = q.budget / q.price_partner;
  const W = 420, H = 250;
  const px = (v) => 34 + (v / maxX) * (W - 50), py = (v) => H - 28 - (v / maxY) * (H - 44);
  const curve = Array.from({ length: 90 }, (_, i) => {
    const x = (maxX * (i + 1)) / 90, y = (l.optimal_utility / x ** alpha) ** (1 / beta);
    return y <= maxY ? `${px(x)},${py(y)}` : null;
  }).filter(Boolean).join(" ");
  return html`<svg class="budget" viewBox="0 0 ${W} ${H}" role="img" aria-label="Budget line touching the best utility curve">
    <polygon points="${px(0)},${py(0)} ${px(maxX)},${py(0)} ${px(0)},${py(maxY)}"/>
    <line x1="${px(0)}" y1="${py(maxY)}" x2="${px(maxX)}" y2="${py(0)}"/>
    <polyline points="${curve}"/>
    <circle cx="${px(l.optimal_x)}" cy="${py(l.optimal_y)}" r="6"/>
    <text x="${px(l.optimal_x) + 10}" y="${py(l.optimal_y) - 8}">(${num(l.optimal_x)}, ${num(l.optimal_y)})</text>
    <text x="${W - 16}" y="${H - 8}" text-anchor="end">this book</text><text x="6" y="12">partner</text>
  </svg>`;
}

function renderPurchase() {
  const o = walk.data.optimization, f = o.loss_function, h = o.hessian_and_convexity, l = o.lagrange_multipliers, q = o.assumptions;
  put($("#s6"), html`
    ${heading(6, "At the purchase desk: should we buy more?", "optimisation for AI")}
    <p class="say">With ₹${num(q.budget)}, the best split is <strong>${Math.floor(l.optimal_x)}</strong> more of this book and <strong>${Math.floor(l.optimal_y)}</strong> of <em>${o.partner.title}</em>.</p>
    <p class="note">Two different questions are answered below. Gradient descent finds how many copies are needed. Lagrange multipliers find the best way to spend a fixed budget, which gives the split above.</p>
    <h3>Walking downhill to the number of copies needed</h3>
    <p><code>${f.formula}</code></p>
    <div id="descent"></div>
    <div class="pair">
      <div><h3>Gradient at the start</h3><p class="fig">(${num(f.gradient_at_eval[0])}, ${num(f.gradient_at_eval[1])})</p><p class="note">${f.partial_dx}<br>${f.partial_dy}</p></div>
      <div><h3>Hessian</h3><div class="hessian">${h.matrix.flat().map((v) => html`<span>${num(v)}</span>`)}</div><p class="note">Eigenvalues ${h.eigenvalues.map(num).join(" and ")}</p></div>
      <div><h3>Shape</h3><p>${h.classification}.</p><p class="note">${h.extremum_type}. Steps above ${h.max_stable_learning_rate} are unstable.</p></div>
    </div>
    <h3>Lagrange multipliers: spending exactly the budget</h3>
    <div class="split">
      <figure>${budgetPlot()}<figcaption>The best point is where the curve just touches the budget line.</figcaption></figure>
      <div><p><code>${l.lagrangian}</code></p><p>λ = ${l.lambda_shadow_price}: roughly how much more satisfaction one extra rupee buys.</p>
        <p class="note">${h.convex_set_note} Prices of ₹${q.price_this} and ₹${q.price_partner} and the budget are assumed.</p></div>
    </div>
    <h3>${theStudent().name.split(" ")[0]} might like next</h3>
    <div class="next">${walk.data.next_reads.map((n) => html`<button data-pick="${n.book_id}"><b>${n.title}</b><span>${n.reason}</span></button>`)}</div>
  `);
  contour();
}

/* ---------- events ---------- */

$("#view-walk").addEventListener("click", (e) => {
  const t = e.target.closest("[data-student],[data-book],[data-go],[data-act],[data-edge],[data-rate],[data-pick]");
  if (!t) return;
  const d = t.dataset;
  if (d.student) choose("student", Number(d.student));
  else if (d.book) choose("book", Number(d.book));
  else if (d.pick) { choose("book", Number(d.pick)); $("#shelf").scrollIntoView({ block: "center" }); }
  else if (d.go) $(`#${d.go}`).scrollIntoView();
  else if (d.edge) { walk.closed.has(d.edge) ? walk.closed.delete(d.edge) : walk.closed.add(d.edge); floorPlan(); }
  else if (d.rate) { walk.rate = Number(d.rate); contour(); }
  else if (d.act === "reopen") { walk.closed.clear(); floorPlan(); }
  else if (d.act === "desk") { walk.from = null; $("#scanned").hidden = true; floorPlan(); }
  else if (d.act === "real") renderGate();
  else act(d.act).catch(fail);
});

$("#view-walk").addEventListener("keydown", (e) => {
  const way = e.target.closest("[data-edge]");
  if (way && (e.key === "Enter" || e.key === " ")) { e.preventDefault(); const id = way.dataset.edge; way.dispatchEvent(new MouseEvent("click", { bubbles: true })); $(`[data-edge="${id}"]`)?.focus(); }
});

$("#view-walk").addEventListener("change", (e) => {
  if (e.target.matches("[data-prop]")) whatIf().catch(fail);
  if (e.target.matches("[data-relation]")) {
    walk.relation = e.target.value;
    api(`/api/walk/${walk.student}/${walk.book}?relation=${walk.relation}`).then((d) => { walk.data.relations = d.relations; renderCatalogue(); }).catch(fail);
  }
});
