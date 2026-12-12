const out = document.querySelector('#out');
const box = document.querySelector('#case');
document.querySelector('#sample').addEventListener('click', async () => {
  const response = await fetch('/sample-case');
  box.value = JSON.stringify(await response.json(), null, 2);
});
document.querySelector('#agent-run').addEventListener('click', async () => {
  out.textContent = '运行中…';
  const response = await fetch('/agent/reports', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: box.value});
  const data = await response.json();
  out.textContent = JSON.stringify(data, null, 2);
});
