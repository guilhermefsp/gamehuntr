"""Haiku review page: matcher setup (model, prompts, schema) + every product_lookups
decision, filterable, with corrections exported as JSON.

  uv run python scripts/haiku_review.py [OUT.html]       # default data/haiku_review.html
  uv run python scripts/haiku_review.py --apply FILE.json # apply corrections from the page
"""
import argparse
import asyncio
import html
import json
import re
from datetime import datetime
from pathlib import Path

from sqlalchemy import select, text

from src import asin_matcher as am
from src.database import AsyncSessionLocal
from src.jobs import store_review, store_sync
from src.models import StoreOffer
from src.scrapers import stores as registry

KEY_MATCH = """case when :k like 'ean:%' then l.ean = substr(:k, 5)
    else l.store_id = (select id from stores where base_url = 'https://' || split_part(:k, ':', 2))
         and l.store_product_id = split_part(:k, ':', 3) end"""
DROP_SQL = text(f"""
    with d as (select l.id from listings l where {KEY_MATCH} and l.game_id is distinct from :g),
    h as (delete from price_history where listing_id in (select id from d))
    delete from listings where id in (select id from d)
""")

SQL = text("""
    select pl.key, pl.title, pl.status, pl.game_id, g.title, g.ludopedia_link, pl.detail,
           pl.attempts, pl.attempted_at, g.is_expansion, b.title,
           g.original_title, g.bgg_type, g.base_source, g.base_conflict,
           (select json_agg(json_build_object('s', s.name, 'p', l.price_brl, 'u', l.url, 'used', l.used))
            from listings l join stores s on s.id = l.store_id
            where case when pl.key like 'ean:%' then l.ean = substr(pl.key, 5)
                  else s.base_url = 'https://' || split_part(pl.key, ':', 2)
                       and l.store_product_id = split_part(pl.key, ':', 3) end)
    from product_lookups pl left join games g on g.ludopedia_id = pl.game_id
    left join games b on b.ludopedia_id = g.base_game_id
    order by pl.attempted_at desc
""")

PIPELINE = [
    "EAN já em game_eans",
    "cache product_lookups (key = ean:… ou plataforma:host:id)",
    "cache por título (veredito de outro produto com mesmo título)",
    "título normalizado idêntico a um jogo",
    "Haiku: extrai (jogo? acessório? expansão? termos) → busca Ludopedia → escolhe candidato",
    "acessório: liga no jogo base (se a Ludopedia lista como expansão, sobe para o base)",
    "enrich_games (depois): nome original, BGG estrito (nome exato + ano), jogo base: BGG > página Ludopedia > nome",
    "EAN destoante (nome diferente dos outros do mesmo EAN) → usa chave por loja, não ensina EAN",
]


ACC_WORDS = re.compile(r"\b(kit|moedas?|coins?|sleeves?|shields?|insert|organizador|3ds?|tokens?|"
                       r"playmat|tapete|dashboard|upgrade|brinde|dados|dice)\b", re.I)


def warnings(st, t, g, bgg_type, conflict) -> list[str]:
    """Review signals (not stored): BGG type vs Haiku, accessory-looking title on a game."""
    w = []
    if bgg_type == "boardgameaccessory":  # Haiku linked to an accessory entry, not the game
        w.append("BGG discorda")
    if conflict:
        w.append("fontes discordam")
    m = ACC_WORDS.search(t or "")
    if st == "matched" and m and not re.search(rf"\b{re.escape(m.group(0))}\b", g or "", re.I):
        w.append("título parece acessório")
    return w


async def product_links(s) -> dict[str, list[dict]]:
    """lookup key -> the product's pages in the last store_offers snapshot (any age)."""
    by_store: dict[str, list[dict]] = {}
    for o in (await s.execute(select(StoreOffer))).scalars():
        by_store.setdefault(o.store, []).append(o.to_offer())
    cats = [store_sync.StoreCatalog(st, by_store[st["name"]]) for st in registry.STORES if st["name"] in by_store]
    outliers = store_sync.ean_outliers(cats)
    links: dict[str, list[dict]] = {}
    for c in cats:
        for o in c.offers:
            key = store_sync.lookup_key(o, c.store["host"], c.store["platform"], outliers)
            links.setdefault(key, []).append({"s": c.store["name"], "u": o["url"], "p": o["price_brl"]})
    return links


STORE_BY_HOST = {st["host"]: st["name"] for st in registry.STORES}


def origins(key: str, pages: list[dict], listed: list[dict]) -> list[str]:
    """Stores the product comes from: its pages, its listings, else the key's host."""
    names = {p["s"] for p in pages} | {o["s"] for o in listed}
    if not key.startswith("ean:"):
        host = key.split(":")[1]
        names.add(STORE_BY_HOST.get(host, host))
    return sorted(names)


async def rows() -> list[dict]:
    async with AsyncSessionLocal() as s:
        res = (await s.execute(SQL)).all()
        links = await product_links(s)
    return [{"k": k, "t": t, "st": st, "gid": gid, "g": g, "gl": gl, "d": d, "n": n,
             "at": at.strftime("%Y-%m-%d %H:%M") if at else "", "x": x, "b": b, "go": go,
             "bt": bt, "bs": bs, "w": warnings(st, t, g, bt, bc), "o": o or [],
             "pl": links.get(k, []), "src": origins(k, links.get(k, []), o or [])}
            for k, t, st, gid, g, gl, d, n, at, x, b, go, bt, bs, bc, o in res]


def setup_html() -> str:
    pre = lambda s: f"<pre>{html.escape(s)}</pre>"
    fields = "".join(f"<li><b>{n}</b>: {html.escape(f.description or '')}</li>"
                     for n, f in am.Extraction.model_fields.items())
    pick = "".join(f"<li><b>{n}</b>: {html.escape(f.description or '')}</li>"
                   for n, f in am.Pick.model_fields.items())
    steps = "".join(f"<li>{html.escape(p)}</li>" for p in PIPELINE)
    return (f"<p>Modelo <b>{am.MODEL}</b>, effort low, até {am.MAX_CANDIDATES} candidatos. "
            f"Só aceita pick com confidence=high. Preço mínimo R$ {store_sync.MIN_PRICE}.</p>"
            f"<h3>Pipeline</h3><ol>{steps}</ol>"
            f"<h3>1. Extração</h3>{pre(am._EXTRACT_SYSTEM)}<ul>{fields}</ul>"
            f"<h3>2. Escolha (jogo)</h3>{pre(am._PICK_SYSTEM)}"
            f"<h3>2. Escolha (acessório)</h3>{pre(am._ACCESSORY_PICK_SYSTEM)}<ul>{pick}</ul>")


def build(out: Path) -> None:
    data = asyncio.run(rows())
    page = (TEMPLATE.replace("__SETUP__", setup_html())
            .replace("__GEN__", datetime.now().strftime("%Y-%m-%d %H:%M"))
            .replace("__DATA__", json.dumps(data, ensure_ascii=False, default=str).replace("</", "<\\/")))
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(page)
    print(f"{len(data)} decisões -> {out}")


async def _drop_listings(key: str, keep_game: int | None) -> int:
    """Delete listings (+ history) of a product not on keep_game; next sync recreates."""
    async with AsyncSessionLocal() as s:
        n = (await s.execute(DROP_SQL, {"k": key, "g": keep_game})).rowcount
        await s.commit()
    return n


async def apply(path: Path) -> None:
    for c in json.loads(path.read_text()):
        k, act = c["key"], c["action"]
        if act in ("link", "accessory"):
            g = await (store_review.link_manually if act == "link" else store_review.mark_accessory)(k, c["url"])
            if not g:
                print(f"link   {k}: JOGO NÃO ENCONTRADO")
                continue
            msg = f"-> {g.title}"
            n = await _drop_listings(k, g.ludopedia_id if act == "link" else None)
        else:
            await (store_review.ignore if act == "ignore" else store_review.retry)(k)
            msg, n = "", await _drop_listings(k, None)
        print(f"{act:6} {k} {msg} ({n} anúncios removidos)")


TEMPLATE = """<!DOCTYPE html><html lang="pt-BR"><head><meta charset="utf-8">
<title>Revisão Haiku</title><style>
body{font:14px system-ui,sans-serif;margin:0;color:#222;background:#fafafa}
header{position:sticky;top:0;background:#fff;border-bottom:1px solid #ddd;padding:8px 16px;z-index:1}
main{padding:0 16px 80px}details{margin:12px 0;background:#fff;border:1px solid #ddd;padding:8px 12px}
pre{white-space:pre-wrap;background:#f3f3f3;padding:8px}
input,select,button{font:inherit;padding:3px 6px}.chip{margin-right:4px}
table{border-collapse:collapse;width:100%;background:#fff}
td,th{border-bottom:1px solid #eee;padding:4px 6px;text-align:left;vertical-align:top}
th{background:#f3f3f3;position:sticky;top:46px}
.st{font-size:12px;padding:1px 6px;border-radius:8px;color:#fff}
.matched{background:#2a7}.no_match{background:#c80}.not_game{background:#888}.accessory{background:#57c}.conflict,.error{background:#c33}
tr.ok{opacity:.45}tr.fix{background:#fff4d6}.k{color:#999;font-size:11px}.warn{color:#c33;font-size:12px;font-weight:600}.small{font-size:12px;color:#666}
#bar{position:fixed;bottom:0;left:0;right:0;background:#222;color:#fff;padding:8px 16px}
</style></head><body>
<header><b>Revisão Haiku</b> <span class="small">gerado __GEN__</span> &nbsp;
<span id="chips"></span>
<input id="q" placeholder="buscar título/jogo/motivo" size="28">
<select id="src"><option value="">todas as lojas</option><option value="-">sem loja</option></select>
<label><input type="checkbox" id="hideok" checked> ocultar revisados</label>
<label><input type="checkbox" id="manual"> incluir manuais</label>
<label><input type="checkbox" id="warn"> só alertas</label>
<span id="count" class="small"></span></header>
<main><details><summary><b>Setup do Haiku</b></summary>__SETUP__</details>
<table><thead><tr><th></th><th>status</th><th>produto</th><th>→ jogo</th><th>motivo Haiku</th><th>anúncios publicados</th><th>quando</th><th>corrigir</th></tr></thead>
<tbody id="tb"></tbody></table><p id="more"></p></main>
<div id="bar"><span id="nfix">0 correções</span> &nbsp;
<button id="dl">Baixar correções.json</button> <button id="clr">Limpar correções</button>
<span class="small">aplicar: uv run python scripts/haiku_review.py --apply correcoes.json</span></div>
<script>
const D=__DATA__, LS='haiku_review_v1';
const S=JSON.parse(localStorage[LS]||'{"ok":{},"fix":{}}'); const save=()=>localStorage[LS]=JSON.stringify(S);
const esc=s=>String(s??'').replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'})[c]);

const sts=[...new Set(D.map(r=>r.st))]; const on=new Set(sts);
document.getElementById('chips').innerHTML=sts.map(s=>`<label class="chip"><input type="checkbox" data-s="${s}" checked> <span class="st ${s}">${s} <b data-n="${s}"></b></span></label>`).join('');
[...new Set(D.flatMap(r=>r.src))].sort().forEach(h=>document.getElementById('src').insertAdjacentHTML('beforeend',`<option>${esc(h)}</option>`));
let LIMIT=300;
function render(){
  const q=document.getElementById('q').value.toLowerCase(), sv=document.getElementById('src').value,
    hide=document.getElementById('hideok').checked, wo=document.getElementById('warn').checked, man=document.getElementById('manual').checked;
  const base=D.filter(r=>(!sv||(sv==='-'?!r.src.length:r.src.includes(sv)))&&(man||r.d!=='manual')&&(!wo||r.w.length)&&!(hide&&S.ok[r.k])
    &&(!q||[r.t,r.g,r.d,r.k].join(' ').toLowerCase().includes(q)));
  const rs=base.filter(r=>on.has(r.st));
  sts.forEach(s=>document.querySelector(`[data-n="${s}"]`).textContent=base.filter(r=>r.st===s).length);
  document.getElementById('count').textContent=rs.length+' linhas';
  document.getElementById('tb').innerHTML=rs.slice(0,LIMIT).map(r=>{
    const f=S.fix[r.k], o=r.o.map(x=>`<a href="${esc(x.u)}" target="_blank">${esc(x.s)}</a> R$${x.p}${x.used?' (usado)':''}`).join('<br>');
    const g=(r.g?(r.gl?`<a href="${esc(r.gl)}" target="_blank">${esc(r.g)}</a>`:esc(r.g)):'')
      +(r.go&&r.go!==r.g?`<div class="small">${esc(r.go)}</div>`:'')
      +(r.st==='accessory'&&r.g?'<div class="small">acessório para este jogo</div>':r.x||r.b?`<div class="small">${r.bt==='boardgameaccessory'?'acessório':'expansão'} de ${esc(r.b||'?')}${r.bs?' ('+r.bs+')':''}</div>`:'')
      +r.w.map(w=>`<div class="warn">⚠ ${w}</div>`).join('');
    return `<tr data-k="${esc(r.k)}" class="${S.ok[r.k]?'ok':''} ${f?'fix':''}">
<td><input type="checkbox" class="okc" title="revisado/ok" ${S.ok[r.k]?'checked':''}></td>
<td><span class="st ${r.st}">${r.st}</span></td>
<td>${esc(r.t)}${r.pl.length?`<div class="small">🔗 ${r.pl.map(x=>`<a href="${esc(x.u)}" target="_blank">${esc(x.s)}</a> R$${x.p}`).join(' · ')}</div>`:'<div class="small">sem página no último catálogo</div>'}<div class="k">${esc(r.k)}</div></td><td>${g}</td>
<td class="small">${esc(r.d)}${r.n>1?` <i>(${r.n} tentativas)</i>`:''}</td>
<td class="small">${o}</td><td class="small">${r.at}</td>
<td>${f?`<b>${f.action}</b> ${esc(f.url||'')} <button class="undo">desfazer</button>`:
`<input class="url" placeholder="URL ludopedia.com.br/jogo/…" size="22"> <button class="link">ligar</button>
<button class="acc" title="acessório do jogo da URL (jogo base)">acessório</button>
<button class="ign" title="não é jogo">ignorar</button> <button class="ret" title="Haiku tenta de novo">re-tentar</button>`}</td></tr>`}).join('');
  document.getElementById('more').innerHTML=rs.length>LIMIT?`<button id="mo">mostrar mais (${rs.length-LIMIT})</button>`:'';
  document.getElementById('nfix').textContent=Object.keys(S.fix).length+' correções';
}
document.addEventListener('change',e=>{
  if(e.target.dataset.s){e.target.checked?on.add(e.target.dataset.s):on.delete(e.target.dataset.s);render()}
  else if(e.target.classList.contains('okc')){const k=e.target.closest('tr').dataset.k;e.target.checked?S.ok[k]=1:delete S.ok[k];save();render()}
  else if(['src','hideok','manual','warn'].includes(e.target.id))render();
});
document.getElementById('q').addEventListener('input',render);
document.addEventListener('click',e=>{
  const tr=e.target.closest('tr'), k=tr&&tr.dataset.k, c=e.target.classList;
  if(e.target.id==='mo'){LIMIT+=300;return render()}
  if(e.target.id==='clr'){if(confirm('Limpar correções?')){S.fix={};save();render()}return}
  if(e.target.id==='dl'){const a=document.createElement('a');
    a.href=URL.createObjectURL(new Blob([JSON.stringify(Object.entries(S.fix).map(([key,v])=>({key,...v})),null,1)],{type:'application/json'}));
    a.download='correcoes.json';a.click();return}
  if(!k)return;
  if(c.contains('link')||c.contains('acc')){const u=tr.querySelector('.url').value.trim();if(!/ludopedia\\.com\\.br\\/jogo\\//.test(u))return alert('Cole uma URL ludopedia.com.br/jogo/...');S.fix[k]={action:c.contains('acc')?'accessory':'link',url:u}}
  else if(c.contains('ign'))S.fix[k]={action:'ignore'};
  else if(c.contains('ret'))S.fix[k]={action:'retry'};
  else if(c.contains('undo'))delete S.fix[k];
  else return;
  S.ok[k]=1;save();render();
});
render();
</script></body></html>"""


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("out", nargs="?", default="data/haiku_review.html")
    ap.add_argument("--apply", metavar="FILE")
    a = ap.parse_args()
    asyncio.run(apply(Path(a.apply))) if a.apply else build(Path(a.out))
