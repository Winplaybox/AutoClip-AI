const $ = id => document.getElementById(id);
const platforms = { youtube: 'YouTube', facebook: 'Facebook', instagram: 'Instagram' };
const projectId = 'winplaybox-ce209';
const configKey = 'autoclip.owner.firebase';
const batchKey = 'autoclip.owner.batch';
const sdk = Promise.all([
  import('https://www.gstatic.com/firebasejs/11.10.0/firebase-app.js'),
  import('https://www.gstatic.com/firebasejs/11.10.0/firebase-auth.js'),
]).catch(() => null);
let auth, authSdk, owner, settings, batch, queueSignature, polling;
let flow = location.hash.startsWith('#oauth=') ? location.hash.slice(7) : '';
if (location.hash === '#oauth-error') notice('Login expired, was cancelled, or state did not match. Connect again.', true);
if (location.hash) history.replaceState(null, '', location.pathname);

function notice(message, error = false) {
  $('notice').textContent = message;
  $('notice').dataset.error = error;
  $('notice').hidden = !message;
}

function node(tag, message, className) {
  const el = document.createElement(tag);
  if (message) el.textContent = message;
  if (className) el.className = className;
  return el;
}

function button(text, action) {
  const el = node('button', text);
  el.type = 'button';
  el.addEventListener('click', () => run(el, action));
  return el;
}

function row(title, description, action) {
  const el = node('div', '', 'admin-row');
  const text = node('div');
  text.append(node('strong', title), node('p', description));
  el.append(text);
  if (action) el.append(action);
  return el;
}

async function run(trigger, operation) {
  if (trigger) trigger.disabled = true;
  try { await operation(); }
  catch (error) { notice(error.message || 'No response. Check that AutoClip is running.', true); }
  finally { if (trigger) trigger.disabled = false; }
}

function submit(id, operation) {
  $(id).addEventListener('submit', event => {
    event.preventDefault();
    run(event.submitter, operation);
  });
}

async function api(path, method = 'GET', body) {
  if (!owner) throw new Error('Sign in with the owner Google account.');
  const headers = { Authorization: 'Bearer ' + await owner.getIdToken() };
  if (body && !(body instanceof FormData)) {
    headers['Content-Type'] = 'application/json';
    body = JSON.stringify(body);
  }
  const response = await fetch('/admin/api' + path, { method, headers, body });
  if (!response.ok) {
    const error = await response.json().catch(() => ({}));
    throw new Error(typeof error.detail === 'string' ? error.detail : 'Request failed (' + response.status + ').');
  }
  return response.json();
}

function toggleTheme() {
  const theme = document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark';
  document.documentElement.dataset.theme = theme;
  localStorage.setItem('ac_theme', theme);
}

$('theme').addEventListener('click', toggleTheme);
$('sign-out').addEventListener('click', () => run(null, async () => {
  await authSdk.signOut(auth);
  notice('Signed out. Previously activated queue items can still run on this PC.');
}));

async function initialize(config) {
  const modules = await sdk;
  if (!modules) throw new Error('Could not load Firebase sign-in. Check your internet connection.');
  const [appSdk, firebaseAuth] = modules;
  authSdk = firebaseAuth;
  if (auth) return;
  const app = appSdk.initializeApp({ ...config, projectId, authDomain: projectId + '.firebaseapp.com' });
  auth = authSdk.initializeAuth(app, {
    persistence: authSdk.browserSessionPersistence, popupRedirectResolver: authSdk.browserPopupRedirectResolver,
  });
  authSdk.onAuthStateChanged(auth, user => run(null, () => onAuth(user)));
}

function savedConfig() {
  try { return JSON.parse(localStorage.getItem(configKey)); }
  catch { return null; }
}

async function onAuth(user) {
  owner = user;
  $('workspace').hidden = true;
  $('login').hidden = false;
  $('sign-out').hidden = !user;
  clearInterval(polling);
  if (!user) {
    $('choices').replaceChildren();
    $('review').hidden = true;
    $('queue').replaceChildren();
    queueSignature = '';
    return;
  }
  await loadSettings();
  $('login').hidden = true;
  $('workspace').hidden = false;
  if (flow) {
    const state = flow;
    flow = '';
    await run(null, () => choose(state));
  }
  await refreshQueue();
  polling = setInterval(() => run(null, refreshQueue), 10000);
  const previous = sessionStorage.getItem(batchKey);
  if (previous) {
    batch = previous;
    watch(previous);
  }
}

submit('firebase-config', async () => {
  const config = { apiKey: $('firebase-key').value.trim(), appId: $('firebase-app').value.trim() };
  if (!/^1:\d+:web:[a-f0-9]+$/i.test(config.appId)) throw new Error('Use the Web app ID from Firebase Project Settings, not an Android app ID.');
  const previous = savedConfig();
  localStorage.setItem(configKey, JSON.stringify(config));
  if (auth && JSON.stringify(previous) !== JSON.stringify(config)) {
    location.reload();
    return;
  }
  await initialize(config);
  try {
    const provider = new authSdk.GoogleAuthProvider();
    provider.setCustomParameters({ prompt: 'select_account' });
    await authSdk.signInWithPopup(auth, provider);
  } catch (error) {
    if (error.code === 'auth/unauthorized-domain') throw new Error('Add 127.0.0.1 to Firebase Authentication → Settings → Authorized domains.');
    throw new Error('Google sign-in did not complete' + (error.code ? ' (' + error.code + ')' : '') + '.');
  }
});

async function loadSettings() {
  settings = await api('/settings');
  const { credentials, schedule, accounts } = settings;
  for (const field of $('credentials').elements) {
    const key = field.name;
    if (!key) continue;
    if (key === 'google_relay') field.checked = Boolean(credentials[key]);
    else if (key.endsWith('_secret')) field.value = '';
    else field.value = credentials[key] || '';
  }
  $('daily').value = schedule.daily;
  $('timezone').value = schedule.timezone;
  $('slots').value = schedule.slots.join(', ');
  for (const option of $('schedule').querySelectorAll('input[type=checkbox]')) {
    option.checked = schedule.active.includes(option.value);
  }
  $('accounts').replaceChildren(...Object.entries(platforms).map(([key, label]) => {
    const account = accounts[key];
    return row(label, account ? account.name : 'Not connected', account
      ? button('Disconnect', async () => {
          const result = await api('/accounts/' + key, 'DELETE');
          await loadSettings();
          if (result.revoked) notice(label + ' disconnected and provider access revoked.');
          else if (result.shared) notice(label + ' disconnected on this PC; Meta grant kept for the other connected Meta platform.');
          else notice(label + ' disconnected on this PC. Revoke access in your provider account if needed.');
        })
      : button('Connect', async () => {
          const response = await api('/oauth/' + (key === 'youtube' ? 'youtube' : 'meta') + '/start', 'POST');
          location.assign(response.url);
        }));
  }));
}

async function choose(state) {
  const choices = await api('/oauth/complete', 'POST', { state });
  const container = $('choices');
  container.replaceChildren(node('strong', 'Choose where to publish'));
  for (const choice of choices) {
    const pick = row(platforms[choice.platform], choice.name, button('Use account', async () => {
      await api('/oauth/select', 'POST', { state, platform: choice.platform, account: choice.id });
      for (const sibling of container.querySelectorAll('[data-platform]')) {
        if (sibling.dataset.platform === choice.platform) sibling.remove();
      }
      container.hidden = !container.querySelector('[data-platform]');
      await loadSettings();
      notice(platforms[choice.platform] + ' connected.');
    }));
    pick.dataset.platform = choice.platform;
    container.append(pick);
  }
  container.hidden = false;
}

submit('credentials', async () => {
  const form = $('credentials');
  const fields = Object.fromEntries(new FormData(form));
  fields.google_relay = form.elements.google_relay.checked;
  await api('/credentials', 'PUT', fields);
  await loadSettings();
  notice('Credentials saved on this PC.');
});

submit('schedule', async () => {
  await api('/schedule', 'PUT', {
    daily: Number($('daily').value),
    timezone: $('timezone').value.trim(),
    slots: $('slots').value.split(',').map(slot => slot.trim()).filter(Boolean),
    active: [...$('schedule').querySelectorAll('input:checked')].map(input => input.value),
  });
  await loadSettings();
  notice('Posting schedule saved.');
});

submit('batch', async () => {
  const url = $('source-url').value.trim();
  const file = $('source-file').files[0];
  if (Boolean(url) === Boolean(file)) throw new Error('Enter a URL or choose a local video, not both.');
  $('review').hidden = true;
  $('batch-status').textContent = file ? 'Reading local file…' : 'Starting batch…';
  const body = { count: Number($('clip-count').value), url };
  if (file) {
    const upload = new FormData();
    upload.append('file', file);
    body.id = (await api('/source', 'POST', upload)).id;
  }
  batch = (await api('/batch', 'POST', body)).job;
  sessionStorage.setItem(batchKey, batch);
  watch(batch);
});

function watch(job) {
  run(null, async () => {
    if (batch !== job || !owner) return;
    let result;
    try { result = await api('/batch/' + encodeURIComponent(job)); }
    catch (error) {
      sessionStorage.removeItem(batchKey);
      throw error;
    }
    if (batch !== job || !owner) return;
    $('batch-status').textContent = result.error || result.stage || result.status;
    if (result.status === 'done') renderClips(result.clips);
    else if (result.status === 'running') setTimeout(() => watch(job), 1750);
  });
}

function field(title, key, value, multiline) {
  const label = node('label', title);
  const input = node(multiline ? 'textarea' : 'input');
  input.dataset.copy = key;
  input.value = Array.isArray(value) ? value.join(', ') : value;
  if (multiline) input.rows = 5;
  label.append(input);
  return label;
}

function renderClips(clips) {
  $('clips').replaceChildren();
  for (const clip of clips) {
    const article = node('article', '', 'admin-stack');
    article.append(node('h3', clip.title));
    if (clip.error) {
      article.append(node('p', clip.error));
      $('clips').append(article);
      continue;
    }
    const group = node('div', '', 'admin-platforms');
    for (const [key, name] of Object.entries(platforms)) {
      const panel = node('fieldset');
      panel.dataset.file = clip.file;
      panel.dataset.platform = key;
      panel.append(node('legend', name));
      const label = node('label', '', 'admin-check');
      const checkbox = node('input');
      checkbox.type = 'checkbox';
      checkbox.checked = Boolean(settings.accounts[key] && settings.schedule.active.includes(key));
      checkbox.disabled = !settings.accounts[key];
      label.append(checkbox, document.createTextNode(checkbox.disabled ? 'Connect account to queue' : 'Queue this clip'));
      panel.append(label);
      for (const [fieldKey, value] of Object.entries(clip.copy[key])) {
        const title = fieldKey[0].toUpperCase() + fieldKey.slice(1);
        panel.append(field(title, fieldKey, value, ['description', 'caption'].includes(fieldKey)));
      }
      group.append(panel);
    }
    article.append(group);
    $('clips').append(article);
  }
  $('review').hidden = !clips.some(clip => clip.file);
}

submit('review', async () => {
  const entries = [];
  for (const panel of $('clips').querySelectorAll('[data-file]')) {
    if (!panel.querySelector('input:checked')) continue;
    const copy = {};
    for (const item of panel.querySelectorAll('[data-copy]')) {
      copy[item.dataset.copy] = item.dataset.copy === 'tags'
        ? item.value.split(',').map(tag => tag.trim()).filter(Boolean) : item.value;
    }
    entries.push({ ...panel.dataset, copy });
  }
  if (!entries.length) throw new Error('Select at least one platform for a clip.');
  const { ids } = await api('/batch/' + encodeURIComponent(batch) + '/queue', 'POST', { entries });
  for (const panel of $('clips').querySelectorAll('[data-file]')) {
    const option = panel.querySelector('input:checked');
    if (option) {
      option.checked = false;
      option.disabled = true;
    }
  }
  notice(ids.length + (ids.length === 1 ? ' post queued.' : ' posts queued.'));
  await refreshQueue();
});

async function refreshQueue() {
  const items = await api('/queue');
  const signature = JSON.stringify([settings.schedule, settings.accounts, items]);
  if (signature === queueSignature) return;
  queueSignature = signature;
  const formatter = new Intl.DateTimeFormat(undefined, {
    dateStyle: 'medium', timeStyle: 'short', timeZone: settings.schedule.timezone,
  });
  const rows = items.map(item => {
    let status = item.status;
    if (['queued', 'preparing', 'retry'].includes(status)) {
      if (!settings.accounts[item.platform]) status += ' · disconnected';
      else if (settings.accounts[item.platform].id !== item.account) status += ' · waiting for original account';
      else if (!settings.schedule.active.includes(item.platform)) status += ' · paused';
    }
    const retry = item.status === 'failed' ? button('Retry', async () => {
      await api('/queue/' + item.id + '/retry', 'POST');
      await refreshQueue();
    }) : null;
    return row(platforms[item.platform] + ' · ' + status, formatter.format(item.slot * 1000)
      + (item.error ? ' · ' + item.error : ''), retry);
  });
  $('queue').replaceChildren(...(rows.length ? rows : [node('p', 'No posts queued yet.')]));
}

const config = savedConfig();
if (config) {
  $('firebase-key').value = config.apiKey;
  $('firebase-app').value = config.appId;
  run(null, () => initialize(config));
}
