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

function apiErrorMessage(body, status) {
  // FastAPI raises HTTPException with {"detail": ...}; other routes use
  // {"error": ...}. Read whichever is present.
  if (body && typeof body === "object") {
    if (body.error) return body.error;
    if (body.detail) return String(body.detail);
  }
  return String(status);
}

// --- API -------------------------------------------------------------------

async function fetchJobs() {
  try {
    const res = await fetch("/api/jobs?sort=match_percent:desc");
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
      throw new Error(apiErrorMessage(body, res.status));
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
  const thActions = document.createElement("th");
  thActions.textContent = "Actions";
  thActions.style.whiteSpace = "nowrap";
  head.appendChild(thActions);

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
  tr.appendChild(actionsCell(job));
  return tr;
}

function rerenderRow(job) {
  const tr = document.querySelector(`tr[data-job-id="${job.id}"]`);
  if (tr) tr.replaceWith(renderRow(job));
}

function matchClass(value) {
  const n = value === null || value === undefined || value === "" ? null : Number(value);
  if (n === null || Number.isNaN(n)) return "match-none";
  if (n >= 70) return "match-high";
  if (n >= 50) return "match-mid";
  return "match-low";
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
      if (col.key === "match_percent") return matchPercentCell(td, job, col);
      return editableCell(td, job, col);
  }
}

function matchPercentCell(td, job, col) {
  td.className = "editable match-cell " + matchClass(job[col.key]);
  const val = displayValue(job[col.key]);
  td.textContent = val === "" ? "—" : val + "%";
  if (job.match_reasoning) {
    td.title = job.match_reasoning;
    td.classList.add("has-reasoning");
  }
  td.tabIndex = 0;

  td.addEventListener("click", () => {
    if (td.querySelector("input")) return;
    // If reasoning exists, toggle expand under the row; otherwise allow edit
    if (job.match_reasoning) {
      toggleReasoningRow(job);
      return;
    }
    // Fall through to inline edit for unscored/empty reasoning
    startNumberEdit(td, job, col);
  });
  // Also allow direct edit via double-click even when reasoning exists
  td.addEventListener("dblclick", (e) => {
    e.stopPropagation();
    if (td.querySelector("input")) return;
    // Close any open reasoning
    closeReasoningRow(job);
    startNumberEdit(td, job, col);
  });
  return td;
}

function startNumberEdit(td, job, col) {
  if (td.querySelector("input, textarea")) return;
  const original = displayValue(job[col.key]);
  const input = document.createElement("input");
  input.type = "number";
  input.min = 0;
  input.max = 100;
  input.value = original;
  td.textContent = "";
  td.appendChild(input);
  input.focus();
  input.setSelectionRange(input.value.length, input.value.length);
  let finished = false;
  const commit = () => {
    if (finished) return;
    finished = true;
    const raw = input.value;
    const value = raw === "" ? null : Number(raw);
    const changed = displayValue(value) !== original;
    td.textContent = displayValue(value) === "" ? "—" : displayValue(value) + "%";
    td.className = "editable match-cell " + matchClass(value);
    if (job.match_reasoning) { td.title = job.match_reasoning; td.classList.add("has-reasoning"); }
    if (changed) {
      job[col.key] = value;
      queuePatch(job, col.key, value);
    }
  };
  const cancel = () => {
    if (finished) return;
    finished = true;
    td.textContent = original === "" ? "—" : original + "%";
    td.className = "editable match-cell " + matchClass(job[col.key]);
    if (job.match_reasoning) { td.title = job.match_reasoning; td.classList.add("has-reasoning"); }
  };
  input.addEventListener("blur", commit);
  input.addEventListener("keydown", (event) => {
    if (event.key === "Escape") { event.preventDefault(); cancel(); }
    else if (event.key === "Enter") { event.preventDefault(); input.blur(); }
  });
}

function closeReasoningRow(job) {
  const existing = document.querySelector(`tr.reasoning-row[data-job-id="${job.id}"]`);
  if (existing) existing.remove();
}
function closeAllReasoningRows() {
  document.querySelectorAll("tr.reasoning-row").forEach((el) => el.remove());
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

function actionsCell(job) {
  const td = document.createElement("td");
  td.className = "actions-cell";
  td.style.whiteSpace = "nowrap";
  td.style.minWidth = "160px";

  const clBtn = document.createElement("button");
  clBtn.textContent = job.cover_letter ? "Edit Letter" : "Cover Letter";
  clBtn.title = job.cover_letter ? "View / edit cover letter" : "Generate cover letter";
  clBtn.className = job.cover_letter ? "action-btn has-letter" : "action-btn";
  clBtn.style.marginRight = "6px";
  clBtn.addEventListener("click", () => openCoverModal(job));
  td.appendChild(clBtn);

  const applyBtn = document.createElement("button");
  // Phase 8 will enable real apply; for Phase 7 show disabled placeholder
  const canApply = ["shortlisted", "ready_for_review", "found", "saved"].includes(job.status);
  applyBtn.textContent = job.status === "ready_for_review" ? "Resume" : "Apply";
  applyBtn.className = "action-btn apply-btn";
  applyBtn.disabled = !canApply || !job.url;
  applyBtn.title = !job.url ? "No apply URL" : canApply ? "Apply to this job" : `Cannot apply from status "${job.status}"`;
  // Click handler: auto by default, preview on Ctrl/Cmd+click
  applyBtn.addEventListener("click", (e) => {
    if (e.ctrlKey || e.metaKey) return; // document listener handles preview
    if (typeof window.triggerApply === "function") window.triggerApply(job, "auto");
    else setStatus("Apply pipeline lands in Phase 8 — use Cover Letter for now", false);
  });
  td.appendChild(applyBtn);

  // Phase 9: when handed off (ready_for_review), show "Mark as applied" for manual submit
  if (job.status === "ready_for_review") {
    const markBtn = document.createElement("button");
    markBtn.textContent = "Mark as applied";
    markBtn.title = "You submitted manually — mark the tracker as applied";
    markBtn.className = "action-btn mark-btn";
    markBtn.style.marginLeft = "6px";
    markBtn.style.background = "#e6f4ea";
    markBtn.style.borderColor = "#a3d9b1";
    markBtn.style.color = "#1e7a34";
    markBtn.addEventListener("click", async () => {
      if (!confirm(`Mark "${job.role} at ${job.company}" as applied?`)) return;
      markBtn.disabled = true;
      markBtn.textContent = "Marking…";
      try {
        const res = await fetch(`/api/jobs/${job.id}`, {
          method: "PATCH",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ status: "applied" }),
        });
        const body = await res.json().catch(() => ({}));
        if (!res.ok) throw new Error(apiErrorMessage(body, res.status));
        Object.assign(job, body);
        setStatus(`Job ${job.id} marked as applied`);
        rerenderRow(job);
        // also refresh full table to ensure filters/sort correct
        await fetchJobs();
      } catch (err) {
        setStatus(`Mark failed: ${err.message}`, true);
        markBtn.disabled = false;
        markBtn.textContent = "Mark as applied";
      }
    });
    td.appendChild(markBtn);
  }

  // Per-job apply progress line (Phase 8)
  if (job._applyState) {
    const prog = document.createElement("div");
    prog.className = "apply-progress placeholder";
    prog.style.fontSize = "0.75rem";
    prog.style.marginTop = "4px";
    prog.textContent = job._applyState;
    td.appendChild(prog);
  }

  return td;
}

function toggleReasoningRow(job) {
  const existing = document.querySelector(`tr.reasoning-row[data-job-id="${job.id}"]`);
  if (existing) { existing.remove(); return; }
  closeAllReasoningRows();
  const tr = document.querySelector(`tr[data-job-id="${job.id}"]`);
  if (!tr) return;
  const detail = document.createElement("tr");
  detail.className = "reasoning-row";
  detail.dataset.jobId = job.id;
  const td = document.createElement("td");
  td.colSpan = COLUMNS.length + 1;
  td.className = "reasoning-cell";
  const badge = job.profile_used ? ` · Profile: ${escapeHtml(job.profile_used)}` : "";
  const score = job.match_percent !== null && job.match_percent !== undefined ? `Match ${job.match_percent}%` : "Unscored";
  td.innerHTML = `<strong>${escapeHtml(score)}${badge}</strong> — ${escapeHtml(job.match_reasoning || "")}`;
  detail.appendChild(td);
  tr.after(detail);
}

// Keep original toggleReasoningRow alias for matchPercentCell compatibility (overridden above)
// (no-op duplicate removed)



// --- CV upload & editing (Phase 2) -----------------------------------------

const cvModal = document.getElementById("cv-modal");
const cvModalBody = document.getElementById("cv-modal-body");
const btnCv = document.getElementById("btn-cv");
let cv = null;

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function field(labelText, input) {
  const wrap = el("label", "field");
  wrap.appendChild(el("span", "field-label", labelText));
  wrap.appendChild(input);
  return wrap;
}

function fieldInput(name, value) {
  const input = document.createElement("input");
  input.id = `cv-${name}`;
  input.value = value || "";
  return input;
}

function textInput(name, value) {
  const input = document.createElement("input");
  input.dataset.k = name;
  input.value = value || "";
  return input;
}

async function loadCv() {
  try {
    const res = await fetch("/api/cv");
    if (!res.ok) throw new Error(`GET /api/cv → ${res.status}`);
    const body = await res.json();
    cv = body.cv || null;
  } catch (err) {
    cv = null;
  }
  return cv;
}

function openCvModal() {
  cvModal.classList.remove("hidden");
  renderCvModal();
}

function closeCvModal() {
  cvModal.classList.add("hidden");
}

function renderCvModal() {
  cvModalBody.innerHTML = "";
  cvModalBody.appendChild(uploadSection());
  if (cv) cvModalBody.appendChild(editorSection(cv));
}

// Upload area: always visible at the top of the modal.
function uploadSection() {
  const box = el("div", "cv-upload");
  const fileLabel = field("CV file (.pdf or .docx)", document.createElement("input"));
  fileLabel.querySelector("input").type = "file";
  fileLabel.querySelector("input").accept = ".pdf,.docx";

  const uploadBtn = el("button", "primary", "Upload & Parse");
  uploadBtn.type = "button";
  uploadBtn.addEventListener("click", async () => {
    const input = fileLabel.querySelector("input");
    const file = input.files && input.files[0];
    if (!file) {
      setStatus("Choose a file first", true);
      return;
    }
    uploadBtn.disabled = true;
    uploadBtn.textContent = "Parsing…";
    try {
      const data = new FormData();
      data.append("file", file);
      const res = await fetch("/api/cv/upload", { method: "POST", body: data });
      const body = await res.json();
      if (!res.ok) throw new Error(apiErrorMessage(body, res.status));
      cv = body.cv;
      setStatus(`Parsed CV for ${cv.full_name || "unknown"}`);
      renderCvModal();
    } catch (err) {
      setStatus(`Upload failed: ${err.message}`, true);
      uploadBtn.disabled = false;
      uploadBtn.textContent = "Upload & Parse";
    }
  });

  box.append(fileLabel, uploadBtn);
  return box;
}

// Editable review form for the parsed CV.
function editorSection(c) {
  const form = el("div", "cv-editor");

  const identity = [
    ["full_name", c.full_name, "Full name"],
    ["email", c.email, "Email"],
    ["phone", c.phone, "Phone"],
    ["linkedin_url", c.linkedin_url, "LinkedIn URL"],
  ];
  for (const [name, value, label] of identity) {
    form.appendChild(field(label, fieldInput(name, value)));
  }

  const skills = stringListEditor("list-editor", "skill-row", "Add skill", c.skills || []);
  skills.classList.add("cv-block");
  form.appendChild(el("h3", "cv-block-title", "Skills"));
  form.appendChild(skills);

  form.appendChild(el("h3", "cv-block-title", "Experience"));
  form.appendChild(experienceEditor(c.experience || []));

  form.appendChild(el("h3", "cv-block-title", "Education"));
  form.appendChild(educationEditor(c.education || []));

  const saveBtn = el("button", "primary", "Save");
  saveBtn.type = "button";
  saveBtn.addEventListener("click", async () => {
    saveBtn.disabled = true;
    try {
      const res = await fetch("/api/cv", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(collectCv()),
      });
      const body = await res.json();
      if (!res.ok) throw new Error(apiErrorMessage(body, res.status));
      cv = body.cv;
      setStatus("CV saved");
      renderCvModal();
    } catch (err) {
      setStatus(`Save failed: ${err.message}`, true);
      saveBtn.disabled = false;
    }
  });
  form.appendChild(saveBtn);
  return form;
}

// List-of-strings editor: inputs with remove buttons + an "add" button.
function stringListEditor(containerClass, rowClass, addLabel, items) {
  const wrap = el("div", containerClass);
  const list = el("div", "list-rows");

  const addRow = (value) => {
    const row = el("div", rowClass);
    const input = document.createElement("input");
    input.value = value || "";
    const remove = el("button", "remove-btn", "×");
    remove.type = "button";
    remove.addEventListener("click", () => row.remove());
    row.append(input, remove);
    list.appendChild(row);
  };

  (items || []).forEach(addRow);
  const addBtn = el("button", "add-btn", addLabel);
  addBtn.type = "button";
  addBtn.addEventListener("click", () => addRow(""));
  wrap.append(list, addBtn);
  return wrap;
}

function experienceEditor(items) {
  const wrap = el("div", "experience-editor");
  const list = el("div", "list-rows");

  const addItem = (item) => {
    const card = el("div", "experience-item group-card");
    const head = el("div", "group-head");
    head.appendChild(el("span", "group-title", "Experience"));
    const remove = el("button", "remove-btn", "×");
    remove.type = "button";
    remove.addEventListener("click", () => card.remove());
    head.appendChild(remove);

    const title = field("Title", textInput("title", item && item.title));
    const company = field("Company", textInput("company", item && item.company));
    const dates = field("Dates", textInput("dates", item && item.dates));
    const bullets = stringListEditor(
      "bullets",
      "bullet-row",
      "Add bullet",
      (item && item.bullets) || []
    );
    bullets.classList.add("cv-block");

    card.append(head, title, company, dates, bullets);
    list.appendChild(card);
  };

  (items || []).forEach(addItem);
  const addBtn = el("button", "add-btn", "Add experience");
  addBtn.type = "button";
  addBtn.addEventListener("click", () => addItem({}));
  wrap.append(list, addBtn);
  return wrap;
}

function educationEditor(items) {
  const wrap = el("div", "education-editor");
  const list = el("div", "list-rows");

  const addItem = (item) => {
    const card = el("div", "education-item group-card");
    const head = el("div", "group-head");
    head.appendChild(el("span", "group-title", "Education"));
    const remove = el("button", "remove-btn", "×");
    remove.type = "button";
    remove.addEventListener("click", () => card.remove());
    head.appendChild(remove);

    const degree = field("Degree", textInput("degree", item && item.degree));
    const school = field("School", textInput("school", item && item.school));
    const year = field("Year", textInput("year", item && item.year));

    card.append(head, degree, school, year);
    list.appendChild(card);
  };

  (items || []).forEach(addItem);
  const addBtn = el("button", "add-btn", "Add education");
  addBtn.type = "button";
  addBtn.addEventListener("click", () => addItem({}));
  wrap.append(list, addBtn);
  return wrap;
}

function collectCv() {
  const get = (selector) => {
    const node = cvModalBody.querySelector(selector);
    return node ? node.value.trim() : "";
  };
  const skills = [...cvModalBody.querySelectorAll(".skill-row input")]
    .map((input) => input.value.trim())
    .filter(Boolean);
  const experience = [...cvModalBody.querySelectorAll(".experience-item")].map((item) => ({
    title: item.querySelector('[data-k="title"]').value.trim(),
    company: item.querySelector('[data-k="company"]').value.trim(),
    dates: item.querySelector('[data-k="dates"]').value.trim(),
    bullets: [...item.querySelectorAll(".bullet-row input")]
      .map((input) => input.value.trim())
      .filter(Boolean),
  }));
  const education = [...cvModalBody.querySelectorAll(".education-item")].map((item) => ({
    degree: item.querySelector('[data-k="degree"]').value.trim(),
    school: item.querySelector('[data-k="school"]').value.trim(),
    year: item.querySelector('[data-k="year"]').value.trim(),
  }));
  return {
    full_name: get("#cv-full_name"),
    email: get("#cv-email"),
    phone: get("#cv-phone"),
    linkedin_url: get("#cv-linkedin_url"),
    skills,
    experience,
    education,
  };
}

// --- profiles (Phase 3) ----------------------------------------------------

const profilesModal = document.getElementById("profiles-modal");
const profilesModalBody = document.getElementById("profiles-modal-body");
const btnProfiles = document.getElementById("btn-profiles");
let profiles = [];

async function fetchProfiles() {
  const res = await fetch("/api/profiles");
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    throw new Error(apiErrorMessage(body, res.status));
  }
  profiles = await res.json();
  return profiles;
}

function openProfilesModal() {
  profilesModal.classList.remove("hidden");
  renderProfilesModal();
}

function closeProfilesModal() {
  profilesModal.classList.add("hidden");
}

async function renderProfilesModal() {
  profilesModalBody.innerHTML = "";
  const addCard = profilesAddForm();
  profilesModalBody.appendChild(addCard);

  const listTitle = el("h3", "cv-block-title", `Saved profiles (${profiles.length})`);
  profilesModalBody.appendChild(listTitle);

  if (profiles.length === 0) {
    profilesModalBody.appendChild(el("p", "placeholder", "No profiles yet — add one above."));
    return;
  }

  const list = el("div", "profiles-list");
  for (const p of profiles) {
    list.appendChild(profileRow(p));
  }
  profilesModalBody.appendChild(list);
}

function profilesAddForm() {
  const box = el("div", "cv-upload");
  box.appendChild(el("h3", null, "Add profile"));
  const nameInput = document.createElement("input");
  nameInput.placeholder = "Name e.g. Backend Engineer";
  nameInput.id = "profile-new-name";
  const kwInput = document.createElement("input");
  kwInput.placeholder = "Keywords comma-separated e.g. python, sql, fastapi, docker";
  kwInput.id = "profile-new-keywords";
  const summaryInput = document.createElement("textarea");
  summaryInput.placeholder = "Tailored summary for cover letters (optional)";
  summaryInput.rows = 3;
  summaryInput.id = "profile-new-summary";

  box.appendChild(field("Name *", nameInput));
  box.appendChild(field("Target keywords (comma-separated)", kwInput));
  box.appendChild(field("CV summary", summaryInput));

  const createBtn = el("button", "primary", "Create profile");
  createBtn.type = "button";
  createBtn.addEventListener("click", async () => {
    const name = nameInput.value.trim();
    if (!name) {
      setStatus("Profile name is required", true);
      return;
    }
    createBtn.disabled = true;
    createBtn.textContent = "Creating…";
    try {
      const res = await fetch("/api/profiles", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          name,
          target_keywords: kwInput.value.trim(),
          cv_summary: summaryInput.value.trim(),
        }),
      });
      const body = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(apiErrorMessage(body, res.status));
      setStatus(`Profile "${body.name}" created`);
      await fetchProfiles();
      await renderProfilesModal();
    } catch (err) {
      setStatus(`Create failed: ${err.message}`, true);
    } finally {
      createBtn.disabled = false;
      createBtn.textContent = "Create profile";
    }
  });
  box.appendChild(createBtn);
  return box;
}

function profileRow(p) {
  const card = el("div", "group-card profile-card");
  card.dataset.profileId = p.id;

  // View mode elements
  const head = el("div", "group-head");
  head.appendChild(el("span", "group-title", p.name));
  const actions = el("div", "profile-actions");
  const editBtn = el("button", null, "Edit");
  editBtn.type = "button";
  const delBtn = el("button", "remove-btn", "Delete");
  delBtn.type = "button";
  delBtn.textContent = "Delete";
  delBtn.style.width = "auto";
  delBtn.style.padding = "4px 10px";
  actions.append(editBtn, delBtn);
  head.appendChild(actions);
  card.appendChild(head);

  const kw = el("p", "profile-kw", null);
  kw.innerHTML = `<strong>Keywords:</strong> ${escapeHtml(p.target_keywords || "—")}`;
  card.appendChild(kw);
  if (p.cv_summary) {
    const sum = el("p", "profile-summary", null);
    sum.innerHTML = `<strong>Summary:</strong> ${escapeHtml(p.cv_summary)}`;
    card.appendChild(sum);
  }
  const meta = el("p", "profile-meta placeholder", `Created ${displayValue(p.created_at)}`);
  meta.style.fontSize = "0.8rem";
  card.appendChild(meta);

  editBtn.addEventListener("click", () => {
    card.replaceWith(profileEditRow(p));
  });

  delBtn.addEventListener("click", async () => {
    if (!confirm(`Delete profile "${p.name}"? Jobs that used it will keep their history (profile_id cleared).`)) return;
    try {
      const res = await fetch(`/api/profiles/${p.id}`, { method: "DELETE" });
      const body = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(apiErrorMessage(body, res.status));
      setStatus(`Profile "${p.name}" deleted`);
      await fetchProfiles();
      await renderProfilesModal();
    } catch (err) {
      setStatus(`Delete failed: ${err.message}`, true);
    }
  });

  return card;
}

function profileEditRow(p) {
  const card = el("div", "group-card profile-card editing");
  const nameInput = document.createElement("input");
  nameInput.value = p.name || "";
  const kwInput = document.createElement("input");
  kwInput.value = p.target_keywords || "";
  const summaryInput = document.createElement("textarea");
  summaryInput.value = p.cv_summary || "";
  summaryInput.rows = 3;

  card.appendChild(field("Name *", nameInput));
  card.appendChild(field("Target keywords (comma-separated)", kwInput));
  card.appendChild(field("CV summary", summaryInput));

  const row = el("div", "profile-actions");
  const saveBtn = el("button", "primary", "Save");
  saveBtn.type = "button";
  const cancelBtn = el("button", null, "Cancel");
  cancelBtn.type = "button";
  row.append(saveBtn, cancelBtn);
  card.appendChild(row);

  cancelBtn.addEventListener("click", () => {
    card.replaceWith(profileRow(p));
  });

  saveBtn.addEventListener("click", async () => {
    const name = nameInput.value.trim();
    if (!name) {
      setStatus("Profile name is required", true);
      return;
    }
    saveBtn.disabled = true;
    try {
      const res = await fetch(`/api/profiles/${p.id}`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          name,
          target_keywords: kwInput.value.trim(),
          cv_summary: summaryInput.value.trim(),
        }),
      });
      const body = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(apiErrorMessage(body, res.status));
      setStatus(`Profile "${body.name}" updated`);
      await fetchProfiles();
      await renderProfilesModal();
    } catch (err) {
      setStatus(`Update failed: ${err.message}`, true);
      saveBtn.disabled = false;
    }
  });

  return card;
}

function escapeHtml(s) {
  return String(s)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

// --- companies (Phase 4) ---------------------------------------------------

const companiesModal = document.getElementById("companies-modal");
const companiesModalBody = document.getElementById("companies-modal-body");
const btnCompanies = document.getElementById("btn-companies");
let companies = [];

async function fetchCompanies() {
  const res = await fetch("/api/companies");
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    throw new Error(apiErrorMessage(body, res.status));
  }
  companies = await res.json();
  return companies;
}

function openCompaniesModal() {
  companiesModal.classList.remove("hidden");
  renderCompaniesModal();
}

function closeCompaniesModal() {
  companiesModal.classList.add("hidden");
}

function atsBadgeClass(ats) {
  if (ats === "greenhouse") return "ats-greenhouse";
  if (ats === "lever") return "ats-lever";
  return "ats-unsupported";
}

function atsHint(url, ats) {
  if (ats === "unsupported") {
    return 'Paste a Greenhouse (<code>boards.greenhouse.io/…</code> or <code>boards.eu.greenhouse.io/…</code>) or Lever (<code>jobs.lever.co/…</code>) URL — other ATS boards aren\u2019t readable in v1. You pasted: ' + escapeHtml(url || "—");
  }
  return "";
}

async function renderCompaniesModal() {
  companiesModalBody.innerHTML = "";
  const addCard = companiesAddForm();
  companiesModalBody.appendChild(addCard);

  const listTitle = el("h3", "cv-block-title", `Tracked companies (${companies.length})`);
  companiesModalBody.appendChild(listTitle);

  if (companies.length === 0) {
    companiesModalBody.appendChild(el("p", "placeholder", "No companies yet — add one above."));
    return;
  }

  const list = el("div", "companies-list");
  for (const c of companies) {
    list.appendChild(companyRow(c));
  }
  companiesModalBody.appendChild(list);
}

function companiesAddForm() {
  const box = el("div", "cv-upload");
  box.appendChild(el("h3", null, "Add company"));
  const nameInput = document.createElement("input");
  nameInput.placeholder = "Name e.g. Acme Corp";
  nameInput.id = "company-new-name";
  const urlInput = document.createElement("input");
  urlInput.placeholder = "Careers URL e.g. https://boards.greenhouse.io/acme or https://jobs.lever.co/acme";
  urlInput.id = "company-new-url";
  urlInput.type = "url";

  box.appendChild(field("Name *", nameInput));
  box.appendChild(field("Careers URL *", urlInput));

  const hint = el("p", "field-hint placeholder", "Paste a Greenhouse or Lever board URL. Other sites will show as unsupported — see hint below the list.");
  hint.style.fontSize = "0.8rem";
  box.appendChild(hint);

  const createBtn = el("button", "primary", "Add company");
  createBtn.type = "button";
  createBtn.addEventListener("click", async () => {
    const name = nameInput.value.trim();
    const url = urlInput.value.trim();
    if (!name) {
      setStatus("Company name is required", true);
      return;
    }
    if (!url) {
      setStatus("Careers URL is required", true);
      return;
    }
    createBtn.disabled = true;
    createBtn.textContent = "Adding…";
    try {
      const res = await fetch("/api/companies", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name, careers_url: url }),
      });
      const body = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(apiErrorMessage(body, res.status));
      setStatus(`Company "${body.name}" added — ${body.ats_type}`);
      await fetchCompanies();
      await renderCompaniesModal();
    } catch (err) {
      setStatus(`Add failed: ${err.message}`, true);
    } finally {
      createBtn.disabled = false;
      createBtn.textContent = "Add company";
    }
  });
  box.appendChild(createBtn);
  return box;
}

function companyRow(c) {
  const card = el("div", "group-card company-card");
  card.dataset.companyId = c.id;

  const head = el("div", "group-head");
  const titleWrap = el("div", null, null);
  titleWrap.appendChild(el("span", "group-title", c.name));
  const badge = el("span", "ats-badge " + atsBadgeClass(c.ats_type), c.ats_type || "unsupported");
  badge.title = c.ats_type === "unsupported" ? "Unsupported ATS — paste a Greenhouse or Lever URL" : c.ats_type;
  titleWrap.appendChild(badge);
  head.appendChild(titleWrap);

  const actions = el("div", "profile-actions");
  const editBtn = el("button", null, "Edit");
  editBtn.type = "button";
  const delBtn = el("button", "remove-btn", "Delete");
  delBtn.type = "button";
  delBtn.textContent = "Delete";
  delBtn.style.width = "auto";
  delBtn.style.padding = "4px 10px";
  actions.append(editBtn, delBtn);
  head.appendChild(actions);
  card.appendChild(head);

  const urlLine = el("p", "company-url", null);
  urlLine.innerHTML = `<strong>URL:</strong> <a href="${escapeHtml(c.careers_url)}" target="_blank" rel="noopener">${escapeHtml(c.careers_url)}</a>`;
  urlLine.style.wordBreak = "break-all";
  urlLine.style.fontSize = "0.85rem";
  card.appendChild(urlLine);

  if (c.ats_type === "unsupported") {
    const hint = el("p", "ats-hint", null);
    hint.innerHTML = atsHint(c.careers_url, c.ats_type);
    hint.style.fontSize = "0.8rem";
    hint.style.color = "#b26a00";
    hint.style.background = "#fff8e1";
    hint.style.padding = "6px 8px";
    hint.style.borderRadius = "6px";
    hint.style.border = "1px solid #ffe0a3";
    card.appendChild(hint);
  }

  const meta = el("p", "profile-meta placeholder", `Created ${displayValue(c.created_at)}${c.last_checked ? " · Last checked " + displayValue(c.last_checked) : ""}`);
  meta.style.fontSize = "0.8rem";
  card.appendChild(meta);

  editBtn.addEventListener("click", () => {
    card.replaceWith(companyEditRow(c));
  });

  delBtn.addEventListener("click", async () => {
    if (!confirm(`Delete company "${c.name}"? Its historical jobs will stay in the tracker (orphaned).`)) return;
    try {
      const res = await fetch(`/api/companies/${c.id}`, { method: "DELETE" });
      const body = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(apiErrorMessage(body, res.status));
      setStatus(`Company "${c.name}" deleted`);
      await fetchCompanies();
      await renderCompaniesModal();
    } catch (err) {
      setStatus(`Delete failed: ${err.message}`, true);
    }
  });

  return card;
}

function companyEditRow(c) {
  const card = el("div", "group-card company-card editing");
  const nameInput = document.createElement("input");
  nameInput.value = c.name || "";
  const urlInput = document.createElement("input");
  urlInput.value = c.careers_url || "";
  urlInput.type = "url";

  card.appendChild(field("Name *", nameInput));
  card.appendChild(field("Careers URL *", urlInput));

  const row = el("div", "profile-actions");
  const saveBtn = el("button", "primary", "Save");
  saveBtn.type = "button";
  const cancelBtn = el("button", null, "Cancel");
  cancelBtn.type = "button";
  row.append(saveBtn, cancelBtn);
  card.appendChild(row);

  cancelBtn.addEventListener("click", () => {
    card.replaceWith(companyRow(c));
  });

  saveBtn.addEventListener("click", async () => {
    const name = nameInput.value.trim();
    const url = urlInput.value.trim();
    if (!name) {
      setStatus("Company name is required", true);
      return;
    }
    if (!url) {
      setStatus("Careers URL is required", true);
      return;
    }
    saveBtn.disabled = true;
    try {
      const res = await fetch(`/api/companies/${c.id}`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name, careers_url: url }),
      });
      const body = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(apiErrorMessage(body, res.status));
      setStatus(`Company "${body.name}" updated — ${body.ats_type}`);
      await fetchCompanies();
      await renderCompaniesModal();
    } catch (err) {
      setStatus(`Update failed: ${err.message}`, true);
      saveBtn.disabled = false;
    }
  });

  return card;
}

// --- cover letter (Phase 7) --------------------------------------------------

const coverModal = document.getElementById("cover-modal");
const coverModalBody = document.getElementById("cover-modal-body");
let coverJob = null;

function openCoverModal(job) {
  coverJob = job;
  coverModal.classList.remove("hidden");
  renderCoverModal();
}

function closeCoverModal() {
  coverModal.classList.add("hidden");
  coverJob = null;
}

async function renderCoverModal() {
  if (!coverJob) return;
  const job = coverJob;
  coverModalBody.innerHTML = "";
  const title = el("p", "placeholder", `${job.role} at ${job.company}`);
  title.style.margin = "0 0 12px";
  title.style.fontWeight = "600";
  coverModalBody.appendChild(title);

  if (job.profile_used) {
    const p = el("p", "placeholder", `Profile: ${job.profile_used} · Match ${job.match_percent ?? "—"}%`);
    p.style.fontSize = "0.85rem";
    p.style.margin = "0 0 12px";
    coverModalBody.appendChild(p);
  }

  const existing = job.cover_letter || "";
  const hasLetter = !!existing.trim();

  const textarea = document.createElement("textarea");
  textarea.id = "cover-textarea";
  textarea.rows = 14;
  textarea.style.width = "100%";
  textarea.style.fontFamily = "inherit";
  textarea.style.padding = "8px";
  textarea.style.border = "1px solid #d0d0d0";
  textarea.style.borderRadius = "6px";
  textarea.style.resize = "vertical";
  textarea.value = existing;
  textarea.placeholder = hasLetter ? "" : "No letter yet — click Generate to create one.";
  coverModalBody.appendChild(textarea);

  const row = el("div", null, null);
  row.style.display = "flex";
  row.style.gap = "8px";
  row.style.marginTop = "12px";
  row.style.flexWrap = "wrap";

  const genBtn = el("button", "primary", hasLetter ? "Regenerate" : "Generate Cover Letter");
  genBtn.type = "button";
  const saveBtn = el("button", null, "Save");
  saveBtn.type = "button";
  saveBtn.style.padding = "8px 16px";
  saveBtn.style.border = "1px solid #d0d0d0";
  saveBtn.style.borderRadius = "6px";
  saveBtn.style.background = "#fff";
  saveBtn.style.cursor = "pointer";
  const closeBtn = el("button", null, "Close");
  closeBtn.type = "button";
  closeBtn.style.padding = "8px 16px";
  closeBtn.style.border = "1px solid #d0d0d0";
  closeBtn.style.borderRadius = "6px";
  closeBtn.style.background = "#fff";
  closeBtn.style.cursor = "pointer";

  genBtn.addEventListener("click", async () => {
    if (hasLetter && textarea.value.trim() !== existing.trim()) {
      if (!confirm("Regenerating will overwrite your edits. Continue?")) return;
    } else if (hasLetter) {
      if (!confirm("Regenerate and overwrite the existing letter?")) return;
    }
    genBtn.disabled = true;
    genBtn.textContent = "Generating…";
    setStatus("Generating cover letter…");
    try {
      const res = await fetch(`/api/jobs/${job.id}/cover-letter`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({}),
      });
      const body = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(apiErrorMessage(body, res.status));
      job.cover_letter = body.cover_letter;
      // Also sync in global jobs array
      const idx = jobs.findIndex((j) => j.id === job.id);
      if (idx !== -1) jobs[idx].cover_letter = body.cover_letter;
      textarea.value = body.cover_letter;
      setStatus("Cover letter generated — edit then Save");
      // Re-render row so button label flips to Edit Letter
      rerenderRow(job);
    } catch (err) {
      setStatus(`Cover letter failed: ${err.message}`, true);
    } finally {
      genBtn.disabled = false;
      genBtn.textContent = "Regenerate";
    }
  });

  saveBtn.addEventListener("click", async () => {
    const letter = textarea.value;
    saveBtn.disabled = true;
    saveBtn.textContent = "Saving…";
    try {
      const res = await fetch(`/api/jobs/${job.id}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ cover_letter: letter }),
      });
      const body = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(apiErrorMessage(body, res.status));
      job.cover_letter = body.cover_letter;
      const idx = jobs.findIndex((j) => j.id === job.id);
      if (idx !== -1) jobs[idx].cover_letter = body.cover_letter;
      setStatus("Cover letter saved");
      rerenderRow(job);
    } catch (err) {
      setStatus(`Save failed: ${err.message}`, true);
    } finally {
      saveBtn.disabled = false;
      saveBtn.textContent = "Save";
    }
  });

  closeBtn.addEventListener("click", closeCoverModal);

  row.append(genBtn, saveBtn, closeBtn);
  coverModalBody.appendChild(row);

  const hint = el("p", "placeholder", "Tip: generate, edit in place, then Save. The letter is stored on the job row and used when you Apply.");
  hint.style.fontSize = "0.8rem";
  hint.style.marginTop = "8px";
  coverModalBody.appendChild(hint);
}

// --- boot ------------------------------------------------------------------

btnCv.addEventListener("click", async () => {
  await loadCv();
  openCvModal();
});
cvModal.querySelector(".modal-close").addEventListener("click", closeCvModal);
cvModal.addEventListener("click", (event) => {
  if (event.target === cvModal) closeCvModal();
});

btnProfiles.addEventListener("click", async () => {
  try {
    await fetchProfiles();
    openProfilesModal();
  } catch (err) {
    setStatus(`Could not load profiles: ${err.message}`, true);
  }
});
profilesModal.querySelector(".modal-close").addEventListener("click", closeProfilesModal);
profilesModal.addEventListener("click", (event) => {
  if (event.target === profilesModal) closeProfilesModal();
});

btnCompanies.addEventListener("click", async () => {
  try {
    await fetchCompanies();
    openCompaniesModal();
  } catch (err) {
    setStatus(`Could not load companies: ${err.message}`, true);
  }
});
companiesModal.querySelector(".modal-close").addEventListener("click", closeCompaniesModal);
companiesModal.addEventListener("click", (event) => {
  if (event.target === companiesModal) closeCompaniesModal();
});

coverModal.querySelector(".modal-close").addEventListener("click", closeCoverModal);
coverModal.addEventListener("click", (event) => {
  if (event.target === coverModal) closeCoverModal();
});

// --- discovery (Phase 5) ---------------------------------------------------

const btnRefresh = document.getElementById("btn-refresh");
let discoveryPollTimer = null;

async function pollDiscovery(runId) {
  try {
    const res = await fetch("/api/discovery/status");
    if (!res.ok) throw new Error(`GET /api/discovery/status → ${res.status}`);
    const status = await res.json();

    // Defensive: if run_id mismatches (another run started), stop polling.
    if (runId && status.run_id && status.run_id !== runId) {
      clearInterval(discoveryPollTimer);
      discoveryPollTimer = null;
      return;
    }

    if (status.state === "running") {
      const done = status.companies_done || 0;
      const total = status.companies_total || 0;
      setStatus(total ? `Refreshing… ${done}/${total} companies` : "Refreshing…");
      return;
    }

    // done | error | idle
    clearInterval(discoveryPollTimer);
    discoveryPollTimer = null;
    btnRefresh.disabled = false;
    btnRefresh.textContent = "Refresh Jobs";

    const newJobs = status.new_jobs || 0;
    const matched = status.matched || 0;
    const errors = status.errors || [];
    let msg = `${newJobs} new job${newJobs === 1 ? "" : "s"} found`;
    if (matched) msg += ` · ${matched} matched`;
    if (errors.length) {
      const unsupported = errors.filter((e) => /unsupported/i.test(e.reason || ""));
      const realErrors = errors.filter((e) => !/unsupported/i.test(e.reason || ""));
      if (realErrors.length) msg += ` — ${realErrors.length} error${realErrors.length === 1 ? "" : "s"}`;
      if (unsupported.length) msg += ` (${unsupported.length} unsupported skipped)`;
      const detail = errors.map((e) => `${e.company}: ${e.reason}`).join("; ");
      setStatus(msg, realErrors.length > 0);
      if (realErrors.length) console.warn("Discovery errors:", errors);
      // Keep a more detailed line in console; statusLine shows summary.
      if (detail) console.log(detail);
    } else {
      setStatus(msg, false);
    }

    await fetchJobs();
    // Also refresh companies list so last_checked badges update if modal is open.
    try { await fetchCompanies(); if (!companiesModal.classList.contains("hidden")) await renderCompaniesModal(); } catch {}
  } catch (err) {
    clearInterval(discoveryPollTimer);
    discoveryPollTimer = null;
    btnRefresh.disabled = false;
    btnRefresh.textContent = "Refresh Jobs";
    setStatus(`Refresh failed: ${err.message}`, true);
  }
}

if (btnRefresh) {
  btnRefresh.disabled = false;
  btnRefresh.addEventListener("click", async () => {
    if (discoveryPollTimer) return; // already running
    btnRefresh.disabled = true;
    btnRefresh.textContent = "Refreshing…";
    setStatus("Starting refresh…");
    try {
      const res = await fetch("/api/discovery/run", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({}),
      });
      const body = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(apiErrorMessage(body, res.status));
      const runId = body.run_id;
      // Poll every 700ms until done.
      discoveryPollTimer = setInterval(() => pollDiscovery(runId), 700);
      // Also kick an immediate poll after a short delay so spinner updates.
      setTimeout(() => pollDiscovery(runId), 400);
    } catch (err) {
      btnRefresh.disabled = false;
      btnRefresh.textContent = "Refresh Jobs";
      setStatus(`Refresh failed: ${err.message}`, true);
    }
  });
}

// --- apply pipeline (Phase 8 + 9) ------------------------------------------

const applyPollTimers = new Map(); // jobId -> intervalId

async function pollApply(jobId) {
  try {
    const res = await fetch(`/api/jobs/${jobId}/apply-status`);
    if (!res.ok) throw new Error(`GET apply-status → ${res.status}`);
    const data = await res.json();
    const job = jobs.find((j) => j.id === jobId);
    if (!job) return;
    const state = data.state || "idle";
    if (state === "filling" || state === "submitting" || state === "running") {
      job._applyState = data.message || state;
      setStatus(`Job ${jobId}: ${data.message || state}`);
      rerenderRow(job);
      return;
    }
    // terminal states
    clearInterval(applyPollTimers.get(jobId));
    applyPollTimers.delete(jobId);
    job._applyState = null;
    if (state === "done") {
      setStatus(`Job ${jobId}: ${data.message || "Applied — check confirmation email"}`);
    } else if (state === "handed_off") {
      setStatus(`Job ${jobId}: ${data.message || "Ready for review — please submit manually"}`, false);
    } else if (state === "preview_done") {
      setStatus(`Job ${jobId}: ${data.message || "Preview done"}`);
    } else if (state === "error") {
      setStatus(`Job ${jobId} apply failed: ${data.message}`, true);
    } else {
      setStatus(`Job ${jobId}: ${state}`);
    }
    await fetchJobs();
  } catch (err) {
    const job = jobs.find((j) => j.id === jobId);
    if (job) job._applyState = null;
    clearInterval(applyPollTimers.get(jobId));
    applyPollTimers.delete(jobId);
    setStatus(`Apply poll failed: ${err.message}`, true);
  }
}

window.triggerApply = async function triggerApply(job, mode) {
  const jobId = job.id;
  if (applyPollTimers.has(jobId)) {
    setStatus(`Job ${jobId} apply already running`, true);
    return;
  }
  // mode: auto (default) or preview (Ctrl+click)
  const chosenMode = mode || "auto";
  // For handed-off jobs, confirm resuming
  if (job.status === "ready_for_review" && chosenMode === "auto") {
    // No confirm needed — just re-trigger (user will resume manually after)
  }
  if (job.cover_letter) {
    // fine
  }
  try {
    const res = await fetch(`/api/jobs/${jobId}/apply`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ mode: chosenMode }),
    });
    const body = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(apiErrorMessage(body, res.status));
    setStatus(`Job ${jobId}: apply started (${chosenMode})…`);
    job._applyState = "Filling…";
    rerenderRow(job);
    const timer = setInterval(() => pollApply(jobId), 800);
    applyPollTimers.set(jobId, timer);
    setTimeout(() => pollApply(jobId), 400);
  } catch (err) {
    setStatus(`Apply failed: ${err.message}`, true);
  }
};

// Ctrl/Cmd+click on Apply triggers preview mode (fill without submit) for selector testing
document.addEventListener("click", (e) => {
  const btn = e.target.closest(".apply-btn");
  if (!btn) return;
  if (e.ctrlKey || e.metaKey) {
    e.preventDefault();
    const tr = btn.closest("tr[data-job-id]");
    if (!tr) return;
    const jobId = parseInt(tr.dataset.jobId, 10);
    const job = jobs.find((j) => j.id === jobId);
    if (job) window.triggerApply(job, "preview");
  }
});

fetchJobs();
