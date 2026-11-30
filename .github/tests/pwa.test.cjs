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
  const document = { documentElement: { dataset: {} }, querySelector: id => id === "#offlineNote" ? offlineNote : button };
  const navigator = { onLine: false, userAgent: "iPhone", platform: "iPhone" };
  const window = { matchMedia: () => ({ matches: false, addEventListener() {} }),
    addEventListener: (name, handler) => { events[name] = handler; } };
  vm.runInNewContext(fs.readFileSync("web/pwa.js", "utf8"), { window, navigator, document });
  assert.equal(document.documentElement.dataset.mobilePlatform, "ios");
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
