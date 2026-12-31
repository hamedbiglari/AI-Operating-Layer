const downloadSection = document.getElementById("downloads");

if (downloadSection && "IntersectionObserver" in window) {
  const visibilityObserver = new IntersectionObserver(([entry]) => {
    document.body.classList.toggle("site-downloads-in-view", entry.isIntersecting);
  });
  visibilityObserver.observe(downloadSection);
}
