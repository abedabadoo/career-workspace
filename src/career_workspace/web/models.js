"use strict";

let localModels = null;
let modelPoll = null;
let endpointDirty = false;
const modelBackends = new Map();
const backendNames = { cpu: "CPU", metal: "Apple Metal", vulkan: "Vulkan GPU" };
const tierNames = { lightweight: "Lightweight", balanced: "Balanced", quality: "Higher capacity" };

function displayBytes(bytes) {
  if (bytes === 0) return "0 MiB";
  return bytes < 1024 ** 3 ? `${Math.ceil(bytes / 1024 ** 2)} MiB` : `${(bytes / 1024 ** 3).toFixed(2)} GiB`;
}

function modelAction(action) {
  return (event) => clicked(event.currentTarget, async () => {
    await action();
    await loadModels(false);
  });
}

async function updateModelSelection(model, backend) {
  await request("/api/models/selection", { method: "PUT", data: { model_id: model, backend } });
  notify(model === "none" ? "Offline writing selected." : model === "user-endpoint" ? "Your configured writing endpoint is selected." : "Local writing model selected.");
}

function modelJobControls(task) {
  const element = node("div", null, "model-task");
  element.setAttribute("role", "status");
  if (!task) return element;
  const model = localModels.models.find((item) => item.id === task.model_id);
  const label = model?.name || "Local model";
  element.append(node("strong", label + " · " + task.stage));
  if (task.status === "running") {
    const progress = document.createElement("progress");
    if (task.total > 0) { progress.max = task.total; progress.value = task.transferred; }
    element.append(progress);
    if (task.operation === "install" && task.total) element.append(node("span", `${displayBytes(task.transferred)} / ${displayBytes(task.total)}`, "muted small"));
    const cancel = button("Cancel", modelAction(() => request(`/api/models/tasks/${task.id}/cancel`, { method: "POST" })), "text-button danger");
    element.append(cancel);
  } else if (task.error) {
    element.append(node("span", task.error, "model-error"));
  }
  return element;
}

function calibrationDetails(measurement) {
  if (!measurement) return null;
  const details = node("details", null, "details model-measurement");
  details.append(node("summary", "Local calibration results"));
  const speed = measurement.tokens_per_second ? `${measurement.tokens_per_second} tokens/sec` : "Speed unavailable";
  details.append(node("p", `${speed} · Peak process memory ${measurement.peak_rss_gib} GiB · Swap growth ${measurement.swap_growth_gib} GiB`, "small"));
  if (measurement.gpu_memory_growth_gib != null) details.append(node("p", `Observed GPU memory growth ${measurement.gpu_memory_growth_gib} GiB`, "small"));
  details.append(node("p", `Source evidence ${measurement.passed_evidence}/${measurement.cases.length} · Relevant examples ${measurement.passed_examples}/${measurement.cases.length}`, "small"));
  for (const item of measurement.cases) {
    const first = item.first_token_seconds == null ? "Unknown" : item.first_token_seconds + "s";
    details.append(node("p", `${item.name} · First token ${first} · Load ${item.startup_seconds}s · Writing ${item.elapsed_seconds}s`, "muted small"));
  }
  return details;
}

function modelCard(model, busy) {
  const card = node("article", null, "model-card");
  const selected = localModels.selection.model_id === model.id;
  if (selected) card.classList.add("selected-model");
  const heading = node("div", null, "model-card-heading");
  heading.append(node("h3", model.name), node("span", tierNames[model.tier], "model-tag"));
  if (model.recommended) heading.append(node("span", "Recommended", "model-tag recommended"));
  if (localModels.best_measured_id === model.id) heading.append(node("span", "Best local test result", "model-tag"));
  if (selected) heading.append(node("span", "Selected", "model-tag recommended"));
  card.append(heading, node("p", model.detail, "muted small"));
  card.append(node("p", `${model.parameters_b}B parameters · ${model.quantization} · ${displayBytes(model.bytes)} weights`, "small"));
  if (!model.options.length) {
    card.append(node("p", model.reason, "model-error"));
    return card;
  }
  const preferred = modelBackends.get(model.id) || (selected ? localModels.selection.backend : model.options[0].backend);
  const option = model.options.find((item) => item.backend === preferred) || model.options[0];
  const field = node("label", "Compute");
  const select = document.createElement("select");
  select.setAttribute("aria-label", `${model.name} compute`);
  for (const record of model.options) {
    const entry = node("option", backendNames[record.backend] + (record.capacity ? "" : " · Insufficient memory"));
    entry.value = record.backend; select.append(entry);
  }
  select.value = option.backend;
  select.disabled = busy;
  select.addEventListener("change", () => { modelBackends.set(model.id, select.value); renderModels(); });
  field.append(select); card.append(field);
  const list = node("dl", null, "model-specs");
  const specs = [
    ["Estimated RAM", `${option.ram_gib} GiB`],
    [option.vram_gib ? "Estimated VRAM" : "Extra GPU memory", option.vram_gib ? `${option.vram_gib} GiB` : "—"],
    ["Download", option.download_bytes ? displayBytes(option.download_bytes) : "Already downloaded"],
    ["500 output tokens", option.measurement?.tokens_per_second ? `~${Math.ceil(500 / option.measurement.tokens_per_second)}s (measured rate)` : `~${option.estimated_seconds_500_tokens[0]}–${option.estimated_seconds_500_tokens[1]}s (estimate)`],
  ];
  for (const [label, value] of specs) { list.append(node("dt", label), node("dd", value)); }
  card.append(list);
  card.append(node("p", option.reason, option.available_now ? "muted small" : "model-error small"));
  const actions = node("div", null, "actions model-card-actions");
  if (option.installed) {
    const active = selected && localModels.selection.backend === option.backend;
    const use = button(active ? "In use" : "Use this model", modelAction(() => updateModelSelection(model.id, option.backend)), active ? "secondary" : "primary");
    use.disabled = busy || active; actions.append(use);
    const calibrate = button("Calibrate", modelAction(() => request("/api/models/calibrate", { method: "POST", data: { model_id: model.id, backend: option.backend } })));
    calibrate.disabled = busy || !option.available_now; actions.append(calibrate);
  } else {
    const download = button(model.partial_bytes ? "Resume download & use" : "Download & use", modelAction(() => request("/api/models/install", { method: "POST", data: { model_id: model.id, backend: option.backend } })), "primary");
    download.disabled = busy || !option.capacity || localModels.hardware.free_disk_gib < option.disk_required_gib + 2;
    actions.append(download);
  }
  if (model.installed || model.partial_bytes) {
    const remove = button("Remove files", modelAction(async () => {
      if (window.confirm(`Remove the local ${model.name} model files? Your saved documents stay available.`)) await request(`/api/models/${model.id}`, { method: "DELETE" });
    }), "text-button danger"); remove.disabled = busy; actions.append(remove);
  }
  card.append(actions);
  const measured = calibrationDetails(option.measurement);
  if (measured) card.append(measured);
  const info = node("a", "Model information and license", "model-source small");
  info.href = model.card; info.target = "_blank"; info.rel = "noopener";
  card.append(info);
  return card;
}

function renderModels() {
  if (!localModels) return;
  const task = localModels.task;
  const busy = task?.status === "running";
  for (const id of ["wizardModels", "settingsModels"]) {
    const container = $(id);
    container.replaceChildren();
    const chosen = localModels.models.find((item) => item.id === localModels.recommended_id);
    const later = localModels.models.find((item) => item.id === localModels.when_memory_free_id);
    const recommendation = node("div", null, "model-recommendation");
    recommendation.append(node("strong", chosen ? `Recommended for this computer · ${chosen.name}` : "Recommended right now · Offline writing"));
    if (later) recommendation.append(node("span", `${later.name} is a candidate when more memory becomes available. Inspect again after closing resource-intensive apps.`, "muted small"));
    else recommendation.append(node("span", "Estimates leave a memory and storage reserve. Calibrate an installed model to measure speed and source accuracy on this computer.", "muted small"));
    container.append(recommendation);
    if (task) container.append(modelJobControls(task));
    const offline = node("div", null, "model-offline");
    const info = node("div");
    info.append(node("strong", "Offline writing · No download"), node("p", localModels.no_model.reason, "muted small"));
    const isOffline = localModels.selection.model_id === "none";
    const use = button(isOffline ? "In use" : "Use offline writing", modelAction(() => updateModelSelection("none", "cpu")), isOffline ? "secondary" : "primary");
    use.disabled = isOffline || busy;
    offline.append(info, use); container.append(offline);
    if (id === "settingsModels" && localModels.runtime_loaded) container.append(button("Unload model from memory", modelAction(() => request("/api/models/unload", { method: "POST" })), "secondary"));
    const grid = node("div", null, "model-grid");
    for (const model of localModels.models) grid.append(modelCard(model, busy));
    container.append(grid, node("p", "Speeds are generation-only estimates unless calibrated. Model loading, reading the posting and checking the PDF also take time. Managed models run on this device.", "muted small model-footnote"));
  }
  renderEndpoint();
}

function renderEndpoint() {
  const endpoint = localModels.endpoint;
  const active = localModels.selection.backend === "endpoint";
  const busy = localModels.task?.status === "running";
  if (!endpointDirty) {
    $("endpointUrl").value = endpoint?.url || "";
    $("endpointModel").value = endpoint?.model || "";
  }
  $("endpointStatus").textContent = active ? "Your tested endpoint is selected for manual writing." :
    endpoint ? "A tested endpoint is saved. Select it to use it." : "No user-owned endpoint is configured.";
  $("endpointTest").disabled = busy;
  $("endpointUse").disabled = busy || !endpoint || active;
  $("endpointDisconnect").disabled = busy || !endpoint;
}

function bindModelEndpoint() {
  for (const id of ["endpointUrl", "endpointModel", "endpointKey"]) {
    $(id).addEventListener("input", () => { endpointDirty = true; });
  }
  $("endpointTest").addEventListener("click", (event) => clicked(event.currentTarget, async () => {
    $("endpointStatus").textContent = "Testing with a fictional prompt…";
    await request("/api/models/endpoint", {method:"POST", data:{
      url:$("endpointUrl").value.trim(), model:$("endpointModel").value.trim(), api_key:$("endpointKey").value
    }});
    $("endpointKey").value = "";
    endpointDirty = false;
    await loadModels(false);
    notify("Endpoint verified and selected for manual writing.");
  }));
  $("endpointUse").addEventListener("click", modelAction(() => updateModelSelection("user-endpoint", "endpoint")));
  $("endpointDisconnect").addEventListener("click", modelAction(async () => {
    await request("/api/models/endpoint", {method:"DELETE"});
    $("endpointKey").value = "";
    endpointDirty = false;
  }));
}

async function loadModels(inspect = false) {
  const latest = await request("/api/models" + (inspect ? "?inspect=true" : ""));
  localModels = latest;
  hardwareInfo = latest.hardware;
  renderHardware();
  renderModels();
  clearTimeout(modelPoll);
  if (latest.task?.status === "running") {
    modelPoll = setTimeout(() => loadModels(false).catch((error) => notify(error.message, true)), 1600);
  }
}
