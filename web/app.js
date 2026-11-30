(() => {
  const $ = selector => document.querySelector(selector);
  const theme = $("#themeBtn");
  const updateTheme = () => theme.setAttribute("aria-pressed", String(document.documentElement.dataset.theme === "dark"));
  updateTheme();
  theme.addEventListener("click", () => {
    const next = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
    document.documentElement.dataset.theme = next;
    try { localStorage.setItem("ac_theme", next); } catch { /* storage blocked */ }
    updateTheme();
  });

  const platform = (navigator.userAgentData?.platform || navigator.platform || "").toLowerCase();
  if (navigator.userAgentData?.mobile || /Android|iPad|iPhone|iPod/i.test(navigator.userAgent || "") ||
      platform === "android" || (platform === "macintel" && navigator.maxTouchPoints > 1)) {
    for (const element of document.querySelectorAll("[data-desktop-only]")) element.hidden = true;
    $("#desktopOnlyMessage").hidden = false;
    return;
  }

  function desktopOS() {
    if (platform.startsWith("win")) return "windows";
    if (platform.startsWith("mac")) return "mac";
    if (platform.startsWith("linux")) return "linux";
    return "";
  }

  const os = desktopOS();
  for (const link of document.querySelectorAll(".download[data-os]")) {
    if (link.dataset.os !== os) continue;
    link.classList.add("highlighted");
    link.querySelector(".recommended").hidden = false;
  }

  const status = $("#desktopStatus");
  const check = $("#checkDesktop");
  const open = $("#openDesktop");
  const download = $("#downloadDesktop");
  const fallback = $("#openFallback");

  async function probeDesktop() {
    check.disabled = true;
    let running = false;
    try {
      const response = await fetch(window.AUTOCLIP_CONFIG.DESKTOP_PING, {
        cache: "no-store", credentials: "omit", redirect: "error", signal: AbortSignal.timeout(1500),
      });
      running = response.ok && (await response.json()).desktop === "autoclip";
    } catch { /* not running or browser blocked the local request */ }

    status.textContent = running ? "AutoClip Desktop is running" : "AutoClip Desktop not detected";
    $(".connection").classList.toggle("connected", running);
    open.hidden = !running;
    fallback.hidden = running;
    download.hidden = running;
    check.disabled = false;
  }

  check.hidden = false;
  check.addEventListener("click", probeDesktop);
  probeDesktop();
})();
