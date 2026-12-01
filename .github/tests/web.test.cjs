const assert = require("node:assert/strict");
const fs = require("node:fs");
const test = require("node:test");
const vm = require("node:vm");

test("OAuth relay forwards only the code and state to a fixed loopback callback", () => {
  const script = fs.readFileSync("web/oauth/relay.js", "utf8");
  for (const provider of ["meta", "google"]) {
    const run = search => {
      let result;
      vm.runInNewContext(script, {
        URL, URLSearchParams, location: { search, replace: url => { result = new URL(url); } },
        document: { currentScript: { dataset: { provider } } },
      });
      return result;
    };
    assert.equal(run("?code=no-state"), undefined);
    const result = run("?code=a%26b%3D1&state=long%20state&redirect=https://wrong.example");
    assert.equal(result.origin, "http://127.0.0.1:8770");
    assert.equal(result.pathname, "/admin/oauth/" + provider + "/callback");
    assert.deepEqual([...result.searchParams], [["state", "long state"], ["code", "a&b=1"]]);
  }
});

test("the retirement worker unregisters itself and removes only this site's old shell caches", async () => {
  const handlers = {};
  const old = ["autoclip-shell:/AutoClip-AI/:old", "autoclip-shell:/another/:old", "other-app"];
  const deleted = [];
  let skipped = false;
  let unregistered = false;
  const self = {
    registration: { scope: "https://example.test/AutoClip-AI/", unregister: async () => { unregistered = true; } },
    addEventListener: (name, handler) => { handlers[name] = handler; },
    skipWaiting: async () => { skipped = true; },
  };
  const caches = { keys: async () => old,
    delete: async name => { deleted.push(name); } };
  vm.runInNewContext(fs.readFileSync("web/sw.js", "utf8"), { self, caches, URL });
  function dispatch(type) {
    let result;
    handlers[type]({ waitUntil: value => { result = value; } });
    return result;
  }
  await dispatch("install");
  assert.equal(skipped, true);
  await dispatch("activate");
  assert.deepEqual(deleted, ["autoclip-shell:/AutoClip-AI/:old"]);
  assert.equal(unregistered, true);
  assert.equal(handlers.fetch, undefined);
});

async function landing(online, navigator, installed, latest) {
  const settle = () => new Promise(resolve => setImmediate(resolve));
  const timers = new Map();
  let now = 0;
  let timerId = 0;
  async function advance(milliseconds) {
    const end = now + milliseconds;
    for (const [id, timer] of timers) {
      if (timer.time > end) break;
      now = timer.time;
      timers.delete(id);
      timer.callback();
      await settle();
    }
    now = end;
  }
  const events = () => ({
    listeners: {},
    addEventListener(name, callback) { this.listeners[name] = callback; },
  });
  const nodes = {};
  const node = (dataset = {}) => {
    const classes = new Set();
    return {
      dataset, hidden: true, classes,
      setAttribute() {}, addEventListener() {},
      querySelector() { return this.badge ||= node(); },
      classList: { add: name => classes.add(name), toggle: (name, value) => value ? classes.add(name) : classes.delete(name) },
    };
  };
  const downloads = ["windows", "mac", "mac", "linux"].map(os => node({ os }));
  const desktopOnly = Array.from({ length: 7 }, () => ({ hidden: false }));
  const document = {
    ...events(),
    documentElement: { dataset: { theme: "light" } },
    querySelector: selector => nodes[selector] ||= node(),
    querySelectorAll: selector => selector === "[data-desktop-only]" ? desktopOnly : downloads,
  };
  const calls = [];
  async function fetch(url, options) {
    calls.push({ url, options });
    if (!online) throw new TypeError("connection refused");
    return { ok: true, json: async () => url === "./version.json" ? { version: latest } : { desktop: "autoclip", version: installed } };
  }
  const window = events();
  const context = vm.createContext({
    window, document, navigator, fetch, AbortSignal, performance: { now: () => now },
    setTimeout: (callback, delay) => timers.set(++timerId, { callback, time: now + delay }) && timerId,
    clearTimeout: id => timers.delete(id),
  });
  for (const file of ["config.js", "app.js"]) vm.runInContext(fs.readFileSync("web/" + file, "utf8"), context);
  await settle();
  return { nodes, downloads, desktopOnly, calls, advance, settle, window, document, setOnline: value => { online = value; } };
}

test("the download page only pings Desktop and gives a manual local link when detection fails", async () => {
  const { nodes, downloads, calls } = await landing(false, { platform: "Win32" });
  assert.equal(calls.length, 1);
  assert.equal(calls[0].url, "http://127.0.0.1:8770/ping");
  assert.equal(calls[0].options.method, undefined); // GET; no job payload
  assert.equal(calls[0].options.body, undefined);
  assert.equal(nodes["#openDesktop"].hidden, true);
  assert.equal(nodes["#openFallback"].hidden, false);
  assert.equal(nodes["#downloadDesktop"].hidden, false);
  assert.deepEqual(downloads.map(link => link.classes.has("highlighted")), [true, false, false, false]);
  const html = fs.readFileSync("web/index.html", "utf8");
  assert.match(html, /connect-src http:\/\/127\.0\.0\.1:8770 'self' https:\/\/api\.winplaybox\.in;/);
  assert.match(html, /id="openFallback" href="http:\/\/127\.0\.0\.1:8770\/"/);
  assert.doesNotMatch(html, /<form\b|type="file"|\/api\/autoclip\/jobs/);
});

test("only the feedback form can send a report to the hosted API", () => {
  const html = fs.readFileSync("web/index.html", "utf8");
  const desktop = fs.readFileSync("desktop/engine/index.html", "utf8");
  const script = fs.readFileSync("web/feedback.js", "utf8");
  assert.match(html, /src="feedback\.js" data-endpoint="https:\/\/api\.winplaybox\.in\/api\/autoclip\/feedback"/);
  assert.match(desktop, /src="\/feedback-assets\/feedback\.js" data-endpoint="\/product-feedback"/);
  assert.match(script, /public GitHub issues/);
  assert.doesNotMatch(script, /type="file"|\/api\/autoclip\/jobs/);
});

async function submitFeedback(endpoint, response, values = {}) {
  let onSubmit;
  let posted;
  let reset = false;
  const result = { replaceChildren(message, link) { Object.assign(this, { message, link }); } };
  const submit = { disabled: false };
  const fields = {
    type: "bug", title: "Playback & captions — नमस्ते", description: "Clips show blank captions.",
    steps: "Open a clip", expected: "Visible captions", actual: "Blank captions",
    os: "Linux", version: "1.1.9", email: "reporter@example.test", website: "",
    ...values,
  };
  const form = {
    elements: Object.fromEntries(Object.entries(fields).map(([name, value]) => [name, { value, addEventListener() {} }])),
    addEventListener(type, handler) { if (type === "submit") onSubmit = handler; },
    reset() { reset = true; },
  };
  const dialog = {
    setAttribute() {},
    querySelector(selector) {
      return { form, '[type="submit"]': submit, ".feedback-result": result, ".feedback-bug": {},
        "[data-close]": { addEventListener() {} } }[selector];
    },
  };
  const browser = {
    document: {
      currentScript: { dataset: { endpoint, ping: "/ping" }, hasAttribute: () => endpoint === "/product-feedback" },
      createElement: tag => tag === "dialog" ? dialog : { dataset: {} },
      body: { append() {} },
      querySelector: () => ({ append() {} }),
      querySelectorAll: () => [],
    },
    URL, AbortSignal, navigator: { platform: "Linux" },
    FormData: class { [Symbol.iterator]() { return Object.entries(fields)[Symbol.iterator](); } },
    async fetch(url, options) {
      if (url === "/ping") return { ok: false };
      posted = { url, options };
      return response();
    },
  };
  vm.runInNewContext(fs.readFileSync("web/feedback.js", "utf8"), browser);
  await onSubmit({ preventDefault() {} });
  assert.equal(posted.url, endpoint);
  assert.equal(posted.options.method, "POST");
  assert.equal(submit.disabled, false);
  return { result, reset };
}

test("feedback failures offer a prefilled GitHub issue on Web and Desktop", async () => {
  const failures = [
    () => ({ ok: false, status: 404, async json() { throw new SyntaxError("HTML response"); } }),
    () => ({ ok: false, status: 502, async json() { return { error: "Try again later." }; } }),
    () => { throw new TypeError("Network unavailable"); },
  ];
  for (const endpoint of ["https://api.winplaybox.in/api/autoclip/feedback", "/product-feedback"]) {
    for (const respond of failures) {
      const { result, reset } = await submitFeedback(endpoint, respond);
      assert.equal(reset, false);
      assert.equal(result.link.textContent, "Open on GitHub instead");
      assert.equal(result.link.rel, "noopener noreferrer");
      const url = new URL(result.link.href);
      assert.equal(url.origin + url.pathname, "https://github.com/winplaybox-YT/AutoClip-AI/issues/new");
      assert.equal(url.searchParams.get("labels"), "feedback");
      assert.equal(url.searchParams.get("title"), "Playback & captions — नमस्ते");
      const body = url.searchParams.get("body");
      for (const value of ["bug", "Clips show blank captions.", "Open a clip", "Visible captions",
        "Blank captions", "Linux", "1.1.9", "reporter@example.test"]) assert.ok(body.includes(value), value);
      assert.doesNotMatch(body, /website/);
    }
  }
});

test("feedback draft trims the encoded URL without splitting Unicode", async () => {
  const description = "🎬".repeat(2000);
  const { result } = await submitFeedback("/product-feedback", () => { throw new TypeError("Offline"); }, { description });
  const url = new URL(result.link.href);
  assert.ok(url.href.length <= 7000);
  const body = url.searchParams.get("body");
  assert.match(body, /🎬+\n\n\[Draft truncated\]$/u);
  assert.doesNotMatch(body, /\uFFFD/);
});

test("a successful feedback submission links to the created issue, not a draft", async () => {
  const url = "https://github.com/winplaybox-YT/AutoClip-AI/issues/123";
  const { result, reset } = await submitFeedback("/product-feedback", () => ({ ok: true, json: async () => ({ url }) }));
  assert.equal(result.link.href, url);
  assert.equal(result.link.textContent, "View your issue on GitHub");
  assert.equal(reset, true);
});

test("a valid Desktop ping switches the primary action to the local app", async () => {
  const { nodes, downloads } = await landing(true, { platform: "Linux x86_64" });
  assert.equal(nodes["#openDesktop"].hidden, false);
  assert.equal(nodes["#openFallback"].hidden, true);
  assert.equal(nodes["#downloadDesktop"].hidden, true);
  assert.equal(nodes["#desktopStatus"].textContent, "AutoClip Desktop is running");
  assert.deepEqual(downloads.map(link => link.classes.has("highlighted")), [false, false, false, true]);
});

test("the hosted page retries a failed probe and stops retrying after it connects", async () => {
  const view = await landing(false, { platform: "Win32" });
  assert.equal(view.nodes["#desktopPermissionHint"].hidden, false);
  assert.match(fs.readFileSync("web/index.html", "utf8"), /id="desktopPermissionHint"[^>]*>[^<]*click Allow/);
  await view.advance(1999);
  assert.equal(view.calls.length, 1);
  view.setOnline(true);
  await view.advance(1);
  assert.equal(view.calls.length, 2);
  assert.equal(view.nodes["#desktopPermissionHint"].hidden, true);
  assert.equal(view.nodes["#openDesktop"].hidden, false);
  await view.advance(65000);
  assert.equal(view.calls.length, 2);
});

test("automatic retries stop after one minute; permission, focus and visibility retry immediately", async () => {
  let permissionChanged;
  const names = [];
  const view = await landing(false, { platform: "Win32", permissions: {
    async query({ name }) {
      names.push(name);
      if (name === "local-network-access") throw new TypeError("Unknown permission");
      return { addEventListener(type, handler) { if (type === "change") permissionChanged = handler; } };
    },
  } });
  assert.deepEqual(names, ["local-network-access", "loopback-network"]);
  await view.advance(120000);
  assert.equal(view.calls.length, 31);
  permissionChanged();
  await view.settle();
  assert.equal(view.calls.length, 32);
  view.window.listeners.focus();
  await view.settle();
  assert.equal(view.calls.length, 33);
  view.document.visibilityState = "hidden";
  view.document.listeners.visibilitychange();
  await view.settle();
  assert.equal(view.calls.length, 33);
  view.document.visibilityState = "visible";
  view.setOnline(true);
  view.document.listeners.visibilitychange();
  await view.settle();
  assert.equal(view.calls.length, 34);
  assert.equal(view.nodes["#openDesktop"].hidden, false);
});

test("only newer published versions prompt an update; legacy installs need one manual download", async () => {
  for (const [installed, latest, message] of [
    ["1.0.0", "1.1.10", /download the latest version/],
    ["1.1.2", "1.1.10", /click Restart to update/],
    ["1.1.10", "1.1.2", null],
    ["1.1.10", "1.1.10", null],
    ["1.1.10", "unpublished", null],
  ]) {
    const { nodes, calls } = await landing(true, { platform: "Linux x86_64" }, installed, latest);
    assert.deepEqual(calls.map(call => call.url), ["http://127.0.0.1:8770/ping", "./version.json"]);
    assert.equal(nodes["#desktopUpdate"].hidden, message === null);
    if (message) assert.match(nodes["#desktopUpdate"].textContent, message);
  }
});

test("phones and tablets see the desktop-only message without attempting a loopback ping", async () => {
  for (const navigator of [
    { platform: "Linux armv8l", userAgent: "Android" },
    { userAgentData: { platform: "Android", mobile: false }, userAgent: "Linux x86_64" },
    { platform: "iPhone", userAgent: "iPhone" },
    { platform: "MacIntel", maxTouchPoints: 5 },
  ]) {
    const { nodes, downloads, desktopOnly, calls } = await landing(true, navigator);
    assert.equal(nodes["#desktopOnlyMessage"].hidden, false);
    assert.ok(desktopOnly.every(element => element.hidden));
    assert.equal(calls.length, 0);
    assert.ok(downloads.every(link => !link.classes.has("highlighted")));
  }
  const html = fs.readFileSync("web/index.html", "utf8");
  assert.match(html, /AutoClip runs on Windows, Mac, and Linux computers\./);
  assert.doesNotMatch(html, /rel="manifest"|pwa\.js|installApp|Add to Home Screen/);
});

test("the next Desktop offer hides the previous update success but still shows failures", async () => {
  const state = { version: "1.1.10", latest: null, can_install: true, phase: "current",
    result: { ok: true, message: "AutoClip updated to v1.1.10." } };
  const createElement = () => ({
    children: [], setAttribute() {}, addEventListener() {},
    append(...children) { this.children.push(...children); },
  });
  let banner, poll;
  vm.runInNewContext(fs.readFileSync("desktop/engine/update.js", "utf8"), {
    document: { createElement, querySelector: () => ({ after(element) { banner = element; } }) },
    fetch: async () => ({ ok: true, json: async () => state }),
    AbortSignal, setTimeout: callback => { poll = callback; },
  });
  await new Promise(resolve => setImmediate(resolve));
  const [status, actions] = banner.children;
  assert.equal(status.textContent, "AutoClip updated to v1.1.10.");
  state.latest = "1.1.11";
  state.phase = "available";
  await poll();
  assert.equal(status.textContent, "Update available v1.1.10 → v1.1.11");
  assert.equal(actions.children[0].hidden, false);
  state.result = { ok: false, message: "The update failed." };
  await poll();
  assert.match(status.textContent, /The update failed/);
});

function desktopElements() {
  function element() {
    return {
      children: [], dataset: {}, style: {}, listeners: {}, value: "", classList: { toggle() {} },
      setAttribute() {}, addEventListener(type, listener) { this.listeners[type] = listener; }, querySelector: () => null,
      getContext() { return { canvas: this }; },
      append(...children) { this.children.push(...children); },
      replaceChildren(...children) { this.children = children; },
    };
  }
  const nodes = {};
  const getElementById = id => nodes[id] ||= element();
  return { nodes, document: { createElement: element, getElementById, querySelectorAll: () => [] } };
}

test("The caption height readout follows the slider without changing its export value", () => {
  const { nodes, document } = desktopElements();
  const context = vm.createContext({
    document, window: {}, fetch: async () => ({ ok: true, json: async () => [] }),
    requestAnimationFrame() {}, setInterval() {}, localStorage: { getItem: () => null },
  });
  vm.runInContext(fs.readFileSync("desktop/engine/app.js", "utf8"), context);
  nodes["caption-y"].value = "1700";
  nodes["caption-y"].listeners.input();
  assert.equal(nodes["caption-y-value"].textContent, "1700 px");
  assert.equal(vm.runInContext("captionOutput().caption_y", context), 1700);
});

test("Platform copy fetches the selected clip and copies each field as shown", async () => {
  const { document } = desktopElements();
  const dialog = document.getElementById("platform-dialog");
  dialog.showModal = () => { dialog.open = true; };
  const copied = [], requests = [];
  const pack = { youtube: { title: "The final corner", description: "Watch the turn\n\n#Shorts", tags: ["corner", "fast lap"] },
    instagram: { caption: "Instagram copy" }, facebook: { caption: "Facebook copy" } };
  const context = vm.createContext({
    document, window: {}, requestAnimationFrame() {}, setInterval() {}, localStorage: { getItem: () => null },
    navigator: { clipboard: { writeText: async text => copied.push(text) } },
    fetch: async path => { requests.push(path); return { ok: true, json: async () => path.endsWith("/platforms") ? pack : [] }; },
  });
  vm.runInContext(fs.readFileSync("desktop/engine/app.js", "utf8"), context);
  const vtt = document.getElementById("vtt");
  // The test DOM's getElementById creates missing nodes, unlike the browser.
  const getElementById = document.getElementById;
  document.getElementById = id => id === "export-platforms" ? null : getElementById(id);
  vtt.after = button => { vtt.next = button; };
  vm.runInContext("showDownload({file: 'clip123'})", context);
  assert.equal(vtt.next.id, "export-platforms");
  await vtt.next.onclick();
  assert.ok(dialog.open);
  assert.ok(requests.includes("/clips/clip123/platforms"));
  const cards = document.getElementById("platform-fields").children;
  assert.deepEqual(cards.map(card => card.children[0].textContent), ["YouTube", "Instagram", "Facebook"]);
  for (const card of cards) {
    for (const field of card.children.slice(1)) await field.children[0].children[1].onclick();
  }
  assert.deepEqual(copied, [pack.youtube.title, pack.youtube.description, "corner, fast lap", pack.instagram.caption, pack.facebook.caption]);
});

test("Make clips refreshes the sidebar count without opening My clips", async () => {
  const { nodes, document } = desktopElements();
  const { getElementById } = document;
  getElementById("library-view").hidden = true;
  getElementById("url").value = "https://www.youtube.com/watch?v=example";
  const calls = [];
  let exported = false;
  async function fetch(path) {
    calls.push(path);
    let value = {};
    if (path.startsWith("/layouts?")) value = [{ id: "blur", mode: "blur", width: 1080, height: 1920 }];
    if (path === "/highlights" || path === "/creators") value = [];
    if (path === "/make") value = { job: "make-job" };
    if (path === "/make/make-job") {
      exported = true;
      value = { status: "done", progress: 1, elapsed_seconds: 2,
        clips: [{ file: "exported", title: "Exported clip", start: 0, end: 5 }] };
    }
    if (path === "/library") {
      value = exported ? [{ id: "exported", title: "Exported clip", meta: { duration: 5 }, settings: {}, created: 0 }] : [];
    }
    return { ok: true, json: async () => value };
  }
  vm.runInNewContext(fs.readFileSync("desktop/engine/app.js", "utf8"), {
    document,
    window: {}, fetch, requestAnimationFrame() {}, setInterval() {},
    localStorage: { getItem: () => null },
  });
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(nodes["library-count"].textContent, 0);
  await nodes.make.onclick();
  assert.equal(nodes["library-count"].textContent, 1);
  assert.equal(nodes["library-view"].hidden, true);
  assert.match(nodes["make-status"].textContent, /Done · 1 clips/);
  assert.deepEqual(calls.filter(path => path === "/library" || path.startsWith("/make")),
    ["/library", "/make", "/make/make-job", "/library"]);
});
