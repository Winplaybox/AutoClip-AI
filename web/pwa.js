(() => {
  const button = document.querySelector("#installApp");
  const hint = document.querySelector("#installHint");
  const standalone = window.matchMedia("(display-mode: standalone)");
  const isIOS = /iPad|iPhone|iPod/.test(navigator.userAgent) ||
    (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1);
  document.documentElement.dataset.mobilePlatform = isIOS ? "ios" : /Android|Mobile/.test(navigator.userAgent) ? "mobile" : "desktop";
  const offline = document.querySelector("#offlineNote");
  const showOffline = () => { offline.hidden = navigator.onLine; };
  window.addEventListener("offline", showOffline);
  window.addEventListener("online", showOffline);
  offline.querySelector("button").addEventListener("click", () => { offline.hidden = true; });
  showOffline();
  let deferredPrompt;

  function update() {
    const installed = standalone.matches || navigator.standalone;
    button.hidden = Boolean(installed || (!deferredPrompt && !isIOS));
    if (installed) hint.hidden = true;
  }
  window.addEventListener("beforeinstallprompt", event => {
    event.preventDefault();
    deferredPrompt = event;
    update();
  });
  window.addEventListener("appinstalled", () => {
    deferredPrompt = undefined;
    button.hidden = true;
    hint.hidden = true;
  });
  standalone.addEventListener("change", update);
  button.addEventListener("click", async () => {
    if (deferredPrompt) {
      const prompt = deferredPrompt;
      deferredPrompt = undefined;
      try { await prompt.prompt(); } finally { update(); }
    } else if (isIOS) {
      hint.hidden = !hint.hidden;
      button.setAttribute("aria-expanded", String(!hint.hidden));
    }
  });
  if (isIOS) {
    button.setAttribute("aria-controls", hint.id);
    button.setAttribute("aria-expanded", "false");
  }
  update();

  if ("serviceWorker" in navigator) {
    navigator.serviceWorker.register("./sw.js", { updateViaCache: "none" })
      .catch(error => console.warn("AutoClip offline shell unavailable:", error));
  }
})();
