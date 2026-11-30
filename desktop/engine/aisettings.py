"""Local AI-key settings page + API. Only reachable from this PC (see guard.py)."""
from fastapi import HTTPException
from fastapi.responses import HTMLResponse
import llm

PAGE = """<!doctype html><html lang=en><head><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1">
<title>AutoClip - AI key</title><link rel="stylesheet" href="/assets/style.css?v=20261120-vision1">
<link rel="stylesheet" href="/assets/ovd.css?v=3"><script src="/assets/theme.js"></script></head><body><main class="utility"><section class="panel">
<h1>Your AI key</h1><p>Used only to pick the best moments and write hooks. It is stored on this PC and sent only to the provider you choose. Without a key, clips are picked by loudness and motion.</p>
<label>Provider<select id=p></select></label><label>API key<input id=k type=password autocomplete=off placeholder="paste your key"></label>
<label>Model (optional)<input id=md placeholder="leave empty for the default"></label>
<div class="controls"><button class=primary id=s>Save &amp; test</button><button class=sec id=c>Remove key</button></div><p id=m></p><p><a href="/">&larr; Back to AutoClip</a></p></section></main>
<script>
const $=i=>document.getElementById(i),msg=(t,c)=>{$('m').className=c;$('m').textContent=t};
async function load(){const r=await (await fetch('/api/ai')).json();$('p').innerHTML=Object.entries(r.providers).map(([k,v])=>`<option value=${k}>${v}</option>`).join('');
 if(r.provider)$('p').value=r.provider;msg(r.configured?'Key saved ('+r.provider+', '+r.model+')':'No key saved yet',r.configured?'ok':'')}
$('s').onclick=async()=>{msg('Testing...','');const r=await fetch('/api/ai',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({provider:$('p').value,key:$('k').value,model:$('md').value})});
 const j=await r.json();if(r.ok){$('k').value='';msg('Saved and working ('+j.model+')','ok')}else msg(j.detail||'Failed','er')};
$('c').onclick=async()=>{await fetch('/api/ai',{method:'DELETE'});msg('Key removed','');load()};load();
</script></body></html>"""


def attach(app):
    @app.get('/ai-key')
    def page():
        return HTMLResponse(PAGE)

    @app.get('/api/ai')
    def status():
        return llm.public()

    @app.post('/api/ai')
    def save(b: dict):
        try:
            llm.save(b.get('provider'), b.get('key'), b.get('model', ''))
        except ValueError as e:
            raise HTTPException(400, str(e))
        try:
            llm.complete('Reply with the JSON {"ok":true}', 40, 0)
        except Exception as e:  # noqa: BLE001
            llm.clear()
            raise HTTPException(400, 'That key did not work: ' + str(e)[:120])
        return llm.public()

    @app.delete('/api/ai')
    def remove():
        llm.clear()
        return llm.public()
