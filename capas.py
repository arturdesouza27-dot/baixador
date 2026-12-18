"""Baixar capas: álbum, filme, série, livro e jogo, pelo nome ou pelo link.

Fontes grátis, sem conta: busca da Apple (iTunes), Deezer, Open Library, Steam e Wikipédia.
Por link: Spotify (capa grande) ou a imagem de destaque da página (og:image).
"""
import html
import json
import os
import re
import urllib.parse
from concurrent.futures import ThreadPoolExecutor

UA = {"User-Agent": "Baixador (app de desktop; capas)"}


def _abrir(url, binario=False, limite=25 * 1024 * 1024):
    import urllib.request
    req = urllib.request.Request(url, headers=UA if "wikipedia" in url else {"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=15) as r:  # noqa: S310
        dados = r.read(limite)
    return dados if binario else dados.decode("utf-8", "replace")


def _json(url):
    return json.loads(_abrir(url))


def _q(t):
    return urllib.parse.quote(t)


def _itunes_grande(u):
    return re.sub(r"/\d+x\d+(bb)?(-\d+)?\.(jpg|png|webp)$", "/3000x3000bb.jpg", u or "")


def _itunes(termo, media, entity="", tipo="", filtro=None, n=8, juntar=False):
    saida = []
    for pais in ("br", "us"):
        try:
            d = _json(f"https://itunes.apple.com/search?term={_q(termo)}&media={media}"
                      + (f"&entity={entity}" if entity else "") + f"&limit={n * 2}&country={pais}")
        except Exception:  # noqa: BLE001
            continue
        for r in d.get("results") or []:
            if filtro and not filtro(r):
                continue
            mini = r.get("artworkUrl100") or r.get("artworkUrl60")
            if not mini:
                continue
            nome = r.get("collectionName") or r.get("trackName") or ""
            ano = (r.get("releaseDate") or "")[:4]
            saida.append({"titulo": nome, "sub": " · ".join(x for x in (r.get("artistName") or "", ano) if x),
                          "mini": re.sub(r"/\d+x\d+bb", "/300x300bb", mini), "grande": _itunes_grande(mini),
                          "fonte": "Apple", "tipo": tipo})
        if saida and not juntar:
            break
    return saida[:n]


def _deezer(termo, n=8):
    try:
        d = _json(f"https://api.deezer.com/search/album?q={_q(termo)}&limit={n}")
    except Exception:  # noqa: BLE001
        return []
    return [{"titulo": a.get("title") or "", "sub": (a.get("artist") or {}).get("name") or "",
             "mini": a.get("cover_medium"), "grande": a.get("cover_xl") or a.get("cover_big"), "fonte": "Deezer",
             "tipo": "Álbum"} for a in d.get("data") or [] if a.get("cover_medium")]


def _openlibrary(termo, n=8):
    try:
        d = _json(f"https://openlibrary.org/search.json?q={_q(termo)}&limit={n}&fields=title,author_name,cover_i,first_publish_year")
    except Exception:  # noqa: BLE001
        return []
    return [{"titulo": b.get("title") or "", "sub": " · ".join(str(x) for x in ((b.get("author_name") or [""])[0], b.get("first_publish_year") or "") if x),
             "mini": f"https://covers.openlibrary.org/b/id/{b['cover_i']}-M.jpg",
             "grande": f"https://covers.openlibrary.org/b/id/{b['cover_i']}-L.jpg", "fonte": "Open Library", "tipo": "Livro"}
            for b in d.get("docs") or [] if b.get("cover_i")]


def _steam(termo, n=8):
    try:
        d = _json(f"https://store.steampowered.com/api/storesearch/?term={_q(termo)}&cc=br&l=portuguese")
    except Exception:  # noqa: BLE001
        return []
    base = "https://shared.akamai.steamstatic.com/store_item_assets/steam/apps/{}/"
    return [{"titulo": j.get("name") or "", "sub": "Jogo", "mini": base.format(j["id"]) + "library_600x900.jpg",
             "grande": base.format(j["id"]) + "library_600x900_2x.jpg", "reserva": base.format(j["id"]) + "header.jpg",
             "fonte": "Steam", "tipo": "Jogo"} for j in (d.get("items") or [])[:n] if j.get("id")]


def _wikipedia(termo, tipo, n=5):
    saida = []
    for lang, extra in (("pt", " filme" if tipo == "Filme" else " série"), ("en", " film" if tipo == "Filme" else " TV series")):
        try:
            d = _json(f"https://{lang}.wikipedia.org/w/api.php?action=query&generator=search&gsrsearch={_q(termo + extra)}"
                      f"&gsrlimit={n}&prop=pageimages&piprop=original|thumbnail&pithumbsize=300&format=json")
        except Exception:  # noqa: BLE001
            continue
        paginas = sorted(((d.get("query") or {}).get("pages") or {}).values(), key=lambda p: p.get("index", 99))
        for p in paginas:
            o = (p.get("original") or {}).get("source")
            if o and not o.lower().endswith(".svg"):
                saida.append({"titulo": p.get("title") or "", "sub": "Wikipédia", "mini": (p.get("thumbnail") or {}).get("source") or o,
                              "grande": o, "fonte": "Wikipédia", "tipo": tipo})
        if saida:
            break
    return saida


def _filme(termo):
    alvo = termo.lower()
    itens = _itunes(termo, "all", tipo="Filme", juntar=True, filtro=lambda r: r.get("kind") == "feature-movie")
    certos = [x for x in itens if alvo in x["titulo"].lower() or x["titulo"].lower() in alvo]
    return certos + [x for x in itens if x not in certos] if certos else (_wikipedia(termo, "Filme") or itens)


BUSCAS = {
    "album": lambda t: _itunes(t, "music", "album", "Álbum") + _deezer(t, 6),
    "filme": _filme,
    "serie": lambda t: _itunes(t, "tvShow", "tvSeason", "Série") or _wikipedia(t, "Série"),
    "livro": lambda t: _itunes(t, "ebook", tipo="Livro", n=6) + _openlibrary(t, 8),
    "jogo": _steam,
}


def _de_link(url):
    """Capa a partir de um link: Spotify (capa grande) ou a imagem de destaque da página."""
    import musica
    h = _abrir(url)

    def meta(nome):
        m = re.search(r'<meta[^>]+(?:property|name)="%s"[^>]+content="([^"]+)"' % re.escape(nome), h) or \
            re.search(r'<meta[^>]+content="([^"]+)"[^>]+(?:property|name)="%s"' % re.escape(nome), h)
        return html.unescape(m.group(1)) if m else ""
    img = meta("og:image") or meta("twitter:image")
    if not img:
        return []
    if "spotify" in url:
        img = musica.capa_grande(img)
    elif "mzstatic.com" in img:
        img = _itunes_grande(img)
    elif "ytimg.com" in img:
        img = re.sub(r"/(hq|mq|sd)?default\.jpg", "/maxresdefault.jpg", img)
    titulo = meta("og:title") or "Capa"
    return [{"titulo": titulo, "sub": meta("og:description")[:80], "mini": img, "grande": img,
             "fonte": urllib.parse.urlparse(url).netloc.replace("www.", ""), "tipo": "Link"}]


def buscar(termo, tipo="tudo"):
    termo = str(termo or "").strip()[:200]
    if not termo:
        return {"itens": []}
    if re.match(r"https?://", termo, re.I):
        try:
            return {"itens": _de_link(termo)}
        except Exception as e:  # noqa: BLE001
            return {"erro": f"Não consegui abrir esse link: {str(e)[:100]}"}
    tipos = list(BUSCAS) if tipo not in BUSCAS else [tipo]
    with ThreadPoolExecutor(max_workers=len(tipos)) as ex:
        partes = list(ex.map(lambda k: BUSCAS[k](termo), tipos))
    if len(tipos) > 1:       # "tudo": um pouco de cada, intercalado
        itens, i = [], 0
        while any(i < len(p) for p in partes) and len(itens) < 30:
            itens += [p[i] for p in partes if i < len(p)]
            i += 1
        palavras = [w for w in re.findall(r"\w+", termo.lower()) if len(w) >= 3]
        if palavras:   # no "tudo", só o que tem a ver com o nome digitado
            itens = [x for x in itens if any(w in (x["titulo"] + " " + x["sub"]).lower() for w in palavras)]
    else:
        itens = partes[0]
    alvo = termo.lower()
    itens.sort(key=lambda x: 0 if alvo in x["titulo"].lower() or x["titulo"].lower() in alvo else 1)
    vistos, unicos = set(), []
    for x in itens:
        if x["grande"] not in vistos:
            vistos.add(x["grande"])
            unicos.append(x)
    return {"itens": unicos}


def baixar(item, pasta):
    """Baixa a capa no maior tamanho; se falhar, tenta a menor."""
    dados = None
    for u in (item.get("grande"), item.get("reserva"), item.get("mini")):
        if not u:
            continue
        try:
            d = _abrir(u, binario=True)
            if d[:3] == b"\xff\xd8\xff" or d[:8] == b"\x89PNG\r\n\x1a\n" or d[:4] == b"RIFF":
                dados = d
                break
        except Exception:  # noqa: BLE001
            continue
    if not dados:
        raise RuntimeError("Não consegui baixar essa capa.")
    ext = ".png" if dados[:4] == b"\x89PNG" else ".webp" if dados[:4] == b"RIFF" else ".jpg"
    nome = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", item.get("titulo") or "capa").strip(" .")[:100] or "capa"
    os.makedirs(pasta, exist_ok=True)
    destino, n = os.path.join(pasta, nome + ext), 2
    while os.path.exists(destino):
        destino, n = os.path.join(pasta, f"{nome} ({n}){ext}"), n + 1
    with open(destino, "wb") as f:
        f.write(dados)
    try:
        from PIL import Image
        with Image.open(destino) as im:
            lado = f"{im.width} × {im.height}"
    except Exception:  # noqa: BLE001
        lado = ""
    return {"caminho": destino, "lado": lado}
