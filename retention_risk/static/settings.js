const out = document.querySelector('#out');
async function call(method, url, body) {
  const response = await fetch(url, {method, headers: {'Content-Type': 'application/json'}, body: body ? JSON.stringify(body) : undefined});
  out.textContent = JSON.stringify(await response.json(), null, 2);
}
document.querySelector('#save').addEventListener('click', () => call('POST', '/api/settings', {
  base_url: document.querySelector('#base').value,
  model: document.querySelector('#model').value,
  api_key: document.querySelector('#key').value || null,
}));
document.querySelector('#probe').addEventListener('click', () => call('POST', '/api/settings/probe', {}));
document.querySelector('#clear').addEventListener('click', () => call('POST', '/api/settings/clear', {}));
