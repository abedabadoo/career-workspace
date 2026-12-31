"use strict";
let mailInfo;
function renderMailResult(result) {
  if (!result) return;
  $("mailResult").textContent = `${result.links} links · ${result.verified} verified · ${result.new} new opportunities` +
    (result.messages_read === undefined ? "" : ` · ${result.messages_read} alerts read · ${result.messages_failed} failed`) +
    (result.scan_limited ? " · Scan limit reached; some recent messages may remain." : "");
  const list = $("mailUnresolved");
  list.replaceChildren();
  if (result.unresolved.length) list.append(node("strong", "Links requiring manual review"));
  for (const item of result.unresolved) {
    const row = node("div", null, "document-row");
    const link = node("a", item.label); link.href = item.url; link.target = "_blank"; link.rel = "noopener noreferrer";
    row.append(link, button("Add manually…", () => {
      showView("opportunities");
      const form = $("manualJob");
      form.hidden = false;
      form.elements.url.value = item.url;
      notify("Review the posting details before saving.");
    }, "text-button")); list.append(row);
  }
}
async function loadMail() {
  mailInfo = await request("/api/mail");
  const record = mailInfo.providers[$("mailProvider").value];
  $("mailConnection").textContent = record.connected ? "Connected · read-only" : record.vault_available ? "Account disconnected" : "Operating system credential storage is unavailable.";
  $("mailRedirect").textContent = "Loopback redirect URI · " + record.redirect;
  $("mailClient").placeholder = record.public_client ? "Optional override" : "Registered desktop client ID";
  $("mailSecret").disabled = $("mailProvider").value === "outlook";
  if ($("mailSecret").disabled) $("mailSecret").value = "";
  $("mailSearch").disabled = !record.connected;
  $("mailDisconnect").disabled = !record.connected;
  renderMailResult(mailInfo.last);
}
function bindMail() {
  $("mailProvider").addEventListener("change", () => loadMail().catch((error) => notify(error.message, true)));
  $("mailCheck").addEventListener("click", (event) => clicked(event.currentTarget, loadMail));
  $("mailConnect").addEventListener("click", (event) => clicked(event.currentTarget, async () => {
    await request("/api/mail/connect", {method:"POST",data:{provider:$("mailProvider").value,client_id:$("mailClient").value.trim(),client_secret:$("mailSecret").value}});
    $("mailSecret").value = ""; notify("Complete the account consent in your browser, then refresh the connection.");
  }));
  $("mailDisconnect").addEventListener("click", (event) => clicked(event.currentTarget, async () => {
    await request(`/api/mail/${$("mailProvider").value}`, {method:"DELETE"}); await loadMail();
  }));
  $("mailSearch").addEventListener("click", (event) => clicked(event.currentTarget, async () => {
    $("mailResult").textContent = "Reading job alerts and verifying posting links…";
    renderMailResult(await request(`/api/mail/${$("mailProvider").value}/search`, {method:"POST"})); await refresh();
  }));
  $("mailImport").addEventListener("click", (event) => clicked(event.currentTarget, async () => {
    const file = $("mailFile").files[0];
    if (!file || file.size > 8 * 1024 * 1024) throw new Error("Choose an EML file under 8 MiB.");
    $("mailResult").textContent = "Verifying posting links…";
    renderMailResult(await request("/api/mail/eml", {method:"POST",raw:await file.arrayBuffer()})); await refresh();
  }));
}
