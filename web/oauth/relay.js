(() => {
  const params = new URLSearchParams(location.search);
  const state = params.get('state');
  const provider = document.currentScript.dataset.provider;
  if (!state || !['google', 'meta'].includes(provider)) return;
  const target = new URL(`http://127.0.0.1:8770/admin/oauth/${provider}/callback`);
  target.searchParams.set('state', state);
  if (params.has('code')) target.searchParams.set('code', params.get('code'));
  location.replace(target.href);
})();
