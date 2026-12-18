"""Letras das músicas (0.50): LRCLIB (com tempo, para o player acompanhar) e lyrics.ovh como reserva.

O Letras.mus.br e o Genius não deixam programas lerem as páginas deles, então ficam de fora."""
import json
import os
import re
import urllib.parse
import urllib.request

_cache = {}


def _json(url):
    req = urllib.request.Request(url, headers={"User-Agent": "Baixador (app de downloads; https://github.com/arturdesouza27-dot/baixador)"})
    with urllib.request.urlopen(req, timeout=12) as r:  # noqa: S310
        return json.loads(r.read(3 * 1024 * 1024).decode("utf-8", "replace"))


def _norm(t):
    import unicodedata
    t = unicodedata.normalize("NFKD", str(t or "").lower())
    return re.sub(r"[^a-z0-9]+", " ", "".join(c for c in t if not unicodedata.combining(c))).strip()


def _limpo(titulo):
    return re.sub(r"\s*[\(\[][^\)\]]*(official|oficial|clipe|video|vídeo|lyric|letra|audio|áudio|remaster|ao vivo|live)[^\)\]]*[\)\]]",
                  "", titulo or "", flags=re.I).strip()


def buscar(artista, titulo, album="", duracao=None):
    """Devolve {texto, sincronizada (texto .lrc ou ""), fonte} ou None."""
    artista = (artista or "").split(",")[0].strip()
    titulo = _limpo(titulo)
    if not artista or not titulo:
        return None
    chave = (_norm(artista), _norm(titulo))
    if chave in _cache:
        return _cache[chave]
    achado = None
    q = {"artist_name": artista, "track_name": titulo}
    if album:
        q["album_name"] = album
    if duracao:
        q["duration"] = int(round(float(duracao)))
    try:
        d = _json("https://lrclib.net/api/get?" + urllib.parse.urlencode(q))
        if d.get("plainLyrics") or d.get("syncedLyrics"):
            achado = d
    except Exception:  # noqa: BLE001
        pass
    if not achado:
        try:
            lista = _json("https://lrclib.net/api/search?" + urllib.parse.urlencode({"artist_name": artista, "track_name": titulo}))
            a, t = _norm(artista), _norm(titulo)
            boas = [x for x in lista or [] if (x.get("plainLyrics") or x.get("syncedLyrics"))
                    and a in _norm(x.get("artistName")) and _norm(x.get("trackName")).startswith(t)]
            if duracao:
                boas.sort(key=lambda x: abs((x.get("duration") or 0) - float(duracao)))
            boas.sort(key=lambda x: not x.get("syncedLyrics"))
            achado = boas[0] if boas else None
        except Exception:  # noqa: BLE001
            pass
    r = None
    if achado:
        sinc = achado.get("syncedLyrics") or ""
        texto = achado.get("plainLyrics") or re.sub(r"^\[[\d:.]+\]\s?", "", sinc, flags=re.M)
        r = {"texto": texto.strip(), "sincronizada": sinc.strip(), "fonte": "LRCLIB"}
    else:
        try:
            d = _json(f"https://api.lyrics.ovh/v1/{urllib.parse.quote(artista)}/{urllib.parse.quote(titulo)}")
            texto = re.sub(r"\n{3,}", "\n\n", (d.get("lyrics") or "").replace("\r", "")).strip()
            if texto:
                r = {"texto": texto, "sincronizada": "", "fonte": "lyrics.ovh"}
        except Exception:  # noqa: BLE001
            pass
    _cache[chave] = r
    return r


def salvar_lrc(arquivo_musica, letra, artista="", titulo=""):
    """Arquivo .lrc com o mesmo nome da música (players como foobar, AIMP, MusicBee e celulares mostram a letra no tempo)."""
    if not letra or not letra.get("sincronizada"):
        return ""
    alvo = os.path.splitext(arquivo_musica)[0] + ".lrc"
    cab = "".join(f"[{k}:{v}]\n" for k, v in (("ar", artista), ("ti", titulo)) if v)
    try:
        with open(alvo, "w", encoding="utf-8") as f:
            f.write(cab + letra["sincronizada"] + "\n")
        return alvo
    except OSError:
        return ""


def por_letra(arquivos, sobrescrever=False):
    """Ferramenta 'Pôr letra nas músicas': lê artista e título de dentro de cada arquivo, busca e grava."""
    import mutagen

    import musica
    feitos, sem, ja = [], [], []
    for c in arquivos:
        try:
            m = mutagen.File(c, easy=True)
        except Exception:  # noqa: BLE001
            m = None
        g = (lambda k: ((m.tags.get(k) or [""])[0] if m is not None and m.tags else "").strip())
        artista, titulo = g("artist") or g("albumartist"), g("title")
        if not titulo:
            base = os.path.splitext(os.path.basename(c))[0]
            base = re.sub(r"^\d+[\s.\-_]+", "", base)
            if " - " in base:
                artista, titulo = (artista or base.split(" - ", 1)[0]), base.split(" - ", 1)[1]
            else:
                titulo = base
        if not sobrescrever and _tem_letra(c):
            ja.append(os.path.basename(c))
            continue
        dur = getattr(getattr(m, "info", None), "length", None) if m is not None else None
        letra = buscar(artista, titulo, g("album"), dur)
        if not letra:
            sem.append(os.path.basename(c))
            continue
        musica.gravar_tags(c, {"letra": letra["texto"]})
        lrc = salvar_lrc(c, letra, artista, titulo)
        feitos.append({"nome": os.path.basename(c), "fonte": letra["fonte"], "lrc": bool(lrc)})
    return {"feitos": feitos, "sem": sem, "ja": ja}


def _tem_letra(c):
    try:
        import mutagen
        m = mutagen.File(c)
        if m is None or not m.tags:
            return False
        return any(str(k).startswith("USLT") or k in ("\xa9lyr", "lyrics", "LYRICS") for k in m.tags.keys())
    except Exception:  # noqa: BLE001
        return False
