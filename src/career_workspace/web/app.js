"use strict";

const $ = (id) => document.getElementById(id);
let state;
let currentView = "opportunities";
let profileDirty = false;
let preferencesDirty = false;
let sourceResults = [];
let backupText = "";
let hardwareInfo = null;
let noticeTimeout;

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

function dateText(value) {
  if (!value) return "Date unknown";
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? "Date unknown" : date.toLocaleDateString(undefined, { month: "short", day: "numeric", year: "numeric" });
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
  await request("/api/profile", { method: "PUT", data: { expected_revision: state.revision, profile } });
  profileDirty = false;
  await refresh();
}

function fillPreferences(preferences) {
  const form = $("preferencesForm");
  form.elements.target_titles.value = preferences.target_titles.join("\n");
  form.elements.location.value = preferences.location || "";
  form.elements.include_remote.checked = preferences.include_remote;
  form.elements.greenhouse_boards.value = preferences.greenhouse_boards.join("\n");
  preferencesDirty = false;
}

async function savePreferences() {
  const form = $("preferencesForm");
  await request("/api/preferences", { method: "PUT", data: {
    target_titles: lines(form.elements.target_titles.value),
    location: form.elements.location.value.trim(), country: state.preferences.country,
    include_remote: form.elements.include_remote.checked, greenhouse_boards: lines(form.elements.greenhouse_boards.value),
  } });
  preferencesDirty = false;
  await refresh();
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
      "Choose your target roles and any public Greenhouse boards you want to search. You can change these preferences later.",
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
  const result = $("sourceResults");
  result.replaceChildren();
  if (!sourceResults.length) {
    const configured = state.preferences.greenhouse_boards.length;
    result.append(node("p", configured ? configured + " configured board" + (configured === 1 ? "" : "s") + ". Choose Search Greenhouse to check now." : "Add a public board name under Settings, or add a job posting directly.", "muted"));
    return;
  }
  sourceResults.forEach((source) => {
    const row = node("div", null, "source-row");
    row.append(node("strong", source.board), node("span", source.status + " · " + source.checked + " checked · " + source.new + " new · " + source.already_saved + " saved. " + source.message));
    result.append(row);
  });
}

function jobRow(job, applied = false) {
  const row = node("div", null, "job-row");
  const detail = node("div", null, "job-main");
  detail.append(node("strong", job.title), node("span", job.company + (job.company_name_verified ? "" : " (board name)") + " · " + (job.location || "Location unknown") + " · " + job.source));
  const date = node("span", applied && job.applied_at ? "Applied " + dateText(job.applied_at) : dateText(job.posted_at), "job-date");
  const actions = node("div", null, "row-actions");
  actions.append(button("Review", () => reviewJob(job)));
  actions.append(button(applied ? "Undo applied" : "Applied?", async () => {
    try { await markJob(job, applied ? "opportunity" : "applied"); } catch (error) { notify(error.message, true); }
  }, applied ? "secondary" : "primary"));
  if (!applied) actions.append(button("Remove", async () => {
    try { await markJob(job, "removed"); } catch (error) { notify(error.message, true); }
  }, "text-button danger"));
  row.append(detail, date, actions);
  return row;
}

function renderJobs() {
  const opportunities = state.jobs.filter((job) => job.state === "opportunity");
  const applied = state.jobs.filter((job) => job.state === "applied");
  $("opportunityCount").textContent = opportunities.length;
  $("appliedCount").textContent = applied.length;
  $("documentCount").textContent = state.documents.length;
  const search = $("jobFilter").value.toLowerCase();
  const shown = opportunities.filter((job) => (job.title + " " + job.company + " " + job.location).toLowerCase().includes(search));
  const opportunityList = $("opportunityList");
  opportunityList.replaceChildren(...shown.map((job) => jobRow(job)));
  if (!shown.length) empty(opportunityList, opportunities.length ? "No opportunities match this filter." : "No opportunities yet. Search a board or add a posting.");
  const appliedList = $("appliedList");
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
  $("resumeJobDetails").textContent = job ? job.company + " · " + (job.location || "Location unknown") : "Build a general resume from your saved profile.";
}

function renderDocuments() {
  const container = $("documentList");
  container.replaceChildren();
  if (!state.documents.length) return empty(container, "Your checked PDFs will appear here after you build a resume.");
  for (const version of state.documents) {
    const item = node("div", null, "document-row");
    const job = state.jobs.find((entry) => entry.id === version.job_id);
    item.append(node("strong", job ? job.title + " · " + job.company : "Verified resume"),
      node("span", dateText(version.created_at) + " · Profile revision " + version.profile_revision, "muted small"));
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
  $("reviewMeta").textContent = (job.location || "Location unknown") + " · " + dateText(job.posted_at) + " · " + job.source;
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
  $("reviewRequirements").replaceChildren(node("p", "Analyzing available source text…", "muted"));
  if (!dialog.open) dialog.showModal();
  try {
    const result = await request("/api/jobs/" + job.id + "/requirements");
    if (dialog.dataset.job !== job.id) return;
    const list = $("reviewRequirements");
    list.replaceChildren();
    for (const item of result.requirements) {
      const line = node("div", null, "requirement");
      const section = { required: "Required", duties: "Responsibility", preferred: "Preferred" }[item.section];
      line.append(node("strong", item.label), node("small", section + " · " + item.source));
      list.append(line);
    }
    if (!result.requirements.length) list.append(node("p", "No distinct requirements were extracted from the available text.", "muted"));
    list.append(node("p", "Qualification scoring is a separate development milestone.", "muted small"));
  } catch (error) {
    $("reviewRequirements").textContent = error.message;
  }
}

async function markJob(job, target) {
  await request("/api/jobs/" + job.id + "/state", { method: "POST", data: { state: target } });
  await refresh();
  notify(target === "applied" ? "Application marked as applied." : target === "removed" ? "Opportunity removed." : "Opportunity restored.");
}

async function runSearch() {
  if (!state.preferences.greenhouse_boards.length) {
    showView("settings");
    throw new Error("Add a public Greenhouse board name in search preferences first.");
  }
  $("searchNow").textContent = "Checking boards…";
  try {
    const result = await request("/api/search/greenhouse", { method: "POST", data: {} });
    sourceResults = result.sources;
    await refresh();
    notify("Board search completed. Review the source results above.");
  } finally {
    $("searchNow").textContent = "Search Greenhouse";
  }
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
  state = await request("/api/state");
  $("sidebarName").textContent = state.profile.name || "Your profile";
  if (forceForms || !profileDirty) fillProfile(state.profile);
  if (forceForms || !preferencesDirty) fillPreferences(state.preferences);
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
    clicked(event.submitter || event.currentTarget.querySelector('button[type="submit"]'), async () => { await saveProfile(); notify("Profile saved on this computer."); });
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
  $("searchNow").addEventListener("click", (event) => clicked(event.currentTarget, runSearch));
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
    try { await loadHardware(); } catch (error) { notify(error.message, true); }
  } catch (error) {
    $("connectionMessage").textContent = error.message;
  }
}

start();
