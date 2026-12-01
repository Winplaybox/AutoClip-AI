(() => {
  const banner = document.createElement("section");
  banner.className = "panel";
  banner.setAttribute("aria-label", "AutoClip updates");
  banner.hidden = true;
  const status = document.createElement("strong");
  status.setAttribute("role", "status");
  const actions = document.createElement("div");
  actions.className = "controls";
  const restart = document.createElement("button");
  restart.className = "primary";
  restart.textContent = "Restart to update";
  const manual = document.createElement("a");
  manual.href = "https://github.com/winplaybox-YT/AutoClip-AI/releases/tag/desktop-latest";
  manual.textContent = "Download the latest version";
  actions.append(restart, manual);
  banner.append(status, actions);
  document.querySelector("main header").after(banner);

  let requesting = false;
  let accepted = false;
  let original;
  let actionError = "";

  async function refresh() {
    try {
      const response = await fetch("/api/update", { cache: "no-store", signal: AbortSignal.timeout(3000) });
      if (!response.ok) return;
      const update = await response.json();
      if (accepted && original && original !== update.version) {
        location.reload();
        return;
      }
      original = update.version;
      const active = ["downloading", "installing", "restarting"].includes(update.phase);
      if (!active && (update.result || update.phase === "error")) accepted = false;
      const result = update.latest && update.result?.ok ? null : update.result;
      banner.hidden = !update.latest && !update.result;
      restart.disabled = active || requesting;
      restart.hidden = !update.latest || !update.can_install;
      manual.hidden = !update.latest || update.can_install;
      const messages = {
        downloading: "Downloading update" + (update.progress == null ? "…" : `… ${update.progress}%`),
        installing: "Verifying and preparing the update…",
        restarting: "Restarting AutoClip…",
      };
      status.textContent = messages[update.phase] || [
        update.latest && `Update available v${update.version} → v${update.latest}`,
        actionError || update.message || result?.message,
      ].filter(Boolean).join(" — ");
    } catch {
      if (accepted) status.textContent = "Restarting AutoClip. Waiting for the local server…";
    }
  }

  restart.addEventListener("click", async () => {
    requesting = true;
    restart.disabled = true;
    actionError = "";
    try {
      const response = await fetch("/api/update", { method: "POST", signal: AbortSignal.timeout(5000) });
      if (!response.ok) throw new Error((await response.json()).detail);
      accepted = true;
    } catch (error) {
      actionError = error.message || "Could not start the update.";
    } finally {
      requesting = false;
      await refresh();
    }
  });
  async function poll() {
    await refresh();
    setTimeout(poll, accepted ? 700 : 4000);
  }
  poll();
})();
