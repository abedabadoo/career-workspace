"use strict";
let currentCover = null;

function renderCover() {
  $("coverTarget").textContent = [currentCover.target.title, currentCover.target.company].filter(Boolean).join(" · ");
  $("coverText").value = currentCover.text;
  $("coverStatus").textContent = currentCover.preview?.message || "Refresh to check the letter.";
  $("coverConfirm").checked = false;
  $("coverSave").disabled = true;
  const preview = $("coverPreview");
  preview.replaceChildren();
  if (currentCover.preview?.ready) {
    const image = document.createElement("img");
    image.className = "checked-page";
    image.alt = "Checked cover letter PDF";
    image.src = `/api/cover/${currentCover.id}/preview?revision=${currentCover.revision}`;
    preview.append(image);
  }
}

async function openCover(target) {
  currentCover = await request("/api/cover", { method: "POST", data: target });
  $("coverInstructions").value = ""; $("coverContext").value = ""; $("coverReference").value = currentCover.research_url || "";
  renderCover();
  if (!$("coverDialog").open) $("coverDialog").showModal();
}
async function reopenCover(identifier) {
  currentCover = await request(`/api/cover/${identifier}`);
  $("coverInstructions").value = ""; $("coverContext").value = ""; $("coverReference").value = currentCover.research_url || "";
  renderCover();
  if (!$("coverDialog").open) $("coverDialog").showModal();
}

async function previewCover() {
  currentCover = await request(`/api/cover/${currentCover.id}`, { method: "PUT", data: { revision: currentCover.revision, text: $("coverText").value } });
  renderCover();
}

function bindCover() {
  $("editorCover").addEventListener("click", (event) => clicked(event.currentTarget, () => openCover({ draft_id: editorDraft.id })));
  $("coverClose").addEventListener("click", () => $("coverDialog").close());
  $("coverText").addEventListener("input", () => {
    $("coverConfirm").checked = false;
    $("coverSave").disabled = true;
    $("coverStatus").textContent = "Refresh the PDF preview after editing.";
  });
  $("coverConfirm").addEventListener("change", () => {
    $("coverSave").disabled = !currentCover.preview?.ready || !$("coverConfirm").checked || $("coverText").value !== currentCover.text;
  });
  $("coverRefresh").addEventListener("click", (event) => clicked(event.currentTarget, previewCover));
  $("coverRewrite").addEventListener("click", (event) => clicked(event.currentTarget, async () => {
    $("coverStatus").textContent = "Writing with the selected local model…";
    try {
      currentCover = await request(`/api/cover/${currentCover.id}/rewrite`, {method:"POST",data:{
        revision:currentCover.revision,text:$("coverText").value,instructions:$("coverInstructions").value,
        company_context:$("coverContext").value,source_url:$("coverReference").value}});
      renderCover();
    } catch (error) {
      $("coverStatus").textContent = "The current draft is still available for editing.";
      throw error;
    }
  }));
  $("coverSave").addEventListener("click", (event) => clicked(event.currentTarget, async () => {
    const version = await request(`/api/cover/${currentCover.id}/save`, { method: "POST", data: { revision: currentCover.revision, confirmed: true } });
    $("coverDialog").close();
    await refresh();
    await openExportDialog(version.id, true);
  }));
}
