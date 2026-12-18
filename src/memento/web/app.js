"use strict";

const $ = (id) => document.getElementById(id);
const views = {
  timeline: {
    title: "Timeline", description: "Recent activity across this project.",
    filter: "Activity type", options: {memory: "Memory", checkpoint: "Checkpoint", task_event: "Task event"},
  },
  memories: {
    title: "Memories", description: "Search saved context and decisions.",
    filter: "Category", options: {decision: "Decision", discovery: "Discovery", bugfix: "Bug fix", note: "Note", task: "Task"},
  },
  checkpoints: {title: "Checkpoints", description: "Review work in progress and resume from a saved state."},
  tasks: {
    title: "Tasks", description: "Review status, assignments, and current leases.",
    filter: "Status", options: {pending: "Pending", in_progress: "In progress", completed: "Completed", failed: "Failed", cancelled: "Cancelled"},
  },
  agents: {title: "Agents", description: "Active agents sent a heartbeat within the last two minutes."},
};

let session = null;
let project = null;
let projects = [];
let projectCursor = null;
let view = "timeline";
let role = null;
let cursor = null;
let filters = {};
let exportCursor = null;
let read = null;
let deleteTarget = null;

function element(tag, text, className) {
  const item = document.createElement(tag);
  if (text != null) item.textContent = text;
  if (className) item.className = className;
  return item;
}

function notify(message, failed = false) {
  const notice = $("notice");
  notice.textContent = message;
  notice.classList.toggle("error", failed);
  notice.hidden = !message;
}

function disconnect(message = "") {
  read?.abort();
  session = project = role = deleteTarget = null;
  projects = [];
  $("projects").replaceChildren();
  $("records").replaceChildren();
  $("metrics").replaceChildren();
  $("delete-dialog").close();
  $("detail").hidden = $("metrics").hidden = true;
  $("workspace").hidden = $("navigation").hidden = $("disconnect").hidden = true;
  $("connection").hidden = false;
  $("project-title").textContent = "Memento dashboard";
  notify(message, Boolean(message));
}

async function api(action, payload, signal) {
  const connected = session;
  if (!connected) throw new Error("Connect first.");
  const response = await fetch("/dashboard/api/" + action, {
    method: "POST",
    headers: {"Content-Type": "application/json", Authorization: "Bearer " + connected.token},
    credentials: "omit",
    cache: "no-store",
    body: JSON.stringify(payload),
    signal,
  });
  if (session !== connected) throw new DOMException("Session changed", "AbortError");
  if (response.status === 401) {
    disconnect("The access token expired or was rejected. Connect again.");
    throw new DOMException("Session ended", "AbortError");
  }
  if (!response.ok) {
    const error = await response.json().catch(() => ({}));
    throw new Error(error.error || "The server could not complete this request.");
  }
  return response.json();
}

function report(error) {
  if (error.name !== "AbortError") notify(error.message, true);
}

async function loadProjects() {
  const page = await api("projects", {cursor: projectCursor});
  for (const item of page.projects) {
    projects.push(item);
    const option = element("option", item.name);
    option.value = item.slug;
    $("projects").append(option);
  }
  projectCursor = page.next_cursor;
  $("more-projects").hidden = projectCursor === null;
}

async function refreshOverview() {
  const selected = project;
  const connected = session;
  const overview = await api("overview", {project: selected.slug});
  if (project !== selected || session !== connected) return;
  role = overview.role;
  const metrics = $("metrics");
  metrics.replaceChildren();
  if (overview.metrics) {
    for (const [key, label] of Object.entries({
      memories: "Memories", checkpoints: "Checkpoints", tasks: "Tasks", agents: "Agents",
      allowed_requests: "Allowed requests", denied_requests: "Denied requests",
    })) {
      const cell = element("div");
      cell.append(element("dt", label), element("dd", overview.metrics[key]));
      metrics.append(cell);
    }
  }
  metrics.hidden = !overview.metrics;
  syncActions();
  for (const button of $("records").querySelectorAll("[data-delete]")) {
    button.hidden = role !== "admin";
  }
}

function syncActions() {
  $("export").hidden = role !== "admin" || !["memories", "checkpoints"].includes(view);
  $("export").textContent = exportCursor == null ? "Export JSON" : "Export next page";
}

function resetFilters() {
  const info = views[view];
  $("filters").hidden = !info.options;
  $("search-field").hidden = view !== "memories";
  $("query").value = "";
  $("filter-label").textContent = info.filter || "Type";
  const all = element("option", "All");
  all.value = "";
  $("filter").replaceChildren(all);
  for (const [value, title] of Object.entries(info.options || {})) {
    const option = element("option", title);
    option.value = value;
    $("filter").append(option);
  }
}

function openView(name) {
  view = name;
  $("view-title").textContent = views[name].title;
  $("view-description").textContent = views[name].description;
  for (const item of $("views").querySelectorAll("[data-view]")) {
    if (item.dataset.view === name) item.setAttribute("aria-current", "page");
    else item.removeAttribute("aria-current");
  }
  exportCursor = null;
  resetFilters();
  syncActions();
  loadRecords(true).catch(report);
}

function selectProject(slug) {
  project = projects.find((item) => item.slug === slug);
  if (!project) return;
  $("project-title").textContent = project.name;
  $("detail").hidden = false;
  $("metrics").hidden = true;
  role = null;
  openView("timeline");
  refreshOverview().catch(report);
}

const fullDate = new Intl.DateTimeFormat(undefined, {dateStyle: "medium", timeStyle: "short"});
function timestamp(value) {
  return fullDate.format(new Date(value));
}

function addList(container, label, values) {
  if (!values.length) return;
  container.append(element("h3", label));
  const list = element("ul");
  for (const value of values) list.append(element("li", value));
  container.append(list);
}

function recordCard(record, kind, started) {
  const card = element("article", null, "record");
  const head = element("div", null, "record-header");
  const title = {
    timeline: () => record.title,
    memories: () => record.title,
    checkpoints: () => record.summary,
    tasks: () => record.title,
    agents: () => record.name,
  }[kind]();
  head.append(element("h3", title));
  const tag = {
    timeline: () => record.kind.replaceAll("_", " "),
    memories: () => record.category,
    checkpoints: () => record.dirty_worktree ? "Dirty worktree" : "Clean worktree",
    tasks: () => record.status.replaceAll("_", " "),
    agents: () => "Offline",
  }[kind]();
  const badge = element("span", tag, "chip");
  if (kind === "agents" && record.active) {
    const remaining = Date.parse(record.active_until) - Date.parse(record.observed_at)
      - (performance.now() - started);
    if (remaining > 0) {
      badge.textContent = "Active";
      badge.classList.add("active");
      badge.dataset.expires = String(performance.now() + remaining);
    }
  }
  head.append(badge);
  card.append(head);

  if (kind === "agents") {
    card.append(element("p", "Last seen " + timestamp(record.last_seen_at), "meta"));
    return card;
  }

  const actor = record.agent || record.actor || record.assignee || record.created_by;
  card.append(element("p", [timestamp(record.created_at), actor, record.branch].filter(Boolean).join(" · "), "meta"));
  const content = record.content || record.detail || record.description;
  if (content) card.append(element("p", content));
  if (kind === "tasks" && record.lease_expires_at) {
    card.append(element("p", "Lease expires " + timestamp(record.lease_expires_at), "meta"));
  }
  if (kind === "checkpoints") {
    const details = element("details");
    details.append(element("summary", "Checkpoint details"));
    if (record.commit_hash) details.append(element("p", record.commit_hash, "meta"));
    addList(details, "Completed", record.completed);
    addList(details, "Pending", record.pending);
    addList(details, "Blockers", record.blockers);
    addList(details, "Next steps", record.next_steps);
    addList(details, "Modified files", record.modified_files);
    card.append(details);
  }
  if (kind === "memories") {
    const button = element("button", "Delete", "quiet");
    button.type = "button";
    button.dataset.delete = "";
    button.hidden = role !== "admin";
    button.setAttribute("aria-label", "Delete memory " + record.title);
    button.addEventListener("click", () => {
      deleteTarget = {session, project, id: record.id};
      $("delete-message").textContent = "Permanently delete “" + record.title + "” and its embeddings?";
      $("delete-dialog").returnValue = "";
      $("delete-dialog").showModal();
    });
    card.append(button);
  }
  return card;
}

async function loadRecords(reset) {
  read?.abort();
  const controller = read = new AbortController();
  const display = $("records");
  $("more-records").hidden = true;
  if (reset) {
    cursor = null;
    display.replaceChildren(element("p", "Loading…", "empty"));
  }
  const kind = view;
  if (reset) {
    const filter = $("filter").value || null;
    filters = {
      memories: {query: $("query").value.trim() || null, category: filter},
      tasks: {status: filter},
      timeline: {kind: filter},
    }[kind] || {};
  }
  const args = {project: project.slug, cursor, limit: 20, ...filters};
  const started = performance.now();
  let page;
  try {
    page = await api(kind, args, controller.signal);
  } catch (error) {
    if (error.name !== "AbortError" && read === controller) {
      if (reset) display.replaceChildren(element("p", "Unable to load records.", "empty"));
      $("more-records").hidden = cursor === null;
    }
    throw error;
  }
  if (read !== controller || controller.signal.aborted) return;
  const entries = page.records || page.tasks;
  if (reset) display.replaceChildren();
  if (!entries.length && reset) display.append(element("p", "No matching records.", "empty"));
  for (const record of entries) display.append(recordCard(record, kind, started));
  cursor = page.next_cursor;
  $("more-records").hidden = cursor === null;
}

function expireBadges() {
  const now = performance.now();
  for (const badge of document.querySelectorAll("[data-expires]")) {
    if (now >= Number(badge.dataset.expires)) {
      badge.textContent = "Offline";
      badge.classList.remove("active");
      delete badge.dataset.expires;
    }
  }
}

$("connect").addEventListener("submit", async (event) => {
  event.preventDefault();
  const input = $("token");
  const token = input.value.trim();
  input.value = "";
  if (!token) return;
  const submit = event.submitter;
  submit.disabled = true;
  session = {token};
  projectCursor = null;
  notify("");
  try {
    await loadProjects();
    $("connection").hidden = true;
    $("workspace").hidden = $("navigation").hidden = $("disconnect").hidden = false;
    if (projects.length) selectProject(projects[0].slug);
    else notify("No projects assigned. Ask an operator for a project role.");
  } catch (error) {
    if (error.name !== "AbortError") disconnect(error.message);
  } finally {
    submit.disabled = false;
  }
});

$("disconnect").addEventListener("click", () => disconnect());
$("projects").addEventListener("change", (event) => selectProject(event.target.value));
$("more-projects").addEventListener("click", async (event) => {
  const button = event.currentTarget;
  button.disabled = true;
  try {
    await loadProjects();
  } catch (error) {
    report(error);
  } finally {
    button.disabled = false;
  }
});
$("views").addEventListener("click", (event) => {
  if (project && event.target.dataset.view) openView(event.target.dataset.view);
});
$("refresh").addEventListener("click", () => {
  notify("");
  loadRecords(true).catch(report);
  refreshOverview().catch(report);
});
$("filters").addEventListener("submit", (event) => {
  event.preventDefault();
  loadRecords(true).catch(report);
});
$("more-records").addEventListener("click", () => loadRecords(false).catch(report));
$("delete-dialog").addEventListener("close", async (event) => {
  const target = deleteTarget;
  deleteTarget = null;
  if (event.target.returnValue !== "delete" || !target || session !== target.session) return;
  try {
    const result = await api("delete-memory", {
      project: target.project.slug, memory_id: target.id, confirm: true,
    });
    if (target.project !== project) return;
    notify(result.deleted ? "Memory deleted." : "This memory has already been removed.");
    await Promise.all([loadRecords(true), refreshOverview()]);
  } catch (error) {
    report(error);
  }
});
$("export").addEventListener("click", async (event) => {
  const button = event.currentTarget;
  const selected = project;
  const resource = view;
  button.disabled = true;
  try {
    const result = await api("export", {
      project: selected.slug, resource, limit: 10, cursor: exportCursor,
    });
    if (selected !== project || resource !== view) return;
    if (!result.records.length) {
      notify("There are no records to export.");
      return;
    }
    const file = new Blob([JSON.stringify(result, null, 2)], {type: "application/json"});
    const url = URL.createObjectURL(file);
    const link = element("a");
    link.href = url;
    link.download = selected.slug + "-" + resource + "-" + result.records[0].id + ".json";
    document.body.append(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
    exportCursor = result.next_cursor;
    syncActions();
    notify(exportCursor == null ? "Export complete." : "Page exported. More records are available.");
  } catch (error) {
    report(error);
  } finally {
    button.disabled = false;
  }
});

setInterval(expireBadges, 1000);
document.addEventListener("visibilitychange", expireBadges);
