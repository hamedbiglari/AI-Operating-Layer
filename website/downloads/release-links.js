// Add official HTTPS release URLs as each platform becomes available.
const releaseLinks = {
  windows: null,
  macos: null,
  android: null,
  ios: null
};

const action = document.querySelector("[data-release-platform]");
const releaseUrl = releaseLinks[action.dataset.releasePlatform];
if (releaseUrl && new URL(releaseUrl).protocol === "https:") {
  const link = document.createElement("a");
  link.href = releaseUrl;
  link.className = action.className;
  link.append(...action.childNodes);
  link.querySelector("span").textContent = "Download AIOL";
  action.replaceWith(link);
  document.querySelector("[data-release-status]").textContent = "Open the official download for your device.";
}
