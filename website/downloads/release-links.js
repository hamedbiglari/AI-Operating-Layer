// Official downloads use the same public release state shown to native clients.
(() => {
  const action = document.querySelector("[data-release-platform]");
  if (!action) return;
  const platform = String(action.dataset.releasePlatform || "").trim().toLowerCase();
  if (!/^(windows|macos|android|ios)$/.test(platform)) return;
  const status = document.querySelector("[data-release-status]");
  const fa = document.documentElement.lang.startsWith("fa");
  const message = (en, persian) => fa ? persian : en;

  const setStatus = (value) => {
    if (!status) return;
    status.setAttribute("role", "status");
    status.setAttribute("aria-live", "polite");
    status.textContent = value;
  };
  const apiOrigin = () => {
    const configured = String(window.AIOL_SITE?.api || "").trim();
    const url = new URL(configured || window.location.origin, window.location.origin);
    const loopback = new Set(["localhost", "127.0.0.1", "[::1]"]).has(url.hostname);
    if (url.username || url.password || url.search || url.hash || !["", "/"].includes(url.pathname)
        || (url.protocol !== "https:" && !(url.protocol === "http:" && loopback))) {
      throw new Error("The Core URL must be an HTTPS origin.");
    }
    return url.origin;
  };
  const safeReleaseUrl = (raw) => {
    try {
      const url = new URL(raw);
      return url.protocol === "https:" && url.hostname && !url.username && !url.password ? url.href : null;
    } catch {
      return null;
    }
  };
  const unavailable = (state) => ({
    PREVIEW: message("A preview build is not an official download yet.", "نسخهٔ پیش‌نمایش هنوز دانلود رسمی نیست."),
    COMING_SOON: message("The official release is coming soon.", "نسخهٔ رسمی به‌زودی منتشر می‌شود."),
    NOT_SUPPORTED: message("AIOL is not available for this platform.", "AIOL برای این دستگاه در دسترس نیست."),
  }[state] || message("No official release is published for this platform.", "هنوز نسخهٔ رسمی برای این دستگاه منتشر نشده است."));

  async function loadRelease() {
    setStatus(message("Checking official release availability…", "در حال بررسی نسخهٔ رسمی…"));
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 6000);
    try {
      const response = await fetch(`${apiOrigin()}/api/v1/clients/config`, {
        method: "GET", headers: {Accept: "application/json"}, credentials: "omit",
        cache: "no-store", redirect: "error", signal: controller.signal,
      });
      if (!response.ok) throw new Error("Release state unavailable");
      const config = await response.json();
      if (!Array.isArray(config?.releases)) throw new Error("Release manifest invalid");
      const rows = config.releases.filter((item) => item?.platform === platform);
      const release = rows.find((item) => item.status === "AVAILABLE" && safeReleaseUrl(item.url));
      if (!release) return setStatus(unavailable(rows[0]?.status));
      const link = document.createElement("a");
      link.href = safeReleaseUrl(release.url);
      link.className = action.className;
      link.append(...action.childNodes);
      const label = link.querySelector("span");
      if (label) label.textContent = release.version
        ? message(`Download AIOL ${release.version}`, `دریافت AIOL ${release.version}`)
        : message("Download AIOL", "دریافت AIOL");
      action.replaceWith(link);
      setStatus(release.version
        ? message(`Official ${platform} release ${release.version} is ready.`, `نسخهٔ رسمی ${platform} ${release.version} آماده است.`)
        : message(`The official ${platform} release is ready.`, `نسخهٔ رسمی ${platform} آماده است.`));
    } catch {
      setStatus(message("Release availability could not be checked. Please try again later.",
        "بررسی وضعیت نسخهٔ رسمی ممکن نشد. بعداً دوباره تلاش کنید."));
    } finally {
      clearTimeout(timeout);
    }
  }
  loadRelease();
})();
