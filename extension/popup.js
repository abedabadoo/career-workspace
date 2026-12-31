"use strict";
const $ = (id) => document.getElementById(id);
let connection = null;
function origin(value) {
  const parsed = new URL(value);
  if (parsed.protocol !== "http:" || parsed.hostname !== "127.0.0.1" || !parsed.port || parsed.username || parsed.password) throw new Error("Enter the local loopback address shown in Settings.");
  return parsed.origin;
}
function action(id, handler) {
  $(id).addEventListener("click", async () => {
    $(id).disabled = true;
    try { await handler(); } catch (error) { $("status").textContent = error.message; }
    finally { $(id).disabled = false; }
  });
}
async function send(path, data, address = connection?.origin, token = connection?.token) {
  if (!address) throw new Error("Pair with your local workspace first.");
  const response = await fetch(origin(address) + "/api/companion/extension/" + path, {method:"POST",headers:{"Content-Type":"application/json","X-Extension-Id":chrome.runtime.id, ...(token?{Authorization:"Bearer "+token}:{})},body:JSON.stringify(data)});
  const result = await response.json();
  if (!response.ok) throw new Error(result.detail || "The local workspace could not complete this action.");
  return result;
}
action("pair", async () => { const address=origin($("origin").value); const result=await send("pair",{code:$("code").value.trim(),extension:chrome.runtime.id},address,null); connection={origin:address,token:result.token}; await chrome.storage.local.set({connection}); $("code").value=""; $("pairing").open=false; $("status").textContent="Paired with local workspace."; });
action("forget",async()=>{await chrome.storage.local.remove("connection");connection=null;$("status").textContent="Connection forgotten. Revoke the token in desktop Settings if needed.";});
action("read",async()=>{const [tab]=await chrome.tabs.query({active:true,currentWindow:true});if(!tab?.id||!/^https?:/.test(tab.url||""))throw new Error("Open a public posting tab first."); const [{result}]=await chrome.scripting.executeScript({target:{tabId:tab.id},func:()=>{let data;for(const script of document.querySelectorAll('script[type="application/ld+json"]')){try{const parsed=JSON.parse(script.textContent);const entries=Array.isArray(parsed)?parsed:(parsed["@graph"]||[parsed]);data=entries.find(entry=>entry["@type"]==="JobPosting");if(data)break;}catch(_){}}return {title:data?.title||document.querySelector("h1")?.textContent||document.title,company:data?.hiringOrganization?.name||"",description:(document.querySelector("main")?.innerText||document.body.innerText||"").slice(0,40000)};}});$("url").value=tab.url;$("title").value=(result.title||"").trim().slice(0,250);$("company").value=result.company.slice(0,250);$("description").value=result.description;$("status").textContent="Review the company and position before saving.";});
async function capture(applied){const data={url:$("url").value.trim(),title:$("title").value.trim(),company:$("company").value.trim(),description:$("description").value,applied};if(!data.title||!data.company)throw new Error("Enter company and position.");const result=await send("capture",data);$("status").textContent=result.applied?"Application marked applied.":result.new?"Opportunity saved.":"Opportunity already saved.";}
action("capture",()=>capture(false));action("applied",()=>capture(true));
chrome.storage.local.get("connection").then(result=>{connection=result.connection||null;if(connection){$("origin").value=connection.origin;$("status").textContent="Local connection stored.";}else{$("pairing").open=true;}});
