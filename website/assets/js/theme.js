(() => {
  const key = "aiol-site-theme";
  function apply(value) {
    const light = value === "light";
    document.documentElement.dataset.theme = light ? "light" : "dark";
    document.querySelector('meta[name="theme-color"]')?.setAttribute("content", light ? "#ffffff" : "#07070c");
    const button = document.querySelector(".appearance-switch");
    if (button) {
      button.setAttribute("aria-pressed", String(light));
      button.firstElementChild.textContent = light ? "☾" : "☀";
    }
  }
  let initial = "dark";
  try { initial = localStorage.getItem(key) || initial; } catch {}
  apply(initial);
  document.addEventListener("DOMContentLoaded", () => {
    apply(document.documentElement.dataset.theme);
    document.querySelector(".appearance-switch")?.addEventListener("click", () => {
      const value = document.documentElement.dataset.theme === "light" ? "dark" : "light";
      apply(value);
      try { localStorage.setItem(key, value); } catch {}
    });
  });
  window.addEventListener("storage", event => {
    if (event.key === key) apply(event.newValue);
  });
})();
