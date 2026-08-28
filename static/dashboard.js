/* Hunter dashboard — Phase 1: editable tracker.
 *
 * Renders the jobs table from GET /api/jobs; every text cell is inline-editable
 * and persists via PATCH /api/jobs/{id}. Status is a dropdown, Applied a
 * yes/no toggle. Patches are debounced so typing doesn't fire per keystroke.
 */

const STATUS_VALUES = [
  "found",
  "saved",
  "shortlisted",
  "ready_for_review",
  "applied",
  "interview",
  "rejected",
];

const COLUMNS = [
  { key: "company", label: "Company", type: "text" },
  { key: "role", label: "Role", type: "text" },
  { key: "match_percent", label: "Match %", type: "number" },
  { key: "pay", label: "Pay", type: "text" },
  { key: "applied", label: "Applied", type: "toggle" },
  { key: "status", label: "Status", type: "select" },
  { key: "date_found", label: "Date Found", type: "readonly" },
  { key: "notes", label: "Notes", type: "textarea" },
  { key: "extra_1", label: "Extra 1", type: "text" },
  { key: "extra_2", label: "Extra 2", type: "text" },
  { key: "extra_3", label: "Extra 3", type: "text" },
];

const PATCH_DEBOUNCE_MS = 400;

let jobs = [];

// --- helpers ---------------------------------------------------------------

const statusLine = document.getElementById("status-line");

function setStatus(message, isError = false) {
  statusLine.textContent = message;
  statusLine.classList.toggle("error", isError);
  if (message) {
    clearTimeout(setStatus.timer);
    setStatus.timer = setTimeout(() => (statusLine.textContent = ""), 4000);
  }
}

function displayValue(value) {
  return value === null || value === undefined ? "" : String(value);
}

// --- API -------------------------------------------------------------------

async function fetchJobs() {
  try {
    const res = await fetch("/api/jobs");
    if (!res.ok) throw new Error(`GET /api/jobs → ${res.status}`);
    jobs = await res.json();
    renderTable();
  } catch (err) {
    setStatus(`Could not load jobs: ${err.message}`, true);
  }
}

// One in-flight timer per (job, field) so rapid keystrokes collapse into a
// single PATCH. Select/toggle changes call patchNow instead (no debounce).
const patchTimers = new Map();

function queuePatch(job, field, value) {
  const key = `${job.id}:${field}`;
  clearTimeout(patchTimers.get(key));
  patchTimers.set(
    key,
    setTimeout(() => patchNow(job, field, value), PATCH_DEBOUNCE_MS)
  );
}

async function patchNow(job, field, value) {
  patchTimers.delete(`${job.id}:${field}`);
  try {
    const res = await fetch(`/api/jobs/${job.id}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ [field]: value }),
    });
    if (!res.ok) {
      const body = await res.json().catch(() => ({}));
      throw new Error(body.error || `${res.status}`);
    }
    const updated = await res.json();
    // The server may have derived fields (applied, date_applied) from a
    // status change — merge its row back over our local copy.
    Object.assign(job, updated);
    rerenderRow(job);
  } catch (err) {
    setStatus(`Save failed for ${field}: ${err.message}`, true);
    await fetchJobs(); // re-sync with what the server actually has
  }
}

// --- rendering -------------------------------------------------------------

function renderTable() {
  const head = document.getElementById("jobs-head-row");
  head.innerHTML = "";
  for (const col of COLUMNS) {
    const th = document.createElement("th");
    th.textContent = col.label;
    head.appendChild(th);
  }

  const body = document.getElementById("jobs-body");
  body.innerHTML = "";
  document
    .getElementById("empty-state")
    .classList.toggle("hidden", jobs.length > 0);

  for (const job of jobs) body.appendChild(renderRow(job));
}

function renderRow(job) {
  const tr = document.createElement("tr");
  tr.dataset.jobId = job.id;
  for (const col of COLUMNS) {
    tr.appendChild(renderCell(job, col));
  }
  return tr;
}

function rerenderRow(job) {
  const tr = document.querySelector(`tr[data-job-id="${job.id}"]`);
  if (tr) tr.replaceWith(renderRow(job));
}

function renderCell(job, col) {
  const td = document.createElement("td");
  switch (col.type) {
    case "select":
      return statusCell(td, job, col);
    case "toggle":
      return appliedCell(td, job);
    case "readonly":
      td.textContent = displayValue(job[col.key]);
      td.className = "readonly";
      return td;
    default:
      return editableCell(td, job, col);
  }
}

// Text/number/textarea cells: click swaps in an input; commit on Enter or
// blur; Escape cancels.
function editableCell(td, job, col) {
  td.className = "editable";
  if (col.type === "textarea") td.classList.add("notes-cell");
  td.textContent = displayValue(job[col.key]);
  td.tabIndex = 0;

  td.addEventListener("click", () => {
    if (td.querySelector("input, textarea")) return;
    const original = displayValue(job[col.key]);

    const input = document.createElement(
      col.type === "textarea" ? "textarea" : "input"
    );
    if (col.type === "number") {
      input.type = "number";
      input.min = 0;
      input.max = 100;
    }
    input.value = original;
    input.rows = 3;
    td.textContent = "";
    td.appendChild(input);
    input.focus();
    input.setSelectionRange(input.value.length, input.value.length);

    let finished = false;
    const commit = () => {
      if (finished) return;
      finished = true;
      const raw = input.value;
      const value =
        col.type === "number"
          ? raw === ""
            ? null
            : Number(raw)
          : raw;
      const changed = displayValue(value) !== original;
      td.textContent = displayValue(value);
      if (changed) {
        job[col.key] = value;
        queuePatch(job, col.key, value);
      }
    };
    const cancel = () => {
      if (finished) return;
      finished = true;
      td.textContent = original;
    };

    input.addEventListener("blur", commit);
    input.addEventListener("keydown", (event) => {
      if (event.key === "Escape") {
        event.preventDefault();
        cancel();
      } else if (event.key === "Enter" && col.type !== "textarea") {
        event.preventDefault();
        input.blur(); // runs commit via the blur handler
      }
    });
  });

  return td;
}

function statusCell(td, job) {
  td.className = "editable status-cell";
  const select = document.createElement("select");
  for (const value of STATUS_VALUES) {
    const option = document.createElement("option");
    option.value = value;
    option.textContent = value;
    option.selected = value === job.status;
    select.appendChild(option);
  }
  td.appendChild(select);
  select.addEventListener("change", () => {
    job.status = select.value;
    // applied is derived from status server-side; the PATCH response
    // re-syncs the local row and rerenders the Applied cell.
    patchNow(job, "status", select.value);
  });
  return td;
}

function appliedCell(td, job) {
  td.className = "editable applied-cell";
  const select = document.createElement("select");
  for (const value of ["no", "yes"]) {
    const option = document.createElement("option");
    option.value = value;
    option.textContent = value;
    option.selected = value === (job.applied || "no");
    select.appendChild(option);
  }
  td.appendChild(select);
  select.addEventListener("change", () => {
    job.applied = select.value;
    patchNow(job, "applied", select.value);
  });
  return td;
}

// --- boot ------------------------------------------------------------------

fetchJobs();
