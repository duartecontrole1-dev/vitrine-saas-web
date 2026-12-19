#!/usr/bin/env python3
"""Vitrine SaaS hospedável — Python stdlib + SQLite, pronto para Render free."""
import hashlib, hmac, html, json, os, secrets, sqlite3, time, unicodedata
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from http.cookies import SimpleCookie
from pathlib import Path
from urllib.parse import urlparse, parse_qs, quote

ROOT = Path(__file__).resolve().parent
DB_PATH = Path(os.environ.get("DATABASE_PATH", ROOT / "data.sqlite3"))
OWNER_PASSWORD = os.environ.get("OWNER_PASSWORD", "")
SESSION_SECRET = os.environ.get("SESSION_SECRET", "")
WORKER_TOKEN = os.environ.get("WORKER_TOKEN", "")
PORT = int(os.environ.get("PORT", "8000"))

SEED = [
 ("ADM Sport Academia","academia","Maranguape/CE","@adm_sport_academia","5585988584432","demo_enviado","Disse sim, recebeu link e prints; toque leve em 2026-12-19.","2026-12-22"),
 ("Andressa Regia Bronze","beleza","Maranguape/CE","@andressaregia_spa_e_bronze","5585988595626","demo_enviado","Disse sim no WhatsApp e perguntou se fica arquivado em aplicativo.","2026-12-20"),
 ("Docce Virtude","moda","Maracanaú/CE","@doccevirtude","5585920009650","demo_enviado","Respondeu pode sim, visualizou o demo.","2026-12-20"),
 ("Sapore de Itália","pizzaria","Aracaju/SE","@pizzasaporeaju","5579998741406","demo_enviado","Sim por áudio; demo Base44 visualizado. Não cobrar no pico.","2026-12-20"),
 ("Maria Tereza Calçados","calçados","Maranguape/CE","@mariaterezacalcadoss","5585986571521","abordada","Instagram e WhatsApp sem resposta.","2026-12-20"),
 ("Boutique Encantada","moda","Fortaleza/CE","@boutiqueencantadafortaleza","","abordada","Toque leve único enviado em 2026-12-18; não repetir.","2026-12-22"),
 ("Eduardo Motos","motos","Maranguape/CE","@eduardo_motosofficial","5585992199070","abordada","Direct e WhatsApp sem resposta.","2026-12-20"),
 ("Pinguim Açaí","açaí","Maracanaú/CE","@pinguim.acai","","abordada","Abordado sem preço/link; avisar Kaleb antes de mandar modelo.","2026-12-20"),
 ("JW iPhones","celular","Fortaleza/CE","@jwiph0nes_","5585992106154","abordada","WhatsApp enviado por Kaleb em 2026-12-18.","2026-12-21"),
 ("Cleilson Móveis","móveis","Maracanaú/CE","@lojacleilsonmoveis","5585988872230","demo_pronto","Demo pronto, aguardando aprovação para abordar.",""),
 ("Amo Pet","pet shop","Maranguape/CE","@amopetmaranguape","5585981275638","demo_pronto","Demo pronto, aguardando aprovação para abordar.",""),
 ("MS Calçados","calçados","Maracanaú/CE","@uusemscalcados","5585985861272","demo_pronto","Demo pronto, aguardando aprovação para abordar.",""),
]

def db():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(DB_PATH, timeout=5); c.row_factory = sqlite3.Row
    c.execute("PRAGMA synchronous=NORMAL"); c.execute("PRAGMA temp_store=MEMORY")
    return c

def norm(v):
    v=unicodedata.normalize("NFKD",str(v or "").strip().lower())
    return "".join(ch for ch in v if not unicodedata.combining(ch))

def search_key(payload):
    return "|".join(norm(payload.get(k,"")) for k in ("niche","city","radius","filter"))

def public_lead(r):
    d=dict(r); return {k:d.get(k,"") for k in ("id","name","niche","city","instagram","whatsapp","address","hours","rating","website","status","notes","source","created_at","updated_at")}

def cached_search(c,payload):
    key=search_key(payload)
    row=c.execute("SELECT * FROM search_cache WHERE cache_key=?",(key,)).fetchone()
    if row:
        try: leads=json.loads(row["leads"] or "[]")
        except Exception: leads=[]
        if leads: return {"key":key,"leads":leads,"cached_at":row["updated_at"],"source":"cache da busca"}
    # Resultado real já salvo no CRM entra na hora, sem inventar loja.
    niche,city=norm(payload.get("niche")),norm(payload.get("city"))
    found=[]
    for r in c.execute("SELECT * FROM leads ORDER BY updated_at DESC LIMIT 200"):
        if niche and niche not in norm(r["niche"]) and norm(r["niche"]) not in niche: continue
        if city and city not in ("brasil todo",) and norm(r["city"]) != city: continue
        found.append(public_lead(r))
        if len(found)>=int(payload.get("quantity") or 10): break
    return {"key":key,"leads":found,"cached_at":now() if found else 0,"source":"já salvo no CRM" if found else ""}

def save_search_cache(c,payload,leads):
    if not leads: return
    c.execute("""INSERT INTO search_cache(cache_key,payload,leads,updated_at) VALUES(?,?,?,?)
      ON CONFLICT(cache_key) DO UPDATE SET payload=excluded.payload,leads=excluded.leads,updated_at=excluded.updated_at""",
      (search_key(payload),json.dumps(payload,ensure_ascii=False),json.dumps(leads[:30],ensure_ascii=False),now()))

def insert_found_lead(c,item,payload):
    name=str(item.get("name","")).strip()
    if not name: return None
    ig=norm(item.get("instagram")); wa=''.join(ch for ch in str(item.get("whatsapp","")) if ch.isdigit())
    for r in c.execute("SELECT * FROM leads WHERE lower(name)=lower(?) OR (?<>'' AND lower(instagram)=?) LIMIT 20",(name,ig,ig)):
        rwa=''.join(ch for ch in str(r["whatsapp"] or "") if ch.isdigit())
        if norm(r["name"])==norm(name) or (ig and norm(r["instagram"])==ig) or (wa and rwa==wa):
            return public_lead(r)
    cur=c.execute("""INSERT INTO leads(name,niche,city,instagram,whatsapp,address,hours,rating,products,colors,website,status,notes,source,created_at,updated_at)
      VALUES(?,?,?,?,?,?,?,?,?,?,?,'nova',?,?,?,?)""",
      (name,item.get("niche",payload.get("niche","")),item.get("city",payload.get("city","")),item.get("instagram",""),item.get("whatsapp",""),
       item.get("address",""),item.get("hours",""),item.get("rating",""),item.get("products",""),item.get("colors",""),
       item.get("website",""),item.get("notes",""),item.get("source","worker Muse"),now(),now()))
    c.execute("INSERT INTO history(lead_id,text,created_at) VALUES(?,?,?)",(cur.lastrowid,"Encontrada pelo agente de leads. Conferir WhatsApp antes de enviar.",now()))
    return public_lead(c.execute("SELECT * FROM leads WHERE id=?",(cur.lastrowid,)).fetchone())

def init():
    with db() as c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS leads(id INTEGER PRIMARY KEY, name TEXT, niche TEXT, city TEXT, instagram TEXT,
          whatsapp TEXT, address TEXT DEFAULT '', hours TEXT DEFAULT '', rating TEXT DEFAULT '', products TEXT DEFAULT '',
          colors TEXT DEFAULT '', website TEXT DEFAULT '', status TEXT DEFAULT 'nova', notes TEXT DEFAULT '',
          next_touch TEXT DEFAULT '', source TEXT DEFAULT 'manual', created_at INTEGER, updated_at INTEGER);
        CREATE TABLE IF NOT EXISTS history(id INTEGER PRIMARY KEY, lead_id INTEGER, text TEXT, created_at INTEGER);
        CREATE TABLE IF NOT EXISTS jobs(id INTEGER PRIMARY KEY, type TEXT, lead_id INTEGER, payload TEXT, status TEXT DEFAULT 'pending',
          result TEXT DEFAULT '', error TEXT DEFAULT '', created_at INTEGER, updated_at INTEGER);
        CREATE TABLE IF NOT EXISTS refs(id INTEGER PRIMARY KEY, lead_id INTEGER, title TEXT, url TEXT, niche TEXT, notes TEXT DEFAULT '', created_at INTEGER);
        CREATE TABLE IF NOT EXISTS projects(id INTEGER PRIMARY KEY, lead_id INTEGER, reference_id INTEGER, status TEXT DEFAULT 'criando',
          preview_url TEXT DEFAULT '', html TEXT DEFAULT '', created_at INTEGER, updated_at INTEGER);
        CREATE TABLE IF NOT EXISTS search_cache(cache_key TEXT PRIMARY KEY, payload TEXT, leads TEXT, updated_at INTEGER);
        """)
        cols={r[1] for r in c.execute("PRAGMA table_info(jobs)")}
        for col,ddl in [("priority","INTEGER DEFAULT 0"),("stage","TEXT DEFAULT 'na_fila'"),("progress","INTEGER DEFAULT 5"),("cache_key","TEXT DEFAULT ''")]:
            if col not in cols: c.execute(f"ALTER TABLE jobs ADD COLUMN {col} {ddl}")
        c.execute("CREATE INDEX IF NOT EXISTS idx_jobs_queue ON jobs(status,priority DESC,id)")
        c.execute("CREATE INDEX IF NOT EXISTS idx_leads_niche_city ON leads(niche,city,updated_at DESC)")
        c.execute("CREATE INDEX IF NOT EXISTS idx_history_lead ON history(lead_id,id DESC)")
        c.execute("PRAGMA journal_mode=WAL")
        if c.execute("SELECT COUNT(*) FROM leads").fetchone()[0] == 0:
            now = int(time.time())
            for name,niche,city,ig,wa,status,notes,touch in SEED:
                cur = c.execute("INSERT INTO leads(name,niche,city,instagram,whatsapp,status,notes,next_touch,source,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                    (name,niche,city,ig,wa,status,notes,touch,"pipeline Vitrine 2026-12-19",now,now))
                c.execute("INSERT INTO history(lead_id,text,created_at) VALUES(?,?,?)",(cur.lastrowid,"Importada do pipeline atual da Vitrine Digital.",now))
            # referência fixa pizzaria
            sapore = c.execute("SELECT id FROM leads WHERE name LIKE 'Sapore%'").fetchone()[0]
            c.execute("INSERT INTO refs(lead_id,title,url,niche,notes,created_at) VALUES(?,?,?,?,?,?)",
                (sapore,"Bom Trigo — referência pizzaria","https://bom-trigo-delivery.base44.app","pizzaria","Referência fixa aprovada pelo Kaleb: clonar estilo, nunca dados da loja.",now))

def sign(v): return hmac.new((SESSION_SECRET or "dev-only-change-me").encode(), v.encode(), hashlib.sha256).hexdigest()
def authed(handler):
    cookie = SimpleCookie(handler.headers.get("Cookie",""))
    if "vitrine_session" not in cookie: return False
    v = cookie["vitrine_session"].value
    try:
        exp, sig = v.split(".",1); return int(exp) > time.time() and hmac.compare_digest(sig, sign(exp))
    except Exception: return False

def rows(c,q,p=()): return [dict(r) for r in c.execute(q,p).fetchall()]
def now(): return int(time.time())

class H(BaseHTTPRequestHandler):
    def log_message(self,*a): pass
    def send_json(self,obj,code=200,headers=None):
        b=json.dumps(obj,ensure_ascii=False).encode(); self.send_response(code)
        self.send_header("Content-Type","application/json; charset=utf-8"); self.send_header("Content-Length",str(len(b)))
        self.send_header("X-Content-Type-Options","nosniff")
        for k,v in (headers or {}).items(): self.send_header(k,v)
        self.end_headers(); self.wfile.write(b)
    def body(self):
        n=int(self.headers.get("Content-Length") or 0)
        if n>2_000_000: raise ValueError("payload grande")
        raw=self.rfile.read(n) if n else b"{}"
        return json.loads(raw or b"{}")
    def require(self):
        if authed(self): return True
        self.send_json({"error":"login necessário"},401); return False
    def worker_ok(self):
        return bool(WORKER_TOKEN) and hmac.compare_digest(self.headers.get("Authorization",""), "Bearer "+WORKER_TOKEN)

    def do_GET(self):
        u=urlparse(self.path); p=u.path
        if p=="/health": return self.send_json({"ok":True,"app":"vitrine-saas-web","worker_configured":bool(WORKER_TOKEN)})
        if p in ("/","/index.html"):
            data=(ROOT/"static"/"index.html").read_bytes(); self.send_response(200)
            self.send_header("Content-Type","text/html; charset=utf-8"); self.send_header("Content-Length",str(len(data)))
            self.send_header("Content-Security-Policy","default-src 'self'; style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'; img-src 'self' data: https:")
            self.end_headers(); self.wfile.write(data); return
        if p=="/api/me": return self.send_json({"authenticated":authed(self),"password_configured":bool(OWNER_PASSWORD)})
        if p.startswith("/api/worker/"):
            if not self.worker_ok(): return self.send_json({"error":"worker token inválido ou não configurado"},401)
            if p=="/api/worker/next":
                with db() as c:
                    job=c.execute("SELECT * FROM jobs WHERE status='pending' ORDER BY priority DESC,id LIMIT 1").fetchone()
                    if not job: return self.send_json({"job":None})
                    c.execute("UPDATE jobs SET status='processing',stage='buscando',progress=25,updated_at=? WHERE id=?",(now(),job["id"]))
                    d=dict(job); d.update(status="processing",stage="buscando",progress=25); d["payload"]=json.loads(d["payload"] or "{}")
                    if d.get("lead_id"):
                        lead=c.execute("SELECT * FROM leads WHERE id=?",(d["lead_id"],)).fetchone()
                        d["lead"]=dict(lead) if lead else None
                    return self.send_json({"job":d})
        if not self.require(): return
        with db() as c:
            if p=="/api/poll":
                q=parse_qs(u.query); since=int((q.get("since") or [0])[0] or 0)
                jobs=rows(c,"SELECT id,type,lead_id,status,stage,progress,error,created_at,updated_at FROM jobs ORDER BY id DESC LIMIT 20")
                fresh=[public_lead(r) for r in c.execute("SELECT * FROM leads WHERE updated_at>=? ORDER BY updated_at DESC LIMIT 30",(since,))]
                return self.send_json({"server_time":now(),"jobs":jobs,"fresh_leads":fresh,
                    "counts":{"leads":c.execute("SELECT COUNT(*) FROM leads").fetchone()[0],
                              "active_jobs":sum(1 for j in jobs if j["status"] in ("pending","processing"))}})
            if p=="/api/state":
                return self.send_json({"server_time":now(),"leads":rows(c,"SELECT * FROM leads ORDER BY updated_at DESC"),
                    "jobs":rows(c,"SELECT id,type,lead_id,payload,status,stage,progress,error,created_at,updated_at FROM jobs ORDER BY id DESC LIMIT 50"),
                    "refs":rows(c,"SELECT * FROM refs ORDER BY id DESC"),
                    "projects":rows(c,"SELECT id,lead_id,reference_id,status,preview_url,created_at,updated_at,(html<>'') AS has_html FROM projects ORDER BY id DESC"),
                    "history":rows(c,"SELECT * FROM history ORDER BY id DESC LIMIT 100")})
            if p.startswith("/api/projects/") and p.endswith("/download"):
                pid=int(p.split("/")[3]); pr=c.execute("SELECT * FROM projects WHERE id=?",(pid,)).fetchone()
                if not pr or not pr["html"]: return self.send_json({"error":"HTML ainda não disponível"},404)
                b=pr["html"].encode(); self.send_response(200); self.send_header("Content-Type","text/html; charset=utf-8")
                self.send_header("Content-Disposition",f'attachment; filename="vitrine-demo-{pid}.html"'); self.send_header("Content-Length",str(len(b)))
                self.end_headers(); self.wfile.write(b); return
        return self.send_json({"error":"não encontrado"},404)

    def do_POST(self):
        p=urlparse(self.path).path
        try: data=self.body()
        except Exception as e: return self.send_json({"error":str(e)},400)
        if p=="/api/login":
            if not OWNER_PASSWORD: return self.send_json({"error":"OWNER_PASSWORD não configurada no servidor"},503)
            if not hmac.compare_digest(str(data.get("password","")),OWNER_PASSWORD): return self.send_json({"error":"senha incorreta"},401)
            exp=str(int(time.time())+60*60*24*7); val=f"{exp}.{sign(exp)}"
            secure="; Secure" if self.headers.get("X-Forwarded-Proto")=="https" else ""
            return self.send_json({"ok":True},headers={"Set-Cookie":f"vitrine_session={val}; Path=/; HttpOnly; SameSite=Strict; Max-Age=604800{secure}"})
        if p=="/api/logout":
            return self.send_json({"ok":True},headers={"Set-Cookie":"vitrine_session=; Path=/; HttpOnly; SameSite=Strict; Max-Age=0"})
        if p.startswith("/api/worker/"):
            if not self.worker_ok(): return self.send_json({"error":"worker token inválido ou não configurado"},401)
            if p=="/api/worker/complete": return self.worker_complete(data)
            if p=="/api/worker/progress": return self.worker_progress(data)
        if not self.require(): return
        with db() as c:
            if p=="/api/leads":
                fields=["name","niche","city","instagram","whatsapp","address","hours","rating","products","colors","website","status","notes","next_touch"]
                vals=[str(data.get(f,"")).strip() for f in fields]
                if not vals[0]: return self.send_json({"error":"nome obrigatório"},400)
                cur=c.execute(f"INSERT INTO leads({','.join(fields)},source,created_at,updated_at) VALUES({','.join('?'*len(fields))},?,?,?)",(*vals,"manual",now(),now()))
                c.execute("INSERT INTO history(lead_id,text,created_at) VALUES(?,?,?)",(cur.lastrowid,"Loja adicionada ao CRM.",now()))
                return self.send_json({"ok":True,"id":cur.lastrowid})
            if p.startswith("/api/leads/") and p.endswith("/update"):
                lid=int(p.split("/")[3]); allowed={"name","niche","city","instagram","whatsapp","address","hours","rating","products","colors","website","status","notes","next_touch"}
                sets={k:str(v).strip() for k,v in data.items() if k in allowed}
                if sets:
                    c.execute(f"UPDATE leads SET {','.join(k+'=?' for k in sets)},updated_at=? WHERE id=?",(*sets.values(),now(),lid))
                    c.execute("INSERT INTO history(lead_id,text,created_at) VALUES(?,?,?)",(lid,"Ficha atualizada: "+", ".join(sets),now()))
                return self.send_json({"ok":True})
            if p.startswith("/api/leads/") and p.endswith("/history"):
                lid=int(p.split("/")[3]); text=str(data.get("text","")).strip()
                if text: c.execute("INSERT INTO history(lead_id,text,created_at) VALUES(?,?,?)",(lid,text,now()))
                return self.send_json({"ok":True})
            if p=="/api/jobs":
                typ=str(data.get("type","")); lead_id=data.get("lead_id")
                if typ not in {"lead_search","enrich_lead","find_references","create_site"}: return self.send_json({"error":"tipo inválido"},400)
                payload=data.get("payload") or {}
                cache={"key":"","leads":[],"cached_at":0,"source":""}; priority=10
                if typ=="lead_search":
                    priority=100; cache=cached_search(c,payload)
                    active=c.execute("SELECT * FROM jobs WHERE type='lead_search' AND cache_key=? AND status IN ('pending','processing') ORDER BY id DESC LIMIT 1",(cache["key"],)).fetchone()
                    if active:
                        return self.send_json({"ok":True,"id":active["id"],"status":active["status"],"stage":active["stage"],"progress":active["progress"],
                            "created_at":active["created_at"],"deduplicated":True,"cached_leads":cache["leads"],"cache_source":cache["source"],"cached_at":cache["cached_at"]})
                cur=c.execute("INSERT INTO jobs(type,lead_id,payload,priority,stage,progress,cache_key,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?)",
                    (typ,lead_id,json.dumps(payload,ensure_ascii=False),priority,"na_fila",8,cache["key"],now(),now()))
                if typ=="find_references" and lead_id:
                    lead=c.execute("SELECT * FROM leads WHERE id=?",(lead_id,)).fetchone()
                    if lead and "pizza" in (lead["niche"] or "").lower():
                        exists=c.execute("SELECT id FROM refs WHERE lead_id=? AND title LIKE 'Bom Trigo%'",(lead_id,)).fetchone()
                        if not exists:
                            c.execute("INSERT INTO refs(lead_id,title,url,niche,notes,created_at) VALUES(?,?,?,?,?,?)",
                              (lead_id,"Bom Trigo — referência pizzaria","https://bom-trigo-delivery.base44.app","pizzaria","Referência fixa aprovada pelo Kaleb.",now()))
                if lead_id: c.execute("INSERT INTO history(lead_id,text,created_at) VALUES(?,?,?)",(lead_id,f"Job criado: {typ}. Aguardando worker Muse.",now()))
                return self.send_json({"ok":True,"id":cur.lastrowid,"status":"pending","stage":"na_fila","progress":8,"created_at":now(),
                    "cached_leads":cache["leads"],"cache_source":cache["source"],"cached_at":cache["cached_at"]})
            if p.startswith("/api/refs/") and p.endswith("/choose"):
                rid=int(p.split("/")[3]); ref=c.execute("SELECT * FROM refs WHERE id=?",(rid,)).fetchone()
                if not ref: return self.send_json({"error":"referência não encontrada"},404)
                cur=c.execute("INSERT INTO projects(lead_id,reference_id,created_at,updated_at) VALUES(?,?,?,?)",(ref["lead_id"],rid,now(),now()))
                payload={"project_id":cur.lastrowid,"reference":dict(ref),"style":str(data.get("style","moderno")),"pages":data.get("pages") or ["inicial","catálogo","sacola","checkout","painel"],"instruction":"Extrair design system da referência e criar site sob medida do zero com dados reais da loja, mobile-first, páginas próprias, sacola/checkout WhatsApp e painel demonstrativo. Não copiar texto, foto, preço, telefone, marca ou dados da referência."}
                job=c.execute("INSERT INTO jobs(type,lead_id,payload,priority,stage,progress,created_at,updated_at) VALUES('create_site',?,?,50,'na_fila',8,?,?)",(ref["lead_id"],json.dumps(payload,ensure_ascii=False),now(),now()))
                c.execute("UPDATE leads SET status='criando_site',updated_at=? WHERE id=?",(now(),ref["lead_id"]))
                c.execute("INSERT INTO history(lead_id,text,created_at) VALUES(?,?,?)",(ref["lead_id"],f"Referência escolhida: {ref['title']}. Criação do site na fila.",now()))
                return self.send_json({"ok":True,"project_id":cur.lastrowid,"job_id":job.lastrowid})
            if p.startswith("/api/projects/") and p.endswith("/preview"):
                pid=int(p.split("/")[3]); url=str(data.get("preview_url","")).strip()
                if not url.startswith("https://"): return self.send_json({"error":"cole um link https válido"},400)
                c.execute("UPDATE projects SET preview_url=?,status='pronto',updated_at=? WHERE id=?",(url,now(),pid))
                return self.send_json({"ok":True})
            if p.startswith("/api/leads/") and p.endswith("/whatsapp-sent"):
                lid=int(p.split("/")[3]); touch=time.strftime("%Y-%m-%d",time.localtime(time.time()+3*86400))
                c.execute("UPDATE leads SET status='demo_enviado',next_touch=?,updated_at=? WHERE id=?",(touch,now(),lid))
                c.execute("INSERT INTO history(lead_id,text,created_at) VALUES(?,?,?)",(lid,f"Botão WhatsApp acionado. Próximo toque: {touch}.",now()))
                return self.send_json({"ok":True,"next_touch":touch})
        return self.send_json({"error":"não encontrado"},404)

    def worker_progress(self,data):
        jid=data.get("id"); stage=str(data.get("stage","buscando"))[:40]
        progress=max(5,min(95,int(data.get("progress") or 45)))
        with db() as c:
            job=c.execute("SELECT * FROM jobs WHERE id=?",(jid,)).fetchone()
            if not job: return self.send_json({"error":"job não encontrado"},404)
            payload=json.loads(job["payload"] or "{}"); partial=[]
            if job["type"]=="lead_search":
                for item in (data.get("partial_leads") or [])[:30]:
                    lead=insert_found_lead(c,item,payload)
                    if lead: partial.append(lead)
                if partial: save_search_cache(c,payload,partial)
            c.execute("UPDATE jobs SET status='processing',stage=?,progress=?,updated_at=? WHERE id=?",(stage,progress,now(),jid))
        return self.send_json({"ok":True,"stage":stage,"progress":progress,"partial_leads":partial})

    def worker_complete(self,data):
        jid=data.get("id"); status=data.get("status"); result=data.get("result") or {}
        if status not in {"done","error"}: return self.send_json({"error":"status inválido"},400)
        with db() as c:
            job=c.execute("SELECT * FROM jobs WHERE id=?",(jid,)).fetchone()
            if not job: return self.send_json({"error":"job não encontrado"},404)
            c.execute("UPDATE jobs SET status=?,stage=?,progress=?,result=?,error=?,updated_at=? WHERE id=?",
                (status,"pronto" if status=="done" else "erro",100 if status=="done" else 100,json.dumps(result,ensure_ascii=False),str(data.get("error","")),now(),jid))
            if status=="done":
                if job["type"]=="lead_search":
                    payload=json.loads(job["payload"] or "{}"); found=[]
                    for item in (result.get("leads") or [])[:30]:
                        lead=insert_found_lead(c,item,payload)
                        if lead: found.append(lead)
                    save_search_cache(c,payload,found)
                elif job["type"]=="enrich_lead" and job["lead_id"]:
                    allowed=["instagram","whatsapp","address","hours","rating","products","colors","website","notes"]
                    sets={k:str(result[k]) for k in allowed if result.get(k)}
                    if sets: c.execute(f"UPDATE leads SET {','.join(k+'=?' for k in sets)},updated_at=? WHERE id=?",(*sets.values(),now(),job["lead_id"]))
                elif job["type"]=="find_references" and job["lead_id"]:
                    for r in (result.get("references") or [])[:5]:
                        c.execute("INSERT INTO refs(lead_id,title,url,niche,notes,created_at) VALUES(?,?,?,?,?,?)",
                          (job["lead_id"],r.get("title","Referência"),r.get("url",""),r.get("niche",""),r.get("notes",""),now()))
                elif job["type"]=="create_site":
                    payload=json.loads(job["payload"] or "{}"); pid=result.get("project_id") or payload.get("project_id")
                    if pid:
                        c.execute("UPDATE projects SET status='pronto',preview_url=?,html=?,updated_at=? WHERE id=?",
                          (result.get("preview_url",""),result.get("html",""),now(),pid))
                    if job["lead_id"]: c.execute("UPDATE leads SET status='demo_pronto',updated_at=? WHERE id=?",(now(),job["lead_id"]))
                if job["lead_id"]:
                    c.execute("INSERT INTO history(lead_id,text,created_at) VALUES(?,?,?)",(job["lead_id"],f"Worker concluiu: {job['type']}.",now()))
        return self.send_json({"ok":True})

if __name__=="__main__":
    init(); print(f"Vitrine SaaS em http://0.0.0.0:{PORT}")
    ThreadingHTTPServer(("0.0.0.0",PORT),H).serve_forever()
