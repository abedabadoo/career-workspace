"use strict";

const $ = (id) => document.getElementById(id);
let state;
let currentView = "opportunities";
let profileDirty = false;
let preferencesDirty = false;
let backupText = "";
let hardwareInfo = null;
let noticeTimeout;
let refreshSequence = 0;
let requestedSearch = false;

function node(tag, text, className) {
  const item = document.createElement(tag);
  if (text !== undefined && text !== null) item.textContent = text;
  if (className) item.className = className;
  return item;
}

function button(text, action, style = "secondary") {
  const item = node("button", text, style);
  item.type = "button";
  item.addEventListener("click", action);
  return item;
}

function notify(message, error = false) {
  const target = $("notice");
  target.textContent = message;
  target.hidden = false;
  target.classList.toggle("error", error);
  clearTimeout(noticeTimeout);
  if (!error) noticeTimeout = setTimeout(() => { target.hidden = true; }, 6500);
}

async function request(path, { method = "GET", data, raw } = {}) {
  const options = { method, credentials: "same-origin", cache: "no-store" };
  if (data !== undefined) {
    options.headers = { "Content-Type": "application/json" };
    options.body = JSON.stringify(data);
  } else if (raw !== undefined) {
    options.headers = { "Content-Type": "application/octet-stream" };
    options.body = raw;
  }
  const response = await fetch(path, options);
  const result = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(result.detail || "This action could not be completed.");
  return result;
}

async function clicked(target, task) {
  if (target.disabled) return;
  target.disabled = true;
  try {
    await task();
  } catch (error) {
    notify(error.message, true);
  } finally {
    target.disabled = false;
  }
}

function uniqueId() {
  return crypto.randomUUID().replaceAll("-", "");
}

function lines(value) {
  return value.split(/\r?\n/).map((part) => part.trim()).filter(Boolean);
}

function terms(value) {
  return [...new Set(value.split(/[\r\n,;]+/).map((part) => part.trim()).filter(Boolean))];
}

function dateText(value, utc = false) {
  if (!value) return "Date unknown";
  const date = new Date(value);
  const options = { month: "short", day: "numeric", year: "numeric" };
  if (utc) options.timeZone = "UTC";
  return Number.isNaN(date.getTime()) ? "Date unknown" : date.toLocaleDateString(undefined, options);
}

function postedText(job) {
  if (!job.posted_at) return "Posting date unknown";
  const prefix = job.date_source === "last_published" ? "Last published " : job.date_source === "user_reported" ? "Entered date " : "Posted ";
  return prefix + dateText(job.posted_at, job.date_source === "user_reported");
}

function timeText(value) {
  if (!value) return "—";
  const date = new Date(value);
  return date.toLocaleString(undefined, { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });
}

function empty(container, message) {
  container.replaceChildren(node("div", message, "empty"));
}

function field(label, key, value = "", multiline = false, placeholder = "") {
  const wrapper = node("label", label);
  if (multiline) wrapper.className = "full";
  const input = document.createElement(multiline ? "textarea" : "input");
  if (multiline) input.rows = 4;
  input.dataset.field = key;
  input.value = value || "";
  if (placeholder) input.placeholder = placeholder;
  wrapper.append(input);
  return wrapper;
}

function value(card, key) {
  return card.querySelector('[data-field="' + key + '"]').value.trim();
}

function editCard(title, parent, onRemove) {
  const card = node("div", null, "edit-card");
  const top = node("div", null, "section-heading");
  top.append(node("h3", title), button("Remove", () => {
    card.remove();
    profileDirty = true;
    if (onRemove) onRemove();
  }, "text-button danger"));
  const grid = node("div", null, "form-grid");
  card.append(top, grid);
  parent.append(card);
  return { card, grid };
}

function addRole(role = {}) {
  const parent = $("roleFields");
  if (parent.children.length >= 12) return notify("This version supports up to 12 experience entries.", true);
  const { card, grid } = editCard("Experience entry", parent);
  card.dataset.id = role.id || uniqueId();
  card.sourceBullets = role.bullets || [];
  grid.append(field("Company", "company", role.company), field("Position", "title", role.title),
    field("Dates", "dates", role.dates, false, "2023 - Present"), field("Location", "location", role.location),
    field("Experience bullets", "bullets", card.sourceBullets.map((item) => item.text).join("\n"), true, "One confirmed accomplishment per line"));
}

function addEducation(education = {}) {
  const parent = $("educationFields");
  if (parent.children.length >= 10) return notify("This version supports up to 10 education entries.", true);
  const { grid } = editCard("Education entry", parent);
  grid.append(field("Institution", "institution", education.institution), field("Degree", "degree", education.degree),
    field("Dates", "dates", education.dates), field("Additional details", "detail", education.detail));
}

function addTrack(track = {}, active = false) {
  const parent = $("trackFields");
  if (parent.children.length >= 12) return notify("This version supports up to 12 career tracks.", true);
  const { card, grid } = editCard("Career track", parent, () => {
    if (!$("profileForm").querySelector('input[name="active-track"]:checked')) {
      $("profileForm").querySelector('input[name="active-track"][value=""]').checked = true;
    }
  });
  card.dataset.id = track.id || uniqueId();
  card.evidenceIds = track.evidence_ids || [];
  grid.append(field("Track name", "label", track.label), field("Target roles", "targets", (track.target_titles || []).join("\n"), true));
  const label = node("label", null, "inline-check");
  const radio = document.createElement("input");
  radio.type = "radio";
  radio.name = "active-track";
  radio.value = card.dataset.id;
  radio.checked = active;
  label.append(radio, node("span", "Use this career track"));
  card.append(label);
}

function fillProfile(profile) {
  const form = $("profileForm");
  for (const key of ["name", "email", "phone", "location", "linkedin", "availability"]) {
    form.elements[key].value = profile[key] || "";
  }
  for (const key of ["skills", "certifications", "interests"]) form.elements[key].value = (profile[key] || []).join("\n");
  $("roleFields").replaceChildren();
  $("educationFields").replaceChildren();
  $("trackFields").replaceChildren();
  (profile.roles || []).forEach((role) => addRole(role));
  (profile.education || []).forEach((education) => addEducation(education));
  form.querySelector('input[name="active-track"][value=""]').checked = !profile.active_track_id;
  (profile.tracks || []).forEach((track) => addTrack(track, track.id === profile.active_track_id));
  profileDirty = false;
}

function collectProfile() {
  const form = $("profileForm");
  const profile = {};
  for (const key of ["name", "email", "phone", "location", "linkedin", "availability"]) profile[key] = form.elements[key].value.trim();
  for (const key of ["skills", "certifications", "interests"]) profile[key] = terms(form.elements[key].value);
  profile.roles = Array.from($("roleFields").children, (card) => {
    const previous = [...card.sourceBullets];
    const bullets = lines(value(card, "bullets")).map((text) => {
      const index = previous.findIndex((bullet) => bullet.text === text);
      if (index !== -1) return previous.splice(index, 1)[0];
      return { id: uniqueId(), text, confirmed: true };
    });
    return { id: card.dataset.id, company: value(card, "company"), title: value(card, "title"),
      dates: value(card, "dates"), location: value(card, "location"), bullets };
  }).filter((role) => role.company || role.title || role.bullets.length);
  profile.education = Array.from($("educationFields").children, (card) => ({
    institution: value(card, "institution"), degree: value(card, "degree"), dates: value(card, "dates"), detail: value(card, "detail"),
  })).filter((item) => item.institution || item.degree);
  const evidence = new Set(profile.roles.flatMap((role) => role.bullets.map((bullet) => bullet.id)));
  profile.tracks = Array.from($("trackFields").children, (card) => ({
    id: card.dataset.id, label: value(card, "label"), target_titles: lines(value(card, "targets")),
    evidence_ids: card.evidenceIds.filter((id) => evidence.has(id)),
  })).filter((track) => track.label);
  const active = form.querySelector('input[name="active-track"]:checked')?.value;
  profile.active_track_id = profile.tracks.some((track) => track.id === active) ? active : null;
  return profile;
}

async function saveProfile() {
  const profile = collectProfile();
  const result = await request("/api/profile", { method: "PUT", data: { expected_revision: state.revision, profile } });
  profileDirty = false;
  await refresh();
  return result.warnings || [];
}

function fillPreferences(preferences) {
  const form = $("preferencesForm");
  form.elements.target_titles.value = preferences.target_titles.join("\n");
  form.elements.location.value = preferences.location || "";
  form.elements.country.value = preferences.country || "";
  form.elements.include_remote.checked = preferences.include_remote;
  form.elements.open_to_relocation.checked = preferences.open_to_relocation;
  form.elements.search_interval_minutes.value = preferences.search_interval_minutes;
  form.elements.minimum_fit.value = preferences.minimum_fit;
  for (const provider of ["greenhouse", "lever", "lever_eu", "ashby"]) {
    const name = provider + "_boards";
    form.elements[name].value = preferences[name].join("\n");
  }
  preferencesDirty = false;
}

async function savePreferences() {
  const form = $("preferencesForm");
  await request("/api/preferences", { method: "PUT", data: {
    target_titles: lines(form.elements.target_titles.value),
    location: form.elements.location.value.trim(), country: form.elements.country.value.trim(),
    include_remote: form.elements.include_remote.checked, open_to_relocation: form.elements.open_to_relocation.checked,
    greenhouse_boards: lines(form.elements.greenhouse_boards.value), lever_boards: lines(form.elements.lever_boards.value),
    lever_eu_boards: lines(form.elements.lever_eu_boards.value), ashby_boards: lines(form.elements.ashby_boards.value),
    search_interval_minutes: Number(form.elements.search_interval_minutes.value), minimum_fit: Number(form.elements.minimum_fit.value),
    monitoring_enabled: state.search.monitoring_enabled,
  } });
  preferencesDirty = false;
  await refresh();
}

function appendBoard(provider, board) {
  const names = { greenhouse: "greenhouse_boards", lever: "lever_boards", "lever-eu": "lever_eu_boards", ashby: "ashby_boards" };
  const field = $("preferencesForm").elements[names[provider]];
  if (!field || !/^[A-Za-z0-9_-]{1,100}$/.test(board)) throw new Error("Use a valid public employer board name.");
  const values = lines(field.value);
  if (!values.some((value) => value.toLowerCase() === board.toLowerCase())) {
    if (values.length >= 20) throw new Error("Choose up to 20 boards per provider.");
    field.value = [...values, board].join("\n");
    preferencesDirty = true;
    return true;
  }
  return false;
}

async function loadCatalog() {
  const { boards } = await request("/api/search/catalog");
  const container = $("boardCatalog");
  container.replaceChildren();
  for (const board of boards) {
    const label = node("label", null, "inline-check catalog-item");
    const type = document.createElement("input");
    type.type = "checkbox";
    type.dataset.provider = board.provider;
    type.dataset.board = board.board;
    label.append(type, node("span", board.company));
    container.append(label);
  }
}

function addCatalogBoards() {
  let added = 0;
  for (const choice of $("boardCatalog").querySelectorAll("input:checked")) {
    added += Number(appendBoard(choice.dataset.provider, choice.dataset.board));
    choice.checked = false;
  }
  notify(added ? `${added} board${added === 1 ? "" : "s"} added. Save search preferences to use them.` : "Choose one or more new employer boards.");
}

function addBoardUrl() {
  let url;
  try { url = new URL($("boardUrl").value.trim()); } catch (_) { throw new Error("Enter the career board's public URL."); }
  const hosts = { "job-boards.greenhouse.io": "greenhouse", "boards.greenhouse.io": "greenhouse", "jobs.lever.co": "lever", "jobs.eu.lever.co": "lever-eu", "jobs.ashbyhq.com": "ashby" };
  const provider = hosts[url.hostname.toLowerCase()];
  const board = url.pathname.split("/")[1];
  if (!provider || !["https:", "http:"].includes(url.protocol) || url.username || url.password) throw new Error("Use a Greenhouse, Lever or Ashby career board URL.");
  const added = appendBoard(provider, board);
  $("boardUrl").value = "";
  notify(added ? "Board added. Save search preferences to use it." : "This board is already listed.");
}

function useSuggestion(suggestion) {
  const draft = collectProfile();
  for (const key of ["name", "email", "phone", "location", "linkedin", "availability"]) {
    if (!draft[key] && suggestion[key]) draft[key] = suggestion[key];
  }
  for (const key of ["roles", "skills", "education", "certifications", "interests"]) {
    if (!draft[key].length && suggestion[key]?.length) draft[key] = suggestion[key];
  }
  fillProfile(draft);
  profileDirty = true;
}

async function inspectFile() {
  const file = $("importFile").files[0];
  if (!file) throw new Error("Choose a PDF or DOCX file first.");
  const result = await request("/api/profile/inspect?filename=" + encodeURIComponent(file.name), { method: "POST", raw: file });
  $("extractedDetails").hidden = false;
  $("extractedDetails").open = true;
  $("extractedText").value = result.text;
  useSuggestion(result.profile);
  $("importStatus").textContent = result.warnings.join(" ");
  notify("Extracted locally. Review the suggested fields and save when ready.");
}

async function inspectPasted() {
  const text = $("pasteSource").value;
  if (!text.trim()) throw new Error("Paste your resume text first.");
  const result = await request("/api/profile/suggest", { method: "POST", data: { text } });
  $("extractedDetails").hidden = false;
  $("extractedText").value = text;
  useSuggestion(result.profile);
  $("importStatus").textContent = result.warnings.join(" ");
  notify("Review the suggested fields before saving.");
}

function renderHardware() {
  for (const id of ["wizardHardware", "settingsHardware"]) {
    const container = $(id);
    container.replaceChildren();
    if (!hardwareInfo) continue;
    const values = [
      ["Computer", hardwareInfo.system + " · " + hardwareInfo.architecture],
      ["CPU threads", hardwareInfo.logical_cpu_threads || "Unavailable"],
      ["Total memory", hardwareInfo.total_memory_gib + " GB"],
      ["Available memory", hardwareInfo.available_memory_gib + " GB"],
      ["Free storage", hardwareInfo.free_disk_gib + " GB"],
      ["Writing setup", "No AI required"],
    ];
    for (const [label, amount] of values) {
      const item = node("div", null, "hardware-cell");
      item.append(node("span", label), node("strong", amount));
      container.append(item);
    }
  }
}

async function loadHardware() {
  hardwareInfo = await request("/api/hardware");
  renderHardware();
}

function renderView() {
  const step = state.onboarding_step;
  const onboarding = step < 4;
  $("shell").classList.toggle("setup-preferences", onboarding && step === 2);
  $("wizard").hidden = !onboarding;
  for (const section of document.querySelectorAll(".view")) section.hidden = true;
  $("navigation").querySelectorAll("button").forEach((item) => {
    const selected = onboarding ? (step === 1 && item.dataset.view === "profile") || (step === 2 && item.dataset.view === "settings") : item.dataset.view === currentView;
    item.classList.toggle("active", selected);
    item.setAttribute("aria-current", selected ? "page" : "false");
    item.disabled = onboarding;
  });
  if (onboarding) {
    const titles = ["Welcome to your workspace", "Your experience", "Your job search", "You're ready"];
    const copy = [
      "This application stores your profile and documents locally. Inspect the computer you are using, then continue without a model in this development build.",
      "Import a resume, paste text or enter the details yourself. Nothing is added to your profile until you save it.",
      "Choose your target roles, work country and any public employer boards you want to monitor. You can change these preferences later.",
      "Your workspace is set up. Add an opportunity manually or start a search of your selected public boards.",
    ];
    $("breadcrumb").textContent = "Welcome / Setup";
    $("wizardProgress").textContent = "Step " + (step + 1) + " of 4";
    $("wizardTitle").textContent = titles[step];
    $("wizardCopy").textContent = copy[step];
    $("wizardHardware").hidden = step !== 0;
    $("wizardBack").hidden = step === 0;
    $("wizardNext").textContent = ["Continue without AI", "Save and continue", "Save and continue", "Open opportunities"][step];
    Array.from($("wizardSteps").children).forEach((item, index) => item.classList.toggle("active", index <= step));
    if (step === 1) $("view-profile").hidden = false;
    if (step === 2) $("view-settings").hidden = false;
    return;
  }
  const current = $("view-" + currentView);
  current.hidden = false;
  $("breadcrumb").textContent = "Workspace / " + current.querySelector("h1").textContent;
}

function showView(view) {
  if (state.onboarding_step < 4) return;
  currentView = view;
  renderView();
  window.scrollTo(0, 0);
}

function renderSources() {
  const search = state.search;
  const result = $("sourceResults");
  result.replaceChildren();
  const count = search.sources.length;
  $("monitorCaption").textContent = `${count} configured employer board${count === 1 ? "" : "s"} · Every ${state.preferences.search_interval_minutes} minutes when enabled`;
  $("monitorToggle").textContent = search.monitoring_enabled ? "Pause monitoring" : "Start monitoring";
  $("searchNow").textContent = search.running ? "Searching…" : "Search now";
  $("searchNow").disabled = search.running;
  $("cancelSearch").hidden = !search.running;
  const progress = search.running ? `Searching ${search.processed || 0} of ${search.total || count} boards` : search.monitoring_enabled ? "Monitoring on" : "Monitoring paused";
  const segments = [progress];
  if (search.last_check) segments.push("Last check " + timeText(search.last_check));
  if (search.monitoring_enabled && search.next_check && !search.running) segments.push("Next check " + timeText(search.next_check));
  $("monitorState").textContent = segments.join(" · ");
  $("sourceProblemCount").textContent = `${search.problem_count} need attention`;
  $("sourceProblemCount").hidden = !search.problem_count;
  $("clearProblems").hidden = !search.problem_count;
  if (!count) {
    result.append(node("p", "Add public employer boards in Settings or save a posting directly.", "muted"));
    return;
  }
  const labels = { checked: "Checked", pending: "Waiting for first check", blocked: "Provider limited access", partial: "Partial results", error: "Could not read board", unavailable: "Board unavailable", cancelled: "Paused" };
  const providers = { greenhouse: "Greenhouse", lever: "Lever", "lever-eu": "Lever EU", ashby: "Ashby" };
  search.sources.forEach((source) => {
    const row = node("div", null, "source-row");
    const title = node("div", null, "source-title");
    const link = node("a", source.board);
    link.href = source.url; link.target = "_blank"; link.rel = "noopener noreferrer";
    title.append(link, node("span", providers[source.provider] || source.provider, "small"));
    const detail = node("div", null, "source-detail");
    const statusText = search.active_source === source.key && search.running ? "Checking now…" : labels[source.status] || source.status;
    detail.append(node("strong", statusText), node("span", `${source.checked} checked · ${source.new} new · ${source.already_saved} saved · ${source.filtered || 0} filtered`), node("span", source.message));
    const reasons = { location: "outside work country or mode", occupation: "different career field", target: "outside target roles", minimum_fit: "below minimum fit", provider: "omitted by source" };
    const filters = Object.entries(source.filter_reasons || {}).filter(([, count]) => count > 0);
    if (filters.length) detail.append(node("span", filters.map(([reason, count]) => `${count} ${reasons[reason] || reason}`).join(" · "), "small"));
    if (source.invalid) detail.append(node("span", `${source.invalid} incomplete records.`));
    if (source.verified_dates || source.dates_pending) detail.append(node("span", `${source.verified_dates || 0} posting dates verified · ${source.dates_pending || 0} still unknown in this pass`));
    if (source.retry_at && ["blocked", "error", "unavailable", "pending"].includes(source.status)) detail.append(node("span", "Next request after " + timeText(source.retry_at)));
    if (source.last_checked_at) detail.append(node("span", "Last checked " + timeText(source.last_checked_at), "small"));
    if (!source.resolved && ["blocked", "error", "partial", "unavailable"].includes(source.status)) row.classList.add("source-problem");
    row.append(title, detail);
    result.append(row);
  });
}

function fitBadge(fit) {
  if (!fit || fit.score === null) return node("span", "Not rated", "fit-chip unrated");
  const badge = node("span", `${fit.score}% ${fit.band}`, "fit-chip " + fit.band);
  badge.title = `Qualification fit · ${fit.confidence} confidence`;
  return badge;
}

function jobRow(job, applied = false) {
  const row = node("div", null, "job-row");
  const detail = node("div", null, "job-main");
  detail.append(node("strong", job.title), node("span", job.company + (job.company_name_verified ? "" : " (board name)") + " · " + (job.location || "Location unknown") + " · " + job.source));
  const meta = node("div", null, "job-meta");
  if (!applied) {
    meta.append(fitBadge(job.fit));
    if (job.fit?.eligibility === "excluded") meta.append(node("span", "Location or career conflict", "small danger"));
    else if (job.fit?.eligibility === "review") meta.append(node("span", "Requirements to check", "small muted"));
  }
  meta.append(node("span", applied && job.applied_at ? "Applied " + dateText(job.applied_at) : postedText(job), "job-date"));
  const actions = node("div", null, "row-actions");
  actions.append(button("Review", () => reviewJob(job)));
  actions.append(button(applied ? "Undo applied" : "Applied?", async () => {
    try { await markJob(job, applied ? "opportunity" : "applied"); } catch (error) { notify(error.message, true); }
  }, applied ? "secondary" : "primary"));
  if (!applied) actions.append(button("Remove", async () => {
    try { await markJob(job, "removed"); } catch (error) { notify(error.message, true); }
  }, "text-button danger"));
  row.append(detail, meta, actions);
  return row;
}

function renderJobs() {
  const opportunities = state.jobs.filter((job) => job.state === "opportunity");
  const applied = state.jobs.filter((job) => job.state === "applied");
  $("opportunityCount").textContent = opportunities.length;
  $("appliedCount").textContent = applied.length;
  $("documentCount").textContent = state.documents.length;
  const search = $("jobFilter").value.toLowerCase();
  const fitFilter = $("fitFilter").value;
  const shown = opportunities.filter((job) => (job.title + " " + job.company + " " + job.location).toLowerCase().includes(search) &&
    (fitFilter === "all" || (fitFilter === "excluded" ? job.fit?.eligibility === "excluded" : job.fit?.band === fitFilter && job.fit?.eligibility !== "excluded")));
  const sort = $("jobSort").value;
  const dates = (job) => job.posted_at ? new Date(job.posted_at).getTime() : -Infinity;
  if (sort === "date") shown.sort((a, b) => dates(b) - dates(a));
  if (sort === "fit") shown.sort((a, b) => (b.fit?.score ?? -1) - (a.fit?.score ?? -1) || dates(b) - dates(a));
  if (sort === "name") shown.sort((a, b) => a.title.localeCompare(b.title));
  const opportunityList = $("opportunityList");
  opportunityList.replaceChildren(...shown.map((job) => jobRow(job)));
  if (!shown.length) empty(opportunityList, opportunities.length ? "No opportunities match this filter." : "No opportunities yet. Search a board or add a posting.");
  const appliedList = $("appliedList");
  applied.sort((a, b) => (b.applied_at || "").localeCompare(a.applied_at || ""));
  appliedList.replaceChildren(...applied.map((job) => jobRow(job, true)));
  if (!applied.length) empty(appliedList, "Applications you mark as applied will appear here.");
  const current = $("resumeJob").value;
  $("resumeJob").replaceChildren(node("option", "General resume"));
  $("resumeJob").firstChild.value = "";
  for (const job of state.jobs) {
    const option = node("option", job.title + " · " + job.company);
    option.value = job.id;
    $("resumeJob").append(option);
  }
  if (state.jobs.some((job) => job.id === current)) $("resumeJob").value = current;
  renderResumeTarget();
}

function renderResumeTarget() {
  const job = state.jobs.find((entry) => entry.id === $("resumeJob").value);
  const details = $("resumeJobDetails");
  const priorities = $("resumePriorities");
  details.replaceChildren();
  priorities.hidden = !job;
  if (!job) {
    details.textContent = "Build a general resume from your saved profile.";
    priorities.replaceChildren();
    priorities.dataset.key = "";
    return;
  }
  details.append(node("p", job.company + " · " + (job.location || "Location unknown")), fitBadge(job.fit));
  const key = `${job.id}:${state.revision}:${job.updated_at || ""}:${job.description.length}`;
  if (priorities.dataset.key === key) return;
  priorities.dataset.key = key;
  priorities.replaceChildren(node("p", "Loading job priorities…", "muted small"));
  request("/api/jobs/" + job.id + "/fit").then((result) => {
    if (priorities.dataset.key !== key) return;
    const relevant = result.matches.filter((match) => ["core", "required", "duties"].includes(match.requirement.priority) && match.requirement.kind !== "experience" && match.requirement.kind !== "degree").slice(0, 7);
    priorities.replaceChildren(node("strong", "Target priorities"));
    if (!relevant.length) priorities.append(node("p", "Add the job's description to see specific priorities.", "muted small"));
    else for (const match of relevant) priorities.append(node("span", match.requirement.label, "priority-chip " + match.status));
  }).catch(() => { if (priorities.dataset.key === key) priorities.textContent = "Job priorities are temporarily unavailable."; });
}

function renderDocuments() {
  const container = $("documentList");
  container.replaceChildren();
  if (!state.documents.length) return empty(container, "Your checked PDFs will appear here after you build a resume.");
  for (const version of state.documents) {
    const item = node("div", null, "document-row");
    const job = state.jobs.find((entry) => entry.id === version.job_id);
    const target = job || version.checks?.target;
    item.append(node("strong", target ? target.title + " · " + target.company : "Verified resume"),
      node("span", dateText(version.created_at) + " · Profile revision " + version.profile_revision, "muted small"));
    const selected = version.checks?.selection;
    if (selected) item.append(node("span", `${selected.selected_evidence_ids.length} confirmed accomplishments · ${selected.selected_skills.length} skills${selected.omitted_evidence_ids.length ? ` · ${selected.omitted_evidence_ids.length} source bullets left in profile` : ""}`, "muted small"));
    const actions = node("div", null, "actions");
    const open = button("Open PDF", async () => {
      try { await request("/api/documents/" + version.id + "/open", { method: "POST" }); } catch (error) { notify(error.message, true); }
    });
    const download = node("a", "Download PDF", "secondary button-link");
    download.href = "/api/documents/" + version.id + "/pdf";
    download.download = "Resume.pdf";
    actions.append(open, download);
    item.append(actions);
    container.append(item);
  }
}

async function reviewJob(job) {
  const dialog = $("reviewDialog");
  dialog.dataset.job = job.id;
  $("reviewTitle").textContent = job.title;
  $("reviewCompany").textContent = job.company + (job.company_name_verified ? "" : " · board name");
  $("reviewMeta").textContent = (job.location || "Location unknown") + " · " + postedText(job) + " · " + job.source;
  $("reviewDescription").textContent = job.description || "No job description was supplied for this posting.";
  const postingLink = node("a", "Original posting link");
  postingLink.href = job.url;
  postingLink.target = "_blank";
  postingLink.rel = "noopener noreferrer";
  $("reviewActions").replaceChildren(
    button("View posting", async () => {
      try { await request("/api/jobs/" + job.id + "/open", { method: "POST" }); } catch (error) { notify(error.message, true); }
    }),
    button("Create resume", () => {
      dialog.close();
      showView("resume");
      $("resumeJob").value = job.id;
      renderResumeTarget();
    }, "primary"),
    button(job.state === "applied" ? "Undo applied" : "Mark as applied", async () => {
      try { await markJob(job, job.state === "applied" ? "opportunity" : "applied"); dialog.close(); } catch (error) { notify(error.message, true); }
    }),
    postingLink,
  );
  $("reviewFit").replaceChildren(node("p", "Comparing the posting with your saved profile…", "muted"));
  $("reviewRequirements").replaceChildren(node("p", "Analyzing available source text…", "muted"));
  if (!dialog.open) dialog.showModal();
  try {
    const result = await request("/api/jobs/" + job.id + "/fit");
    if (dialog.dataset.job !== job.id) return;
    const summary = $("reviewFit");
    summary.replaceChildren();
    const badges = node("div", null, "fit-heading");
    badges.append(fitBadge(result), node("span", `${result.confidence} confidence`, "muted small"));
    if (result.eligibility === "excluded") badges.append(node("span", "Location or career conflict", "problem-count"));
    else if (result.eligibility === "review") badges.append(node("span", "Review eligibility", "problem-count"));
    summary.append(badges);
    const reasons = node("ul", null, "fit-reasons");
    for (const reason of result.reasons) reasons.append(node("li", reason));
    summary.append(reasons);
    const list = $("reviewRequirements");
    list.replaceChildren();
    const sections = { core: "Primary specialty", required: "Required", duties: "Responsibility", preferred: "Preferred" };
    const statuses = { supported: "Supported", related: "Related evidence", missing: "Missing evidence", unknown: "Needs verification" };
    for (const match of result.matches) {
      const item = match.requirement;
      const line = node("div", null, "requirement");
      const heading = node("div", null, "requirement-heading");
      heading.append(node("strong", item.label), node("span", statuses[match.status], "match-status " + match.status));
      line.append(heading, node("small", sections[item.priority] + " · " + item.source), node("p", match.explanation, "requirement-explanation"));
      if (match.evidence.length) {
        const details = node("details", null, "evidence-details");
        details.append(node("summary", "Profile evidence"));
        const evidence = node("ul");
        for (const item of match.evidence) evidence.append(node("li", item.text));
        details.append(evidence);
        line.append(details);
      }
      list.append(line);
    }
    if (!result.matches.length) list.append(node("p", "No distinct requirements were extracted from the available text.", "muted"));
  } catch (error) {
    $("reviewFit").textContent = error.message;
    $("reviewRequirements").textContent = error.message;
  }
}

async function markJob(job, target) {
  await request("/api/jobs/" + job.id + "/state", { method: "POST", data: { state: target } });
  await refresh();
  notify(target === "applied" ? "Application marked as applied." : target === "removed" ? "Opportunity removed." : "Opportunity restored.");
}

async function runSearch() {
  if (!state.search.sources.length) {
    showView("settings");
    $("boardConfiguration").open = true;
    throw new Error("Add a public employer board in search preferences first.");
  }
  $("searchNow").disabled = true;
  try {
    const result = await request("/api/search", { method: "POST" });
    requestedSearch = result.accepted;
    if (state.search.generation !== result.generation) await refresh();
    else { state.search = result; renderSources(); }
    if (!result.running && requestedSearch) { requestedSearch = false; notify("Board search finished. Review the source results."); }
  } catch (error) { renderSources(); throw error; }
}

async function toggleMonitoring() {
  if (!state.search.sources.length && !state.search.monitoring_enabled) {
    showView("settings");
    $("boardConfiguration").open = true;
    throw new Error("Configure job boards before starting monitoring.");
  }
  await request("/api/search/monitor", { method: "PUT", data: { enabled: !state.search.monitoring_enabled } });
  await refresh();
}

async function pollSearch() {
  try {
    const status = await request("/api/search/status");
    if (status.generation !== state.search.generation) await refresh();
    else { state.search = status; renderSources(); }
    if (requestedSearch && !status.running) {
      requestedSearch = false;
      notify("Board search finished. Review the source results.");
    }
  } catch (_) {
    $("monitorState").textContent = "Search status is temporarily unavailable. Reconnecting…";
  } finally {
    setTimeout(pollSearch, state?.search?.running ? 3000 : 10000);
  }
}

async function removeOldPostings() {
  const days = Number($("cleanupAge").value);
  if (!window.confirm(`Remove opportunities with known posting dates at least ${days} days old?`)) return;
  const result = await request("/api/jobs/cleanup", { method: "POST", data: { days } });
  await refresh();
  notify(`${result.removed} old posting${result.removed === 1 ? "" : "s"} removed.`);
}

async function buildResume() {
  if (profileDirty) throw new Error("Save your profile changes before building a resume.");
  $("resumeBuildStatus").textContent = "Building and checking the PDF…";
  try {
    await request("/api/resumes", { method: "POST", data: {
      expected_revision: state.revision, job_id: $("resumeJob").value || null,
    } });
    await refresh();
    $("resumeBuildStatus").textContent = "Checked PDF saved.";
    notify("Your checked PDF is available in Saved PDFs.");
  } catch (error) {
    $("resumeBuildStatus").textContent = error.message;
    throw error;
  }
}

async function previewBackup() {
  const file = $("backupFile").files[0];
  if (!file) throw new Error("Choose a backup file first.");
  if (file.size > 20 * 1024 * 1024) throw new Error("Choose a backup under 20 MB.");
  backupText = await file.text();
  const result = await request("/api/backup/preview", { method: "POST", data: { backup: backupText } });
  $("backupStatus").textContent = "Profile: " + (result.profile_name || "Empty") + ". " + result.jobs + " posting records, " + result.applied + " applied. Restoring replaces the saved profile and merges the records into this workspace.";
  $("restoreBackup").hidden = false;
}

async function restoreBackup() {
  if (!backupText) throw new Error("Preview a backup first.");
  if (profileDirty || preferencesDirty) throw new Error("Save or review your unsaved changes before restoring a backup.");
  await request("/api/backup/restore", { method: "POST", data: { backup: backupText, expected_revision: state.revision } });
  backupText = "";
  $("restoreBackup").hidden = true;
  $("backupStatus").textContent = "Records restored.";
  profileDirty = false;
  preferencesDirty = false;
  await refresh(true);
  notify("Backup restored.");
}

async function checkUpdates() {
  const result = await request("/api/updates");
  $("updateStatus").textContent = result.message;
  notify(result.message);
}

async function nextWizard() {
  const step = state.onboarding_step;
  if (step === 1) await saveProfile();
  if (step === 2) await savePreferences();
  await request("/api/onboarding", { method: "POST", data: { step: Math.min(step + 1, 4) } });
  await refresh();
  window.scrollTo(0, 0);
}

async function refresh(forceForms = false) {
  const sequence = ++refreshSequence;
  const next = await request("/api/state");
  if (sequence !== refreshSequence) return;
  const previous = state;
  state = next;
  $("sidebarName").textContent = state.profile.name || "Your profile";
  if (forceForms || (!profileDirty && previous?.revision !== state.revision)) fillProfile(state.profile);
  if (forceForms || (!preferencesDirty && JSON.stringify(previous?.preferences) !== JSON.stringify(state.preferences))) fillPreferences(state.preferences);
  renderJobs();
  renderSources();
  renderDocuments();
  renderView();
}

function bindActions() {
  $("navigation").querySelectorAll("[data-view]").forEach((item) => item.addEventListener("click", () => showView(item.dataset.view)));
  document.querySelectorAll("[data-go]").forEach((item) => item.addEventListener("click", () => showView(item.dataset.go)));
  $("collapseSidebar").addEventListener("click", () => {
    const collapsed = $("shell").classList.toggle("collapsed");
    $("collapseSidebar").textContent = collapsed ? "›" : "‹";
    $("collapseSidebar").setAttribute("aria-expanded", String(!collapsed));
    $("collapseSidebar").setAttribute("aria-label", collapsed ? "Expand sidebar" : "Collapse sidebar");
    $("collapseSidebar").title = collapsed ? "Expand sidebar" : "Collapse sidebar";
  });
  $("profileForm").addEventListener("input", () => { profileDirty = true; });
  $("preferencesForm").addEventListener("input", () => { preferencesDirty = true; });
  $("profileForm").addEventListener("submit", (event) => {
    event.preventDefault();
    clicked(event.submitter || event.currentTarget.querySelector('button[type="submit"]'), async () => {
      const warnings = await saveProfile();
      notify(["Profile saved on this computer.", ...warnings].join(" "));
    });
  });
  $("preferencesForm").addEventListener("submit", (event) => {
    event.preventDefault();
    clicked(event.submitter || event.currentTarget.querySelector('button[type="submit"]'), async () => { await savePreferences(); notify("Search preferences saved."); });
  });
  $("addRole").addEventListener("click", () => { addRole(); profileDirty = true; });
  $("addEducation").addEventListener("click", () => { addEducation(); profileDirty = true; });
  $("addTrack").addEventListener("click", () => { addTrack(); profileDirty = true; });
  $("inspectFile").addEventListener("click", (event) => clicked(event.currentTarget, inspectFile));
  $("suggestProfile").addEventListener("click", (event) => clicked(event.currentTarget, inspectPasted));
  $("wizardNext").addEventListener("click", (event) => clicked(event.currentTarget, nextWizard));
  $("wizardBack").addEventListener("click", (event) => clicked(event.currentTarget, async () => {
    await request("/api/onboarding", { method: "POST", data: { step: Math.max(0, state.onboarding_step - 1) } });
    await refresh();
  }));
  $("searchNow").addEventListener("click", () => { runSearch().catch((error) => notify(error.message, true)); });
  $("monitorToggle").addEventListener("click", (event) => clicked(event.currentTarget, toggleMonitoring));
  $("cancelSearch").addEventListener("click", (event) => clicked(event.currentTarget, async () => {
    await request("/api/search/cancel", { method: "POST" });
    notify("Search cancellation requested.");
  }));
  $("clearProblems").addEventListener("click", (event) => clicked(event.currentTarget, async () => {
    const result = await request("/api/search/problems/resolve-all", { method: "POST" });
    await refresh();
    notify(`${result.resolved} source problem${result.resolved === 1 ? "" : "s"} cleared.`);
  }));
  $("cleanupJobs").addEventListener("click", (event) => clicked(event.currentTarget, removeOldPostings));
  $("addCatalogBoards").addEventListener("click", (event) => clicked(event.currentTarget, addCatalogBoards));
  $("addBoardUrl").addEventListener("click", (event) => clicked(event.currentTarget, addBoardUrl));
  $("toggleAdd").addEventListener("click", () => { $("manualJob").hidden = false; $("manualJob").elements.url.focus(); });
  $("cancelAdd").addEventListener("click", () => { $("manualJob").hidden = true; });
  $("manualJob").addEventListener("submit", (event) => {
    event.preventDefault();
    clicked(event.submitter || event.currentTarget.querySelector('button[type="submit"]'), async () => {
      const payload = Object.fromEntries(new FormData($("manualJob")));
      const result = await request("/api/jobs", { method: "POST", data: payload });
      $("manualJob").reset();
      $("manualJob").hidden = true;
      await refresh();
      notify(result.created ? "Opportunity saved." : "This posting is already in your workspace.");
    });
  });
  $("jobFilter").addEventListener("input", renderJobs);
  $("fitFilter").addEventListener("change", renderJobs);
  $("jobSort").addEventListener("change", renderJobs);
  $("closeReview").addEventListener("click", () => $("reviewDialog").close());
  $("resumeJob").addEventListener("change", renderResumeTarget);
  $("buildResume").addEventListener("click", (event) => clicked(event.currentTarget, buildResume));
  $("refreshHardware").addEventListener("click", (event) => clicked(event.currentTarget, loadHardware));
  $("backupFile").addEventListener("change", () => { backupText = ""; $("restoreBackup").hidden = true; $("backupStatus").textContent = ""; });
  $("previewBackup").addEventListener("click", (event) => clicked(event.currentTarget, previewBackup));
  $("restoreBackup").addEventListener("click", (event) => clicked(event.currentTarget, restoreBackup));
  $("sidebarUpdate").addEventListener("click", (event) => clicked(event.currentTarget, checkUpdates));
  $("settingsUpdate").addEventListener("click", (event) => clicked(event.currentTarget, checkUpdates));
}

async function start() {
  try {
    const launch = new URLSearchParams(location.hash.slice(1)).get("launch");
    if (launch) {
      history.replaceState(null, "", location.pathname);
      try {
        await request("/api/session", { method: "POST", data: { launch_token: launch } });
      } catch (error) {
        // A previous successful launch may already have left a valid cookie.
        await request("/api/state");
      }
    }
    bindActions();
    await refresh(true);
    $("connection").hidden = true;
    $("shell").hidden = false;
    if (window.innerWidth <= 900) {
      $("shell").classList.add("collapsed");
      $("collapseSidebar").textContent = "›";
      $("collapseSidebar").setAttribute("aria-expanded", "false");
      $("collapseSidebar").setAttribute("aria-label", "Expand sidebar");
      $("collapseSidebar").title = "Expand sidebar";
    }
    setTimeout(pollSearch, 2000);
    try { await loadCatalog(); } catch (error) { notify(error.message, true); }
    try { await loadHardware(); } catch (error) { notify(error.message, true); }
  } catch (error) {
    $("connectionMessage").textContent = error.message;
  }
}

start();
