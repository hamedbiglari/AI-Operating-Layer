// Download pages read the same public release manifest used by the official clients.
// A package becomes clickable only after Cloud Core publishes it as AVAILABLE with an HTTPS URL.
(() => {
  const action = document.querySelector("[data-release-platform]");
  if (!action) return;

  const platform = String(action.dataset.releasePlatform || "").trim().toLowerCase();
  const status = document.querySelector("[data-release-status]");
  if (!/^(windows|macos|android|ios)$/.test(platform)) return;

  const setStatus = (message) => {
    if (!status) return;
    status.setAttribute("role", "status");
    status.setAttribute("aria-live", "polite");
    status.textContent = message;
  };

  const apiOrigin = () => {
    const configured = String(window.AIOL_SITE?.api || "").trim();
    const raw = configured || window.location.origin;
    const url = new URL(raw, window.location.origin);
    const loopback = new Set(["localhost", "127.0.0.1", "[::1]"]).has(url.hostname);
    if (url.username || url.password || url.search || url.hash || !["", "/"].includes(url.pathname)
        || (url.protocol !== "https:" && !(url.protocol === "http:" && loopback))) {
      throw new Error("The Core URL must be an HTTPS origin.");
    }
    return url.origin;
  };

  const releaseUrl = (raw) => {
    try {
      const url = new URL(raw);
      return url.protocol === "https:" && url.hostname && !url.username && !url.password ? url.href : null;
    } catch {
      return null;
    }
  };

  const stateMessage = (state) => ({
    PREVIEW: "A preview build is not published as an official download yet.",
    COMING_SOON: "The official release for this platform is coming soon.",
    NOT_SUPPORTED: "AIOL is not currently available for this platform.",
  }[state] || "No official release is currently published for this platform.");

  async function loadRelease() {
    setStatus("Checking official release availability…");
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 6000);
    try {
      const response = await fetch(`${apiOrigin()}/api/v1/clients/config`, {
        method: "GET",
        headers: { Accept: "application/json" },
        credentials: "omit",
        cache: "no-store",
        redirect: "error",
        signal: controller.signal,
      });
      if (!response.ok) throw new Error("Release status is unavailable.");
      const config = await response.json();
      if (!Array.isArray(config?.releases)) throw new Error("Release manifest is invalid.");

      const rows = config.releases.filter((item) => item?.platform === platform);
      const release = rows.find((item) => item.status === "AVAILABLE" && releaseUrl(item.url));
      if (!release) {
        setStatus(stateMessage(rows[0]?.status));
        return;
      }

      const href = releaseUrl(release.url);
      const link = document.createElement("a");
      link.href = href;
      link.className = action.className;
      link.append(...action.childNodes);
      const label = link.querySelector("span");
      if (label) label.textContent = release.version ? `Download AIOL ${release.version}` : "Download AIOL";
      action.replaceWith(link);
      setStatus(release.version
        ? `Official ${platform} release ${release.version} is ready to download.`
        : `The official ${platform} release is ready to download.`);
    } catch {
      setStatus("Release availability could not be checked. Please try again later.");
    } finally {
      clearTimeout(timeout);
    }
  }

  loadRelease();
})();
