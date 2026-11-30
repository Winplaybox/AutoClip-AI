const assert = require("node:assert/strict");
const fs = require("node:fs");
const test = require("node:test");
const vm = require("node:vm");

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
  const window = {};
  const context = vm.createContext({ window, document, navigator, fetch, AbortSignal });
  for (const file of ["config.js", "app.js"]) vm.runInContext(fs.readFileSync("web/" + file, "utf8"), context);
  await new Promise(resolve => setImmediate(resolve));
  return { nodes, downloads, desktopOnly, calls };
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
  assert.match(html, /connect-src http:\/\/127\.0\.0\.1:8770 'self';/);
  assert.match(html, /id="openFallback" href="http:\/\/127\.0\.0\.1:8770\/"/);
  assert.doesNotMatch(html, /<form\b|type="file"|api\.winplaybox\.in/);
});

test("a valid Desktop ping switches the primary action to the local app", async () => {
  const { nodes, downloads } = await landing(true, { platform: "Linux x86_64" });
  assert.equal(nodes["#openDesktop"].hidden, false);
  assert.equal(nodes["#openFallback"].hidden, true);
  assert.equal(nodes["#downloadDesktop"].hidden, true);
  assert.equal(nodes["#desktopStatus"].textContent, "AutoClip Desktop is running");
  assert.deepEqual(downloads.map(link => link.classes.has("highlighted")), [false, false, false, true]);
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
