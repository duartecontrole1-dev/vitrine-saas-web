import json, os, subprocess, sys, time, urllib.request, http.cookiejar
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
env={**os.environ,"PORT":"8767","OWNER_PASSWORD":"teste123","SESSION_SECRET":"segredo-teste","WORKER_TOKEN":"worker-teste","DATABASE_PATH":"/tmp/vitrine-saas-test.sqlite3"}
for suffix in ["","-wal","-shm"]:
    try: Path(env["DATABASE_PATH"]+suffix).unlink()
    except FileNotFoundError: pass
proc=subprocess.Popen([sys.executable,"server.py"],cwd=ROOT,env=env,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True)
base="http://127.0.0.1:8767"; jar=http.cookiejar.CookieJar(); opener=urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
def call(path,data=None,headers=None):
    req=urllib.request.Request(base+path,data=json.dumps(data).encode() if data is not None else None,
        headers={"Content-Type":"application/json",**(headers or {})},method="POST" if data is not None else "GET")
    with opener.open(req,timeout=10) as r: return json.loads(r.read() or b"{}")
try:
    for _ in range(50):
        try:
            if call("/health")["ok"]: break
        except Exception: time.sleep(.1)
    assert call("/api/login",{"password":"teste123"})["ok"]
    state=call("/api/state"); assert len(state["leads"])==12, state["leads"]
    lead=call("/api/leads",{"name":"Loja Teste Moda","niche":"moda","city":"Maranguape/CE","whatsapp":"5585999999999"})
    lid=lead["id"]
    job=call("/api/jobs",{"type":"lead_search","payload":{"niche":"moda","city":"Maranguape/CE","filter":"sem_site"}})
    nxt=call("/api/worker/next",headers={"Authorization":"Bearer worker-teste"})
    assert nxt["job"]["id"]==job["id"]
    done=call("/api/worker/complete",{"id":job["id"],"status":"done","result":{"leads":[{"name":"Boutique Worker Teste","niche":"moda","city":"Maranguape/CE","whatsapp":"5585988888888","source":"teste"}]}},
        headers={"Authorization":"Bearer worker-teste"})
    assert done["ok"]
    refjob=call("/api/jobs",{"type":"find_references","lead_id":lid,"payload":{"niche":"moda"}})
    nxt=call("/api/worker/next",headers={"Authorization":"Bearer worker-teste"})
    call("/api/worker/complete",{"id":refjob["id"],"status":"done","result":{"references":[{"title":"Referência Moda Teste","url":"https://example.com","niche":"moda","notes":"teste"}]}},
        headers={"Authorization":"Bearer worker-teste"})
    state=call("/api/state"); ref=[r for r in state["refs"] if r["lead_id"]==lid][0]
    chosen=call(f"/api/refs/{ref['id']}/choose",{"style":"luxuoso","pages":["inicial","catálogo","checkout"]})
    nxt=call("/api/worker/next",headers={"Authorization":"Bearer worker-teste"})
    assert nxt["job"]["type"]=="create_site"
    assert nxt["job"]["payload"]["style"]=="luxuoso"
    assert nxt["job"]["payload"]["pages"]==["inicial","catálogo","checkout"]
    call("/api/worker/complete",{"id":nxt["job"]["id"],"status":"done","result":{"project_id":chosen["project_id"],"preview_url":"https://loja-teste.base44.app","html":"<html>demo</html>"}},
        headers={"Authorization":"Bearer worker-teste"})
    sent=call(f"/api/leads/{lid}/whatsapp-sent",{}); assert sent["next_touch"]
    state=call("/api/state"); lead2=[l for l in state["leads"] if l["id"]==lid][0]
    assert lead2["status"]=="demo_enviado" and lead2["next_touch"]==sent["next_touch"]
    print("PASS login, seed 12, CRM CRUD, jobs leads/referências/site, worker fake, WhatsApp +3 dias")
finally:
    proc.terminate(); proc.wait(timeout=5)
