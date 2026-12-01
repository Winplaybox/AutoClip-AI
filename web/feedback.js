(() => {
  const endpoint = document.currentScript.dataset.endpoint;
  const ping = document.currentScript.dataset.ping;
  if (document.currentScript.hasAttribute("data-desktop")) {
    const button = document.createElement("button");
    button.type = "button";
    button.dataset.feedback = "";
    button.textContent = "Report feedback";
    document.querySelector("main > header .social").append(button);
  }
  const dialog = document.createElement("dialog");
  dialog.className = "feedback-dialog";
  dialog.setAttribute("aria-labelledby", "feedback-title");
  dialog.innerHTML = `
    <form>
      <header><h2 id="feedback-title">Report feedback</h2><button type="button" data-close aria-label="Close feedback">×</button></header>
      <p>Submissions become public GitHub issues. Do not include passwords, private links, or other sensitive information. An email address is optional and will also be public.</p>
      <div class="feedback-fields">
        <label>Type <select name="type" required><option value="bug">Bug</option><option value="idea">Idea</option><option value="other">Other</option></select></label>
        <label>Title <input name="title" maxlength="120" required></label>
        <label class="feedback-wide">Description <textarea name="description" rows="4" maxlength="4000" required></textarea></label>
        <div class="feedback-wide feedback-bug">
          <label>Steps to reproduce <textarea name="steps" rows="3" maxlength="2000" required></textarea></label>
          <label>Expected behavior <textarea name="expected" rows="2" maxlength="1500" required></textarea></label>
          <label>Actual behavior <textarea name="actual" rows="2" maxlength="1500" required></textarea></label>
        </div>
        <label>Operating system <input name="os" maxlength="80" required></label>
        <label>App version <input name="version" maxlength="40" required></label>
        <label class="feedback-wide">Public contact email (optional) <input name="email" type="email" maxlength="254"></label>
        <label hidden aria-hidden="true">Leave blank <input name="website" tabindex="-1" autocomplete="off" maxlength="200"></label>
      </div>
      <p class="feedback-result" role="status"></p>
      <div class="feedback-actions">
        <button type="submit">Create GitHub issue</button>
        <a href="https://github.com/winplaybox-YT/AutoClip-AI/issues" target="_blank" rel="noopener noreferrer">View GitHub issues</a>
      </div>
    </form>`;
  document.body.append(dialog);
  const form = dialog.querySelector("form");
  const fields = form.elements;
  const submit = dialog.querySelector('[type="submit"]');
  const result = dialog.querySelector(".feedback-result");
  const bug = dialog.querySelector(".feedback-bug");
  const bugFields = ["steps", "expected", "actual"];
  function githubDraft(data) {
    const url = new URL("https://github.com/winplaybox-YT/AutoClip-AI/issues/new");
    url.searchParams.set("labels", "feedback");
    url.searchParams.set("title", data.title);
    const sections = [
      ["type", "Type"], ["os", "Operating system"], ["version", "App version"],
      ["email", "Public contact email"], ["description", "Description"],
      ...(data.type === "bug" ? [["steps", "Steps to reproduce"],
        ["expected", "Expected behavior"], ["actual", "Actual behavior"]] : []),
    ];
    const body = sections.filter(([key]) => data[key]).map(([key, heading]) =>
      `### ${heading}\n\n${data[key].split(/\r?\n/).map(line => "    " + line).join("\n")}`).join("\n\n");
    const maxUrlLength = 7000;
    url.searchParams.set("body", body);
    if (url.href.length > maxUrlLength) {
      const characters = Array.from(body);
      const truncated = length => characters.slice(0, length).join("") + "\n\n[Draft truncated]";
      let low = 0, high = characters.length;
      while (low < high) {
        const mid = Math.ceil((low + high) / 2);
        url.searchParams.set("body", truncated(mid));
        if (url.href.length <= maxUrlLength) low = mid;
        else high = mid - 1;
      }
      url.searchParams.set("body", truncated(low));
    }
    return url.href;
  }
  function updateType() {
    const isBug = fields.type.value === "bug";
    bug.hidden = !isBug;
    for (const name of bugFields) fields[name].disabled = !isBug;
  }
  function autofill() {
    const platform = navigator.userAgentData?.platform || navigator.platform || "";
    fields.os.value = /Win/i.test(platform) ? "Windows" : /Mac/i.test(platform) ? "macOS"
      : /Linux/i.test(platform) ? "Linux" : platform.slice(0, 80) || "Unknown";
    fields.version.value = "Not detected";
    if (document.querySelector("#desktopOnlyMessage")?.hidden === false) return;
    fetch(ping, { signal: AbortSignal.timeout(1800), credentials: "omit" })
      .then(response => response.ok ? response.json() : null)
      .then(data => {
        if (data?.desktop === "autoclip" && /^\d+\.\d+\.\d+(?:[-+][\w.-]+)?$/.test(data.version)
            && fields.version.value === "Not detected") fields.version.value = data.version;
      }).catch(() => {});
  }
  fields.type.addEventListener("change", updateType);
  dialog.querySelector("[data-close]").addEventListener("click", () => dialog.close());
  document.querySelectorAll("[data-feedback]").forEach(button => button.addEventListener("click", () => {
    if (!fields.os.value) autofill();
    updateType();
    dialog.showModal();
  }));
  form.addEventListener("input", event => event.target.setCustomValidity?.(""));
  form.addEventListener("submit", async event => {
    event.preventDefault();
    if (submit.disabled) return;
    const data = Object.fromEntries([...new FormData(form)].map(([name, value]) => [name, value.trim()]));
    for (const name of ["title", "description", "os", "version", ...(data.type === "bug" ? bugFields : [])]) {
      if (!data[name]) {
        fields[name].setCustomValidity("Enter a value, not just spaces.");
        fields[name].reportValidity();
        return;
      }
    }
    submit.disabled = true;
    result.textContent = "Submitting feedback…";
    try {
      const response = await fetch(endpoint, { method: "POST", credentials: "omit", redirect: "error",
        headers: { "Content-Type": "application/json" }, body: JSON.stringify(data), signal: AbortSignal.timeout(20000) });
      const payload = await response.json().catch(() => null);
      if (!response.ok) throw new Error(typeof payload?.error === "string" ? payload.error : "Feedback is temporarily unavailable.");
      if (!/^https:\/\/github\.com\/(?:winplaybox-YT|Winplaybox)\/AutoClip-AI\/issues\/[1-9]\d*$/.test(payload?.url)) throw new Error("Could not confirm an issue URL.");
      const issue = document.createElement("a");
      issue.href = payload.url;
      issue.target = "_blank";
      issue.rel = "noopener noreferrer";
      issue.textContent = "View your issue on GitHub";
      result.replaceChildren("Feedback submitted. ", issue);
      form.reset();
      autofill();
      updateType();
    } catch (error) {
      const message = error.name === "TypeError" || error.name === "TimeoutError"
        ? "Could not confirm submission. Check GitHub issues before trying again." : error.message;
      const fallback = document.createElement("a");
      fallback.href = githubDraft(data);
      fallback.target = "_blank";
      fallback.rel = "noopener noreferrer";
      fallback.textContent = "Open on GitHub instead";
      result.replaceChildren(message + " ", fallback);
    } finally {
      submit.disabled = false;
    }
  });
})();
