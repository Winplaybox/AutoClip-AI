const assert = require("node:assert/strict");
const fs = require("node:fs");
const test = require("node:test");
const vm = require("node:vm");

const scope = "https://example.test/AutoClip-AI/";
const source = fs.readFileSync("web/sw.js", "utf8");

function worker(version = "dev", offline = false) {
  const handlers = {};
  const cache = { addAll: async requests => { cache.urls = requests.map(r => r.url); },
    match: async request => "cache:" + (request.url || request) };
  const old = ["autoclip-shell:/AutoClip-AI/:old", "autoclip-shell:/another/:old", "other-app"];
  const deleted = [];
  const self = { registration: { scope }, addEventListener: (name, handler) => { handlers[name] = handler; },
    skipWaiting: async () => {}, clients: { claim: async () => {} } };
  const caches = { open: async () => cache, keys: async () => old,
    delete: async name => { deleted.push(name); } };
  async function fetch(request) {
    if (offline) throw new TypeError("offline");
    return "network:" + request.url;
  }
  vm.runInNewContext(source.replace('"dev";', JSON.stringify(version) + ";"), { self, caches, fetch, URL, Request });
  function dispatch(type, request) {
    let result;
    const respond = value => { result = value; };
    handlers[type]({ request, waitUntil: respond, respondWith: respond });
    return result;
  }
  return { cache, deleted, dispatch };
}

test("deployed worker precaches only versioned shell files and removes only its own old caches", async () => {
  const { cache, deleted, dispatch } = worker("a1b2c3d4");
  await dispatch("install");
  assert.deepEqual(Array.from(cache.urls, url => url.replace(scope, "")).sort(), [
    "app.js?v=a1b2c3d4", "assets/favicon.svg", "assets/icon-192.png", "assets/icon-512.png",
    "assets/icon-maskable-512.png", "config.js?v=a1b2c3d4", "index.html", "manifest.webmanifest",
    "pwa.js?v=a1b2c3d4", "styles.css?v=a1b2c3d4", "theme.js",
  ]);
  await dispatch("activate");
  assert.deepEqual(deleted, ["autoclip-shell:/AutoClip-AI/:old"]);
});

test("only exact shell URLs and app navigations can be served from the cache", async () => {
  const { dispatch } = worker("dev", true);
  const request = (url, mode = "cors", method = "GET") => ({ url: new URL(url, scope).href, mode, method });
  assert.equal(await dispatch("fetch", request("./?launch=1", "navigate")), "cache:" + scope + "index.html");
  assert.equal(await dispatch("fetch", request("app.js")), "cache:" + scope + "app.js");
  for (const req of [
    request("api/options"), request("jobs/private", "navigate"), request("jobs/upload", "cors", "POST"),
    request("index.html", "cors", "POST"), request("media/demo.mp4"), request("app.js?unknown=1"),
    request("https://api.example.test/AutoClip-AI/app.js"), request("/another/app.js", "navigate"),
  ]) assert.equal(dispatch("fetch", req), undefined);
  assert.equal(await worker().dispatch("fetch", request("./", "navigate")), "network:" + scope);
});

test("offline notice can be dismissed and returns on the next disconnect", () => {
  const events = {};
  let dismiss;
  const offlineNote = { querySelector: () => ({ addEventListener: (_event, handler) => { dismiss = handler; } }) };
  const button = { addEventListener() {}, setAttribute() {} };
  const document = { querySelector: id => id === "#offlineNote" ? offlineNote : button };
  const navigator = { onLine: false, userAgent: "iPhone", platform: "iPhone" };
  const window = { matchMedia: () => ({ matches: false, addEventListener() {} }),
    addEventListener: (name, handler) => { events[name] = handler; } };
  vm.runInNewContext(fs.readFileSync("web/pwa.js", "utf8"), { window, navigator, document });
  assert.equal(button.hidden, false);
  assert.equal(offlineNote.hidden, false);
  dismiss();
  assert.equal(offlineNote.hidden, true);
  navigator.onLine = true;
  events.online();
  assert.equal(offlineNote.hidden, true);
  navigator.onLine = false;
  events.offline();
  assert.equal(offlineNote.hidden, false);
});

async function landing(online, navigator) {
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
  const document = {
    documentElement: { dataset: { theme: "light" } },
    querySelector: selector => nodes[selector] ||= node(),
    querySelectorAll: () => downloads,
  };
  const calls = [];
  async function fetch(url, options) {
    calls.push({ url, options });
    if (!online) throw new TypeError("connection refused");
    return { ok: true, json: async () => ({ desktop: "autoclip" }) };
  }
  const window = {};
  const context = vm.createContext({ window, document, navigator, fetch, AbortSignal });
  for (const file of ["config.js", "app.js"]) vm.runInContext(fs.readFileSync("web/" + file, "utf8"), context);
  await new Promise(resolve => setImmediate(resolve));
  return { nodes, downloads, calls };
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
  assert.match(html, /connect-src http:\/\/127\.0\.0\.1:8770;/);
  assert.match(html, /id="openFallback" href="http:\/\/127\.0\.0\.1:8770\/"/);
  assert.doesNotMatch(html, /<form\b|type="file"|api\.winplaybox\.in/);
});

test("a valid Desktop ping switches the primary action to the local app", async () => {
  const { nodes, downloads } = await landing(true, { platform: "Linux armv8l", userAgent: "Android" });
  assert.equal(nodes["#openDesktop"].hidden, false);
  assert.equal(nodes["#openFallback"].hidden, true);
  assert.equal(nodes["#downloadDesktop"].hidden, true);
  assert.equal(nodes["#desktopStatus"].textContent, "AutoClip Desktop is running");
  assert.ok(downloads.every(link => !link.classes.has("highlighted")));
});
