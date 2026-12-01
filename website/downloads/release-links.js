// Releases are enabled only when Cloud Core reports a verified HTTPS URL in CLIENT_RELEASES_JSON.
(async()=>{
  const action=document.querySelector("[data-release-platform]");
  if(!action)return;
  const platform=action.dataset.releasePlatform;
  const status=document.querySelector("[data-release-status]");
  const configured=String(window.AIOL_SITE?.api||"").replace(/\/$/,"");
  const api=configured?(configured.endsWith("/api/v1")?configured:configured+"/api/v1"):location.origin+"/api/v1";
  try{
    const response=await fetch(api+"/clients/config",{credentials:"omit",headers:{Accept:"application/json"}});
    if(!response.ok)throw new Error("release config unavailable");
    const config=await response.json();
    const release=(config.releases||[]).find(item=>item.platform===platform&&item.status==="AVAILABLE"&&typeof item.url==="string"&&new URL(item.url).protocol==="https:");
    if(release){
      const link=document.createElement("a");
      link.href=release.url;link.className=action.className;link.rel="noopener noreferrer";link.dataset.releasePlatform=platform;
      link.append(...action.childNodes);
      const label=link.querySelector("span");if(label)label.textContent="Download AIOL";
      action.replaceWith(link);
      if(status)status.textContent=release.version?("Official "+platform+" release "+release.version+" is ready."):("Official "+platform+" release is ready.");
    }else if(status){
      status.textContent="No verified "+platform+" installer has been published yet.";
    }
  }catch{
    if(status)status.textContent="Release availability could not be checked. Please try again later.";
  }
})();
