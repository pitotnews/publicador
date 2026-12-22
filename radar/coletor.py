"""Coletor de notícias do Pitot News.

Lê todos os feeds RSS/Atom de automacao/fontes.json, junta as matérias recentes, remove repetidas
e grava o resultado do dia em dados/coletas/AAAA-MM-DD.json (para a triagem do Claude).

Uso:
  python3 automacao/coletor.py            # coleta das últimas 36 horas
  python3 automacao/coletor.py --horas 72 # janela maior
  python3 automacao/coletor.py --testar   # só testa cada feed e mostra quantas matérias trouxe
Só usa a biblioteca padrão do Python: nada para instalar.
"""
import argparse
import html
import json
import re
import sys
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
FONTES = RAIZ / "automacao" / "fontes.json"
SAIDA = RAIZ / "dados" / "coletas"
AGENTE = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) PitotNewsLeitorRSS/1.0"
NS = {"atom": "http://www.w3.org/2005/Atom", "media": "http://search.yahoo.com/mrss/",
      "content": "http://purl.org/rss/1.0/modules/content/", "dc": "http://purl.org/dc/elements/1.1/"}


def baixar(url, tempo=20):
    req = urllib.request.Request(url, headers={"User-Agent": AGENTE, "Accept": "application/rss+xml, application/atom+xml, application/xml, text/xml, */*"})
    with urllib.request.urlopen(req, timeout=tempo) as r:
        return r.read()


def limpar(texto, limite=600):
    if not texto:
        return ""
    texto = re.sub(r"<[^>]+>", " ", html.unescape(texto))
    texto = re.sub(r"\s+", " ", texto).strip()
    return texto[:limite]


def data(texto):
    if not texto:
        return None
    texto = texto.strip()
    try:
        d = parsedate_to_datetime(texto)
    except (TypeError, ValueError):
        try:
            d = datetime.fromisoformat(texto.replace("Z", "+00:00"))
        except ValueError:
            return None
    if d.tzinfo is None:
        d = d.replace(tzinfo=timezone.utc)
    return d.astimezone(timezone.utc)


def url_normal(u):
    """Remove parâmetros de rastreamento (utm etc.) para achar a mesma matéria em links diferentes."""
    p = urllib.parse.urlsplit(u.strip())
    q = [(k, v) for k, v in urllib.parse.parse_qsl(p.query) if not k.lower().startswith(("utm_", "fbclid", "gclid", "ref"))]
    return urllib.parse.urlunsplit((p.scheme, p.netloc.lower().removeprefix("www."), p.path.rstrip("/"), urllib.parse.urlencode(q), ""))


def imagem_do_item(item):
    """Imagem que o próprio feed indica. Serve SÓ como pista (ex.: achar a foto oficial).
    Nunca é usada no post sem checar a licença."""
    for tag in ("media:content", "media:thumbnail"):
        el = item.find(tag, NS)
        if el is not None and el.get("url"):
            return el.get("url")
    el = item.find("enclosure")
    if el is not None and (el.get("type") or "").startswith("image"):
        return el.get("url")
    return None


def ler_feed(fonte):
    """Devolve (fonte, lista_de_materias, erro)."""
    try:
        raiz = ET.fromstring(baixar(fonte["url"]))
    except Exception as e:  # noqa: BLE001 — um feed quebrado não pode parar a coleta
        return fonte, [], f"{type(e).__name__}: {e}"[:160]
    materias = []
    # Aceita RSS 2.0, RSS 1.0 (RDF) e Atom, olhando só o nome local das tags
    local = lambda el: el.tag.rsplit("}", 1)[-1]
    itens = [el for el in raiz.iter() if local(el) in ("item", "entry")]
    for it in itens:
        filhos = {}
        for f in it:
            filhos.setdefault(local(f), f)
        txt = lambda *nomes: next(((filhos[n].text or "") for n in nomes if n in filhos and (filhos[n].text or "").strip()), "")
        titulo = txt("title")
        link = ""
        for f in it:
            if local(f) == "link":
                if f.get("href") and f.get("rel", "alternate") == "alternate":
                    link = f.get("href")
                    break
                if (f.text or "").strip():
                    link = f.text
                    break
        if not link and txt("guid").startswith("http"):
            link = txt("guid")
        resumo = txt("description", "summary", "encoded", "content")
        quando = txt("pubDate", "published", "date", "updated")
        titulo = limpar(titulo, 300)
        if not titulo or not link:
            continue
        d = data(quando)
        materias.append({
            "titulo": titulo,
            "link": link.strip(),
            "resumo": limpar(resumo),
            "publicado": d.isoformat() if d else None,
            "fonte": fonte["nome"],
            "area": fonte["area"],
            "pais": fonte.get("pais", ""),
            "imagem_do_feed": imagem_do_item(it),
        })
    return fonte, materias, None


def chave_titulo(t):
    t = re.sub(r"[^a-z0-9áéíóúâêôãõç ]", "", t.lower())
    return " ".join(sorted(set(w for w in t.split() if len(w) > 3)))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--horas", type=int, default=36)
    ap.add_argument("--testar", action="store_true")
    args = ap.parse_args()

    config = json.loads(FONTES.read_text(encoding="utf-8"))
    fontes = list(config["feeds"])
    for busca in config.get("google_news", []):
        q = urllib.parse.quote(busca["busca"])
        hl, gl, ceid = ("pt-BR", "BR", "BR:pt-419") if busca.get("idioma") == "pt" else ("en-US", "US", "US:en")
        fontes.append({"nome": f"Google Notícias: {busca['busca']}", "area": busca["area"],
                       "pais": gl, "url": f"https://news.google.com/rss/search?q={q}+when:2d&hl={hl}&gl={gl}&ceid={ceid}"})

    with ThreadPoolExecutor(max_workers=16) as ex:
        resultados = list(ex.map(ler_feed, fontes))

    if args.testar:
        for fonte, materias, erro in sorted(resultados, key=lambda r: -len(r[1])):
            print(f"{'ERRO' if erro else 'ok  '} {len(materias):4d}  {fonte['nome'][:45]:45s} {erro or ''}")
        print(f"\n{sum(1 for r in resultados if not r[2])}/{len(resultados)} feeds funcionando")
        return

    limite = datetime.now(timezone.utc) - timedelta(hours=args.horas)
    vistos_url, vistos_titulo, todas, erros = set(), {}, [], []
    for fonte, materias, erro in resultados:
        if erro:
            erros.append({"fonte": fonte["nome"], "erro": erro})
        for m in materias:
            if m["publicado"] and datetime.fromisoformat(m["publicado"]) < limite:
                continue
            u = url_normal(m["link"])
            k = chave_titulo(m["titulo"])
            if u in vistos_url:
                continue
            if k and k in vistos_titulo:          # mesma matéria em outro site: guarda como fonte extra
                vistos_titulo[k].setdefault("outras_fontes", []).append({"fonte": m["fonte"], "link": m["link"]})
                continue
            vistos_url.add(u)
            if k:
                vistos_titulo[k] = m
            todas.append(m)

    todas.sort(key=lambda m: m["publicado"] or "", reverse=True)
    for i, m in enumerate(todas, 1):
        m["id"] = i
    hoje = datetime.now().strftime("%Y-%m-%d")
    SAIDA.mkdir(parents=True, exist_ok=True)
    destino = SAIDA / f"{hoje}.json"
    destino.write_text(json.dumps({
        "coletado_em": datetime.now().isoformat(timespec="seconds"),
        "janela_horas": args.horas,
        "feeds_ok": sum(1 for r in resultados if not r[2]),
        "feeds_total": len(resultados),
        "erros": erros,
        "materias": todas,
    }, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"{len(todas)} matérias de {sum(1 for r in resultados if not r[2])}/{len(resultados)} feeds -> {destino.relative_to(RAIZ)}")


if __name__ == "__main__":
    sys.exit(main())
