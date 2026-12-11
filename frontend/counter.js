"use strict";
/* The counter: day to day library work and data entry. Staff features appear after signing in. */

const isStaff = () => store.user && ["ADMIN", "LIBRARIAN"].includes(store.user.role);
const field = (name, label, attrs = "") => html`<label>${label}<input name="${name}" ${new Safe(attrs)}></label>`;
const day = (iso) => new Date(iso).toLocaleDateString("en-IN", { day: "numeric", month: "short" });

function accountPanel() {
  if (store.user) {
    return html`<section><h2>Signed in</h2><p>${store.user.name}, ${store.user.role.toLowerCase()}.</p><button data-do="signout">Sign out</button></section>`;
  }
  return html`<section><h2>Sign in</h2>
    <form data-form="login">${field("username", "Username", "required autocomplete='username'")}${field("password", "Password", "type='password' required autocomplete='current-password'")}<button class="primary">Sign in</button></form>
    <p class="note">Demo: librarian / lib123, admin / admin123, or a USN with student123.</p>
    ${more("New student? Register", html`<form data-form="register">
      ${field("username", "USN", "required minlength='3'")}${field("full_name", "Full name", "required minlength='2'")}${field("email", "Email", "type='email' required")}
      ${field("password", "Password", "type='password' required minlength='6'")}${field("department", "Department", "value='CSE' required")}${field("semester", "Semester", "type='number' min='1' max='8' value='3'")}
      <button>Register</button></form>`)}
  </section>`;
}

async function renderCounter() {
  const root = $("#view-counter");
  if (HOSTED) {
    put(root, html`<h1>The counter</h1><p class="lede">Data entry, returns, fines and accounts need the Python server, which this hosted page does not have.</p>
      <h2>Test everything</h2>
      <p><a href="https://codespaces.new/neonjava/Vidyora?ref=vidyora-ui">Start your own copy in GitHub Codespaces</a>. It needs a free GitHub account, takes a few minutes the first time, and is yours alone.</p>
      <p>When it is ready, open the <b>Ports</b> tab and click the globe next to port 8000. Sign in here as <code>admin</code> / <code>admin123</code> or <code>librarian</code> / <code>lib123</code>.</p>
      <p class="note">These are throwaway demo accounts with sample data. Delete the codespace when you finish.</p>`);
    return;
  }
  const lib = await api("/api/library/overview");
  const open = lib.borrowings.filter((b) => b.status !== "RETURNED");
  const waiting = lib.reservations.filter((r) => r.status === "WAITING");
  const staff = isStaff();
  const [health, audit, mail] = staff
    ? await Promise.all([api("/api/analytics/overview"), api("/api/audit-logs"), api("/api/notifications")])
    : [null, null, null];
  const users = store.user?.role === "ADMIN" ? (await api("/api/admin/users")).users : null;

  put(root, html`
    <h1>The counter</h1>
    <p class="lede">${lib.kpis.available_copies} of ${lib.kpis.total_copies} copies are on the shelf. ${lib.kpis.overdue_borrowings} loans are overdue and ${lib.kpis.waiting_reservations} people are waiting.</p>
    <div class="desk">
      ${accountPanel()}
      <section><h2>Find a book</h2>
        <form data-form="search">${field("q", "Title, author or topic", "required")}<button>Search</button></form>
        <div id="found"></div>
      </section>

      <section class="wide"><h2>Books out now</h2>
        ${table(["Student", "Book", "Due", "Status", ""], open.map((l) => [l.student_name, l.book_title, day(l.due_at), l.status === "OVERDUE" ? `overdue, ₹${l.fine_amount}` : "on time",
          html`<button data-do="return" data-id="${l.id}">Return</button> <button data-do="renew" data-id="${l.id}">Renew</button>`]))}
      </section>

      <section class="wide"><h2>Students</h2>
        ${table(["Name", "USN", "Books", "Fine", ""], lib.students.map((s) => [s.name, s.usn, `${s.active_borrowed} of ${s.borrow_limit}`, `₹${s.fine_balance}`,
          html`<button data-do="toggle" data-id="${s.id}">${s.is_eligible ? "Block card" : "Unblock card"}</button> ${s.fine_balance > 0 && html`<button data-do="pay" data-id="${s.id}">Collect fine</button>`}`]))}
        ${more("Add a student", html`<form data-form="student">
          ${field("usn", "USN", "required minlength='3'")}${field("card_id", "Card number", "required minlength='3'")}${field("name", "Name", "required minlength='2'")}
          ${field("department", "Department", "required minlength='2'")}${field("semester", "Semester", "type='number' min='1' max='8' value='3'")}${field("borrow_limit", "Borrow limit", "type='number' min='1' max='10' value='4'")}
          <button class="primary">Add student</button></form>`)}
      </section>

      <section><h2>Add books</h2>
        ${more("One book", html`<form data-form="book">
          ${field("isbn", "ISBN", "required minlength='5'")}${field("title", "Title", "required minlength='2'")}${field("author", "Author", "required minlength='2'")}
          <label>Category<select name="category_code">${lib.categories.map((c) => html`<option value="${c.code}">${c.name}</option>`)}</select></label>
          ${field("total_copies", "Copies", "type='number' min='1' max='50' value='3'")}${field("demand_score", "Demand (1 to 100)", "type='number' min='1' max='100' value='70'")}
          <button class="primary">Add book</button></form>`)}
        ${more("Many books from CSV", html`<form data-form="csv"><label>CSV text<textarea name="csv_text" rows="5" required>isbn,title,author,category_code,total_copies
</textarea></label><button>Import</button></form>`)}
        ${more("QR label for a book", html`<label>Book<select data-qr><option value="">Choose a book</option>${lib.books.map((b) => html`<option value="${b.id}">${b.title}</option>`)}</select></label><div id="qr"></div>`)}
      </section>

      <section><h2>Scan to check in or out</h2>
        <form data-form="scan">${field("code", "Book code or ISBN", "required minlength='2'")}${field("student_code", "Student USN")}<button>Scan</button></form>
      </section>

      <section class="wide"><h2>Waiting list</h2>
        ${waiting.length ? table(["Place", "Student", "Book", ""], waiting.map((r) => [r.priority_rank, r.student_name, r.book_title, html`<button data-do="cancel" data-id="${r.id}">Cancel</button>`])) : html`<p>Nobody is waiting.</p>`}
      </section>

      ${staff && html`
      <section class="wide"><h2>Stock that needs attention</h2>
        ${table(["Book", "On shelf", "Waiting", "Suggested purchase"], health.inventory_alerts.map((a) => [a.title, `${a.available_copies} of ${a.total_copies}`, a.waiting_reservations, a.recommended_restock]))}
        <p>Overdue rate ${health.summary.overdue_rate_pct}%, unpaid fines ₹${health.summary.total_outstanding_fines_inr}.</p>
        <button data-do="remind">Send due reminders</button> <button data-do="sweep">Mark overdue loans</button>
        ${more(`Reminders sent (${mail.notifications.length})`, table(["To", "Subject"], mail.notifications.map((n) => [n.recipient_name, n.subject])))}
        ${more("Activity record", table(["Who", "Action", "Details"], audit.audit_logs.map((a) => [a.actor_username, a.action.toLowerCase().replaceAll("_", " "), a.details])))}
      </section>`}

      ${users && html`<section class="wide"><h2>Accounts</h2>
        ${table(["Username", "Name", "Role", ""], users.map((u) => [u.username, u.name,
          html`<select data-role="${u.id}" aria-label="Role of ${u.username}">${["ADMIN", "LIBRARIAN", "STUDENT"].map((r) => html`<option ${r === u.role ? "selected" : ""}>${r}</option>`)}</select>`,
          html`<button data-do="active" data-id="${u.id}">${u.is_active ? "Disable" : "Enable"}</button>`]))}
        ${more("Add an account", html`<form data-form="user">${field("username", "Username", "required minlength='3'")}${field("full_name", "Full name", "required")}${field("email", "Email", "type='email' required")}${field("password", "Password", "type='password' required minlength='6'")}
          <label>Role<select name="role"><option>LIBRARIAN</option><option>ADMIN</option></select></label><button>Add account</button></form>`)}
      </section>`}

      <section><h2>Start the demo again</h2><p class="note">Puts the sample students, books and loans back. Everything you added is removed.</p><button data-do="reset">Reset sample data</button></section>
    </div>`);
}

const ACTIONS = {
  return: (id) => api("/api/library/return", { borrowing_id: id }),
  renew: (id) => api("/api/library/renew", { borrowing_id: id }),
  toggle: (id) => api(`/api/library/students/${id}/toggle-eligibility`, {}),
  pay: (id) => api("/api/library/fines/pay", { student_id: id }),
  cancel: (id) => api(`/api/library/reservations/${id}/cancel`, {}),
  remind: () => api("/api/notifications/send-reminders", {}),
  sweep: () => api("/api/library/overdue/sweep", {}),
  active: (id) => api(`/api/admin/users/${id}/toggle-active`, {}, "PATCH"),
  reset: () => api("/api/library/reset", {}),
};

const FORMS = {
  login: async (v) => { const r = await api("/api/auth/login", v); signIn(r.token, r.user); return { message: `Signed in as ${r.user.name}.` }; },
  register: async (v) => { const r = await api("/api/auth/register", { ...v, semester: Number(v.semester) }); if (r.token) signIn(r.token, r.user); return { message: "Registered." }; },
  student: (v) => api("/api/library/students", { ...v, semester: Number(v.semester), borrow_limit: Number(v.borrow_limit) }),
  book: (v) => api("/api/library/books", { ...v, total_copies: Number(v.total_copies), demand_score: Number(v.demand_score) }),
  csv: async (v) => { const r = await api("/api/library/books/import-csv", v); return { message: `Imported ${r.imported_count}, skipped ${r.skipped_count}, errors ${r.error_count}.` }; },
  scan: (v) => api("/api/library/scan", { code: v.code, student_code: v.student_code || null }),
  user: (v) => api("/api/admin/users", v),
};

$("#view-counter").addEventListener("click", async (e) => {
  const t = e.target.closest("[data-do]");
  if (!t) return;
  try {
    if (t.dataset.do === "signout") signOut();
    else {
      const res = await ACTIONS[t.dataset.do](Number(t.dataset.id));
      toast(res.message || (res.sent_count !== undefined ? `Sent ${res.sent_count} reminders.` : "Done."), res.success === false);
    }
    await renderCounter();
  } catch (err) { fail(err); }
});

$("#view-counter").addEventListener("submit", async (e) => {
  e.preventDefault();
  const form = e.target, kind = form.dataset.form;
  const values = Object.fromEntries(new FormData(form));
  try {
    if (kind === "search") {
      const res = await api(`/api/ai/search?q=${encodeURIComponent(values.q)}`);
      put($("#found"), res.results.length
        ? html`<ul>${res.results.map((b) => html`<li><b>${b.title}</b>, ${b.author}. ${b.available_copies} on the shelf. <small>${b.match_reason}</small></li>`)}</ul>`
        : html`<p>No book matches that. Try a topic such as graphs or optimisation.</p>`);
      return;
    }
    const res = await FORMS[kind](values);
    toast(res.message || "Saved.", res.success === false);
    await renderCounter();
  } catch (err) { fail(err); }
});

$("#view-counter").addEventListener("change", async (e) => {
  const el = e.target;
  if (el.matches("[data-qr]")) {
    if (el.value) put($("#qr"), html`<img src="/api/library/books/${el.value}/qr" alt="QR label" width="180" height="180">`);
  } else if (el.matches("[data-role]")) {
    try { await api(`/api/admin/users/${el.dataset.role}/role`, { role: el.value }, "PATCH"); toast("Role changed."); } catch (err) { fail(err); }
    await renderCounter().catch(fail);
  }
});

/* ---------- which view ---------- */

function route() {
  const [name, first, second] = location.hash.slice(1).split("/");
  const view = name === "counter" || name === "kit" ? name : "walk";
  // QR codes: #walk/<student>/<book>, #card/<student>, #tag/<book>, #room/<id>
  const scan = ["card", "tag", "room"].includes(name) ? { kind: name, id: first } : null;
  if (name === "walk" && Number(first) && Number(second)) { remember("student", Number(first)); remember("book", Number(second)); }
  if (name === "card" && Number(first)) remember("student", Number(first));
  if (name === "tag" && Number(first)) remember("book", Number(first));
  walk.from = name === "room" ? first : null;
  $("#scanned").hidden = true;
  for (const v of ["walk", "counter", "kit"]) $(`#view-${v}`).hidden = view !== v;
  $$("[data-view]").forEach((a) => a.toggleAttribute("aria-current", a.dataset.view === view));
  window.scrollTo(0, 0);
  const show = { walk: () => loadWalk().then(() => scan && showScan(scan)), counter: renderCounter, kit: renderKit };
  show[view]().catch(fail);
}

window.addEventListener("hashchange", route);
route();
