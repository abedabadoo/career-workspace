"use strict";
let archiveContent = "";
let archiveVersion = null;

function archiveScopes() {
  return Array.from($("archiveScopes").querySelectorAll("input:checked"), (item) => item.value);
}

async function loadSync() {
  const result = await request("/api/sync");
  $("syncFolder").value = result.configuration.folder;
  $("syncEnabled").checked = result.configuration.enabled;
  $("syncProfile").checked = result.configuration.share_profile;
  $("syncPreferences").checked = result.configuration.share_preferences;
  if (result.last) $("syncStatus").textContent = `Last sync · ${result.last.received} received · ${result.last.published} published`;
  renderShared(result.last);
}

function syncConfiguration() {
  return {folder:$("syncFolder").value.trim(),enabled:$("syncEnabled").checked,
    share_profile:$("syncProfile").checked,share_preferences:$("syncPreferences").checked};
}

function renderShared(result) {
  const list = $("syncShared");
  list.replaceChildren();
  for (const item of result?.shared_candidates || []) {
    const row = node("div", null, "document-row");
    row.append(node("strong", `Device ${item.device.slice(0,8)} · ${item.profile_name || "Shared settings"}`));
    for (const scope of item.scopes) row.append(button(`Adopt shared ${scope}`, (event) => clicked(event.currentTarget, async () => {
      if (!window.confirm(`Replace the current ${scope} with the shared copy?`)) return;
      await request("/api/sync/adopt",{method:"POST",data:{device:item.device,scopes:[scope],expected_revision:state.revision}});
      await refresh(true); await loadSync(); notify("Shared section adopted.");
    })));
    list.append(row);
  }
}

function bindPortability() {
  $("archiveExport").addEventListener("click", (event) => clicked(event.currentTarget, async () => {
    const response = await fetch("/api/archive/export", {method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify({scopes:archiveScopes(),password:$("archivePassword").value})});
    if (!response.ok) throw new Error((await response.json()).detail);
    const url = URL.createObjectURL(await response.blob());
    const link = document.createElement("a"); link.href = url; link.download = "CareerWorkspace.cwarchive"; link.click();
    setTimeout(() => URL.revokeObjectURL(url), 60000);
    $("archiveStatus").textContent = "Archive exported.";
  }));
  $("archiveFile").addEventListener("change", () => { archiveContent = ""; $("archiveRestore").hidden = true; });
  $("archivePreview").addEventListener("click", (event) => clicked(event.currentTarget, async () => {
    const file = $("archiveFile").files[0];
    if (!file || file.size > 105 * 1024 * 1024) throw new Error("Choose an archive under 105 MiB.");
    archiveContent = await new Promise((resolve, reject) => { const reader = new FileReader(); reader.onload = () => resolve(reader.result.split(",")[1]); reader.onerror = reject; reader.readAsDataURL(file); });
    const result = await request("/api/archive/preview", { method: "POST", data: {scopes:archiveScopes(),password:$("archivePassword").value,archive:archiveContent} });
    archiveVersion = state.revision;
    $("archiveStatus").textContent = `${result.profile_name || "Archive"} · ${result.jobs} posting records · ${result.documents} PDFs · ${result.drafts} drafts`;
    for (const input of $("archiveScopes").querySelectorAll("input")) input.checked = result.scopes.includes(input.value);
    $("archiveRestore").hidden = false;
  }));
  $("archiveRestore").addEventListener("click", (event) => clicked(event.currentTarget, async () => {
    if (!window.confirm("Restore the selected sections? Selected profile and preferences replace the current values.")) return;
    await request("/api/archive/restore", {method:"POST",data:{scopes:archiveScopes(),password:$("archivePassword").value,archive:archiveContent,expected_revision:archiveVersion}});
    archiveContent = ""; $("archiveRestore").hidden = true;
    await refresh(true); await loadResumeSettings(); notify("Workspace archive restored.");
  }));
  $("syncSave").addEventListener("click", (event) => clicked(event.currentTarget, async () => {
    await request("/api/sync", {method:"PUT",data:syncConfiguration()});
    notify("Private folder configuration saved.");
  }));
  $("syncNow").addEventListener("click", (event) => clicked(event.currentTarget, async () => {
    await request("/api/sync", {method:"PUT",data:syncConfiguration()});
    const result = await request("/api/sync", {method:"POST"});
    $("syncStatus").textContent = `${result.received} received · ${result.published} published`;
    renderShared(result);
    await refresh();
  }));
}
