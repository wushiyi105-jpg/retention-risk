const out = document.querySelector('#out');
function caseBody() { return JSON.parse(document.querySelector('#case').value); }
async function send(url, body) {
  const response = await fetch(url, {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)});
  const data = await response.json();
  out.textContent = JSON.stringify(data, null, 2);
}
document.querySelector('#draft').addEventListener('click', () => send('/intake', caseBody()));
document.querySelector('#run').addEventListener('click', () => send('/reports', caseBody()));
