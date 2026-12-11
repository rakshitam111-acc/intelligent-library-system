"use strict";
/* The maths in plain words, for programmers: the idea, the live numbers worked out, the line of code, and
   the questions an examiner is likely to ask. Code lines are copied from backend/engines. */

const LESSONS = [
  {
    ask: "May this student take this book?",
    maths: "Propositional logic",
    idea: "It is an if statement. Each condition is a true or false value, and the rule joins them with AND (∧) and NOT (¬).",
    steps: () => {
      const { P, Q, R, S } = walk.data.logic.inputs, t = (v) => v ? "true" : "false";
      return [
        `P (card is fine) = ${t(P)}, Q (copy on shelf) = ${t(Q)}, R (overdue or fine) = ${t(R)}, S (someone ahead) = ${t(S)}.`,
        "Issue = P AND Q AND (NOT R) AND (NOT S).",
        `= ${t(P)} AND ${t(Q)} AND ${t(!R)} AND ${t(!S)} = ${t(P && Q && !R && !S)}.`,
      ];
    },
    file: "backend/engines/unit1_logic.py",
    code: "can_issue = p and q and (not r) and (not s)",
    qa: [
      ["Why call it logic and not just an if?", "It is the same thing. Writing it as propositions lets us simplify the rule with De Morgan's law and prove, over all 16 cases, that the short form means the same."],
      ["What is the K-map?", "The truth table folded into a 4 by 4 grid, so you can see which cases allow an issue."],
    ],
  },
  {
    ask: "How many different sets of books could they still take?",
    maths: "Combinations and permutations",
    idea: "Count the choices without listing them. A combination ignores order, a permutation counts it.",
    steps: () => {
      const a = walk.data.counting.arrangements_and_selections, n = a.n_books, r = a.r_select;
      if (!r) return ["There is no room for another book, so there is only 1 choice: take nothing."];
      const down = Array.from({ length: r }, (_, i) => n - i).join(" × "), up = Array.from({ length: r }, (_, i) => r - i).join(" × ");
      return [
        `${n} titles are available and there is room for ${r}.`,
        `If order matters: ${down} = ${num(a.permutations.result)}.`,
        `Order does not matter in a bag, so divide by ${up}: ${num(a.combinations.result)} bags.`,
      ];
    },
    file: "backend/engines/unit2_combinatorics.py",
    code: "combinations = math.comb(n_books, r_select)",
    qa: [
      ["Why divide?", "The same books picked in a different order are the same bag, and r books can be ordered in r! ways."],
      ["What is induction doing here?", "It proves that n books always give 2ⁿ possible bags, not just for the sizes we tried."],
    ],
  },
  {
    ask: "How are students, cards, books and categories connected?",
    maths: "Relations and functions",
    idea: "A relation is a set of pairs, like a join table. A function gives each input exactly one output, like a lookup in a dictionary.",
    steps: () => {
      const t = walk.data.relations.this_request;
      return [
        `f(${t.student_chain[0]}) = ${t.student_chain[1]}, then g(${t.student_chain[1]}) = ${t.student_chain[2]}. Doing one after the other is composition.`,
        "f never gives two students the same card, so we can run it backwards. That is the inverse.",
        "The grid of 0s and 1s is the relation: 1 means the row student is related to the column student.",
      ];
    },
    file: "backend/engines/unit3_relations.py",
    code: "symmetric = all(matrix[i][j] == matrix[j][i] for i in range(n) for j in range(n))",
    qa: [
      ["Why is \"same department\" an equivalence relation?", "You are in your own department (reflexive), it works both ways (symmetric) and it chains (transitive). So it splits students into separate groups."],
      ["What is a Hasse diagram?", "A picture of an ordering with the obvious shortcuts removed. Here it shows which category builds on which."],
    ],
  },
  {
    ask: "How many copies will be on the shelf in the coming weeks?",
    maths: "Recurrence relations",
    idea: "A loop where each value is made from the one before it. The closed form is a formula that jumps straight to week n.",
    steps: () => {
      const r = walk.data.recurrence, a = r.assumptions, rows = r.shelf.table;
      // four decimals, as the engine uses, so the sums below add up on a calculator
      const c = Number((1 - a.weekly_take_up - a.weekly_return_rate).toFixed(4)), d = num(a.weekly_return_rate * a.total_copies);
      return [
        `Next week = ${c} × this week + ${d}.`,
        `Week 1 = ${c} × ${num(rows[0].iterative)} + ${d} = ${num(rows[1].iterative)}.`,
        `Week 2 = ${c} × ${num(rows[1].iterative)} + ${d} = ${num(rows[2].iterative)}. It settles near ${num(r.settles_at)}.`,
      ];
    },
    file: "backend/engines/unit4_recurrence.py",
    code: "iterative_seq.append(c * iterative_seq[-1] + d)",
    qa: [
      ["Where do those two numbers come from?", "They are our modelling choices: half of the loaned copies return each week (loans are 14 days), and the take-up is the demand score divided by 200."],
      ["What is the characteristic equation for?", "When a value depends on the last two values, solving that quadratic gives the formula for any week."],
    ],
  },
  {
    ask: "What is the shortest way to the book, and what if a corridor closes?",
    maths: "Graph theory",
    idea: "Rooms are nodes and corridors are edges. Breadth first search looks at rooms 1 step away, then 2, and so on.",
    steps: () => {
      const p = walk.data.graphs.path_and_distances, ids = p.distance_matrix_labels;
      const from = p.distance_matrix[ids.indexOf(p.source)];
      const rings = [1, 2, 3].map((n) => `${n} away: ${ids.filter((_, i) => from[i] === n).join(", ")}`).filter((s) => !s.endsWith(": "));
      return [`Start at the desk, room ${p.source}.`, `${rings.join(". ")}.`, `The book is in room ${p.target}, so the path is ${p.shortest_path.join(" to ")}.`];
    },
    file: "backend/engines/unit5_graphs.py",
    code: "dist[v] = dist[u] + 1",
    qa: [
      ["What are a cut-point and a bridge?", "A room or a corridor that, if removed, splits the library into pieces. They are the single points of failure."],
      ["What is the barcode?", "A Huffman code: symbols used often get shorter bit patterns, and no code is the start of another, so it decodes without separators."],
    ],
  },
  {
    ask: "How many more copies should we buy?",
    maths: "Gradient descent and Lagrange multipliers",
    idea: "Make a score for how wrong an order is. The gradient says which way the score rises, so step the other way and repeat. This is how machine learning models are trained.",
    steps: () => {
      const o = walk.data.optimization, g = o.loss_function.gradient_at_eval, run = o.gradient_descent_experiments[1];
      const q = o.assumptions, l = o.lagrange_multipliers;
      const [, a, b] = l.objective.match(/x\^([\d.]+) · y\^([\d.]+)/);
      return [
        `Start by buying nothing: (0, 0). The slope there is (${num(g[0])}, ${num(g[1])}).`,
        `New point = old point − ${run.learning_rate} × slope = (${num(-run.learning_rate * g[0])}, ${num(-run.learning_rate * g[1])}). Repeat ${run.iterations_recorded} times to reach (${num(run.final_x)}, ${num(run.final_y)}).`,
        `With a budget, this book gets the share ${a} ÷ (${a} + ${b}) of ₹${num(q.budget)}. At ₹${q.price_this} a copy that is ${num(l.optimal_x)} copies.`,
      ];
    },
    file: "backend/engines/unit6_optimization.py",
    code: "x_next = x - lr * gx",
    qa: [
      ["What happens if the learning rate is too big?", "Each step jumps past the bottom and lands higher, so the loss grows instead of shrinking."],
      ["Why only one answer?", "The Hessian is positive definite, so the surface is a single bowl with one lowest point."],
    ],
  },
];

let explainAll = false;

function explain(n) {
  const l = LESSONS[n - 1];
  return html`<details class="explain" ${explainAll ? "open" : ""}>
    <summary>What is the maths doing?</summary>
    <p class="idea">${l.idea}</p>
    <h4>With the numbers on this page</h4>
    <ol>${l.steps().map((s) => html`<li>${s}</li>`)}</ol>
    <h4>In the code, <small>${l.file}</small></h4>
    <pre><code>${l.code}</code></pre>
    <h4>Common questions</h4>
    <dl>${l.qa.map(([q, a]) => html`<dt>${q}</dt><dd>${a}</dd>`)}</dl>
  </details>`;
}

/* the end of the scroll: everything on one screen */
function renderRecap() {
  const answers = findings();
  put($("#recap"), html`
    <h2>So what is the maths actually doing?</h2>
    <p class="say">A librarian has six questions about one request. Each unit of the course answers one.</p>
    ${table(["The question", "The maths", "Answer right now"], LESSONS.map((l, i) => [l.ask, l.maths, answers[i]]))}
    <h3>How it is built</h3>
    <div class="flow">
      <span><b>Database</b>students, books, loans</span>
      <span><b>backend/walk.py</b>turns them into inputs</span>
      <span><b>Six engines</b>plain Python, one per unit</span>
      <span><b>This page</b>JSON drawn as pictures</span>
    </div>
    <p class="note">The maths is not decoration: the same logic function that draws station 1 is the one that allows or refuses a real issue at the counter.</p>
    <button class="primary" data-explain>${explainAll ? "Hide the explanations" : "Open every explanation"}</button>`);
}

document.addEventListener("click", (e) => {
  if (!e.target.closest("[data-explain]")) return;
  explainAll = !explainAll;
  $$(".explain").forEach((d) => { d.open = explainAll; });
  $$("[data-explain]").forEach((b) => { b.textContent = explainAll ? "Hide the explanations" : b.dataset.label || "Open every explanation"; });
  if (explainAll) $("#s1").scrollIntoView();
});
