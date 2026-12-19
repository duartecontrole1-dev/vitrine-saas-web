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
    # CRM/Ficha: 12 do pipeline, sem Lie/Maria Gourmet, travas de contato
    names={l["name"] for l in state["leads"]}
    assert names=={"ADM Sport Academia","Andressa Regia Bronze","Docce Virtude","Sapore de Itália","Maria Tereza Calçados","Boutique Encantada","Eduardo Motos","Pinguim Açaí","JW iPhones","Cleilson Móveis","Amo Pet","MS Calçados"}, names
    by={l["name"]:l for l in state["leads"]}
    assert by["Boutique Encantada"]["whatsapp"]=="" and "2026-12-18" in by["Boutique Encantada"]["notes"]
    assert by["Pinguim Açaí"]["whatsapp"]==""
    assert all(by[n]["status"]=="demo_pronto" for n in ("Cleilson Móveis","Amo Pet","MS Calçados"))
    def expect409(path,data):
        try: call(path,data)
        except Exception as e:
            assert "409" in str(e), e; return
        raise AssertionError(f"esperava 409 em {path}")
    expect409(f"/api/leads/{by['Cleilson Móveis']['id']}/whatsapp-sent",{})  # aguardando aprovação
    call(f"/api/leads/{by['ADM Sport Academia']['id']}/update",{"next_touch":"2999-01-01"})
    expect409(f"/api/leads/{by['ADM Sport Academia']['id']}/whatsapp-sent",{})  # toque já feito, não repetir
    expect409("/api/leads",{"name":"Pizzaria Maria Gourmet","niche":"pizzaria","city":"São Luís/MA"})
    expect409("/api/leads",{"name":"ADM Sport Academia","niche":"academia","city":"Maranguape/CE"})
    lie=call("/api/leads",{"name":"Lie Espaço de Beleza","niche":"salão/beleza","city":"Maranguape/CE","whatsapp":"5585987797042"})
    state=call("/api/state"); lie2=[l for l in state["leads"] if l["id"]==lie["id"]][0]
    assert lie2["whatsapp"]=="" and "outra pessoa" in lie2["notes"], lie2
    lead=call("/api/leads",{"name":"Loja Teste Moda","niche":"moda","city":"Maranguape/CE","whatsapp":"5585999999999"})
    lid=lead["id"]
    # job comum antigo não pode passar na frente da busca de leads
    slow=call("/api/jobs",{"type":"enrich_lead","lead_id":lid,"payload":{"auto":True}})
    t0=time.perf_counter(); job=call("/api/jobs",{"type":"lead_search","payload":{"niche":"moda","city":"Maranguape/CE","radius":"20 km","filter":"sem_site","quantity":10}}); search_ms=(time.perf_counter()-t0)*1000
    assert search_ms<500, search_ms
    assert job["cached_leads"], job  # loja real já salva volta na hora
    dup=call("/api/jobs",{"type":"lead_search","payload":{"niche":"moda","city":"Maranguape/CE","radius":"20 km","filter":"sem_site","quantity":10}})
    assert dup["id"]==job["id"] and dup["deduplicated"]
    nxt=call("/api/worker/next",headers={"Authorization":"Bearer worker-teste"})
    assert nxt["job"]["id"]==job["id"] and nxt["job"]["stage"]=="buscando"
    prog=call("/api/worker/progress",{"id":job["id"],"stage":"conferindo_contato","progress":72,"partial_leads":[{"name":"Parcial Worker Teste","niche":"moda","city":"Maranguape/CE","whatsapp":"5585977777777","source":"teste"}]},
        headers={"Authorization":"Bearer worker-teste"})
    assert prog["partial_leads"] and prog["stage"]=="conferindo_contato"
    poll=call("/api/poll?since=0"); assert any(j["id"]==job["id"] and j["progress"]==72 for j in poll["jobs"])
    done=call("/api/worker/complete",{"id":job["id"],"status":"done","result":{"leads":[{"name":"Boutique Worker Teste","niche":"moda","city":"Maranguape/CE","whatsapp":"5585988888888","source":"teste"}]}},
        headers={"Authorization":"Bearer worker-teste"})
    assert done["ok"]
    again=call("/api/jobs",{"type":"lead_search","payload":{"niche":"moda","city":"Maranguape/CE","radius":"20 km","filter":"sem_site","quantity":10}})
    assert again["cached_leads"] and again["cache_source"]=="cache da busca", again
    # limpa fila para os próximos asserts pegarem o job certo
    while True:
        n=call("/api/worker/next",headers={"Authorization":"Bearer worker-teste"})
        if not n["job"]: break
        call("/api/worker/complete",{"id":n["job"]["id"],"status":"done","result":{}},headers={"Authorization":"Bearer worker-teste"})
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
    call(f"/api/leads/{lid}/update",{"status":"aprovada_para_abordar"})  # sim do Kaleb antes de abordar
    # WhatsApp: link do worker nasce NÃO aprovado; colar plano B também não aprova
    expect409(f"/api/leads/{lid}/whatsapp-sent",{"mode":"demo"})
    pid=chosen["project_id"]
    try:
        call(f"/api/projects/{pid}/preview",{"preview_url":"https://example.com/demo"}); raise AssertionError("plano B fora do Base44 deveria falhar")
    except Exception as e: assert "400" in str(e), e
    assert call(f"/api/projects/{pid}/preview",{"preview_url":"https://loja-teste.base44.app"})["approved_for_share"] is False
    expect409(f"/api/leads/{lid}/whatsapp-sent",{"mode":"demo"})
    assert call(f"/api/projects/{pid}/approve-share",{"approved":True})["approved_for_share"] is True
    sent=call(f"/api/leads/{lid}/whatsapp-sent",{"mode":"demo"}); assert sent["next_touch"] and sent["confirmed_by_store"] is False
    state=call("/api/state"); lead2=[l for l in state["leads"] if l["id"]==lid][0]
    assert lead2["status"]=="demo_enviado" and lead2["next_touch"]==sent["next_touch"]
    assert any("sem confirmação de envio/leitura pela loja" in h["text"] for h in state["history"] if h["lead_id"]==lid)
    # permissão sem link: DDD sem 55 normaliza; número inválido não marca nada
    lead3=call("/api/leads",{"name":"Loja Permissão","niche":"moda","city":"Maranguape/CE","whatsapp":"(85) 98888-7777"})
    perm=call(f"/api/leads/{lead3['id']}/whatsapp-sent",{"mode":"permissao"})
    assert perm["status"]=="abordada" and perm["whatsapp"]=="5585988887777" and perm["preview_url"]=="", perm
    lead4=call("/api/leads",{"name":"Loja Número Ruim","niche":"moda","city":"Maranguape/CE","whatsapp":"123"})
    expect409(f"/api/leads/{lead4['id']}/whatsapp-sent",{"mode":"permissao"})
    state=call("/api/state"); assert [l for l in state["leads"] if l["id"]==lead4["id"]][0]["status"]=="nova"
    html=(ROOT/"static/index.html").read_text(); msg_fn=html.split("function whatsappMessage")[1].split("function detail")[0]
    assert "encodeURIComponent(msg)" in html and "approvedLink" in html and "normalizeWhatsApp" in html
    assert "R$" not in msg_fn and "Kaleb" not in msg_fn and "sem compromisso e sem custo" in msg_fn
    # --- auditoria referências: fixas, teto 5, anti-inventada, retry, destrave, escolher ---
    def drain():
        while True:
            n=call("/api/worker/next",headers={"Authorization":"Bearer worker-teste"})
            if not n["job"]: break
            call("/api/worker/complete",{"id":n["job"]["id"],"status":"done","result":{}},headers={"Authorization":"Bearer worker-teste"})
    drain()
    state=call("/api/state"); by_name={l["name"]:l for l in state["leads"]}
    assert any(r["url"]=="https://bom-trigo-delivery.base44.app" for r in state["refs"] if r["lead_id"]==by_name["Sapore de Itália"]["id"])
    assert any(r["url"]=="https://acaidoedu.base44.app" for r in state["refs"] if r["lead_id"]==by_name["Pinguim Açaí"]["id"]), "açaí sem referência fixa Açaí do Edu"
    pizza=call("/api/leads",{"name":"Pizzaria Ref Teste","niche":"pizzaria","city":"Maracanaú/CE"})
    rj=call("/api/jobs",{"type":"find_references","lead_id":pizza["id"],"payload":{"niche":"pizzaria"}})
    dup_rj=call("/api/jobs",{"type":"find_references","lead_id":pizza["id"],"payload":{"niche":"pizzaria"}})
    assert dup_rj["id"]==rj["id"] and dup_rj["deduplicated"], dup_rj
    nxt=call("/api/worker/next",headers={"Authorization":"Bearer worker-teste"})
    assert nxt["job"]["id"]==rj["id"] and nxt["job"]["payload"]["max_references"]==5
    assert nxt["job"]["payload"]["fixed_reference"]["url"]=="https://bom-trigo-delivery.base44.app"
    assert "Nunca inventar" in nxt["job"]["payload"]["instruction"]
    refs_in=[{"title":"","url":"","notes":""},{"title":"Sem Https","url":"http://ref0.example.com","notes":"motivo"},
             {"title":"Ref Um","url":"https://ref1.example.com","niche":"pizzaria","notes":"hero e cardápio claros"},
             {"title":"Ref Um Repetida","url":"https://ref1.example.com/","niche":"pizzaria","notes":"duplicada"}]+[
             {"title":f"Ref {i}","url":f"https://ref{i}.example.com","niche":"pizzaria","notes":"estrutura boa para delivery"} for i in range(2,8)]
    done_refs=call("/api/worker/complete",{"id":rj["id"],"status":"done","result":{"references":refs_in}},headers={"Authorization":"Bearer worker-teste"})
    assert done_refs["inserted_references"]==4 and done_refs["skipped_references"]==6, done_refs
    state=call("/api/state"); pizza_refs=[r for r in state["refs"] if r["lead_id"]==pizza["id"]]
    assert len(pizza_refs)==5 and "Bom Trigo" in pizza_refs[0]["title"], pizza_refs
    assert all(r["title"] and r["url"].startswith("https://") and r["notes"] for r in pizza_refs)
    full=call("/api/jobs",{"type":"find_references","lead_id":pizza["id"],"payload":{}})
    assert full.get("references_full") is True, full
    chosen2=call(f"/api/refs/{pizza_refs[1]['id']}/choose",{"style":"clean","pages":["inicial","catálogo"]})
    chosen_dup=call(f"/api/refs/{pizza_refs[1]['id']}/choose",{"style":"clean","pages":["inicial","catálogo"]})
    assert chosen_dup["deduplicated"] and chosen_dup["project_id"]==chosen2["project_id"]
    nxt=call("/api/worker/next",headers={"Authorization":"Bearer worker-teste"})
    assert nxt["job"]["type"]=="create_site" and nxt["job"]["payload"]["style"]=="clean"
    assert nxt["job"]["payload"]["pages"]==["inicial","catálogo"]
    instr=nxt["job"]["payload"]["instruction"]
    assert "ficha curta" in instr and "Proibido copiar" in instr and "Consultar valor" in instr and "design system" in instr
    call("/api/worker/complete",{"id":nxt["job"]["id"],"status":"done","result":{"project_id":chosen2["project_id"],"preview_url":"https://pizzaria-ref-teste.base44.app"}},headers={"Authorization":"Bearer worker-teste"})
    for bad in ({"style":"inventado","pages":["inicial"]},{"style":"clean","pages":["página-x"]}):
        try:
            call(f"/api/refs/{pizza_refs[1]['id']}/choose",bad); raise AssertionError(f"choose inválido aceito: {bad}")
        except Exception as e: assert "400" in str(e), e
    moda2=call("/api/leads",{"name":"Moda Sem Ref Teste","niche":"moda","city":"Maranguape/CE"})
    rj2=call("/api/jobs",{"type":"find_references","lead_id":moda2["id"],"payload":{}})
    nxt=call("/api/worker/next",headers={"Authorization":"Bearer worker-teste"}); assert nxt["job"]["id"]==rj2["id"]
    bad_done=call("/api/worker/complete",{"id":rj2["id"],"status":"done","result":{"references":[{"title":"Referência","url":"","notes":""}]}},headers={"Authorization":"Bearer worker-teste"})
    assert bad_done["status"]=="error" and bad_done["inserted_references"]==0, bad_done
    state=call("/api/state"); job2=[j for j in state["jobs"] if j["id"]==rj2["id"]][0]
    assert job2["status"]=="error" and "Nada foi inventado" in job2["error"], job2
    assert not [r for r in state["refs"] if r["lead_id"]==moda2["id"]]
    retry=call("/api/jobs",{"type":"find_references","lead_id":moda2["id"],"payload":{}})
    assert retry["id"]!=rj2["id"] and retry["status"]=="pending", retry
    nxt=call("/api/worker/next",headers={"Authorization":"Bearer worker-teste"}); assert nxt["job"]["id"]==retry["id"]
    call("/api/worker/complete",{"id":retry["id"],"status":"done","result":{"references":[{"title":"Moda Real Teste","url":"https://moda-real.example.com","niche":"moda","notes":"catálogo limpo"}]}},headers={"Authorization":"Bearer worker-teste"})
    rj3=call("/api/jobs",{"type":"find_references","lead_id":moda2["id"],"payload":{}})
    nxt=call("/api/worker/next",headers={"Authorization":"Bearer worker-teste"}); assert nxt["job"]["id"]==rj3["id"]
    import sqlite3 as _sq
    _c=_sq.connect(env["DATABASE_PATH"]); _c.execute("UPDATE jobs SET updated_at=0 WHERE id=?",(rj3["id"],)); _c.commit(); _c.close()
    state=call("/api/state"); job3=[j for j in state["jobs"] if j["id"]==rj3["id"]][0]
    assert job3["status"]=="error" and "destravado" in job3["error"], job3
    retry2=call("/api/jobs",{"type":"find_references","lead_id":moda2["id"],"payload":{}})
    assert retry2["id"]!=rj3["id"] and retry2["status"]=="pending", retry2
    drain()
    html_refs=(ROOT/"static/index.html").read_text()
    for trecho in ("refCards","Tentar de novo","Escolher esta e criar","fixa aprovada","Por que esta","retryRefs","openRef"):
        assert trecho in html_refs, trecho
    # --- auditoria velocidade leads: heartbeat, supersede auto, cache mescla/fatia, fonte, ETag ---
    poll=call("/api/poll?since=0"); assert poll["worker_last_seen"]>0, poll
    auto_a=call("/api/jobs",{"type":"lead_search","payload":{"niche":"pizzaria","city":"Fortaleza/CE","radius":"20 km","filter":"sem_site","quantity":10,"auto":True}})
    auto_b=call("/api/jobs",{"type":"lead_search","payload":{"niche":"moda","city":"Fortaleza/CE","radius":"20 km","filter":"sem_site","quantity":10,"auto":True}})
    state=call("/api/state"); ja=[j for j in state["jobs"] if j["id"]==auto_a["id"]][0]
    assert ja["status"]=="error" and ja["stage"]=="substituida", ja
    drain()
    hit1=call("/api/jobs",{"type":"lead_search","payload":{"niche":"moda","city":"Maranguape/CE","radius":"20 km","filter":"sem_site","quantity":1}})
    assert len(hit1["cached_leads"])==1, hit1
    hit10=call("/api/jobs",{"type":"lead_search","payload":{"niche":"moda","city":"Maranguape/CE","radius":"20 km","filter":"sem_site","quantity":10}})
    nomes={l["name"] for l in hit10["cached_leads"]}
    assert {"Parcial Worker Teste","Boutique Worker Teste"}<=nomes, nomes  # parcial não some do cache no final
    drain()
    semfonte=call("/api/jobs",{"type":"lead_search","payload":{"niche":"pet shop","city":"Caucaia/CE","radius":"10 km","filter":"sem_site","quantity":5}})
    nxt=call("/api/worker/next",headers={"Authorization":"Bearer worker-teste"}); assert nxt["job"]["id"]==semfonte["id"]
    call("/api/worker/complete",{"id":semfonte["id"],"status":"done","result":{"leads":[{"name":"Pet Sem Fonte Teste","niche":"pet shop","city":"Caucaia/CE"}]}},headers={"Authorization":"Bearer worker-teste"})
    state=call("/api/state"); pet=[l for l in state["leads"] if l["name"]=="Pet Sem Fonte Teste"][0]
    assert pet["source"].startswith("fonte não informada"), pet
    with opener.open(base+"/",timeout=10) as r: etag=r.headers.get("ETag"); assert etag
    try:
        opener.open(urllib.request.Request(base+"/",headers={"If-None-Match":etag}),timeout=10); raise AssertionError("ETag deveria dar 304")
    except urllib.error.HTTPError as e: assert e.code==304, e.code
    print(f"PASS login, seed 12, cache instantâneo, dedupe, prioridade, progresso parcial, poll rápido, referências fixas/teto5/retry/destrave, WhatsApp +3 dias; criar busca {search_ms:.1f}ms")
finally:
    proc.terminate(); proc.wait(timeout=5)
