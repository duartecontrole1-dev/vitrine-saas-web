#!/usr/bin/env python3
"""Vitrine SaaS hospedável — Python stdlib + SQLite, pronto para Render free."""
import hashlib, hmac, html, json, math, os, re, secrets, sqlite3, threading, time, unicodedata
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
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
JOB_STALE_SECONDS = int(os.environ.get("JOB_STALE_SECONDS", "300"))  # worker sem progresso = travado, destrava p/ tentar de novo

SEED = [
 ("ADM Sport Academia","academia","Maranguape/CE","@adm_sport_academia","5585988584432","demo_enviado","Disse sim, recebeu link e prints; toque leve em 2026-12-19.","2026-12-22"),
 ("Andressa Regia Bronze","bronze/beleza","Maranguape/CE","@andressaregia_spa_e_bronze","5585988595626","demo_enviado","Disse sim no WhatsApp e perguntou se fica arquivado em aplicativo.","2026-12-20"),
 ("Docce Virtude","moda feminina","Maracanaú/CE","@doccevirtude","5585920009650","demo_enviado","Respondeu pode sim, visualizou o demo.","2026-12-20"),
 ("Sapore de Itália","pizzaria","Aracaju/SE","@pizzasaporeaju","5579998741406","demo_enviado","Sim por áudio; demo Base44 visualizado. Não cobrar no pico.","2026-12-20"),
 ("Maria Tereza Calçados","calçados","Maranguape/CE","@mariaterezacalcadoss","5585986571521","abordada","Instagram e WhatsApp sem resposta.","2026-12-20"),
 ("Boutique Encantada","moda feminina","Fortaleza/CE","@boutiqueencantadafortaleza","","abordada","Toque leve único enviado em 2026-12-18; não repetir.","2026-12-22"),
 ("Eduardo Motos","motos","Maranguape/CE","@eduardo_motosofficial","5585992199070","abordada","Direct e WhatsApp sem resposta.","2026-12-20"),
 ("Pinguim Açaí","açaí","Maracanaú/Fortaleza/CE","@pinguim.acai","","abordada","Abordado sem preço/link; avisar Kaleb antes de mandar modelo.","2026-12-20"),
 ("JW iPhones","iPhones/celulares","Fortaleza/CE","@jwiph0nes_","5585992106154","abordada","WhatsApp enviado por Kaleb em 2026-12-18; não reenviar. Se responder sim, atualizar link público (versão antiga) antes de enviar.","2026-12-21"),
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
    v="".join(ch for ch in v if not unicodedata.combining(ch))
    return re.sub(r"\s+"," ",re.sub(r"[^a-z0-9@/_]+"," ",v)).strip()

BLOCKED_WHATSAPP_SUFFIXES=("987797042","989197042")  # Lie: números da bio caem em outra pessoa / não confirmados
def digits(v): return "".join(ch for ch in str(v or "") if ch.isdigit())
def is_lie(name): return "lie espaco" in norm(name)
def is_maria_gourmet(name): return "maria gourmet" in norm(name)
def normalize_whatsapp(raw):
    """Número BR para wa.me: dígitos com DDI 55, ou '' se não der para confiar."""
    d=digits(raw)
    if d.startswith("00"): d=d[2:]
    if d.startswith("0") and len(d) in (11,12): d=d[1:]  # tronco 0 + DDD
    if len(d) in (10,11): d="55"+d  # só DDD + número
    if len(d) not in (12,13) or not d.startswith("55"): return ""
    ddd,sub=d[2:4],d[4:]
    if ddd not in {"11","12","13","14","15","16","17","18","19","21","22","24","27","28","31","32","33","34","35","37","38","41","42","43","44","45","46","47","48","49","51","53","54","55","61","62","63","64","65","66","67","68","69","71","73","74","75","77","79","81","82","83","84","85","86","87","88","89","91","92","93","94","95","96","97","98","99"}: return ""
    if len(sub)==9 and not sub.startswith("9"): return ""
    if len(sub)==8 and sub[0] not in "2345": return ""  # fixo comercial
    return d
def is_base44_url(url):
    u=urlparse(str(url or "").strip()); host=(u.hostname or "").lower()
    return u.scheme=="https" and (host=="base44.app" or host.endswith(".base44.app")) and not u.username and not u.password
def sanitize_contact(name, whatsapp, notes=""):
    """Nunca expor como válido o WhatsApp errado do Lie nem número sem DDI/DDD confiável."""
    wa=digits(whatsapp)
    if wa.endswith(BLOCKED_WHATSAPP_SUFFIXES) or (is_lie(name) and wa):
        warn="WhatsApp não confirmado (número da bio cai em outra pessoa) — confirmar no direct antes de enviar."
        return "", (str(notes or "")+" "+warn).strip()
    if wa and not normalize_whatsapp(wa):
        warn="WhatsApp inválido ou sem DDD confiável — conferir o número antes de enviar."
        return "", (str(notes or "")+" "+warn).strip()
    return normalize_whatsapp(wa), notes
def today_fortaleza(): return datetime.now(ZoneInfo("America/Fortaleza")).date()

def safe_qty(payload):
    try: return max(1,min(30,int(payload.get("quantity") or 10)))
    except Exception: return 10
def touch_worker(c):
    c.execute("CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY,value TEXT)")
    c.execute("INSERT INTO meta(key,value) VALUES('worker_last_seen',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",(str(now()),))
def worker_last_seen(c):
    try:
        r=c.execute("SELECT value FROM meta WHERE key='worker_last_seen'").fetchone()
        return int(r[0]) if r else 0
    except Exception: return 0
def search_key(payload):
    return "|".join(norm(payload.get(k,"")) for k in ("niche","city","radius","filter"))

def public_lead(r):
    d=dict(r); return {k:d.get(k,"") for k in ("id","name","niche","city","instagram","whatsapp","address","hours","rating","products","colors","website","status","notes","next_touch","source","created_at","updated_at")}

def cached_search(c,payload):
    key=search_key(payload)
    row=c.execute("SELECT * FROM search_cache WHERE cache_key=?",(key,)).fetchone()
    if row and now()-safe_int(row["updated_at"],0) < 86400:
        try: leads=json.loads(row["leads"] or "[]")
        except Exception: leads=[]
        fresh=[]
        for item in leads:
            if not isinstance(item,dict): continue
            cur=c.execute("SELECT * FROM leads WHERE id=?",(safe_int(item.get("id"),-1),)).fetchone() if item.get("id") else None
            lead=public_lead(cur) if cur else item
            if lead.get("status") in ("fechada","perdida"): continue
            fresh.append(lead)
        if fresh: return {"key":key,"leads":fresh[:safe_qty(payload)],"cached_at":row["updated_at"],"source":"cache da busca"}
    # Resultado real já salvo no CRM entra na hora, sem inventar loja.
    niche,city,filt=norm(payload.get("niche")),norm(payload.get("city")),norm(payload.get("filter"))
    if filt not in ("sem_site","so_instagram",""):
        return {"key":key,"leads":[],"cached_at":0,"source":""}  # sem campo confiável no CRM, não fingir que bateu o filtro
    def niche_match(a,b):
        if not a or not b: return False
        if a in b or b in a: return True
        stop={"de","da","do","e"}
        ta={x for x in re.split(r"[^a-z0-9]+",a) if x and x not in stop}
        tb={x for x in re.split(r"[^a-z0-9]+",b) if x and x not in stop}
        return bool(ta and tb and (ta<=tb or tb<=ta))
    found=[]
    for r in c.execute("SELECT * FROM leads ORDER BY updated_at DESC LIMIT 200"):
        if not niche_match(niche,norm(r["niche"])): continue
        lead_cities={norm(x) for x in str(r["city"] or "").split("/")}
        # cidade composta tipo Maracanaú/Fortaleza/CE: aceita a cidade pedida dentro dela
        if city and city!="brasil todo" and city not in lead_cities and city.split("/")[0] not in {x.split("/")[0] for x in lead_cities}: continue
        if filt=="sem_site" and (r["website"] or "").strip(): continue
        if filt=="so_instagram" and ((r["website"] or "").strip() or not (r["instagram"] or "").strip()): continue
        found.append(public_lead(r))
        if len(found)>=max(1,min(30,safe_int(payload.get("quantity"),10) or 10)): break
    return {"key":key,"leads":found,"cached_at":now() if found else 0,"source":"já salvo no CRM" if found else ""}

def save_search_cache(c,payload,leads):
    if not leads: return
    key=search_key(payload); merged={}; order=[]
    row=c.execute("SELECT leads FROM search_cache WHERE cache_key=?",(key,)).fetchone()
    old=[]
    if row:
        try: old=json.loads(row["leads"] or "[]")
        except Exception: old=[]
    for item in list(leads)+old:  # novo primeiro, antigo preservado (parcial não some no final)
        k=str(item.get("id") or norm(item.get("name")))
        if k and k not in merged: merged[k]=item; order.append(k)
    out=[merged[k] for k in order[:30]]
    c.execute("""INSERT INTO search_cache(cache_key,payload,leads,updated_at) VALUES(?,?,?,?)
      ON CONFLICT(cache_key) DO UPDATE SET payload=excluded.payload,leads=excluded.leads,updated_at=excluded.updated_at""",
      (key,json.dumps(payload,ensure_ascii=False),json.dumps(out,ensure_ascii=False),now()))

def insert_found_lead(c,item,payload):
    if not isinstance(item,dict): return None
    name=str(item.get("name","")).strip()
    # item fora da busca não contamina CRM/cache
    def _match(a,b):
        a,b=norm(a),norm(b)
        if not a or not b: return True
        ta={x for x in re.split(r"[^a-z0-9]+",a) if x}; tb={x for x in re.split(r"[^a-z0-9]+",b) if x}
        return bool(ta and tb and (ta<=tb or tb<=ta))
    if item.get("niche") and payload.get("niche") and not _match(payload.get("niche"),item.get("niche")): return None
    if item.get("city") and payload.get("city") and norm(payload.get("city"))!="brasil todo":
        cities={norm(x) for x in str(item.get("city")).split("/")}
        if norm(payload.get("city")) not in cities and not any(norm(payload.get("city")).split("/")[0] in x for x in cities): return None
    if norm(payload.get("filter")) in ("sem_site","so_instagram") and str(item.get("website","") or "").strip(): return None
    if not item.get("niche"): item={**item,"niche":payload.get("niche","")}
    if not item.get("city"): item={**item,"city":payload.get("city","")}
    ig_url=re.search(r"instagram\.com/([A-Za-z0-9._]{1,30})",str(item.get("instagram","") or ""))
    if ig_url: item={**item,"instagram":"@"+ig_url.group(1)}
    if not name or is_maria_gourmet(name): return None  # fora do CRM; toque de 2026-12-18 não repetir
    item=dict(item); item["whatsapp"],item["notes"]=sanitize_contact(name,item.get("whatsapp",""),item.get("notes",""))
    ig_raw=str(item.get("instagram","") or "").strip()
    if ig_raw and not re.fullmatch(r"@?[A-Za-z0-9._]{1,30}",ig_raw): item["instagram"]=""
    elif ig_raw: item["instagram"]="@"+ig_raw.lstrip("@")
    for f in ("niche","city","address","hours","rating","products","colors","source"):
        item[f]=str(item.get(f,"") or "")[:2000]
    ig=norm(item.get("instagram")).lstrip("@"); wa=digits(item.get("whatsapp",""))
    if not str(item.get("source","")).strip():
        item["source"]="fonte não informada pelo agente — conferir antes de usar"
    for r in c.execute("SELECT * FROM leads ORDER BY updated_at DESC LIMIT 500"):
        def _name_key(v):
            v=norm(v)
            for suf in (" loja"," store"," oficial"):
                if v.endswith(suf): v=v[:-len(suf)].strip()
            return v
        if _name_key(r["name"])==_name_key(name) or (ig and norm(r["instagram"]).lstrip("@")==ig) or (wa and digits(r["whatsapp"])==wa):
            # atualiza fonte/contato faltante sem apagar dado bom
            upd={}
            if item.get("source") and "fonte não informada" in str(r["source"] or ""): upd["source"]=item["source"]
            if item.get("instagram") and not r["instagram"]: upd["instagram"]=item["instagram"]
            if item.get("whatsapp") and not r["whatsapp"]: upd["whatsapp"]=item["whatsapp"]
            if upd:
                c.execute(f"UPDATE leads SET {','.join(k+'=?' for k in upd)},updated_at=? WHERE id=?",(*upd.values(),now(),r["id"]))
                r=c.execute("SELECT * FROM leads WHERE id=?",(r["id"],)).fetchone()
            return public_lead(r)
    cur=c.execute("""INSERT INTO leads(name,niche,city,instagram,whatsapp,address,hours,rating,products,colors,website,status,notes,source,created_at,updated_at)
      VALUES(?,?,?,?,?,?,?,?,?,?,?,'nova',?,?,?,?)""",
      (name,item.get("niche",payload.get("niche","")),item.get("city",payload.get("city","")),item.get("instagram",""),item.get("whatsapp",""),
       item.get("address",""),item.get("hours",""),item.get("rating",""),item.get("products",""),item.get("colors",""),
       safe_https_url(item.get("website","")),str(item.get("notes",""))[:2000],item.get("source","worker Muse"),now(),now()))
    c.execute("INSERT INTO history(lead_id,text,created_at) VALUES(?,?,?)",(cur.lastrowid,"Encontrada pelo agente de leads. Conferir WhatsApp antes de enviar.",now()))
    return public_lead(c.execute("SELECT * FROM leads WHERE id=?",(cur.lastrowid,)).fetchone())

# Referências fixas aprovadas pelo Kaleb (skill referencia-design-extractor):
# estilo sim, conteúdo da referência nunca. Contam dentro do teto de 5.
FIXED_REFERENCES = [
    ("pizza", {"title":"Bom Trigo — referência pizzaria","url":"https://bom-trigo-delivery.base44.app","niche":"pizzaria",
               "notes":"Referência fixa aprovada pelo Kaleb para pizzaria: aproveitar estrutura e visual, trocar tudo pelos dados reais da loja."}),
    ("acai", {"title":"Açaí do Edu — referência açaí","url":"https://acaidoedu.base44.app","niche":"açaí",
              "notes":"Referência fixa aprovada pelo Kaleb para açaí: aproveitar estrutura e visual, trocar tudo pelos dados reais da loja."}),
]
REFERENCE_SEARCH_INSTRUCTION = (
    "Pesquisar até 5 referências REAIS e bonitas do nicho desta loja (contando a referência fixa, se houver, dentro das 5). "
    "Cada referência precisa de title (nome real), url https que abre e notes com o motivo curto da escolha. "
    "Nunca inventar referência, nome ou link: se não achar referência real válida, devolva status error dizendo o que faltou, sem preencher com exemplo. "
    "Referência é só estrutura/linguagem visual; não copiar texto, foto, vídeo, preço, telefone, WhatsApp, endereço, horário, depoimento, avaliação, nome, logo, marca ou asset dela.")
CREATE_SITE_INSTRUCTION = (
    "Seguir a skill referencia-design-extractor (~/workspace/custom-skills/referencia-design-extractor/SKILL.md). "
    "1) Extrair o design system da referência escolhida: paleta, fontes, escala tipográfica, espaçamentos, raios, sombras, grid, hero, cards, botões, navegação, ordem das seções, animações, breakpoints 360-430px e estados. "
    "2) Gerar ficha curta da referência SEPARADA da ficha real da loja alvo + comando de construção do zero (nada de prompt genérico nem trocar só nome/telefone por cima de clone; clone HTML, se existir, é só mapa estrutural interno). "
    "3) Reconstruir limpo, do zero, com dados reais da loja: nome, logo/cores reais, produtos/serviços reais, preços reais publicados ou 'Consultar valor', fotos da própria loja, WhatsApp/endereço/horário/Instagram conferidos. "
    "Proibido copiar da referência: texto, foto, vídeo, preço, telefone, WhatsApp, endereço, horário, depoimento, avaliação, nome, logo, marca, ícone proprietário, fonte licenciada ou qualquer asset. "
    "Manter o padrão Vitrine: mobile-first 360-430, hero curto e cardápio/catálogo na primeira tela, páginas próprias que substituem a tela (inicial, produto/montar, sacola, checkout, sobre, painel) com voltar, cards 2 por linha alinhados, sacola com quantidade/remover/subtotal só de preço confirmado, checkout visual com Pix/cartão/dinheiro e aviso demonstrativo/pagamentos online na versão final antes do botão WhatsApp, painel demonstrativo aberto sem login nem dado real. Nunca letra/inicial no lugar de foto: foto real da loja ou ilustrativa com selo visível Foto ilustrativa, ou estado vazio elegante. Nunca preço/produto inventado: sem confirmação, Consultar valor fora do total. Banner Modelo demonstrativo visível. QA botão por botão em viewport mobile e prints mobile para o Kaleb aprovar antes de compartilhar. "
    "Se travar ou faltar dado real, devolva status error dizendo o que faltou; nunca fingir que criou nem inventar dado. "
    "Contrato de retorno: {project_id, preview_url somente https://*.base44.app, html}. QA automático lê o DOM sem comentários: cada preço visível precisa estar em elemento com data-price-confirmed='true' e fonte no texto, ou usar Consultar valor; cada imagem/background precisa selo adjacente 'Foto ilustrativa' ou 'Foto real da loja'; thumb/avatar/initial nunca com letra sozinha; páginas escolhidas no payload precisam existir como seção/rota com voltar, e sacola/checkout/painel só são exigidos se escolhidos.")
CREATE_SITE_NO_REFERENCE_INSTRUCTION = (
    "Criar SEM referência escolhida: não esperar, não pesquisar e não usar site de referência. "
    "Direção de arte própria para o nicho da loja, a partir dos dados reais e da identidade real dela: nome, logo/cores reais quando houver, produtos/serviços reais, preços reais publicados ou 'Consultar valor', fotos da própria loja, WhatsApp/endereço/horário/Instagram conferidos. "
    "Nada de template genérico nem copiar layout/texto/foto/preço/telefone/marca de outra loja. Se faltar dado real, usar estado vazio elegante ou 'Consultar valor' e avisar no retorno; nunca inventar produto, preço, depoimento, avaliação, horário ou contato. "
    "Manter o padrão Vitrine: mobile-first 360-430, hero curto e cardápio/catálogo na primeira tela, páginas próprias que substituem a tela (inicial, produto/montar, sacola, checkout, sobre, painel) com voltar, cards 2 por linha alinhados, sacola com quantidade/remover/subtotal só de preço confirmado, checkout visual com Pix/cartão/dinheiro e aviso demonstrativo/pagamentos online na versão final antes do botão WhatsApp, painel demonstrativo aberto sem login nem dado real. Nunca letra/inicial no lugar de foto: foto real da loja ou ilustrativa com selo visível Foto ilustrativa, ou estado vazio elegante. Banner Modelo demonstrativo visível. QA botão por botão em viewport mobile e prints mobile para o Kaleb aprovar antes de compartilhar. "
    "Se travar ou faltar dado real essencial, devolva status error dizendo o que faltou; nunca fingir que criou. "
    "Contrato de retorno: {project_id, preview_url somente https://*.base44.app, html}. QA automático lê o DOM sem comentários: cada preço visível precisa estar em elemento com data-price-confirmed='true' e fonte no texto, ou usar Consultar valor; cada imagem/background precisa selo adjacente 'Foto ilustrativa' ou 'Foto real da loja'; thumb/avatar/initial nunca com letra sozinha; páginas escolhidas no payload precisam existir como seção/rota com voltar, e sacola/checkout/painel só são exigidos se escolhidos.")
ALLOWED_STYLES = {"moderno","clean","luxuoso","colorido","minimalista"}
ALLOWED_PAGES = ["inicial","catálogo","produto","sacola","checkout","sobre","painel"]

def fixed_reference_for(niche):
    n = norm(niche)
    for key, ref in FIXED_REFERENCES:
        if key in n: return ref
    return None

def ensure_fixed_reference(c, lead_id, niche=None):
    """Bom Trigo (pizzaria) / Açaí do Edu (açaí) sempre presentes, sem duplicar e dentro do teto de 5."""
    if niche is None:
        lead = c.execute("SELECT niche FROM leads WHERE id=?", (lead_id,)).fetchone()
        niche = lead["niche"] if lead else ""
    ref = fixed_reference_for(niche)
    if not ref: return None
    if c.execute("SELECT id FROM refs WHERE lead_id=? AND lower(url)=lower(?)", (lead_id, ref["url"])).fetchone(): return ref
    if c.execute("SELECT COUNT(*) FROM refs WHERE lead_id=?", (lead_id,)).fetchone()[0] >= 5:
        fixed_urls={r["url"].lower() for _,r in FIXED_REFERENCES}
        for old in c.execute("SELECT id,url FROM refs WHERE lead_id=? ORDER BY id ASC",(lead_id,)).fetchall():
            if str(old[1]).lower().rstrip("/") not in fixed_urls:
                c.execute("DELETE FROM refs WHERE id=?",(old[0],)); break
        else: return ref
    c.execute("INSERT INTO refs(lead_id,title,url,niche,notes,created_at) VALUES(?,?,?,?,?,?)",
              (lead_id, ref["title"], ref["url"], ref["niche"], ref["notes"], int(time.time())))
    return ref

def valid_reference(item, fallback_niche=""):
    """Referência só entra com nome real, link https e motivo. Vazia/inventada é descartada, nunca completada."""
    if not isinstance(item, dict): return None
    title = str(item.get("title") or "").strip()[:120]
    url = str(item.get("url") or "").strip()[:500]
    notes = str(item.get("notes") or "").strip()[:500]
    niche = str(item.get("niche") or fallback_niche or "").strip()[:80]
    parsed = urlparse(url)
    if len(title) < 3 or norm(title) in {"referencia", "referencia teste", "exemplo"}: return None
    host=(parsed.hostname or "").lower()
    if not safe_https_url(url) or "." not in host or " " in url: return None
    if host in ("localhost",) or host.endswith((".example.com",".example.org",".example.net")) or host.startswith("example.") or re.fullmatch(r"\d+\.\d+\.\d+\.\d+",host): return None
    if len(notes) < 12: return None
    if fallback_niche and niche:
        ta={x for x in re.split(r"[^a-z0-9]+",norm(fallback_niche)) if x}; tb={x for x in re.split(r"[^a-z0-9]+",norm(niche)) if x}
        if ta and tb and not (ta<=tb or tb<=ta): return None
    return {"title": title, "url": url, "niche": niche, "notes": notes}

def unlock_stale_jobs(c):
    """Job processing sem progresso além do limite = agente travado: vira erro e libera tentar de novo."""
    cutoff = int(time.time()) - JOB_STALE_SECONDS
    stale = c.execute("SELECT id,lead_id,type,payload FROM jobs WHERE status='processing' AND updated_at<?", (cutoff,)).fetchall()
    for job in stale:
        msg = "Agente travou sem dar progresso e foi destravado. Pode tentar de novo."
        c.execute("UPDATE jobs SET status='error',stage='erro',progress=100,error=?,updated_at=? WHERE id=?",
                  (msg, int(time.time()), job["id"]))
        if job["type"]=="create_site":
            try: payload=json.loads(job["payload"] or "{}")
            except Exception: payload={}
            if payload.get("project_id"): c.execute("UPDATE projects SET status='erro',updated_at=? WHERE id=? AND status='criando'",(int(time.time()),payload["project_id"]))
            if job["lead_id"]: c.execute("UPDATE leads SET status=?,updated_at=? WHERE id=? AND status='criando_site'",(payload.get("previous_status") or "respondeu",int(time.time()),job["lead_id"]))
        if job["lead_id"]:
            c.execute("INSERT INTO history(lead_id,text,created_at) VALUES(?,?,?)",
                      (job["lead_id"], f"Pedido destravado ({job['type']}): {msg}", int(time.time())))
    return len(stale)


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
        pcols={r[1] for r in c.execute("PRAGMA table_info(projects)")}
        if "approved_for_share" not in pcols: c.execute("ALTER TABLE projects ADD COLUMN approved_for_share INTEGER DEFAULT 0")
        c.execute("CREATE INDEX IF NOT EXISTS idx_jobs_queue ON jobs(status,priority DESC,id)")
        c.execute("CREATE INDEX IF NOT EXISTS idx_leads_niche_city ON leads(niche,city,updated_at DESC)")
        c.execute("CREATE INDEX IF NOT EXISTS idx_history_lead ON history(lead_id,id DESC)")
        c.execute("CREATE INDEX IF NOT EXISTS idx_leads_updated ON leads(updated_at DESC)")
        c.execute("CREATE INDEX IF NOT EXISTS idx_jobs_cache ON jobs(type,cache_key,status)")
        c.execute("CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY,value TEXT)")
        c.execute("PRAGMA journal_mode=WAL")
        if c.execute("SELECT COUNT(*) FROM leads").fetchone()[0] == 0:
            now = int(time.time())
            for name,niche,city,ig,wa,status,notes,touch in SEED:
                cur = c.execute("INSERT INTO leads(name,niche,city,instagram,whatsapp,status,notes,next_touch,source,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                    (name,niche,city,ig,wa,status,notes,touch,"pipeline Vitrine 2026-12-19",now,now))
                c.execute("INSERT INTO history(lead_id,text,created_at) VALUES(?,?,?)",(cur.lastrowid,"Importada do pipeline atual da Vitrine Digital.",now))
        # referências fixas (Bom Trigo p/ pizzaria, Açaí do Edu p/ açaí) também em banco já existente
        for lead_row in c.execute("SELECT id,niche FROM leads").fetchall():
            ensure_fixed_reference(c, lead_row[0], lead_row[1])

def sign(v): return hmac.new(SESSION_SECRET.encode(), v.encode(), hashlib.sha256).hexdigest()
def authed(handler):
    if not SESSION_SECRET: return False
    cookie = SimpleCookie(handler.headers.get("Cookie",""))
    if "vitrine_session" not in cookie: return False
    v = cookie["vitrine_session"].value
    try:
        parts=v.split(".")
        if len(parts)==3: exp,jti,sig=parts; signed=exp+"."+jti
        else: exp,sig=parts; signed=exp
        if not (int(exp) > time.time() and hmac.compare_digest(sig, sign(signed))): return False
        with db() as c:
            c.execute("CREATE TABLE IF NOT EXISTS revoked_sessions(sig_hash TEXT PRIMARY KEY,exp INTEGER)")
            return not c.execute("SELECT 1 FROM revoked_sessions WHERE sig_hash=?",(hashlib.sha256(v.encode()).hexdigest(),)).fetchone()
    except Exception: return False

def rows(c,q,p=()): return [dict(r) for r in c.execute(q,p).fetchall()]
def now(): return int(time.time())
def safe_https_url(v):
    v=str(v or "").strip()
    try:
        u=urlparse(v)
        return v if u.scheme=="https" and u.netloc and not u.username and not u.password else ""
    except Exception: return ""
def safe_int(v,default=0):
    if isinstance(v,bool): return default
    if isinstance(v,int): return v
    if isinstance(v,str) and re.fullmatch(r"-?\d+",v.strip()): return int(v)
    return default
def valid_date(v):
    try:
        datetime.strptime(str(v),"%Y-%m-%d"); return True
    except Exception: return False
def clean_text(v):
    return "" if v is None else str(v).strip()[:2000]

def queue_create_site(c, lead_id, reference, data):
    """Enfileira criação com referência escolhida ou direto, sem referência.

    Retorna (http_code, objeto). Sem referência também cancela busca de
    referências ativa da loja: tocar em criar direto nunca espera esse agente.
    """
    lead = c.execute("SELECT * FROM leads WHERE id=?", (lead_id,)).fetchone()
    if not lead: return 404, {"error":"Loja não encontrada."}
    if lead["status"] in ("fechada","perdida"):
        return 409, {"error":"Loja fechada/perdida; não criar demo."}
    style = str(data.get("style","moderno"))
    if style not in ALLOWED_STYLES:
        return 400, {"error":"Estilo inválido. Toque em um estilo da lista."}
    pages = data.get("pages") or ["inicial","catálogo","sacola","checkout","painel"]
    if not isinstance(pages,list) or not pages or any(pg not in ALLOWED_PAGES for pg in pages):
        return 400, {"error":"Escolha pelo menos uma página válida para o demo."}
    pages = list(dict.fromkeys(pages))
    try:
        price = float(data.get("price_monthly") or 89.9)
        if math.isnan(price) or math.isinf(price): raise ValueError("preço inválido")
        price = max(0.0,min(1000.0,price))
    except Exception:
        return 400, {"error":"Preço mensal inválido."}
    active_project = c.execute(
        "SELECT * FROM projects WHERE lead_id=? AND status='criando' ORDER BY id DESC LIMIT 1",
        (lead_id,)).fetchone()
    if active_project:
        active_job = None
        for jr in c.execute(
                "SELECT id,payload FROM jobs WHERE type='create_site' AND lead_id=? AND status IN ('pending','processing') ORDER BY id DESC",
                (lead_id,)).fetchall():
            try: jp = json.loads(jr["payload"] or "{}")
            except Exception: jp = {}
            if safe_int(jp.get("project_id"),-1) == active_project["id"]:
                active_job = jr; break
        return 200, {"ok":True,"project_id":active_project["id"],
                     "job_id":active_job["id"] if active_job else None,"deduplicated":True}
    ready = c.execute(
        "SELECT id FROM projects WHERE lead_id=? AND status='pronto' ORDER BY id DESC LIMIT 1",
        (lead_id,)).fetchone()
    if ready and data.get("confirm_recreate") is not True:
        return 409, {"error":"Já existe demo pronto. Confirme para criar outro e gastar nova criação.",
                     "needs_confirm_recreate":True}
    previous_status = lead["status"] if lead["status"] != "criando_site" else "respondeu"
    reference_id = reference["id"] if reference else None
    cur = c.execute(
        "INSERT INTO projects(lead_id,reference_id,created_at,updated_at) VALUES(?,?,?,?)",
        (lead_id,reference_id,now(),now()))
    instruction = (CREATE_SITE_INSTRUCTION if reference else CREATE_SITE_NO_REFERENCE_INSTRUCTION)
    payload = {
        "project_id":cur.lastrowid,"lead_id":lead_id,"lead":public_lead(lead),
        "reference":dict(reference) if reference else None,
        "reference_mode":"chosen" if reference else "none",
        "style":style,"color":str(data.get("color","cor da logo"))[:80],
        "price_monthly":price,"domain_first_month":data.get("domain_first_month") is True,
        "previous_status":previous_status,"pages":pages,
        "skill":"~/workspace/custom-skills/referencia-design-extractor/SKILL.md" if reference else "",
        "instruction":instruction+" Preço mensal é interno: não mostrar no modelo demonstrativo nem na primeira mensagem, só depois do interesse. Garantia, só na negociação: conserto de erro ou site fora do ar grátis. Não prometer venda, lucro ou cliente."}
    job = c.execute(
        "INSERT INTO jobs(type,lead_id,payload,priority,stage,progress,created_at,updated_at) VALUES('create_site',?,?,50,'na_fila',8,?,?)",
        (lead_id,json.dumps(payload,ensure_ascii=False),now(),now()))
    if not reference:
        # Criar direto dispensa a etapa: busca de referências ativa não segura
        # a criação nem volta depois para confundir a ficha.
        c.execute(
            "UPDATE jobs SET status='error',stage='substituida',progress=100,error='Referência dispensada: criação direta sem referência.',updated_at=? WHERE type='find_references' AND lead_id=? AND status IN ('pending','processing')",
            (now(),lead_id))
    c.execute("UPDATE leads SET status='criando_site',updated_at=? WHERE id=?",(now(),lead_id))
    history = (f"Referência escolhida: {reference['title']} (estilo {style}; páginas: {', '.join(pages)}). Criação do site na fila."
               if reference else
               f"Criação direta sem referência (estilo {style}; páginas: {', '.join(pages)}). Direção de arte própria do nicho, com dados reais da loja.")
    c.execute("INSERT INTO history(lead_id,text,created_at) VALUES(?,?,?)",(lead_id,history,now()))
    return 200, {"ok":True,"project_id":cur.lastrowid,"job_id":job.lastrowid,
                 "reference_mode":payload["reference_mode"]}

_fails={}; _fails_lock=threading.Lock()
class H(BaseHTTPRequestHandler):
    protocol_version="HTTP/1.1"
    def log_message(self,*a): pass
    def client_key(self,kind):
        # Não confiar em X-Forwarded-For do cliente: atrás do Render todos dividem o proxy,
        # então o teto é por tipo com janela curta; forjar header não fura.
        return kind+":origem"
    def rate_limited(self,kind):
        key=self.client_key(kind); t=time.time()
        with _fails_lock:
            _fails[key]=[x for x in _fails.get(key,[]) if t-x<300]
            return len(_fails[key])>=10
    def note_fail(self,kind):
        with _fails_lock:
            key=self.client_key(kind); t=time.time()
            _fails[key]=[x for x in _fails.get(key,[]) if t-x<300]+[t]
            for k in list(_fails):
                if not [x for x in _fails[k] if t-x<300]: del _fails[k]
    def clear_fails(self,kind):
        with _fails_lock: _fails.pop(self.client_key(kind),None)
    def secure_cookie(self):
        host=(self.headers.get("Host") or "").split(":")[0].lower()
        if self.headers.get("X-Forwarded-Proto")=="https": return "; Secure"
        return "" if host in ("localhost","127.0.0.1","::1") else "; Secure"
    def security_headers(self,cache="no-store"):
        self.send_header("X-Content-Type-Options","nosniff")
        self.send_header("X-Frame-Options","DENY")
        self.send_header("Referrer-Policy","no-referrer")
        self.send_header("Cache-Control",cache)
        if self.headers.get("X-Forwarded-Proto")=="https":
            self.send_header("Strict-Transport-Security","max-age=31536000; includeSubDomains")
    def send_json(self,obj,code=200,headers=None):
        b=json.dumps(obj,ensure_ascii=False).encode(); self.send_response(code)
        self.send_header("Content-Type","application/json; charset=utf-8"); self.send_header("Content-Length",str(len(b)))
        self.security_headers()
        for k,v in (headers or {}).items(): self.send_header(k,v)
        self.end_headers(); self.wfile.write(b)
    def body(self):
        if "application/json" not in (self.headers.get("Content-Type") or ""):
            raise ValueError("Content-Type precisa ser application/json")
        if self.headers.get("Transfer-Encoding"):
            self.close_connection=True; raise ValueError("Transfer-Encoding não suportado; envie Content-Length")
        n=safe_int(self.headers.get("Content-Length"),-1)
        if n<0: raise ValueError("requisição inválida")
        if n>2_000_000:
            self.close_connection=True; raise ValueError("dados grandes demais")
        raw=self.rfile.read(n) if n else b"{}"
        data=json.loads(raw or b"{}")
        if not isinstance(data,dict): raise ValueError("dados inválidos: esperado objeto JSON")
        return data
    def require(self):
        if authed(self): return True
        self.send_json({"error":"Faça login para continuar."},401); return False
    def worker_ok(self):
        if self.rate_limited("worker"): return False
        ok=bool(WORKER_TOKEN) and hmac.compare_digest(self.headers.get("Authorization",""), "Bearer "+WORKER_TOKEN)
        if not ok: self.note_fail("worker")
        return ok

    def _method_not_allowed(self): return self.send_json({"error":"Método não permitido."},405)
    do_PUT=_method_not_allowed; do_PATCH=_method_not_allowed; do_DELETE=_method_not_allowed
    def do_HEAD(self):
        self.send_response(405); self.security_headers(); self.send_header("Content-Length","0"); self.end_headers()
    def do_GET(self):
        u=urlparse(self.path); p=u.path
        if p=="/health": return self.send_json({"ok":True,"app":"vitrine-saas-web"})
        if p in ("/","/index.html"):
            data=(ROOT/"static"/"index.html").read_bytes()
            etag='"'+hashlib.sha256(data).hexdigest()[:20]+'"'
            if self.headers.get("If-None-Match")==etag:
                self.send_response(304); self.send_header("ETag",etag); self.security_headers("no-cache"); self.send_header("Content-Length","0"); self.end_headers(); return
            self.send_response(200); self.send_header("ETag",etag)
            self.send_header("Content-Type","text/html; charset=utf-8"); self.send_header("Content-Length",str(len(data)))
            self.security_headers("no-cache")
            self.send_header("Content-Security-Policy","default-src 'self'; style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'; img-src 'self' data: https:; connect-src 'self'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'; object-src 'none'")
            self.end_headers(); self.wfile.write(data); return
        if p=="/api/me": return self.send_json({"authenticated":authed(self)})
        if p.startswith("/api/worker/"):
            if not self.worker_ok(): return self.send_json({"error":"worker token inválido ou não configurado"},401)
            if p=="/api/worker/next":
                with db() as c:
                    unlock_stale_jobs(c)
                    touch_worker(c); job=None
                    for _ in range(5):
                        job=c.execute("SELECT * FROM jobs WHERE status='pending' ORDER BY priority DESC,id LIMIT 1").fetchone()
                        if not job: return self.send_json({"job":None,"server_time":now()})
                        cur=c.execute("UPDATE jobs SET status='processing',stage='buscando',progress=25,updated_at=? WHERE id=? AND status='pending'",(now(),job["id"]))
                        if cur.rowcount: break
                    else: return self.send_json({"job":None,"server_time":now()})
                    d=dict(job); d.update(status="processing",stage="buscando",progress=25); d["payload"]=json.loads(d["payload"] or "{}")
                    if d.get("lead_id"):
                        lead=c.execute("SELECT * FROM leads WHERE id=?",(d["lead_id"],)).fetchone()
                        d["lead"]=dict(lead) if lead else None
                    return self.send_json({"job":d,"server_time":now()})
            return self.send_json({"error":"Rota worker não encontrada."},404)
        if not self.require(): return
        with db() as c:
            unlock_stale_jobs(c)
            if p=="/api/poll":
                q=parse_qs(u.query); since=safe_int((q.get("since") or [0])[0],0)
                jobs=rows(c,"SELECT id,type,lead_id,status,stage,progress,error,created_at,updated_at FROM jobs ORDER BY id DESC LIMIT 20")
                fresh=[public_lead(r) for r in c.execute("SELECT * FROM leads WHERE updated_at>=? ORDER BY updated_at DESC LIMIT 30",(since,))]
                return self.send_json({"server_time":now(),"worker_last_seen":worker_last_seen(c),"jobs":jobs,"fresh_leads":fresh,
                    "counts":{"leads":c.execute("SELECT COUNT(*) FROM leads").fetchone()[0],
                               "active_jobs":c.execute("SELECT COUNT(*) FROM jobs WHERE status IN ('pending','processing')").fetchone()[0]}})
            if p=="/api/state":
                return self.send_json({"server_time":now(),"worker_last_seen":worker_last_seen(c),"leads":rows(c,"SELECT * FROM leads ORDER BY updated_at DESC"),
                    "jobs":rows(c,"SELECT id,type,lead_id,payload,status,stage,progress,error,created_at,updated_at FROM jobs ORDER BY id DESC LIMIT 50"),
                    "refs":rows(c,"SELECT * FROM refs ORDER BY id ASC"),
                    "projects":rows(c,"SELECT id,lead_id,reference_id,status,preview_url,approved_for_share,created_at,updated_at,(html<>'') AS has_html FROM projects ORDER BY id DESC"),
                    "history":rows(c,"SELECT * FROM history ORDER BY id DESC LIMIT 100")})
            if p=="/api/export":
                data={"exported_at":now(),"leads":rows(c,"SELECT * FROM leads ORDER BY id"),
                    "history":rows(c,"SELECT * FROM history ORDER BY id"),
                    "refs":rows(c,"SELECT * FROM refs ORDER BY id"),
                    "projects":rows(c,"SELECT * FROM projects ORDER BY id"),
                    "jobs":rows(c,"SELECT id,type,lead_id,payload,status,stage,progress,error,created_at,updated_at FROM jobs ORDER BY id")}
                b=json.dumps(data,ensure_ascii=False,indent=1).encode(); self.send_response(200)
                self.send_header("Content-Type","application/json; charset=utf-8")
                self.send_header("Content-Disposition",'attachment; filename="vitrine-backup.json"')
                self.send_header("Content-Length",str(len(b))); self.security_headers()
                self.end_headers(); self.wfile.write(b); return
            if p.startswith("/api/projects/") and p.endswith("/download"):
                pid=safe_int(p.split("/")[3],-1); pr=c.execute("SELECT * FROM projects WHERE id=?",(pid,)).fetchone()
                if not pr or not pr["html"]: return self.send_json({"error":"HTML ainda não disponível."},404)
                b=pr["html"].encode(); self.send_response(200); self.send_header("Content-Type","text/html; charset=utf-8"); self.security_headers()
                self.send_header("Content-Security-Policy","sandbox")
                self.send_header("Content-Disposition",f'attachment; filename="vitrine-demo-{pid}.html"'); self.send_header("Content-Length",str(len(b)))
                self.end_headers(); self.wfile.write(b); return
        return self.send_json({"error":"Não encontrado."},404)

    def do_POST(self):
        p=urlparse(self.path).path
        try: data=self.body()
        except Exception as e:
            msg=str(e)
            if "Expecting" in msg or "delimiter" in msg or "Unterminated" in msg: msg="JSON inválido."
            return self.send_json({"error":msg},400)
        if p=="/api/login":
            if not OWNER_PASSWORD or not SESSION_SECRET: return self.send_json({"error":"Login não configurado no servidor."},503)
            if self.rate_limited("login"): return self.send_json({"error":"Muitas tentativas. Aguarde alguns minutos."},429)
            if not hmac.compare_digest(str(data.get("password","")),OWNER_PASSWORD):
                self.note_fail("login"); time.sleep(0.3); return self.send_json({"error":"Senha incorreta."},401)
            self.clear_fails("login")
            exp=str(int(time.time())+60*60*24*7); jti=secrets.token_hex(12); val=f"{exp}.{jti}.{sign(exp+'.'+jti)}"
            return self.send_json({"ok":True},headers={"Set-Cookie":f"vitrine_session={val}; Path=/; HttpOnly; SameSite=Strict; Max-Age=604800{self.secure_cookie()}"})
        if p=="/api/logout":
            cookie=SimpleCookie(self.headers.get("Cookie",""))
            if "vitrine_session" in cookie:
                v=cookie["vitrine_session"].value
                try:
                    exp=int(v.split(".",1)[0])
                    with db() as c:
                        c.execute("CREATE TABLE IF NOT EXISTS revoked_sessions(sig_hash TEXT PRIMARY KEY,exp INTEGER)")
                        c.execute("INSERT OR IGNORE INTO revoked_sessions(sig_hash,exp) VALUES(?,?)",(hashlib.sha256(v.encode()).hexdigest(),exp))
                        c.execute("DELETE FROM revoked_sessions WHERE exp<?",(now(),))
                except Exception: pass
            return self.send_json({"ok":True},headers={"Set-Cookie":f"vitrine_session=; Path=/; HttpOnly; SameSite=Strict; Max-Age=0{self.secure_cookie()}"})
        if p.startswith("/api/worker/"):
            if not self.worker_ok(): return self.send_json({"error":"worker token inválido ou não configurado"},401)
            if p=="/api/worker/complete": return self.worker_complete(data)
            if p=="/api/worker/progress": return self.worker_progress(data)
        if not self.require(): return
        with db() as c:
            if p=="/api/leads":
                fields=["name","niche","city","instagram","whatsapp","address","hours","rating","products","colors","website","status","notes","next_touch"]
                if any(data.get(f) is not None and not isinstance(data.get(f),str) for f in fields):
                    return self.send_json({"error":"Campos da loja precisam ser texto."},400)
                vals=[clean_text(data.get(f,"")) for f in fields]
                if not vals[0]: return self.send_json({"error":"Informe o nome da loja."},400)
                if is_maria_gourmet(vals[0]): return self.send_json({"error":"Maria Gourmet está fora do CRM; toque de 2026-12-18 não repetir"},409)
                if not vals[fields.index("status")]: vals[fields.index("status")]="nova"
                if vals[fields.index("status")] not in {"nova","abordada","aprovada_para_abordar","respondeu","demo_pronto","demo_enviado","criando_site","fechada","perdida"}:
                    return self.send_json({"error":"status inválido"},400)
                if vals[fields.index("website")]:
                    vals[fields.index("website")]=safe_https_url(vals[fields.index("website")])
                    if not vals[fields.index("website")]: return self.send_json({"error":"Site precisa ser link https válido"},400)
                if vals[fields.index("next_touch")] and not valid_date(vals[fields.index("next_touch")]):
                    return self.send_json({"error":"Próximo toque precisa ser data AAAA-MM-DD"},400)
                vals[4],vals[12]=sanitize_contact(vals[0],vals[4],vals[12])
                if vals[4] and not (12<=len(vals[4])<=13): return self.send_json({"error":"WhatsApp precisa de DDI+DDD+número; conferir antes de salvar"},400)
                if vals[3] and not re.fullmatch(r"@[A-Za-z0-9._]{1,30}",vals[3]): return self.send_json({"error":"Instagram precisa ser @ válido; conferir antes de salvar"},400)
                dup=None
                for r in c.execute("SELECT name,instagram,whatsapp FROM leads"):
                    if norm(r[0])==norm(vals[0]) or (vals[3] and norm(r[1])==norm(vals[3])) or (vals[4] and r[2]==vals[4]): dup=r; break
                if dup: return self.send_json({"error":f"Loja já está no CRM: {dup[0]}"},409)
                cur=c.execute(f"INSERT INTO leads({','.join(fields)},source,created_at,updated_at) VALUES({','.join('?'*len(fields))},?,?,?)",(*vals,"manual",now(),now()))
                c.execute("INSERT INTO history(lead_id,text,created_at) VALUES(?,?,?)",(cur.lastrowid,"Loja adicionada ao CRM.",now()))
                return self.send_json({"ok":True,"id":cur.lastrowid})
            if p.startswith("/api/leads/") and p.endswith("/update"):
                lid=safe_int(p.split("/")[3],-1); allowed={"name","niche","city","instagram","whatsapp","address","hours","rating","products","colors","website","status","notes","next_touch"}
                if any(v is not None and not isinstance(v,str) for k,v in data.items() if k in allowed):
                    return self.send_json({"error":"Campos da ficha precisam ser texto."},400)
                sets={k:clean_text(v) for k,v in data.items() if k in allowed}
                lead0=c.execute("SELECT name,instagram,whatsapp FROM leads WHERE id=?",(lid,)).fetchone()
                if not lead0: return self.send_json({"error":"loja não encontrada"},404)
                if "name" in sets and not sets["name"]: return self.send_json({"error":"Nome da loja não pode ficar vazio"},400)
                if "name" in sets and is_maria_gourmet(sets["name"]): return self.send_json({"error":"Maria Gourmet está fora do CRM; toque de 2026-12-18 não repetir"},409)
                if "instagram" in sets and sets["instagram"] and not re.fullmatch(r"@[A-Za-z0-9._]{1,30}",sets["instagram"]):
                    return self.send_json({"error":"Instagram precisa ser @ válido; conferir antes de salvar"},400)
                if "website" in sets and sets["website"]:
                    sets["website"]=safe_https_url(sets["website"])
                    if not sets["website"]: return self.send_json({"error":"Site precisa ser link https válido"},400)
                if "next_touch" in sets and sets["next_touch"] and not valid_date(sets["next_touch"]):
                    return self.send_json({"error":"Próximo toque precisa ser data AAAA-MM-DD"},400)
                if "status" in sets and sets["status"] not in {"nova","abordada","aprovada_para_abordar","respondeu","demo_pronto","demo_enviado","criando_site","fechada","perdida"}:
                    return self.send_json({"error":"status inválido"},400)
                if "whatsapp" in sets or "name" in sets:
                    current_wa=sets.get("whatsapp",lead0[2] or "")
                    clean_wa,extra=sanitize_contact(sets.get("name",lead0[0]),current_wa)
                    if "whatsapp" in sets or clean_wa!=(lead0[2] or ""): sets["whatsapp"]=clean_wa
                    if extra:
                        base_notes=sets.get("notes")
                        if base_notes is None:
                            row=c.execute("SELECT notes FROM leads WHERE id=?",(lid,)).fetchone(); base_notes=row[0] or ""
                        sets["notes"]=(base_notes+" "+extra).strip()[:2000] if extra not in base_notes else base_notes
                    if sets["whatsapp"] and not (12<=len(sets["whatsapp"])<=13): return self.send_json({"error":"WhatsApp precisa de DDI+DDD+número"},400)
                dup_name=sets.get("name",lead0[0]); dup_ig=sets.get("instagram",lead0[1] or ""); dup_wa=sets.get("whatsapp",lead0[2] or "")
                dup=None
                for r in c.execute("SELECT name,instagram,whatsapp FROM leads WHERE id<>?",(lid,)):
                    if norm(r[0])==norm(dup_name) or (dup_ig and norm(r[1])==norm(dup_ig)) or (dup_wa and r[2]==dup_wa): dup=r; break
                if dup: return self.send_json({"error":f"Loja já está no CRM: {dup[0]}"},409)
                if sets:
                    c.execute(f"UPDATE leads SET {','.join(k+'=?' for k in sets)},updated_at=? WHERE id=?",(*sets.values(),now(),lid))
                    c.execute("INSERT INTO history(lead_id,text,created_at) VALUES(?,?,?)",(lid,"Ficha atualizada: "+", ".join(sets),now()))
                return self.send_json({"ok":True})
            if p.startswith("/api/leads/") and p.endswith("/history"):
                lid=safe_int(p.split("/")[3],-1); text=str(data.get("text","")).strip()[:2000]
                if not c.execute("SELECT 1 FROM leads WHERE id=?",(lid,)).fetchone(): return self.send_json({"error":"loja não encontrada"},404)
                if not text: return self.send_json({"error":"Nota vazia."},400)
                recent=c.execute("SELECT 1 FROM history WHERE lead_id=? AND text=? AND created_at>=? LIMIT 1",(lid,text,now()-120)).fetchone()
                if not recent: c.execute("INSERT INTO history(lead_id,text,created_at) VALUES(?,?,?)",(lid,text,now()))
                return self.send_json({"ok":True,"deduplicated":bool(recent)})
            if p=="/api/jobs":
                unlock_stale_jobs(c)
                typ=str(data.get("type","")); lead_id=data.get("lead_id")
                if typ not in {"lead_search","enrich_lead","find_references","create_site"}: return self.send_json({"error":"Tipo de pedido inválido."},400)
                payload=data.get("payload") or {}
                if not isinstance(payload,dict): return self.send_json({"error":"Payload inválido."},400)
                if lead_id is not None:
                    lead_id=safe_int(lead_id,-1)
                    if lead_id<0 or not c.execute("SELECT 1 FROM leads WHERE id=?",(lead_id,)).fetchone():
                        return self.send_json({"error":"Loja não encontrada."},404)
                if typ in {"enrich_lead","find_references","create_site"} and not lead_id:
                    return self.send_json({"error":"Escolha uma loja para este pedido."},400)
                if typ=="create_site":
                    return self.send_json({"error":"Criação de demo só pela ficha da loja: escolha uma referência ou toque em Criar sem referência."},400)
                if typ=="enrich_lead":
                    payload={**payload,"instruction":"Levantar só dado com fonte. Devolver source e campos conferidos; campo inválido/vazio não apaga dado existente; WhatsApp/@ de outra loja é bloqueado."}
                if typ=="lead_search":
                    payload={**payload,"quantity":safe_qty(payload)}
                    if str(payload.get("filter","")) not in {"sem_site","site_fraco","sem_catalogo","so_instagram","precisa_whatsapp"}:
                        return self.send_json({"error":"Filtro de busca inválido. Toque em um filtro da lista."},400)
                    if str(payload.get("radius","")) not in {"5 km","10 km","20 km","40 km"}:
                        return self.send_json({"error":"Raio inválido. Toque em um raio da lista."},400)
                    if not str(payload.get("niche","")).strip() or not str(payload.get("city","")).strip():
                        return self.send_json({"error":"Escolha nicho e cidade tocando nas opções."},400)
                cache={"key":"","leads":[],"cached_at":0,"source":""}; priority=10
                if typ=="find_references":
                    if not lead_id: return self.send_json({"error":"Escolha uma loja para buscar referências."},400)
                    lead=c.execute("SELECT * FROM leads WHERE id=?",(lead_id,)).fetchone()
                    if not lead: return self.send_json({"error":"Loja não encontrada."},404)
                    fixed=ensure_fixed_reference(c,lead_id,lead["niche"])
                    total_refs=c.execute("SELECT COUNT(*) FROM refs WHERE lead_id=?",(lead_id,)).fetchone()[0]
                    if total_refs>=5:
                        return self.send_json({"ok":True,"id":None,"status":"done","stage":"pronto","progress":100,"deduplicated":True,"references_full":True,
                            "cached_leads":[],"cache_source":"","cached_at":0})
                    active=c.execute("SELECT * FROM jobs WHERE type='find_references' AND lead_id=? AND status IN ('pending','processing') ORDER BY id DESC LIMIT 1",(lead_id,)).fetchone()
                    if active:
                        return self.send_json({"ok":True,"id":active["id"],"status":active["status"],"stage":active["stage"],"progress":active["progress"],
                            "created_at":active["created_at"],"deduplicated":True,"cached_leads":[],"cache_source":"","cached_at":0})
                    payload={**payload,"niche":lead["niche"],"max_references":5,"already_have":total_refs,
                        "fixed_reference":fixed,"required_fields":["title","url","notes"],
                        "instruction":REFERENCE_SEARCH_INSTRUCTION}
                if typ=="lead_search":
                    priority=100; cache=cached_search(c,payload)
                    active=c.execute("SELECT * FROM jobs WHERE type='lead_search' AND cache_key=? AND status IN ('pending','processing') ORDER BY id DESC LIMIT 1",(cache["key"],)).fetchone()
                    if active:
                        return self.send_json({"ok":True,"id":active["id"],"status":active["status"],"stage":active["stage"],"progress":active["progress"],
                            "created_at":active["created_at"],"updated_at":active["updated_at"],"deduplicated":True,"worker_last_seen":worker_last_seen(c),"server_time":now(),"cached_leads":cache["leads"],"cache_source":cache["source"],"cached_at":cache["cached_at"]})
                if typ=="enrich_lead":
                    active=c.execute("SELECT * FROM jobs WHERE type='enrich_lead' AND lead_id=? AND status IN ('pending','processing') ORDER BY id DESC LIMIT 1",(lead_id,)).fetchone()
                    if active:
                        return self.send_json({"ok":True,"id":active["id"],"status":active["status"],"stage":active["stage"],"progress":active["progress"],"created_at":active["created_at"],"deduplicated":True,"cached_leads":[],"cache_source":"","cached_at":0})
                if typ=="lead_search" and payload.get("auto") is True:
                    # busca automática nova substitui as pendentes antigas: fila não entope com escolha velha
                    c.execute("UPDATE jobs SET status='error',stage='substituida',progress=100,error='Substituída por uma busca mais nova.',updated_at=? WHERE type='lead_search' AND status='pending' AND cache_key<>?",(now(),cache["key"]))
                cur=c.execute("INSERT INTO jobs(type,lead_id,payload,priority,stage,progress,cache_key,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?)",
                    (typ,lead_id,json.dumps(payload,ensure_ascii=False),priority,"na_fila",8,cache["key"],now(),now()))
                if lead_id: c.execute("INSERT INTO history(lead_id,text,created_at) VALUES(?,?,?)",(lead_id,f"Pedido criado: {dict(lead_search='buscar lojas',enrich_lead='levantar dados da loja',find_references='buscar referências',create_site='criar modelo demonstrativo').get(typ,typ)}. Aguardando worker.",now()))
                return self.send_json({"ok":True,"id":cur.lastrowid,"status":"pending","stage":"na_fila","progress":8,"created_at":now(),"updated_at":now(),"worker_last_seen":worker_last_seen(c),"server_time":now(),
                    "cached_leads":cache["leads"],"cache_source":cache["source"],"cached_at":cache["cached_at"]})
            if p.startswith("/api/refs/") and p.endswith("/choose"):
                unlock_stale_jobs(c)
                rid=safe_int(p.split("/")[3],-1); ref=c.execute("SELECT * FROM refs WHERE id=?",(rid,)).fetchone()
                if not ref: return self.send_json({"error":"Referência não encontrada."},404)
                if not valid_reference(dict(ref),ref["niche"]):
                    return self.send_json({"error":"Referência incompleta (nome, link https e motivo são obrigatórios). Busque referências de novo ou crie sem referência."},422)
                code,obj=queue_create_site(c,ref["lead_id"],ref,data)
                return self.send_json(obj,code)
            if p.startswith("/api/leads/") and p.endswith("/create-without-reference"):
                unlock_stale_jobs(c)
                lid=safe_int(p.split("/")[3],-1)
                code,obj=queue_create_site(c,lid,None,data)
                return self.send_json(obj,code)
            if p.startswith("/api/projects/") and p.endswith("/preview"):
                # Plano B rotulado: só Base44, e colar NÃO aprova compartilhar com a loja.
                pid=safe_int(p.split("/")[3],-1); url=safe_https_url(data.get("preview_url",""))
                pr=c.execute("SELECT * FROM projects WHERE id=?",(pid,)).fetchone()
                if not pr: return self.send_json({"error":"Projeto não encontrado."},404)
                if pr["status"]=="criando": return self.send_json({"error":"Demo ainda criando. Aguarde terminar ou dar erro antes do plano B."},409)
                if not is_base44_url(url): return self.send_json({"error":"Plano B aceita só link https do Base44 (…base44.app)."},400)
                c.execute("UPDATE projects SET preview_url=?,status='pronto',approved_for_share=0,updated_at=? WHERE id=?",(url,now(),pid))
                c.execute("INSERT INTO history(lead_id,text,created_at) VALUES(?,?,?)",(pr["lead_id"],f"Link Base44 (plano B) colado, aguardando aprovação para compartilhar: {url}",now()))
                return self.send_json({"ok":True,"approved_for_share":False})
            if p.startswith("/api/projects/") and p.endswith("/approve-share"):
                pid=safe_int(p.split("/")[3],-1); pr=c.execute("SELECT * FROM projects WHERE id=?",(pid,)).fetchone()
                if not pr: return self.send_json({"error":"Projeto não encontrado."},404)
                approved=data.get("approved") is True
                if approved and (pr["status"]!="pronto" or not is_base44_url(pr["preview_url"])):
                    return self.send_json({"error":"Só aprova demo pronto com link Base44 válido."},409)
                c.execute("UPDATE projects SET approved_for_share=?,updated_at=? WHERE id=?",(1 if approved else 0,now(),pid))
                c.execute("INSERT INTO history(lead_id,text,created_at) VALUES(?,?,?)",(pr["lead_id"],
                    ("Link do demo aprovado pelo Kaleb para compartilhar: " if approved else "Aprovação do link do demo retirada: ")+(pr["preview_url"] or ""),now()))
                return self.send_json({"ok":True,"approved_for_share":approved,"preview_url":pr["preview_url"]})
            if p.startswith("/api/leads/") and p.endswith("/whatsapp-sent"):
                # Registra só a ação do Kaleb ao abrir o WhatsApp DELE.
                # Não confirma envio, entrega nem leitura pela loja.
                lid=safe_int(p.split("/")[3],-1); mode=str(data.get("mode","demo"))
                if mode not in ("demo","permissao"): return self.send_json({"error":"Modo inválido."},400)
                lead0=c.execute("SELECT name,whatsapp,status,next_touch FROM leads WHERE id=?",(lid,)).fetchone()
                if not lead0: return self.send_json({"error":"loja não encontrada"},404)
                wa,_warn=sanitize_contact(lead0["name"],lead0["whatsapp"])
                if not wa: return self.send_json({"error":"WhatsApp inválido/não confirmado; conferir DDI+DDD+número antes de enviar"},409)
                if lead0["status"] in ("fechada","perdida"): return self.send_json({"error":"Loja fechada/perdida; não abordar."},409)
                if lead0["next_touch"] and lead0["next_touch"]>today_fortaleza().isoformat():
                    return self.send_json({"error":f"Toque já feito; próximo só em {lead0['next_touch']}. Não repetir antes."},409)
                touch=(today_fortaleza()+timedelta(days=3)).isoformat(); preview=""
                if mode=="demo":
                    if lead0["status"] not in ("respondeu","aprovada_para_abordar","demo_pronto","demo_enviado"):
                        return self.send_json({"error":"Loja ainda não respondeu/autorizou ver o modelo; peça permissão sem link primeiro"},409)
                    latest=c.execute("SELECT * FROM projects WHERE lead_id=? ORDER BY id DESC LIMIT 1",(lid,)).fetchone()
                    if latest and latest["status"]=="criando":
                        return self.send_json({"error":"Demo novo ainda criando; aguarde para não enviar link antigo sem querer"},409)
                    pr=c.execute("SELECT * FROM projects WHERE lead_id=? AND approved_for_share=1 AND preview_url<>'' ORDER BY id DESC LIMIT 1",(lid,)).fetchone()
                    if not pr or not is_base44_url(pr["preview_url"]):
                        return self.send_json({"error":"Demo sem link aprovado para compartilhar; confira e aprove o link antes de marcar como enviado"},409)
                    preview=pr["preview_url"]; status="demo_enviado"
                    text=f"Kaleb abriu o WhatsApp dele com o demo aprovado ({preview}) para enviar. Ação dele registrada, sem confirmação de envio/leitura pela loja. Próximo toque: {touch}."
                else:
                    if lead0["status"]=="demo_pronto": return self.send_json({"error":"Demo aguardando aprovação do Kaleb; não abordar no silêncio"},409)
                    status=lead0["status"] if lead0["status"] in ("respondeu","demo_enviado","criando_site","aprovada_para_abordar") else "abordada"
                    text=f"Kaleb abriu o WhatsApp dele para pedir permissão de mostrar o modelo (sem link). Ação dele registrada, sem confirmação de envio/leitura pela loja. Próximo toque: {touch}."
                c.execute("UPDATE leads SET status=?,next_touch=?,updated_at=? WHERE id=?",(status,touch,now(),lid))
                c.execute("INSERT INTO history(lead_id,text,created_at) VALUES(?,?,?)",(lid,text,now()))
                return self.send_json({"ok":True,"status":status,"next_touch":touch,"whatsapp":wa,"preview_url":preview,"confirmed_by_store":False})
        return self.send_json({"error":"Não encontrado."},404)

    def worker_progress(self,data):
        with db() as c: unlock_stale_jobs(c)
        jid=safe_int(data.get("id"),-1); stage=str(data.get("stage","buscando"))[:40]
        if stage not in {"buscando","coletando","conferindo_contato","validando","salvando"}:
            return self.send_json({"error":"Etapa inválida."},400)
        progress=max(5,min(95,safe_int(data.get("progress"),45) or 45))
        with db() as c:
            job=c.execute("SELECT * FROM jobs WHERE id=?",(jid,)).fetchone()
            if not job: return self.send_json({"error":"Pedido não encontrado."},404)
            if job["status"]!="processing": return self.send_json({"error":"Pedido não está em andamento; pegue o próximo da fila."},409)
            touch_worker(c); payload=json.loads(job["payload"] or "{}"); partial=[]
            if job["type"]=="lead_search":
                partial_in=data.get("partial_leads") or []
                if not isinstance(partial_in,list): return self.send_json({"error":"partial_leads precisa ser lista."},400)
                for item in partial_in[:safe_qty(payload)]:
                    lead=insert_found_lead(c,item,payload)
                    if lead: partial.append(lead)
                if partial: save_search_cache(c,payload,partial)
            c.execute("UPDATE jobs SET status='processing',stage=?,progress=?,updated_at=? WHERE id=?",(stage,progress,now(),jid))
        return self.send_json({"ok":True,"stage":stage,"progress":progress,"partial_leads":partial})

    def worker_complete(self,data):
        with db() as c: unlock_stale_jobs(c)
        jid=safe_int(data.get("id"),-1); status=data.get("status"); result=data.get("result") or {}
        if not isinstance(result,dict): return self.send_json({"error":"Resultado inválido."},400)
        if status not in {"done","error"}: return self.send_json({"error":"Status inválido."},400)
        with db() as c:
            job=c.execute("SELECT * FROM jobs WHERE id=?",(jid,)).fetchone()
            if not job: return self.send_json({"error":"Pedido não encontrado."},404)
            if job["status"]!="processing": return self.send_json({"error":"Pedido já encerrado ou ainda na fila; não sobrescrever resultado."},409)
            inserted_refs=skipped_refs=0; error_msg=str(data.get("error","") or result.get("error",""))[:2000]
            if status=="done" and job["type"]=="find_references":
                if not job["lead_id"]:
                    status="error"; error_msg="Busca de referências sem loja. Escolha uma loja e tente de novo."
                else:
                    lead=c.execute("SELECT niche FROM leads WHERE id=?",(job["lead_id"],)).fetchone()
                    ensure_fixed_reference(c,job["lead_id"],lead["niche"] if lead else "")
                    existing={str(r[0]).strip().lower().rstrip("/") for r in c.execute("SELECT url FROM refs WHERE lead_id=?",(job["lead_id"],))}
                    total_refs=c.execute("SELECT COUNT(*) FROM refs WHERE lead_id=?",(job["lead_id"],)).fetchone()[0]
                    refs_in=result.get("references") or []
                    if not isinstance(refs_in,list): refs_in=[]
                    for item in refs_in:
                        ref=valid_reference(item,lead["niche"] if lead else "")
                        if total_refs>=5 or not ref or ref["url"].lower().rstrip("/") in existing:
                            skipped_refs+=1; continue
                        c.execute("INSERT INTO refs(lead_id,title,url,niche,notes,created_at) VALUES(?,?,?,?,?,?)",
                          (job["lead_id"],ref["title"],ref["url"],ref["niche"],ref["notes"],now()))
                        existing.add(ref["url"].lower().rstrip("/")); total_refs+=1; inserted_refs+=1
                    if total_refs==0:
                        status="error"
                        error_msg="Agente terminou sem referência real válida (nome, link https e motivo). Nada foi inventado; pode tentar de novo."
            touch_worker(c)
            c.execute("UPDATE jobs SET status=?,stage=?,progress=?,result=?,error=?,updated_at=? WHERE id=?",
                (status,"pronto" if status=="done" else "erro",100,json.dumps(result,ensure_ascii=False),error_msg,now(),jid))
            if status=="done":
                if job["type"]=="lead_search":
                    payload=json.loads(job["payload"] or "{}"); found=[]
                    leads_in=result.get("leads") or []
                    if not isinstance(leads_in,list):
                        c.execute("UPDATE jobs SET status='error',stage='erro',progress=100,error=?,updated_at=? WHERE id=?",("Resultado de leads inválido: esperado lista.",now(),jid))
                        return self.send_json({"ok":True,"status":"error","error":"Resultado de leads inválido: esperado lista."})
                    for item in leads_in[:safe_qty(payload)]:
                        lead=insert_found_lead(c,item,payload)
                        if lead: found.append(lead)
                    save_search_cache(c,payload,found)
                elif job["type"]=="enrich_lead" and job["lead_id"]:
                    allowed=["instagram","whatsapp","address","hours","rating","products","colors","website","notes","source"]
                    sets={}
                    for k in allowed:
                        if not result.get(k): continue
                        v=safe_https_url(result[k]) if k=="website" else str(result[k])[:2000]
                        if k=="website" and not v: continue
                        sets[k]=v
                    if sets and not str(result.get("source","")).strip():
                        sets={}  # sem fonte, não sobrescreve ficha
                    lead_full=c.execute("SELECT * FROM leads WHERE id=?",(job["lead_id"],)).fetchone()
                    if "notes" in sets and lead_full and lead_full["notes"] and sets["notes"] not in lead_full["notes"]:
                        sets["notes"]=(lead_full["notes"]+" | Agente: "+sets["notes"])[:2000]
                    for field in ("instagram","whatsapp"):
                        if field in sets:
                            dup=c.execute(f"SELECT id FROM leads WHERE id<>? AND lower({field})=lower(?) LIMIT 1",(job["lead_id"],sets[field])).fetchone()
                            if dup: sets.pop(field)
                    lead0=c.execute("SELECT name FROM leads WHERE id=?",(job["lead_id"],)).fetchone()
                    if "instagram" in sets:
                        ig=str(sets["instagram"]).strip()
                        if re.fullmatch(r"@?[A-Za-z0-9._]{1,30}",ig): sets["instagram"]="@"+ig.lstrip("@")
                        else: sets.pop("instagram")
                    if "whatsapp" in sets and lead0:
                        sets["whatsapp"],extra=sanitize_contact(lead0[0],sets["whatsapp"],sets.get("notes",""))
                        if extra: sets["notes"]=extra
                        if not sets["whatsapp"]: sets.pop("whatsapp")
                    if sets:
                        c.execute(f"UPDATE leads SET {','.join(k+'=?' for k in sets)},updated_at=? WHERE id=?",(*sets.values(),now(),job["lead_id"]))
                        c.execute("INSERT INTO history(lead_id,text,created_at) VALUES(?,?,?)",(job["lead_id"],"Ficha levantada pelo agente: "+", ".join(sets)+". Conferir WhatsApp/@ antes de enviar.",now()))
                elif job["type"]=="find_references" and job["lead_id"]:
                    c.execute("INSERT INTO history(lead_id,text,created_at) VALUES(?,?,?)",(job["lead_id"],
                      f"Referências: {inserted_refs} nova(s) válida(s) salva(s)"+(f"; {skipped_refs} descartada(s) por inválida, duplicada ou teto de 5." if skipped_refs else "."),now()))
                elif job["type"]=="create_site":
                    payload=json.loads(job["payload"] or "{}"); pid=result.get("project_id") or payload.get("project_id")
                    html=str(result.get("html","")); preview_raw=str(result.get("preview_url","") or "").strip(); preview=safe_https_url(preview_raw)
                    if preview_raw and not is_base44_url(preview_raw):
                        status="error"; error_msg="Preview fora do Base44 recusado. Devolva preview_url só https://*.base44.app ou só HTML."
                        c.execute("UPDATE jobs SET status='error',stage='erro',progress=100,error=?,updated_at=? WHERE id=?",(error_msg,now(),jid))
                        pid0=payload.get("project_id")
                        if pid0: c.execute("UPDATE projects SET status='erro',updated_at=? WHERE id=?",(now(),pid0))
                        if job["lead_id"]: c.execute("UPDATE leads SET status=?,updated_at=? WHERE id=? AND status='criando_site'",(payload.get("previous_status") or "respondeu",now(),job["lead_id"]))
                        return self.send_json({"ok":True,"status":"error","error":error_msg})
                    if pid and safe_int(pid,-1)!=safe_int(payload.get("project_id"),-2): pid=payload.get("project_id")
                    # QA por DOM, sem comentários: palavra solta não aprova demo.
                    from html.parser import HTMLParser
                    class _QA(HTMLParser):
                        def __init__(self):
                            super().__init__(convert_charrefs=True);self.text=[];self.stack=[];self.thumb_letter=False;self.price_bad=False;self.img_bad=False;self.pages=set()
                        def handle_starttag(self,tag,attrs):
                            a={k.lower():(v or "") for k,v in attrs};self.stack.append((tag,a,[]))
                            ident=(a.get("id","")+" "+a.get("class","")+" "+a.get("data-page","")).lower()
                            for pg in ("inicial","catalogo","catálogo","produto","sacola","checkout","sobre","painel"):
                                if pg in ident: self.pages.add(pg)
                            if tag=="img":
                                label=(a.get("alt","")+" "+a.get("data-photo-label","")).lower()
                                if "foto ilustrativa" not in label and "foto real da loja" not in label: self.img_bad=True
                            style=a.get("style","").lower()
                            if "background-image" in style and a.get("data-photo-label","").lower() not in ("foto ilustrativa","foto real da loja"): self.img_bad=True
                        def handle_endtag(self,tag):
                            if not self.stack:return
                            t,a,texts=self.stack.pop();txt=" ".join(texts).strip()
                            cls=a.get("class","").lower()
                            if any(x in cls for x in ("thumb","avatar","initial")) and re.fullmatch(r"[A-Za-zÀ-ÿ]",txt): self.thumb_letter=True
                            if re.search(r"R\$\s*\d",txt) and a.get("data-price-confirmed","").lower()!="true" and not any(x[1].get("data-price-confirmed","").lower()=="true" for x in self.stack):
                                # preço em filho de elemento confirmado é aceito; solto/comentário não
                                if tag in ("p","span","b","strong","div","li","td","h1","h2","h3","h4"): self.price_bad=True
                            if self.stack: self.stack[-1][2].append(txt)
                        def handle_data(self,data):
                            if data.strip(): self.text.append(data.strip())
                            if self.stack: self.stack[-1][2].append(data.strip())
                    qa=_QA()
                    try: qa.feed(html)
                    except Exception: pass
                    visible=" ".join(qa.text).lower()
                    chosen_pages=[norm(x) for x in (payload.get("pages") or [])]
                    missing=[pg for pg in chosen_pages if pg not in qa.pages and pg not in visible]
                    # sacola/checkout/painel escolhidos exigem estrutura, não só palavra
                    structural_missing=[pg for pg in chosen_pages if pg in ("sacola","checkout","painel") and pg not in qa.pages]
                    if html and (("demonstrativo" not in visible) or missing or structural_missing or qa.thumb_letter or qa.price_bad or qa.img_bad):
                        status="error"; error_msg="Demo reprovado no QA automático: aviso demonstrativo visível, páginas escolhidas como seção/rota, foto rotulada por imagem, nada de letra no lugar de foto e preço só em elemento data-price-confirmed=true com fonte ou Consultar valor. Corrija e tente de novo."
                        c.execute("UPDATE jobs SET status='error',stage='erro',progress=100,error=?,updated_at=? WHERE id=?",(error_msg,now(),jid))
                        if pid: c.execute("UPDATE projects SET status='erro',updated_at=? WHERE id=?",(now(),pid))
                        if job["lead_id"]:
                            c.execute("UPDATE leads SET status=?,updated_at=? WHERE id=? AND status='criando_site'",(payload.get("previous_status") or "respondeu",now(),job["lead_id"]))
                            c.execute("INSERT INTO history(lead_id,text,created_at) VALUES(?,?,?)",(job["lead_id"],"Demo reprovado no QA automático. "+error_msg,now()))
                        return self.send_json({"ok":True,"status":"error","error":error_msg})
                    if not html and not preview:
                        status="error"; error_msg="Agente terminou sem link Base44 nem HTML do demo. Nada foi marcado como pronto; pode tentar de novo."
                        c.execute("UPDATE jobs SET status='error',stage='erro',progress=100,error=?,updated_at=? WHERE id=?",(error_msg,now(),jid))
                        if pid: c.execute("UPDATE projects SET status='erro',updated_at=? WHERE id=?",(now(),pid))
                        if job["lead_id"]: c.execute("UPDATE leads SET status=?,updated_at=? WHERE id=? AND status='criando_site'",(payload.get("previous_status") or "respondeu",now(),job["lead_id"]))
                        return self.send_json({"ok":True,"status":"error","error":error_msg})
                    if pid:
                        c.execute("UPDATE projects SET status='pronto',preview_url=?,approved_for_share=0,html=?,updated_at=? WHERE id=?",
                          (preview,html,now(),pid))
                    if job["lead_id"]: c.execute("UPDATE leads SET status='demo_pronto',updated_at=? WHERE id=?",(now(),job["lead_id"]))
                if job["lead_id"]:
                    c.execute("INSERT INTO history(lead_id,text,created_at) VALUES(?,?,?)",(job["lead_id"],f"Concluído: {dict(lead_search='buscar lojas',enrich_lead='levantar dados da loja',find_references='buscar referências',create_site='criar modelo demonstrativo').get(job['type'],job['type'])}.",now()))
            if status=="error" and job["type"]=="create_site":
                try: payload=json.loads(job["payload"] or "{}")
                except Exception: payload={}
                if payload.get("project_id"): c.execute("UPDATE projects SET status='erro',updated_at=? WHERE id=? AND status='criando'",(now(),payload["project_id"]))
                if job["lead_id"]: c.execute("UPDATE leads SET status=?,updated_at=? WHERE id=? AND status='criando_site'",(payload.get("previous_status") or "respondeu",now(),job["lead_id"]))
            if status=="error" and job["lead_id"]:
                c.execute("INSERT INTO history(lead_id,text,created_at) VALUES(?,?,?)",(job["lead_id"],
                  f"Não concluiu ({job['type']}): {error_msg or 'erro sem detalhe do agente.'} Pode tentar de novo.",now()))
        return self.send_json({"ok":True,"status":status,"inserted_references":inserted_refs,"skipped_references":skipped_refs})

if __name__=="__main__":
    init(); print(f"Vitrine SaaS em http://0.0.0.0:{PORT}")
    ThreadingHTTPServer(("0.0.0.0",PORT),H).serve_forever()
