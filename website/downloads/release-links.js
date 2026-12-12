// Published release manifest, resolved relative to this script on every language page.
(function () {
  const script = document.currentScript;
  const action = document.querySelector("[data-release-platform]");
  if (!script || !action) return;
  const manifest = new URL("releases.json", script.src);
  fetch(manifest, {cache: "no-cache"}).then(response => {
    if (!response.ok) throw new Error("Release manifest unavailable");
    return response.json();
  }).then(releases => {
    const value = releases[action.dataset.releasePlatform];
    if (typeof value !== "string" || !value.trim()) return;
    const url = new URL(value, manifest);
    if (url.protocol !== "https:" || url.username || url.password) return;
    const fa = document.documentElement.lang.startsWith("fa");
    const link = document.createElement("a");
    link.href = url.href;
    link.className = action.className;
    link.append(...action.childNodes);
    (link.querySelector("span") || link).textContent = fa ? "دانلود AIOL" : "Download AIOL";
    action.replaceWith(link);
    const status = document.querySelector("[data-release-status]");
    if (status) status.textContent = fa ? "دانلود رسمی برای دستگاه شما آماده است." : "Official download available for your device.";
  }).catch(() => { /* Keep the page's unavailable state. */ });
})();
