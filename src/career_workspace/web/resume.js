"use strict";

let resumeSettings = null;
let editorDraft = null;
let editorDirty = false;
let editorChanges = 0;
let editorSaveTimer;
let editorSaving = null;
let editorTask = null;
let editorTab = "priorities";
let exportingVersion = null;
let editorListTimer;

const writingLabels = { inspiration: "Inspiration", rewrite: "Rewrite my experience", verified: "Verified wording" };
const writingDescriptions = {
  inspiration: "Draft hypothetical achievement examples and role-specific skills. Review every example before using it.",
  rewrite: "Rephrase relevant accomplishments from your saved experience, with source references.",
  verified: "Select and reorder your exact confirmed wording."
};
const provenanceLabels = { source: "Confirmed source", rewrite: "Rewritten · review", example: "Example · review", manual: "Edited · review" };

function handleEditorAction(action) {
  return async (event) => {
    const button = event?.currentTarget;
    if (button?.disabled) return;
    if (button) button.disabled = true;
    try { await action(event); }
    catch (error) { notify(error.message, true); }
    finally { if (button) button.disabled = false; updateEditorControls(); }
  };
}

function modeOptions(workflow, mode, help) {
  const inspiration = Array.from(mode.options).find((option) => option.value === "inspiration");
  inspiration.disabled = workflow.value === "quick_part_time";
  if (inspiration.disabled && mode.value === "inspiration") mode.value = "rewrite";
  if (help) help.textContent = writingDescriptions[mode.value];
}

function fillResumeSettings(settings) {
  resumeSettings = settings;
  const form = $("resumeSettingsForm");
  for (const key of ["workflow", "mode", "page_size", "page_limit", "export_folder", "auto_threshold", "auto_limit"]) {
    form.elements[key].value = settings[key];
  }
  for (const key of ["auto_enabled", "auto_idle_only", "auto_on_battery"]) form.elements[key].checked = settings[key];
  modeOptions(form.elements.workflow, form.elements.mode);
  $("wizardWritingMode").value = settings.mode;
  $("wizardWritingHelp").textContent = writingDescriptions[settings.mode];
  if (!editorDraft) setSetupDefaults();
}

function setSetupDefaults() {
  if (!resumeSettings) return;
  $("resumeWorkflow").value = resumeSettings.workflow;
  $("resumeMode").value = resumeSettings.mode;
  $("resumePageSize").value = resumeSettings.page_size;
  $("resumePageLimit").value = resumeSettings.page_limit;
  modeOptions($("resumeWorkflow"), $("resumeMode"), $("resumeModeHelp"));
}

async function loadResumeSettings() {
  fillResumeSettings(await request("/api/editor/settings"));
}

async function saveResumeSettings() {
  const form = $("resumeSettingsForm");
  const payload = {};
  for (const key of ["workflow", "mode", "page_size", "export_folder"]) payload[key] = form.elements[key].value;
  for (const key of ["page_limit", "auto_threshold", "auto_limit"]) payload[key] = Number(form.elements[key].value);
  for (const key of ["auto_enabled", "auto_idle_only", "auto_on_battery"]) payload[key] = form.elements[key].checked;
  fillResumeSettings(await request("/api/editor/settings", { method: "PUT", data: payload }));
  notify("Resume preferences saved.");
}

function refreshResumeTargets() {
  const select = $("resumeJob");
  const previous = select.value;
  const general = node("option", "General resume"); general.value = "";
  const manual = node("option", "Paste a job posting"); manual.value = "__manual__";
  select.replaceChildren(general, manual);
  for (const job of state.jobs) {
    const option = node("option", `${job.title} · ${job.company}`);
    option.value = job.id;
    select.append(option);
  }
  if (Array.from(select.options).some((option) => option.value === previous)) select.value = previous;
  resumeTargetChanged();
}

function resumeTargetChanged() {
  const choice = $("resumeJob").value;
  const manual = choice === "__manual__";
  $("resumeManualFields").hidden = !manual;
  const job = state.jobs.find((entry) => entry.id === choice);
  const details = $("resumeJobDetails");
  details.replaceChildren();
  if (job) details.append(node("p", `${job.company} · ${job.location || "Location unknown"}`), fitBadge(job.fit));
  else if (!manual) details.textContent = "Prepare a general resume from your saved profile.";
}

function setupRequest(reuse = true) {
  const choice = $("resumeJob").value;
  let target = {};
  if (choice === "__manual__") target = { company: $("resumeManualCompany").value.trim(), title: $("resumeManualTitle").value.trim(),
    url: $("resumeManualUrl").value.trim(), description: $("resumeManualDescription").value.trim() };
  else if (choice) target = { job_id: choice };
  return { expected_revision: state.revision, target, workflow: $("resumeWorkflow").value,
    mode: $("resumeMode").value, page_size: $("resumePageSize").value, page_limit: Number($("resumePageLimit").value), reuse };
}

async function prepareResume(body = null) {
  if (profileDirty) throw new Error("Save your profile changes before creating a resume draft.");
  await flushEditorEdits(true);
  $("resumeSetupStatus").textContent = "Analyzing the job requirements…";
  try {
    const draft = await request("/api/editor/drafts", { method: "POST", data: body || setupRequest() });
    openEditorDraft(draft);
    await loadDraftList();
  } finally { $("resumeSetupStatus").textContent = ""; }
}

async function resumeOpenJob(jobId) {
  showView("resume");
  try {
    if (!resumeSettings) await loadResumeSettings();
    if (editorDraft?.target.job_id === jobId && !editorDraft.source_changed) { renderEditor(); return; }
    setSetupDefaults();
    $("resumeJob").value = jobId;
    resumeTargetChanged();
    await prepareResume();
  } catch (error) { notify(error.message, true); }
}

async function loadDraftList() {
  const { drafts } = await request("/api/editor/drafts");
  const list = $("draftList");
  list.replaceChildren();
  if (!drafts.length) { empty(list, "No drafts yet. Select an opportunity to begin."); return; }
  for (const draft of drafts) {
    const row = node("div", null, "document-row draft-list-row");
    const title = [draft.target.title, draft.target.company].filter(Boolean).join(" · ") || "General resume";
    const description = [writingLabels[draft.mode], draft.built ? "Drafted" : "Analyzed", draft.automatic ? "Automatic" : null].filter(Boolean).join(" · ");
    const info = node("div"); info.append(node("strong", title), node("span", description, "muted small"));
    row.append(info, button("Open draft", handleEditorAction(async () => {
      await flushEditorEdits(true);
      openEditorDraft(await request(`/api/editor/drafts/${draft.id}`));
    }))) ;
    list.append(row);
  }
}

function openEditorDraft(draft) {
  clearTimeout(editorSaveTimer);
  editorDraft = draft;
  editorDirty = false;
  editorChanges = 0;
  editorTask = null;
  editorTab = draft.built ? "content" : "priorities";
  renderEditor();
  if (currentView === "resume") window.scrollTo(0, 0);
}

async function resumeViewOpened() {
  try {
    if (!resumeSettings) await loadResumeSettings();
    await loadDraftList();
    if (editorDraft) renderEditor();
  } catch (error) { notify(error.message, true); }
}

function editorEntry(kind, id) {
  return kind === "priority" ? editorDraft.priorities.find((item) => item.match.requirement.id === id) :
    kind === "bullet" ? editorDraft.bullets.find((item) => item.id === id) : editorDraft.skills.find((item) => item.id === id);
}

function markEditorChanged() {
  editorDirty = true;
  editorChanges += 1;
  editorDraft.preview = null;
  $("editorAutosave").textContent = "Saving changes…";
  $("editorPreviewStatus").textContent = "Update the preview to see your latest changes.";
  $("editorPreviewChecks").hidden = true;
  $("editorPreviewWarnings").hidden = true;
  $("editorPreviewPages").classList.add("stale-preview");
  updateEditorControls();
  clearTimeout(editorSaveTimer);
  editorSaveTimer = setTimeout(() => { flushEditorEdits(false).catch((error) => { $("editorAutosave").textContent = error.message; }); }, 550);
}

function draftPayload(draft) {
  return { expected_revision: draft.revision,
    priorities: draft.priorities.map((item) => ({ id: item.match.requirement.id, label: item.match.requirement.label.trim(), enabled: item.enabled })),
    bullets: draft.bullets.map((item) => ({ id: item.id, role_id: item.role_id, text: item.text.trim(), included: item.included })),
    skills: draft.skills.map((item) => ({ id: item.id, text: item.text.trim(), included: item.included })),
    included_roles: draft.included_roles, summary: draft.summary, page_size: draft.page_size, page_limit: draft.page_limit };
}

async function flushEditorEdits(strict = false) {
  clearTimeout(editorSaveTimer);
  if (editorSaving) {
    await editorSaving;
    return flushEditorEdits(strict);
  }
  if (!editorDraft || !editorDirty) return;
  const draft = editorDraft;
  const changes = editorChanges;
  const payload = draftPayload(draft);
  if (payload.bullets.some((item) => !item.text) || payload.skills.some((item) => !item.text) || payload.priorities.some((item) => !item.label)) {
    $("editorAutosave").textContent = "Complete or remove blank entries before saving.";
    if (strict) throw new Error("Complete or remove blank draft entries first.");
    return;
  }
  editorSaving = request(`/api/editor/drafts/${draft.id}`, { method: "PUT", data: payload }).then((saved) => {
    if (editorDraft?.id !== draft.id) return;
    if (editorChanges === changes) {
      // Keep the current form nodes mounted while someone is typing.
      editorDraft = saved;
      editorDirty = false;
      $("editorAutosave").textContent = "Draft saved locally.";
    } else {
      editorDraft.revision = saved.revision;
      editorDraft.source_changed = saved.source_changed;
      $("editorAutosave").textContent = "Saving changes…";
    }
    updateEditorControls();
  });
  try { await editorSaving; }
  finally { editorSaving = null; }
  if (editorDirty) {
    if (strict) return flushEditorEdits(true);
    editorSaveTimer = setTimeout(() => { flushEditorEdits(false).catch((error) => { $("editorAutosave").textContent = error.message; }); }, 550);
  }
}

function checkControl(checked, title, callback) {
  const label = node("label", null, "inline-check editor-include");
  const input = document.createElement("input"); input.type = "checkbox"; input.checked = checked;
  if (!title) input.setAttribute("aria-label", "Include skill");
  input.addEventListener("change", () => callback(input.checked));
  label.append(input, node("span", title));
  return label;
}

function movePriority(id, delta) {
  const index = editorDraft.priorities.findIndex((item) => item.match.requirement.id === id);
  const end = index + delta;
  if (end < 0 || end >= editorDraft.priorities.length) return;
  const priorities = editorDraft.priorities;
  [priorities[index], priorities[end]] = [priorities[end], priorities[index]];
  markEditorChanged(); renderPriorities();
}

function addPriority() {
  const input = $("editorPriorityInput");
  const label = input.value.trim();
  if (!label) return;
  if (editorDraft.priorities.length >= 80) throw new Error("This draft supports up to 80 priorities.");
  const id = uniqueId();
  editorDraft.priorities.push({ enabled: true, match: { requirement: { id, label, source: "Selected by applicant", priority: "required" }, status: "unknown", evidence: [], explanation: "Selected for this resume." } });
  input.value = "";
  markEditorChanged(); renderPriorities();
}

function renderPriorities() {
  const container = $("editorPriorityList"); container.replaceChildren();
  const priorities = editorDraft.priorities;
  if (!priorities.length) { empty(container, "No job priorities yet. Add any keywords you want the resume to emphasize."); return; }
  const labels = { core: "Primary", required: "Required", duties: "Responsibility", preferred: "Preferred" };
  const states = { supported: "Supported", related: "Related evidence", missing: "Missing evidence", unknown: "Review" };
  for (const [index, priority] of priorities.entries()) {
    const requirement = priority.match.requirement;
    const id = requirement.id;
    const row = node("article", null, "editor-priority");
    const top = node("div", null, "priority-top");
    top.append(checkControl(priority.enabled, `${index + 1}.`, (checked) => { editorEntry("priority", id).enabled = checked; markEditorChanged(); }));
    const input = document.createElement("input"); input.value = requirement.label; input.maxLength = 250; input.setAttribute("aria-label", `Priority ${index + 1}`);
    input.addEventListener("input", () => { editorEntry("priority", id).match.requirement.label = input.value; markEditorChanged(); });
    top.append(input);
    const options = node("div", null, "editor-icon-actions");
    const up = button("↑", () => movePriority(id, -1), "text-button"); up.disabled = index === 0; up.title = "Move priority up"; up.setAttribute("aria-label", "Move priority up");
    const down = button("↓", () => movePriority(id, 1), "text-button"); down.disabled = index === priorities.length - 1; down.title = "Move priority down"; down.setAttribute("aria-label", "Move priority down");
    const remove = button("×", () => { editorDraft.priorities = editorDraft.priorities.filter((item) => item.match.requirement.id !== id); markEditorChanged(); renderPriorities(); }, "text-button danger"); remove.title = "Remove priority"; remove.setAttribute("aria-label", "Remove priority");
    options.append(up, down, remove); top.append(options); row.append(top);
    const meta = node("div", null, "priority-meta");
    meta.append(node("span", labels[requirement.priority] || "Custom", "muted small"), node("span", states[priority.match.status] || "Review", `match-status ${priority.match.status}`));
    row.append(meta);
    const detail = node("details", null, "evidence-details"); detail.append(node("summary", "Posting & source evidence"), node("p", requirement.source, "muted small"));
    for (const item of priority.match.evidence || []) detail.append(node("p", item.text, "muted small"));
    row.append(detail); container.append(row);
  }
}

function moveBullet(id, delta) {
  const index = editorDraft.bullets.findIndex((item) => item.id === id);
  const current = editorDraft.bullets[index];
  const candidates = editorDraft.bullets.map((item, number) => ({ item, number })).filter(({ item }) => item.role_id === current.role_id);
  const position = candidates.findIndex(({ item }) => item.id === id);
  const neighbor = candidates[position + delta];
  if (!neighbor) return;
  [editorDraft.bullets[index], editorDraft.bullets[neighbor.number]] = [editorDraft.bullets[neighbor.number], editorDraft.bullets[index]];
  markEditorChanged(); renderEditorContent();
}

function addBullet(roleId) {
  if (editorDraft.bullets.length >= 420) throw new Error("There are too many statements in this draft.");
  const id = uniqueId();
  editorDraft.bullets.push({ id, text: "", role_id: roleId, origin: "manual", evidence_ids: [], included: true });
  markEditorChanged(); renderEditorContent();
  document.querySelector(`[data-bullet-id="${id}"] textarea`)?.focus();
}

function bulletRow(bullet, sourceEvidence) {
  const row = node("div", null, "editor-bullet"); row.dataset.bulletId = bullet.id;
  const top = node("div", null, "editor-bullet-meta");
  top.append(checkControl(bullet.included, "Include", (checked) => { editorEntry("bullet", bullet.id).included = checked; markEditorChanged(); }));
  const badge = node("span", provenanceLabels[bullet.origin] || "Review", `provenance ${bullet.origin}`); top.append(badge);
  const controls = node("div", null, "editor-icon-actions");
  const up = button("↑", () => moveBullet(bullet.id, -1), "text-button"); up.title = "Move statement up"; up.setAttribute("aria-label", "Move statement up");
  const down = button("↓", () => moveBullet(bullet.id, 1), "text-button"); down.title = "Move statement down"; down.setAttribute("aria-label", "Move statement down");
  const remove = button("×", () => { editorDraft.bullets = editorDraft.bullets.filter((item) => item.id !== bullet.id); markEditorChanged(); renderEditorContent(); }, "text-button danger"); remove.title = "Remove statement"; remove.setAttribute("aria-label", "Remove statement");
  controls.append(up, down, remove); top.append(controls); row.append(top);
  const area = document.createElement("textarea"); area.rows = 3; area.maxLength = 2000; area.value = bullet.text; area.placeholder = "Enter a confirmed accomplishment or edit this example."; area.setAttribute("aria-label", "Resume statement");
  area.addEventListener("input", () => {
    const item = editorEntry("bullet", bullet.id); item.text = area.value;
    const recovered = Array.from(sourceEvidence.values()).some((source) => source.text === area.value && source.role_id === item.role_id);
    item.origin = recovered ? "source" : "manual"; badge.textContent = provenanceLabels[item.origin]; badge.className = `provenance ${item.origin}`;
    markEditorChanged();
  });
  row.append(area);
  const evidence = (bullet.evidence_ids || []).map((id) => sourceEvidence.get(id)).filter(Boolean);
  if (evidence.length) {
    const detail = node("details", null, "evidence-details"); detail.append(node("summary", "Original source evidence"));
    for (const source of evidence) detail.append(node("p", source.text, "muted small"));
    row.append(detail);
  }
  return row;
}

function skillRow(skill) {
  const row = node("div", null, "editor-skill");
  row.append(checkControl(skill.included, "", (checked) => { editorEntry("skill", skill.id).included = checked; markEditorChanged(); }));
  const input = document.createElement("input"); input.value = skill.text; input.maxLength = 450; input.setAttribute("aria-label", "Resume skill");
  const badge = node("span", provenanceLabels[skill.origin], `provenance ${skill.origin}`);
  input.addEventListener("input", () => { const item = editorEntry("skill", skill.id); item.text = input.value; item.origin = editorDraft.source.skills.includes(input.value) ? "source" : "manual"; badge.textContent = provenanceLabels[item.origin]; badge.className = `provenance ${item.origin}`; markEditorChanged(); });
  const remove = button("×", () => { editorDraft.skills = editorDraft.skills.filter((item) => item.id !== skill.id); markEditorChanged(); renderEditorContent(); }, "text-button danger"); remove.setAttribute("aria-label", "Remove skill");
  row.append(input, badge, remove);
  return row;
}

function addSkill() {
  const field = $("editorSkillInput"); const value = field.value.trim();
  if (!value) return;
  if (editorDraft.skills.length >= 160) throw new Error("There are too many skills in this draft.");
  editorDraft.skills.push({ id: uniqueId(), text: value, included: true, origin: editorDraft.source.skills.includes(value) ? "source" : "manual" });
  field.value = ""; markEditorChanged(); renderEditorContent();
}

function renderEditorContent() {
  $("editorContentEmpty").hidden = editorDraft.built;
  $("editorContentFields").hidden = !editorDraft.built;
  const notes = $("editorBuildNotes"); notes.replaceChildren(); notes.hidden = !editorDraft.notes.length;
  for (const note of editorDraft.notes) notes.append(node("p", note, "small"));
  if (!editorDraft.built) return;
  $("editorSummary").value = editorDraft.summary || "";
  $("editorInterests").textContent = editorDraft.source.interests.length ? "Interests included · " + editorDraft.source.interests.join(", ") : "";
  const roles = $("editorRoles"); roles.replaceChildren();
  const evidence = new Map();
  const activeTrack = editorDraft.source.tracks.find((track) => track.id === editorDraft.source.active_track_id);
  const activeEvidence = activeTrack?.evidence_ids.length ? new Set(activeTrack.evidence_ids) : null;
  for (const role of editorDraft.source.roles) for (const bullet of role.bullets) {
    if (bullet.confirmed && (!activeEvidence || activeEvidence.has(bullet.id))) evidence.set(bullet.id, { text: bullet.text, role_id: role.id });
  }
  for (const role of editorDraft.source.roles) {
    if (!role.company || !role.title) continue;
    const section = node("section", null, "editor-role");
    const heading = node("div", null, "section-heading"); const names = node("div");
    names.append(node("h3", role.title), node("p", `${role.company} · ${role.dates || "Dates not entered"}`, "muted small"));
    heading.append(names, checkControl(editorDraft.included_roles.includes(role.id), "Include role", (checked) => {
      if (checked && !editorDraft.included_roles.includes(role.id)) editorDraft.included_roles.push(role.id);
      if (!checked) editorDraft.included_roles = editorDraft.included_roles.filter((id) => id !== role.id);
      markEditorChanged();
    })); section.append(heading);
    const bullets = editorDraft.bullets.filter((bullet) => bullet.role_id === role.id);
    for (const bullet of bullets.filter((item) => item.included)) section.append(bulletRow(bullet, evidence));
    const available = bullets.filter((item) => !item.included);
    if (available.length) {
      const other = node("details", null, "details editor-available"); other.append(node("summary", `${available.length} additional statement${available.length === 1 ? "" : "s"}`));
      for (const bullet of available) other.append(bulletRow(bullet, evidence));
      section.append(other);
    }
    section.append(button("+ Add statement", () => addBullet(role.id), "text-button")); roles.append(section);
  }
  const unassigned = editorDraft.bullets.filter((bullet) => !bullet.role_id);
  if (unassigned.length) {
    const section = node("section", null, "editor-role"); section.append(node("h3", "Unassigned examples"), node("p", "Choose an experience entry in your source profile before including these examples.", "muted small"));
    for (const bullet of unassigned) section.append(node("p", bullet.text, "muted"));
    roles.append(section);
  }
  const skills = $("editorSkills"); skills.replaceChildren();
  for (const skill of editorDraft.skills.filter((item) => item.included)) skills.append(skillRow(skill));
  const available = editorDraft.skills.filter((item) => !item.included);
  if (available.length) {
    const details = node("details", null, "details editor-available"); details.append(node("summary", `${available.length} additional skills`));
    for (const skill of available) details.append(skillRow(skill)); skills.append(details);
  }
}

function switchEditorTab(tab) {
  editorTab = tab;
  $("tabPriorities").classList.toggle("active", tab === "priorities");
  $("tabContent").classList.toggle("active", tab === "content");
  $("tabPriorities").setAttribute("aria-selected", String(tab === "priorities"));
  $("tabContent").setAttribute("aria-selected", String(tab === "content"));
  $("editorPrioritiesPanel").hidden = tab !== "priorities";
  $("editorContentPanel").hidden = tab !== "content";
}

function updateEditorControls() {
  if (!editorDraft) return;
  const busy = editorTask?.status === "queued" || editorTask?.status === "running";
  const preview = editorDraft.preview;
  $("editorBuild").textContent = editorDraft.built ? "Rebuild draft" : "Build draft";
  $("editorBuild").disabled = busy;
  document.querySelector(".editor-left").inert = busy;
  document.querySelector(".editor-preview-options").inert = busy;
  $("editorChangeMode").disabled = busy;
  $("editorEditTarget").disabled = busy;
  $("editorUpdateSource").disabled = busy;
  $("editorPreview").disabled = busy || !editorDraft.built;
  $("editorSavePdf").disabled = busy || editorDirty || !editorDraft.built || preview?.status !== "ready" || preview.revision !== editorDraft.revision;
  $("editorCancel").hidden = !busy;
  $("editorCancel").disabled = !editorTask?.id;
  const taskState = $("editorTaskState");
  if (busy) taskState.textContent = editorTask.stage;
  $("editorProgress").hidden = !busy;
  if (busy) $("editorProgress").value = editorTask.progress;
}

function renderEditorPreview() {
  const container = $("editorPreviewPages"); const metadata = $("editorPreviewChecks"); const warnings = $("editorPreviewWarnings");
  container.replaceChildren(); container.classList.toggle("stale-preview", editorDirty); metadata.hidden = true; warnings.hidden = true;
  const preview = editorDraft.preview;
  $("editorPageSize").value = editorDraft.page_size;
  $("editorPageLimit").value = editorDraft.page_limit;
  if (!preview || preview.revision !== editorDraft.revision) {
    $("editorPreviewStatus").textContent = editorDraft.built ? "Refresh the preview to check this draft." : "Build a draft to preview the PDF.";
    empty(container, "The current PDF preview is not ready."); return;
  }
  $("editorPreviewStatus").textContent = preview.message;
  if (preview.status !== "ready") { empty(container, preview.message); return; }
  for (let page = 1; page <= preview.checks.pages; page++) {
    const image = document.createElement("img"); image.src = `/api/editor/drafts/${editorDraft.id}/preview/${page}?revision=${editorDraft.revision}`;
    image.alt = `Checked resume preview, page ${page}`; image.className = "checked-page"; container.append(image);
  }
  metadata.replaceChildren(node("span", `${preview.checks.pages} page${preview.checks.pages === 1 ? "" : "s"} · ${editorDraft.page_size === "letter" ? "US Letter" : "A4"}`), node("span", `Text and geometry checked · ${Math.round(preview.checks.fill_ratio * 100)}% content fill`)); metadata.hidden = false;
  if (editorDraft.review_items?.length) { warnings.textContent = `${editorDraft.review_items.length} included item${editorDraft.review_items.length === 1 ? " requires" : "s require"} factual review before export.`; warnings.hidden = false; }
}

function renderEditor() {
  if (!editorDraft) return;
  $("resumeSetup").hidden = true; $("resumeEditor").hidden = false; $("resumeNew").hidden = false;
  $("editorTargetTitle").textContent = editorDraft.target.title || "General resume";
  $("editorTargetMeta").textContent = [editorDraft.target.company, editorDraft.workflow === "quick_part_time" ? "Quick Part-Time" : "Professional", writingLabels[editorDraft.mode], `Profile revision ${editorDraft.profile_revision}`, editorDraft.built ? editorDraft.writer === "offline" ? "Offline writing" : editorDraft.writer : null].filter(Boolean).join(" · ");
  $("editorSourceChanged").hidden = !editorDraft.source_changed; $("editorUpdateSource").hidden = !editorDraft.source_changed;
  $("editorEditTarget").hidden = Boolean(editorDraft.target.job_id);
  $("editorAutosave").textContent = editorDirty ? "Unsaved changes" : "Draft saved locally.";
  $("editorTaskState").textContent = editorDraft.preview?.message || (editorDraft.built ? "Draft ready for editing." : "Review the priorities, then build your draft.");
  renderPriorities(); renderEditorContent(); renderEditorPreview(); switchEditorTab(editorTab); updateEditorControls();
}

async function newResume() {
  await flushEditorEdits(true);
  editorDraft = null; editorTask = null; editorDirty = false;
  $("resumeSetup").hidden = false; $("resumeEditor").hidden = true; $("resumeNew").hidden = true;
  setSetupDefaults(); await loadDraftList(); window.scrollTo(0, 0);
}

async function changeMode(editTarget = false) {
  await flushEditorEdits(true);
  const draft = editorDraft;
  await newResume();
  if (draft.target.job_id) $("resumeJob").value = draft.target.job_id;
  else if (draft.target.description || draft.target.company || draft.target.title) {
    $("resumeJob").value = "__manual__"; $("resumeManualCompany").value = draft.target.company; $("resumeManualTitle").value = draft.target.title;
    $("resumeManualUrl").value = draft.target.url; $("resumeManualDescription").value = draft.target.description;
  }
  $("resumeWorkflow").value = draft.workflow; $("resumeMode").value = draft.mode; $("resumePageSize").value = draft.page_size; $("resumePageLimit").value = draft.page_limit;
  if (editTarget && !draft.target.job_id) $("resumeJob").value = "__manual__";
  modeOptions($("resumeWorkflow"), $("resumeMode"), $("resumeModeHelp")); resumeTargetChanged();
  (editTarget ? $("resumeManualCompany") : $("resumeMode")).focus();
}

async function startEditorTask(operation) {
  await flushEditorEdits(true);
  if (operation === "build" && editorDraft.built && !window.confirm("Rebuild this draft using its current priorities? The checked PDF history stays available.")) return;
  const id = editorDraft.id;
  const revision = editorDraft.revision;
  editorTask = { status: "queued", stage: "Preparing the draft…", progress: 0 };
  updateEditorControls();
  let submitted;
  try { submitted = await request(`/api/editor/drafts/${id}/${operation}`, { method: "POST", data: { expected_revision: revision } }); }
  catch (error) {
    if (editorDraft?.id === id) { editorTask = null; updateEditorControls(); }
    throw error;
  }
  if (editorDraft?.id === id) editorTask = submitted;
  updateEditorControls();
  const taskId = submitted.id;
  while (true) {
    await new Promise((resolve) => setTimeout(resolve, 450));
    const result = await request(`/api/editor/tasks/${taskId}`);
    if (editorDraft?.id === id) { editorTask = result; updateEditorControls(); }
    if (!["queued", "running"].includes(result.status)) {
      if (editorDraft?.id === id) {
        editorDraft = await request(`/api/editor/drafts/${id}`); editorDirty = false;
        if (operation === "build" && editorDraft.built) editorTab = "content";
        renderEditor();
        if (result.status === "failed") notify(result.error || result.stage, true);
        else if (result.status === "cancelled") $("editorTaskState").textContent = result.stage;
      }
      await loadDraftList();
      return;
    }
  }
}

async function reviewAndSave() {
  await flushEditorEdits(true);
  if (editorDraft.preview?.status !== "ready" || editorDraft.preview.revision !== editorDraft.revision) throw new Error("Refresh the current checked preview first.");
  const items = editorDraft.review_items || [];
  if (!items.length) { await saveChecked([]); return; }
  const list = $("editorReviewItems"); list.replaceChildren();
  for (const item of items) {
    const label = node("label", null, "editor-review-item");
    label.append(node("span", provenanceLabels[item.origin] || "Review", `provenance ${item.origin}`), node("span", item.text));
    const checkbox = document.createElement("input"); checkbox.type = "checkbox"; checkbox.dataset.reviewId = item.id;
    checkbox.addEventListener("change", updateReviewConfirmation); label.prepend(checkbox); list.append(label);
  }
  $("editorConfirmAll").checked = false; $("editorConfirmSave").disabled = true; $("editorReviewDialog").showModal();
}

function updateReviewConfirmation() {
  const checks = Array.from($("editorReviewItems").querySelectorAll("input"));
  const all = checks.every((check) => check.checked);
  $("editorConfirmAll").checked = all; $("editorConfirmSave").disabled = !all;
}

async function saveChecked(ids) {
  const version = await request(`/api/editor/drafts/${editorDraft.id}/save`, { method: "POST", data: { expected_revision: editorDraft.revision, reviewed_ids: ids } });
  $("editorReviewDialog").close();
  editorDraft = await request(`/api/editor/drafts/${editorDraft.id}`); renderEditor();
  await refresh(); await loadDraftList(); await openExportDialog(version.id, true);
}

async function openExportDialog(id, choose = false) {
  exportingVersion = id;
  const result = await request(`/api/documents/${id}/exports`);
  $("editorExportPath").value = result.suggested_path;
  $("editorExportStatus").textContent = "";
  $("editorDownloadExport").href = `/api/documents/${id}/pdf`;
  $("editorDownloadExport").download = /CoverLetter\.pdf$/i.test(result.suggested_path) ? "CoverLetter.pdf" : "Resume.pdf";
  const history = $("editorExportHistory"); history.replaceChildren();
  for (const record of result.exports) {
    const item = node("div", null, "document-row"); item.append(node("span", record.path, "small muted"));
    item.append(button(record.available ? "Use this location" : "Recover this copy", () => { $("editorExportPath").value = record.path; }, "text-button")); history.append(item);
  }
  const native = typeof window.pywebview?.api?.choose_resume_file === "function";
  $("editorBrowseExport").hidden = !native;
  if (!$("editorExportDialog").open) $("editorExportDialog").showModal();
  if (choose && native) await browseExport();
}

async function browseExport() {
  const path = await window.pywebview.api.choose_resume_file($("editorExportPath").value);
  if (path) { $("editorExportPath").value = path; await writeExport(); }
}

async function writeExport() {
  if (!exportingVersion) return;
  const path = $("editorExportPath").value.trim();
  let result;
  try { result = await request(`/api/documents/${exportingVersion}/export`, { method: "POST", data: { path } }); }
  catch (error) {
    if (error.status !== 409 || !window.confirm("A PDF already exists at the selected location. Replace it with this checked version?")) throw error;
    result = await request(`/api/documents/${exportingVersion}/export`, { method: "POST", data: { path, overwrite: true } });
  }
  $("editorExportStatus").textContent = `Saved to ${result.path}`;
  notify("Checked PDF exported.");
  $("editorExportDialog").close();
}

function renderSavedDocuments() {
  const container = $("documentList"); container.replaceChildren();
  if (!state.documents.length) { empty(container, "Your saved checked PDFs will appear here."); return; }
  for (const version of state.documents) {
    const item = node("div", null, "document-row");
    const job = state.jobs.find((entry) => entry.id === version.job_id);
    const target = job || version.checks?.target;
    const title = target ? [target.title, target.company].filter(Boolean).join(" · ") : "Verified resume";
    item.append(node("strong", (version.kind === "cover_letter" ? "Cover letter · " : "Resume · ") + (title || "General resume")), node("span", `${dateText(version.created_at)} · Profile revision ${version.profile_revision}`, "muted small"));
    if (version.checks?.selection) { const selected = version.checks.selection; item.append(node("span", `${selected.statement_count ?? selected.selected_evidence_ids.length} statements · ${selected.selected_skills.length} skills · ${version.checks.pages} page${version.checks.pages === 1 ? "" : "s"}`, "muted small")); }
    const actions = node("div", null, "actions");
    actions.append(button("Open PDF", handleEditorAction(() => request(`/api/documents/${version.id}/open`, { method: "POST" }))),
      button("Export copy…", handleEditorAction(() => openExportDialog(version.id))),
      button("Open folder", handleEditorAction(() => request(`/api/documents/${version.id}/folder`, { method: "POST" }))));
    if (version.kind === "cover_letter" && version.checks?.cover_draft_id) actions.append(button("Edit letter", handleEditorAction(() => reopenCover(version.checks.cover_draft_id))));
    const download = node("a", "Download", "secondary button-link"); download.href = `/api/documents/${version.id}/pdf`; download.download = version.kind === "cover_letter" ? "CoverLetter.pdf" : "Resume.pdf"; actions.append(download);
    item.append(actions); container.append(item);
  }
}

function bindResumeEditor() {
  $("resumeJob").addEventListener("change", resumeTargetChanged);
  $("wizardWritingMode").addEventListener("change", () => { $("wizardWritingHelp").textContent = writingDescriptions[$("wizardWritingMode").value]; });
  for (const id of ["resumeWorkflow", "resumeMode"]) $(id).addEventListener("change", () => modeOptions($("resumeWorkflow"), $("resumeMode"), $("resumeModeHelp")));
  $("resumeTargetForm").addEventListener("submit", (event) => { event.preventDefault(); prepareResume().catch((error) => notify(error.message, true)); });
  $("resumeNew").addEventListener("click", handleEditorAction(newResume));
  $("refreshDrafts").addEventListener("click", handleEditorAction(loadDraftList));
  $("tabPriorities").addEventListener("click", () => switchEditorTab("priorities"));
  $("tabContent").addEventListener("click", () => switchEditorTab("content"));
  $("editorAddPriority").addEventListener("click", handleEditorAction(addPriority));
  $("editorAddSkill").addEventListener("click", handleEditorAction(addSkill));
  $("editorSummary").addEventListener("input", () => { editorDraft.summary = $("editorSummary").value; markEditorChanged(); });
  $("editorPageSize").addEventListener("change", () => { editorDraft.page_size = $("editorPageSize").value; markEditorChanged(); });
  $("editorPageLimit").addEventListener("change", () => { editorDraft.page_limit = Number($("editorPageLimit").value); markEditorChanged(); });
  $("editorBuild").addEventListener("click", handleEditorAction(() => startEditorTask("build")));
  $("editorPreview").addEventListener("click", handleEditorAction(() => startEditorTask("preview")));
  $("editorCancel").addEventListener("click", handleEditorAction(() => request(`/api/editor/tasks/${editorTask.id}/cancel`, { method: "POST" })));
  $("editorSavePdf").addEventListener("click", handleEditorAction(reviewAndSave));
  $("editorChangeMode").addEventListener("click", handleEditorAction(() => changeMode()));
  $("editorEditTarget").addEventListener("click", handleEditorAction(() => changeMode(true)));
  $("editorUpdateSource").addEventListener("click", handleEditorAction(() => prepareResume({ expected_revision: state.revision, target: editorDraft.target, workflow: editorDraft.workflow, mode: editorDraft.mode, page_size: editorDraft.page_size, page_limit: editorDraft.page_limit, reuse: false })));
  $("editorJumpPreview").addEventListener("click", () => $("editorPreviewPanel").scrollIntoView({ behavior: "smooth", block: "start" }));
  $("closeEditorReview").addEventListener("click", () => $("editorReviewDialog").close());
  $("editorReturnEdit").addEventListener("click", () => { $("editorReviewDialog").close(); switchEditorTab("content"); });
  $("editorConfirmAll").addEventListener("change", () => { for (const item of $("editorReviewItems").querySelectorAll("input")) item.checked = $("editorConfirmAll").checked; updateReviewConfirmation(); });
  $("editorConfirmSave").addEventListener("click", handleEditorAction(() => saveChecked(Array.from($("editorReviewItems").querySelectorAll("input:checked"), (item) => item.dataset.reviewId))));
  $("closeEditorExport").addEventListener("click", () => $("editorExportDialog").close());
  $("editorBrowseExport").addEventListener("click", handleEditorAction(browseExport));
  $("editorWriteExport").addEventListener("click", handleEditorAction(writeExport));
  $("resumeSettingsForm").addEventListener("submit", (event) => { event.preventDefault(); saveResumeSettings().catch((error) => notify(error.message, true)); });
  const settings = $("resumeSettingsForm").elements;
  settings.workflow.addEventListener("change", () => modeOptions(settings.workflow, settings.mode));
  window.addEventListener("beforeunload", (event) => { if (editorDirty) { event.preventDefault(); event.returnValue = true; } });
  editorListTimer = setInterval(() => { if (currentView === "resume" && !editorDraft) loadDraftList().catch(() => {}); }, 10000);
}
