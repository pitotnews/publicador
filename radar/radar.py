"""Radar do Pitot News: lê as notícias, acha o assunto de engenharia que VÁRIOS sites estão dando ao mesmo tempo e avisa no celular (ntfy).
Só biblioteca padrão. Roda no GitHub (radar.yml) e no Mac (LaunchAgent). Os dois veem o que já foi avisado (histórico do ntfy + dados/radar.json).

  python3 radar.py                       # mostra o que acharia agora, sem avisar
  python3 radar.py --avisar              # avisa de verdade (código em NTFY_TOPICO ou no arquivo `topico` ao lado)
  python3 radar.py --dados A.json --em 2026-12-22T17:30   # simula um horário passado
"""
import argparse, json, math, os, re, sys, unicodedata, urllib.parse, urllib.request
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

AQUI = Path(__file__).resolve().parent
for p in (AQUI, AQUI.parent):
    if (p / "coletor.py").exists(): sys.path.insert(0, str(p)); FEEDS = p / "fontes.json"; break
import coletor

BRASILIA = timezone(timedelta(hours=-3))
NTFY = "https://ntfy.sh/"
HISTORICO_WEB = "https://raw.githubusercontent.com/{}/main/dados/radar.json"
JANELA, MAX_DIA, NOTA_AVISO, NOTA_ENORME = 4, 3, 15, 26      # horas; avisos por dia; nota mínima; nota que fura o silêncio
BUSCAS = ["SpaceX OR Starship OR foguete", "NASA OR satélite OR astronautas OR telescópio", "Embraer OR Boeing OR Airbus", "avião OR aeronave", "ponte OR barragem OR túnel OR viaduto",
          "usina OR nuclear OR reator OR apagão", "engenharia OR engenheiros", "maior do mundo OR recorde mundial OR inédito engenharia", "trem OR navio OR submarino"]
BUSCAS_EN = ["rocket OR SpaceX OR NASA OR spacecraft", "bridge OR dam OR tunnel OR skyscraper engineering", "world's largest OR \"first time\" engineering", "Boeing OR Airbus OR aircraft"]
TEMA = re.compile(r"foguete|rocket|starship|spacex|nasa\b|sat[ée]lite|astronaut|espacial|spacecraft|\blua\b|\bmoon\b|\bmarte\b|\bmars\b|avi[ãõ]|aeronave|aircraft|airliner|boeing|airbus|embraer|\bjato|supers[ôo]n|"
                  r"\bponte|\bbridge|barragem|\bdam\b|t[úu]nel|tunnel|viaduto|arranha-c|skyscraper|\busina|nuclear|\breator|reactor|fus[ãa]o|fusion|apag[ãa]o|blackout|hidrel|engenh|engineer|"
                  r"\btrem\b|\btrens\b|ferrovi|metr[ôo]\b|railway|\bnavio|submarin|turbina|turbine|e[óo]lic|rob[ôo]|robot|telesc|carro voador|evtol|plataforma de petr", re.I)
FORTE = re.compile(r"primeira vez|1ª|pela primeira|first[- ]ever|first time|for the first|hist[óo]ric|recorde|record\b|maior do mundo|world'?s (?:largest|biggest|longest|first)|in[ée]dit|explod|explos|explosion|desab|colaps|collapse|rompe", re.I)
BRASIL = re.compile(r"brasil|brazil|nordeste|embraer|petrobras|itaipu|angra|alc[âa]ntara|\bfab\b|s[ãa]o paulo|\brio\b|bahia|cear[áa]|pernambuco|para[íi]ba|minas", re.I)
CERTO = re.compile(r"foguete|rocket|starship|spacex|avi[ãõ]|boeing|nuclear|\bnasa\b", re.I)          # temas que já renderam no perfil
FORA = re.compile(r"\bbolsonaro|\blula\b|\btrump\b|elei[çc]|\bstf\b|deputad|senador|prefeit|vereador|\ba[çc][õo]es\b|\bshares\b|stock|dividend|hor[óo]scopo|futebol|\bgol\b|bbb|novela|oferta|desconto|\bdeal\b|cupom|"
                  r"concurso|vagas|ucr[âa]nia|ukrain|kiev|r[úu]ssia|russia|\bir[ãa]\b|\biran\b|israel|gaza|m[íi]ssil|missile|ataque|guerra|\bwar\b|tr[áa]fico|preso|pol[íi]cia|filme|s[ée]rie|\bgame\b|preview|como assistir|coca[íi]na|droga|apreend|monomotor|cantor|\bxand\b|aeroclube|circula[çc][ãa]o|hor[áa]rio|operação do metr|contrato|preso|morre|how to watch", re.I)
VAZIAS = set("para pela pelo como mais apos sobre entre esta este isso essa esse onde quando veja video fotos foto ainda pode ser sera foi sao uma com que dos das nos nas seu sua seus suas primeira primeiro hoje ontem anos ano dia dias "
             "with from that this after will have been their into over what when says said first year years news week today more than about your they were just could would live vivo diz novo nova new mundo world brasil brazil engenharia engineering".split())


def palavras(t):
    t = unicodedata.normalize("NFD", t.lower()); t = "".join(c for c in t if unicodedata.category(c) != "Mn")
    return {w[:7] for w in re.findall(r"[a-z0-9]+", t) if (len(w) > 3 or w.isdigit() and len(w) > 2) and w not in VAZIAS}


def coletar():
    feeds = json.loads(FEEDS.read_text(encoding="utf-8"))["feeds"]
    feeds += [{"nome": "GN", "area": "", "url": "https://news.google.com/rss/search?q=" + urllib.parse.quote(f"({q}) when:1d") + "&hl=pt-BR&gl=BR&ceid=BR:pt-419"} for q in BUSCAS]
    feeds += [{"nome": "GN", "area": "", "pais": "EN", "url": "https://news.google.com/rss/search?q=" + urllib.parse.quote(f"({q}) when:1d") + "&hl=en-US&gl=US&ceid=US:en"} for q in BUSCAS_EN]
    with ThreadPoolExecutor(16) as ex: r = list(ex.map(coletor.ler_feed, feeds))
    ruins = [f["nome"] for f, _, e in r if e]
    if ruins: print("sem resposta:", ", ".join(ruins))
    return [m for _, l, _ in r for m in l], len(feeds) - len(ruins)


def preparar(brutas, agora):
    """Só engenharia, só as últimas 24 h, sem repetida; no Google Notícias o nome do site vem no fim do título."""
    out, vistos = [], set()
    for m in brutas:
        if not m["publicado"]: continue
        q = datetime.fromisoformat(m["publicado"])
        if not (agora - timedelta(hours=24) <= q <= agora): continue
        t, site = m["titulo"], m["fonte"]
        if "news.google.com" in m["link"] and " - " in t: t, site = t.rsplit(" - ", 1)
        if not TEMA.search(t) or FORA.search(t): continue
        k = (site.lower(), t.lower()[:60])
        if k in vistos: continue
        vistos.add(k); out.append({"t": t.strip(), "site": site.strip(), "q": q, "link": m["link"], "p": palavras(t), "pt": m.get("pais") == "BR" or "news.google.com" in m["link"] and m.get("pais") != "EN"})
    return out


def agrupar(itens):
    """Junta manchetes do mesmo assunto pelas palavras raras em comum (nomes próprios valem mais)."""
    n = len(itens); df = Counter(w for i in itens for w in i["p"]); peso = {w: math.log(1 + n / (1 + c)) for w, c in df.items()}
    norma = lambda d: math.sqrt(sum(v * v for v in d.values())) or 1
    grupos = []
    for i in sorted(itens, key=lambda x: x["q"]):
        v = {w: peso[w] for w in i["p"]}; melhor, nota = None, 0
        for g in grupos:
            comuns = [w for w in v if w in g["v"]]
            if len(comuns) < 2: continue
            s = sum(v[w] * g["v"][w] for w in comuns) / norma(v) / norma(g["v"])
            if s > nota: melhor, nota = g, s
        if nota >= .30: melhor["i"].append(i); [melhor["v"].__setitem__(w, melhor["v"].get(w, 0) + x) for w, x in v.items()]
        else: grupos.append({"i": [i], "v": dict(v)})
    return fundir(grupos)


def fundir(grupos):
    """O mesmo assunto contado de jeitos diferentes: duas palavras fortes presentes em boa parte dos dois grupos."""
    grupos = sorted(grupos, key=lambda g: -len(g["i"])); out = []
    fortes = lambda g: {w for w, c in Counter(w for i in g["i"] for w in i["p"]).items() if c >= max(1, len(g["i"]) * .4)}
    for g in grupos:
        alvo = next((o for o in out if len(o["i"]) >= 3 and len(o["f"] & fortes(g)) >= 2), None)
        if alvo: alvo["i"] += g["i"]; [alvo["v"].__setitem__(w, alvo["v"].get(w, 0) + x) for w, x in g["v"].items()]
        else: out.append({**g, "f": fortes(g)})
    return out


def pontuar(g, agora):
    rec = [i for i in g["i"] if i["q"] >= agora - timedelta(hours=JANELA)]
    sites = {i["site"].lower() for i in rec}; n = len(sites); tudo = [i["t"] for i in rec]
    parte = lambda r: sum(bool(r.search(t)) for t in tudo) >= max(1, len(tudo) * .25)
    nota = n + 4 * parte(FORTE) + 2 * parte(BRASIL) + 3 * parte(CERTO) if n >= 5 else 0
    chave = [w for w, _ in sorted(g["v"].items(), key=lambda x: -x[1])[:8]]
    cen = lambda i: sum(g["v"][w] for w in i["p"]) / (3 + len(i["p"])) + (2 if i["pt"] else 0) * max(g["v"].values()) / 4 + (max(g["v"].values()) / 6 if FORTE.search(i["t"]) else 0)
    m = max(rec, key=cen) if rec else None
    return {"nota": nota, "sites": n, "min": int((agora - min(i["q"] for i in rec)).total_seconds() / 60) if rec else 0, "titulo": m and m["t"], "link": m and m["link"], "chave": chave, "nomes": [i["site"] for i in rec], "capitulo": capitulo(rec, agora, cen)}


def capitulo(rec, agora, cen):
    """O que apareceu nos últimos 90 min: serve para avisar de novo quando a história MUDA (lançou ontem, pousou hoje)."""
    r = [i for i in rec if i["q"] >= agora - timedelta(minutes=90)]; sites = {i["site"].lower() for i in r}
    antes = {i["site"].lower() for i in rec if agora - timedelta(minutes=180) <= i["q"] < agora - timedelta(minutes=90)}
    if len(sites) < 12 or len(sites) < 2 * len(antes): return None        # só conta como capítulo novo se a cobertura DISPARAR de novo
    c = Counter(w for i in r for w in i["p"]); f = [w for w, n in c.most_common(14) if n >= len(r) * .25]
    m = max(r, key=lambda i: cen(i) + sum(w in f for w in i["p"]) / 2)
    return {"chave": f, "sites": len(sites), "titulo": m["t"], "link": m["link"]}


def ja_avisado(c, hist, agora):
    novo = False
    for h in hist:
        if agora - datetime.fromisoformat(h["quando"]) > timedelta(hours=60): continue
        if len(set(c["chave"]) & set(h["chave"])) < 3 and not (c["capitulo"] and len(set(c["capitulo"]["chave"]) & set(h["chave"])) >= 3): continue
        k = c["capitulo"]; passou = agora - datetime.fromisoformat(h["quando"]) >= timedelta(hours=3)
        if not (k and passou and len(set(k["chave"]) - set(h["chave"])) >= 2): return True
        novo = True
    if novo: c.update(titulo=c["capitulo"]["titulo"], link=c["capitulo"]["link"], sites=c["capitulo"]["sites"], min=90, chave=list(dict.fromkeys(c["capitulo"]["chave"] + c["chave"]))[:14], novo=True)
    return False


def escolher(brutas, agora, hist):
    c = sorted((pontuar(g, agora) for g in agrupar(preparar(brutas, agora))), key=lambda x: -x["nota"]); avisos = []
    local = agora.astimezone(BRASILIA); silencio = local.hour >= 23 or local.hour < 7
    hoje = sum(datetime.fromisoformat(h["quando"]).astimezone(BRASILIA).date() == local.date() for h in hist)
    for x in c:
        if x["nota"] < (NOTA_ENORME if silencio or hoje >= MAX_DIA else NOTA_AVISO): break
        if ja_avisado(x, hist + avisos, agora): continue
        avisos.append({**x, "quando": agora.isoformat(timespec="seconds")}); break          # um por vez: o próximo espera a rodada seguinte
    return c, avisos


def pedir(url, dados=None):
    r = urllib.request.Request(url, data=dados, headers={"User-Agent": "PitotRadar/1.0"})
    with urllib.request.urlopen(r, timeout=25) as x: return x.read().decode()


def topico():
    t = os.environ.get("NTFY_TOPICO", "").strip()
    return t or ((AQUI / "topico").read_text().strip() if (AQUI / "topico").exists() else "")


def historico(arq, top):
    """O que já foi avisado, por qualquer um dos dois lados. As palavras-chave vão escondidas no fim do link (#k=...)."""
    h = json.loads(arq.read_text()) if arq.exists() else []
    if os.environ.get("RADAR_REPO"):
        try: h += json.loads(pedir(HISTORICO_WEB.format(os.environ["RADAR_REPO"])))
        except Exception: pass                                                                 # ainda não existe
    for l in pedir(NTFY + top + "/json?poll=1&since=12h").splitlines():                        # se falhar, a rodada para: melhor calar que repetir
        m = json.loads(l); k = m.get("click", "").partition("#k=")[2].split(".") if "#k=" in m.get("click", "") else [t[2:] for t in m.get("tags", []) if t.startswith("k-")]
        if k: h.append({"titulo": m.get("title", ""), "chave": k, "quando": datetime.fromtimestamp(m["time"], timezone.utc).isoformat()})
    un = {}
    for x in sorted(h, key=lambda x: x["quando"]): un.setdefault(tuple(sorted(x["chave"])), {k: x[k] for k in ("titulo", "chave", "quando")})
    return list(un.values())[-60:]


def avisar(a, top):
    tempo = f"{a['min']} min" if a["min"] < 60 else f"{a['min'] // 60}h{a['min'] % 60:02d}"
    corpo = {"topic": top, "title": ("ATUALIZOU: " if a.get("novo") else "ENORME: " if a["nota"] >= NOTA_ENORME else "") + a["titulo"][:150], "message": f"{a['sites']} sites em {tempo}. Toque para ler. Para virar post, mande ao Claude: \"faz esse\".",
             "tags": ["rotating_light"], "priority": 5 if a["nota"] >= NOTA_ENORME else 4, "click": a["link"] + "#k=" + ".".join(a["chave"])}
    pedir(NTFY, json.dumps(corpo).encode())


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--avisar", action="store_true"); ap.add_argument("--dados"); ap.add_argument("--em"); ap.add_argument("--historico", default=str(AQUI / "historico.json")); o = ap.parse_args()
    agora = datetime.fromisoformat(o.em).replace(tzinfo=BRASILIA) if o.em else datetime.now(timezone.utc)
    top, arq = topico(), Path(o.historico)
    if o.avisar and not top: print("Falta o código do ntfy: radar desligado."); return 0
    hist = historico(arq, top) if o.avisar else []
    if o.dados: brutas = json.loads(Path(o.dados).read_text())
    else:
        brutas, ok = coletar()
        if ok < 20: print("Quase nenhum site respondeu."); return 1
    c, av = escolher(brutas, agora, hist)
    for x in c[:8]: print(x["nota"], f"{x['sites']} sites/{x['min']} min", x["titulo"], x["chave"][:5])
    for a in av:
        print("AVISO:", a["titulo"])
        if o.avisar: avisar(a, top); hist.append({k: a[k] for k in ("titulo", "chave", "quando")})
    if o.avisar: arq.parent.mkdir(exist_ok=True); arq.write_text(json.dumps(hist, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__": sys.exit(main())
