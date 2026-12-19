// Shared site behaviour: mobile navbar burger.
document.addEventListener("DOMContentLoaded", () => {
  document.querySelectorAll(".navbar-burger").forEach((burger) => {
    burger.addEventListener("click", () => {
      const menu = document.getElementById(burger.dataset.target);
      const open = burger.classList.toggle("is-active");
      menu.classList.toggle("is-active", open);
      burger.setAttribute("aria-expanded", String(open));
    });
  });
});

// Page visits, counted by GoatCounter (no cookies). The dashboard is private;
// only the total is shown, at the bottom of the home page.
(function () {
  "use strict";
  const SITE = "https://knaitoxyz.goatcounter.com";

  // Count only on the real site, so previews and tests are never counted.
  if (location.hostname === "knaito.xyz") {
    // One entry per page: ignore "?..." and "index.html" in the address.
    window.goatcounter = { path: () => location.pathname.replace(/index\.html$/, "") };
    const script = document.createElement("script");
    script.async = true;
    script.dataset.goatcounter = SITE + "/count";
    // Fixed version with its fingerprint: browsers refuse a changed file.
    // New versions: https://www.goatcounter.com/help/countjs-versions
    script.crossOrigin = "anonymous";
    script.integrity = "sha384-atnOLvQb9t+jTSipvd75X2yginT4PjVbqDdlJAmxMm+wYElFmeR6EmLP5bYeoRVQ";
    script.src = "https://gc.zgo.at/count.v5.js";
    document.head.appendChild(script);
  }

  // Show the total (reading it does not count as a visit). It stays hidden if
  // GoatCounter is unavailable, blocked, or has no visits yet.
  document.addEventListener("DOMContentLoaded", () => {
    const box = document.getElementById("visit-counter");
    if (!box) return;
    fetch(SITE + "/counter/TOTAL.json")
      .then((r) => (r.ok ? r.json() : Promise.reject(new Error("HTTP " + r.status))))
      .then((d) => {
        if (!/\d/.test(d.count)) return;
        document.getElementById("visit-count").textContent = d.count;
        box.hidden = false;
      })
      .catch(() => {});
  });
})();
