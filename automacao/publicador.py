"""Publica no @pitotnews, pela API oficial do Instagram, os posts que o dono aprovou.

Só olha a pasta `aprovados/`. Cada post é uma subpasta "AAAA-MM-DD HHh - assunto" com descricao.txt e
post.jpg (imagem única) OU 1.jpg, 2.jpg, 3.jpg... (carrossel, de 2 a 10 imagens) OU reels.mp4 (Reels).
Regra do dono: terça e sexta às 19h são SÓ Reels.

  python3 automacao/publicador.py                # SIMULAÇÃO: confere tudo e não publica nada
  python3 automacao/publicador.py --publicar     # publica o que estiver no horário

Travas: só publica com --publicar; nunca antes da hora; nunca com mais de 2 h de atraso; nunca duas vezes
(registro local + conferência das legendas já publicadas no perfil); confere formato, legenda, fonte e crédito.
A chave vem da variável IG_TOKEN (nuvem) ou das Chaves do macOS. Nunca é impressa.
A API exige que a imagem esteja em um endereço público: variável URL_BASE (ainda não definida).
"""
import argparse
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
APROVADOS = RAIZ / "aprovados"
RESERVA = RAIZ / "reserva"                         # posts de segurança, aprovados pelo dono, atemporais
HORARIOS = ()                                     # horários em que a reserva sai sozinha. Vazio = desligada (dono, 22/12: só carrossel 12h e Reels 19h; a reserva é de fotos)
FOLGA_RESERVA = timedelta(minutes=10)             # se nada sair até 10 min depois do horário, sai um da reserva
ANTECEDENCIA_MANUAL = timedelta(minutes=90)      # post feito à mão até 90 min antes do horário já ocupa o horário
REGISTRO = RAIZ / "dados" / "publicados.json"
API = "https://graph.facebook.com/v27.0/"
CONTA = "17841465473963513"                      # @pitotnews
BRASILIA = timezone(timedelta(hours=-3))
ATRASO_MAXIMO = timedelta(hours=2)
NOME = re.compile(r"(\d{4}-\d{2}-\d{2}) (\d{2})h(\d{2})? - (.+)")


def chave():
    if os.environ.get("IG_TOKEN"):
        return os.environ["IG_TOKEN"].strip()
    sys.path.insert(0, str(Path(__file__).parent))
    import guardar_chave
    return guardar_chave.ler()


def api(caminho, dados=None):
    token = chave()
    if not token:
        raise RuntimeError("Chave do Instagram não encontrada.")
    corpo = urllib.parse.urlencode(dados).encode() if dados is not None else None
    req = urllib.request.Request(API + caminho, data=corpo, headers={"Authorization": "Bearer " + token})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"API respondeu {e.code}: {e.read().decode(errors='replace')[:400].replace(token, '***')}") from None


def tamanho_jpeg(dados):
    """Largura e altura lidas do próprio arquivo, sem depender de bibliotecas. None se não for JPEG."""
    if dados[:2] != b"\xff\xd8":
        return None
    i = 2
    while i + 9 < len(dados):
        if dados[i] != 0xFF:
            i += 1
            continue
        m = dados[i + 1]
        if 0xC0 <= m <= 0xCF and m not in (0xC4, 0xC8, 0xCC):
            return int.from_bytes(dados[i + 7:i + 9], "big"), int.from_bytes(dados[i + 5:i + 7], "big")
        i += 2 + int.from_bytes(dados[i + 2:i + 4], "big") if m not in (0xFF, 0x01) and not 0xD0 <= m <= 0xD8 else 1
    return None


DIAS_DE_REELS = (1, 4)                           # terça e sexta (segunda = 0), regra até 22/12/2026
REELS_TODO_DIA = "2026-12-23"                    # desta data em diante, 19h é Reels todos os dias (dono, 22/12)
HORA_DOS_REELS = 19
VIDEO_MAX_MB = 95                                # o GitHub não aceita arquivos acima de 100 MB


def video(pasta):
    """reels.mp4, se a pasta for de Reels."""
    v = pasta / "reels.mp4"
    return v if v.exists() else None


def imagens(pasta):
    """post.jpg (imagem única) ou 1.jpg, 2.jpg... (carrossel), na ordem. Lista vazia se não houver nenhuma."""
    if (pasta / "post.jpg").exists():
        return [pasta / "post.jpg"]
    numeradas = sorted((p for p in pasta.glob("*.jpg") if p.stem.isdigit()), key=lambda p: int(p.stem))
    return numeradas


def conferir(pasta):
    """Devolve (legenda, lista_de_problemas)."""
    problemas, legenda = [], ""
    txt, imgs, vid = pasta / "descricao.txt", imagens(pasta), video(pasta)
    hora = horario(pasta.name)
    # exceção pontual autorizada pelo dono: arquivo "excecao-feed.txt" na pasta libera post de feed nesse horário
    if hora and (hora.weekday() in DIAS_DE_REELS or f"{hora:%Y-%m-%d}" >= REELS_TODO_DIA) and hora.hour == HORA_DOS_REELS and not vid \
            and not (pasta / "excecao-feed.txt").exists():
        problemas.append("às 19h é só Reels (falta reels.mp4)")
    if vid:
        dados = vid.read_bytes()[:12]
        if dados[4:8] != b"ftyp":
            problemas.append("reels.mp4 não é um vídeo MP4 válido")
        if vid.stat().st_size > VIDEO_MAX_MB * 1024 * 1024:
            problemas.append(f"reels.mp4 maior que {VIDEO_MAX_MB} MB")
        if imgs:
            problemas.append("pasta tem vídeo e imagens ao mesmo tempo: deixe só um formato")
        capa = pasta / "capa.jpg"                 # capa própria do Reels (opcional)
        if capa.exists() and (capa.read_bytes()[:2] != b"\xff\xd8" or capa.stat().st_size > 8 * 1024 * 1024):
            problemas.append("capa.jpg precisa ser JPEG de até 8 MB")
        imgs = []
    elif not imgs:
        problemas.append("falta post.jpg (ou 1.jpg, 2.jpg... para carrossel)")
    elif len(imgs) > 1:
        if [int(p.stem) for p in imgs] != list(range(1, len(imgs) + 1)):
            problemas.append("carrossel com numeração falhando (use 1.jpg, 2.jpg, 3.jpg...)")
        if len(imgs) > 10:
            problemas.append("carrossel com mais de 10 imagens")
    for img in imgs:
        t = tamanho_jpeg(img.read_bytes())
        if not t:
            problemas.append(f"{img.name} não é um JPEG válido")
        elif abs(t[0] / t[1] - 0.8) > 0.01:
            problemas.append(f"{img.name} com {t[0]}x{t[1]} não está em 4:5")
    if not txt.exists():
        problemas.append("falta descricao.txt")
    else:
        legenda = txt.read_text(encoding="utf-8").strip()
        if not 1 <= len(legenda) <= 2200:
            problemas.append(f"legenda com {len(legenda)} caracteres (limite 2200)")
        if len(re.findall(r"#\w+", legenda)) > 30:
            problemas.append("mais de 30 hashtags")
        credito = ("Vídeo:", r"\bV[íi]deos?(?:/Videos?)?:") if vid else ("Imagem:", r"\bImage(?:m|ns)(?:/Images?)?:")
        # vídeos (regra do dono, 16/12): fontes e créditos ficam na página de referências do site, e a descrição só aponta para lá
        ref = re.search(r"pitotnews\.github\.io/referencias(?:#([\w-]+))?", legenda) if vid else None
        if ref:
            pagina = RAIZ / "site" / "referencias.html"
            if pagina.exists() and ref.group(1) and f'id="{ref.group(1)}"' not in pagina.read_text(encoding="utf-8"):
                problemas.append(f'o vídeo "#{ref.group(1)}" ainda não está na página de referências (site/referencias.html)')
        else:
            for linha, padrao in (("Fonte:", r"\bFontes?(?:/Sources?)?:"), credito):
                if not re.search(padrao, legenda):
                    problemas.append(f'legenda sem a linha "{linha}"' + (" (ou a frase com pitotnews.github.io/referencias)" if vid else ""))
        if re.search(r"CC BY", legenda) and "creativecommons.org/" not in legenda:
            problemas.append("crédito Creative Commons sem o endereço da licença")
    return legenda, problemas


def ler_registro():
    return json.loads(REGISTRO.read_text(encoding="utf-8")) if REGISTRO.exists() else {}


def gravar_registro(reg):
    REGISTRO.parent.mkdir(parents=True, exist_ok=True)
    REGISTRO.write_text(json.dumps(reg, ensure_ascii=False, indent=1), encoding="utf-8")


def ja_esta_no_perfil(legenda):
    inicio = " ".join(legenda.split())[:120]
    posts = api(f"{CONTA}/media?fields=caption&limit=25").get("data", [])
    return any(" ".join((p.get("caption") or "").split()).startswith(inicio) for p in posts)


def esperar_pronto(rascunho, tentativas=30, pausa=4):
    for _ in range(tentativas):
        estado = api(f"{rascunho}?fields=status_code").get("status_code")
        if estado == "FINISHED":
            return rascunho
        if estado in ("ERROR", "EXPIRED"):
            raise RuntimeError(f"O Instagram recusou o arquivo ({estado}).")
        time.sleep(pausa)
    raise RuntimeError("O Instagram demorou demais para processar o arquivo.")


def preparar(pasta, legenda):
    """Envia a(s) imagem(ns) e a legenda como rascunho. Nada aparece no perfil ainda."""
    base = os.environ.get("URL_BASE", "").rstrip("/")
    if pasta.parent == RESERVA and base.endswith("/aprovados"):
        base = base[: -len("/aprovados")] + "/reserva"
    if not base.startswith("https://"):
        raise RuntimeError("URL_BASE não definida: a imagem precisa de um endereço público.")
    if video(pasta):                              # Reels: o vídeo leva mais tempo para processar (até ~10 min)
        url = f"{base}/{urllib.parse.quote(pasta.name)}/reels.mp4"
        dados = {"media_type": "REELS", "video_url": url, "caption": legenda, "share_to_feed": "true"}
        if (pasta / "capa.jpg").exists():         # capa própria (aparece no perfil e na grade)
            dados["cover_url"] = f"{base}/{urllib.parse.quote(pasta.name)}/capa.jpg"
        return esperar_pronto(api(f"{CONTA}/media", dados)["id"], tentativas=60, pausa=10)
    urls = [f"{base}/{urllib.parse.quote(pasta.name)}/{img.name}" for img in imagens(pasta)]
    if len(urls) == 1:
        return esperar_pronto(api(f"{CONTA}/media", {"image_url": urls[0], "caption": legenda})["id"])
    filhos = [esperar_pronto(api(f"{CONTA}/media", {"image_url": u, "is_carousel_item": "true"})["id"]) for u in urls]
    return esperar_pronto(api(f"{CONTA}/media", {"media_type": "CAROUSEL", "children": ",".join(filhos), "caption": legenda})["id"])


def horario(nome):
    m = NOME.fullmatch(nome.strip())
    if not m:
        return None
    try:
        return datetime.strptime(f"{m[1]} {m[2]}:{m[3] or '00'}", "%Y-%m-%d %H:%M").replace(tzinfo=BRASILIA)
    except ValueError:
        return None


def esperar_horario(pastas, reg, minutos):
    """Na nuvem o programa começa adiantado e espera aqui, para o post sair na hora certa."""
    agora = datetime.now(BRASILIA)
    proximos = [h for p in pastas if p.name not in reg and (h := horario(p.name))
                and agora < h <= agora + timedelta(minutes=minutos)]
    if proximos:
        print(f"Esperando até {min(proximos):%H:%M}...", flush=True)
        time.sleep((min(proximos) - agora).total_seconds() + 2)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--esperar", type=int, default=0, metavar="MIN", help="espera posts marcados para os próximos MIN minutos")
    ap.add_argument("--publicar", action="store_true", help="publica de verdade (sem isso, só simula)")
    args = ap.parse_args()
    reg, falhas = ler_registro(), 0
    pastas = sorted(p for p in APROVADOS.iterdir() if p.is_dir()) if APROVADOS.exists() else []
    if args.publicar and args.esperar:
        esperar_horario(pastas, reg, args.esperar)
    agora = datetime.now(BRASILIA)
    print(f"{'PUBLICAÇÃO' if args.publicar else 'SIMULAÇÃO (nada será publicado)'}: {agora:%d/%m/%Y %H:%M}")

    try:
        print(f"Conectado ao Instagram como @{api(CONTA + '?fields=username')['username']}")
    except Exception as e:  # noqa: BLE001
        print(f"SEM CONEXÃO com o Instagram: {e}")
        return 1
    falhas = rodada(pastas, reg, agora, args)
    falhas += reserva(reg, agora, args)
    return 1 if falhas else 0


def publicar(pasta, legenda, reg, agora, chave_reg=None):
    """Prepara e publica uma pasta. Devolve 0 (ok) ou 1 (falha)."""
    k = chave_reg or pasta.name
    try:
        rascunho = preparar(pasta, legenda)
    except Exception as e:  # noqa: BLE001
        print(f"- {k}: a preparação falhou, a próxima execução tenta de novo: {e}")   # nada foi ao ar: não anota
        return 1
    # Anota ANTES de publicar: se algo cair no meio, fica para conferência manual em vez de sair duas vezes
    reg[k] = {"estado": "em andamento, conferir no perfil", "inicio": agora.isoformat()}
    gravar_registro(reg)
    try:
        reg[k] = {"estado": "publicado", "id": api(f"{CONTA}/media_publish", {"creation_id": rascunho})["id"],
                  "quando": datetime.now(BRASILIA).isoformat(timespec="seconds")}
        print(f"- {k}: PUBLICADO")
        falha = 0
    except Exception as e:  # noqa: BLE001
        reg[k] = {"estado": "falhou ao publicar, conferir no perfil", "erro": str(e)}
        print(f"- {k}: FALHOU: {e}")
        falha = 1
    gravar_registro(reg)
    return falha


def rodada(pastas, reg, agora, args):
    falhas = 0
    if not pastas:
        print("Nenhum post em aprovados.")
    for pasta in pastas:
        hora = horario(pasta.name)
        if not hora:
            print(f"- {pasta.name}: nome fora do padrão, ignorado")
            continue
        if pasta.name in reg:
            print(f"- {pasta.name}: já tratado ({reg[pasta.name]['estado']})")
            continue
        legenda, problemas = conferir(pasta)
        if problemas:
            falhas += 1
            print(f"- {pasta.name}: NÃO vai sair: {'; '.join(problemas)}")
        elif agora < hora:
            print(f"- {pasta.name}: tudo certo, aguardando {hora:%d/%m %H:%M}")
        elif agora - hora > ATRASO_MAXIMO:
            print(f"- {pasta.name}: passou mais de 2 h do horário, não será publicado sozinho")
        elif ja_esta_no_perfil(legenda):
            print(f"- {pasta.name}: já está no perfil, não vou repetir")
        elif not args.publicar:
            print(f"- {pasta.name}: seria publicado agora")
        else:
            falhas += publicar(pasta, legenda, reg, agora)
    return falhas


def horario_vazio(reg, slot):
    """True se nenhum post desse horário saiu (ou está saindo), nem dos aprovados nem da reserva."""
    for k, v in reg.items():
        h = horario(k) if not k.startswith("reserva/") else (datetime.fromisoformat(v["horario"]) if v.get("horario") else None)
        if h == slot and not str(v.get("estado", "")).startswith("falhou"):
            return False
    return True


def postado_a_mao(slot):
    """Post que já está no perfil perto desse horário (ex.: Reels que o dono postou pelo app às 18h50), ou None."""
    for m in api(f"{CONTA}/media?fields=caption,timestamp&limit=10").get("data", []):
        quando = datetime.strptime(m["timestamp"], "%Y-%m-%dT%H:%M:%S%z").astimezone(BRASILIA)
        if slot - ANTECEDENCIA_MANUAL <= quando <= slot + ATRASO_MAXIMO:
            return f"{quando:%H:%M} \"{' '.join((m.get('caption') or '').split())[:50]}\""
    return None


def proxima_reserva(reg):
    if not RESERVA.exists():
        return []
    return [p for p in sorted(RESERVA.iterdir()) if p.is_dir() and f"reserva/{p.name}" not in reg]


def reserva(reg, agora, args):
    """Post de segurança: se um horário fixo passou e nada saiu até 10 min depois, publica o próximo da reserva."""
    for h in HORARIOS:
        slot = agora.replace(hour=h, minute=0, second=0, microsecond=0)
        if not (slot <= agora <= slot + ATRASO_MAXIMO) or not horario_vazio(reg, slot):
            continue
        if agora < slot + FOLGA_RESERVA:
            if not (args.publicar and args.esperar):
                print(f"- reserva: {slot:%H:%M} ainda vazio; se continuar vazio às {slot + FOLGA_RESERVA:%H:%M}, sai um post da reserva")
                continue
            espera = (slot + FOLGA_RESERVA - agora).total_seconds() + 5
            print(f"- reserva: {slot:%H:%M} vazio; esperando {espera / 60:.0f} min antes de usar a reserva", flush=True)
            time.sleep(espera)
            subprocess.run(["git", "-C", str(RAIZ), "pull", "--ff-only", "-q", "origin", "main"], check=False)
            agora = datetime.now(BRASILIA)
            pastas = sorted(p for p in APROVADOS.iterdir() if p.is_dir()) if APROVADOS.exists() else []
            if rodada(pastas, reg, agora, args) == 0 and not horario_vazio(reg, slot):
                continue            # o dono aprovou algo nesses 10 min e já saiu
        try:                              # olha o perfil de verdade: o dono pode ter postado pelo app
            manual = postado_a_mao(slot)
        except Exception as e:  # noqa: BLE001
            print(f"- reserva: não consegui conferir o perfil, então não publico nada ({e})")
            return 1
        if manual:
            print(f"- reserva: {slot:%H:%M} já tem post no perfil ({manual}); a reserva não sai")
            continue
        fila = proxima_reserva(reg)
        if not fila:
            print(f"- reserva: {slot:%H:%M} ficou VAZIO e a reserva acabou. Avise o dono.")
            return 1
        pasta = fila[0]
        legenda, problemas = conferir(pasta)
        if problemas:
            print(f"- reserva/{pasta.name}: NÃO vai sair: {'; '.join(problemas)}")
            return 1
        if not args.publicar:
            print(f"- reserva: {slot:%H:%M} ficou vazio; sairia reserva/{pasta.name} (restam {len(fila) - 1} depois dele)")
            continue
        print(f"- reserva: {slot:%H:%M} ficou vazio; publicando reserva/{pasta.name}")
        falha = publicar(pasta, legenda, reg, agora, f"reserva/{pasta.name}")
        reg[f"reserva/{pasta.name}"]["horario"] = slot.isoformat()
        gravar_registro(reg)
        if len(fila) - 1 <= 2:
            print(f"- reserva: ATENÇÃO, restam só {len(fila) - 1} posts na reserva")
        if falha:
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
