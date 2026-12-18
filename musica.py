"""Música completa: álbum, artista do álbum, nº da faixa, ano e capa (dados públicos do Spotify).

Usado ao baixar músicas: decide a pasta do álbum, grava as informações dentro do arquivo
(MP3, M4A, FLAC, OPUS/OGG) e salva a capa (cover.jpg) na pasta do álbum.
"""
import html
import json
import os
import re
import threading

_cache_album = {}
_trava = threading.Lock()


def _ler(ydl, url, binario=False):
    from yt_dlp.networking import Request
    r = ydl.urlopen(Request(url, headers={"User-Agent": "Mozilla/5.0", "Accept-Language": "pt-BR,pt;q=0.9"}))
    dados = r.read(15 * 1024 * 1024)
    return dados if binario else dados.decode("utf-8", "replace")


def capa_grande(url):
    """Capa do Spotify no maior tamanho que eles servem (~1000 px em vez de 640)."""
    return re.sub(r"ab67616d0000(b273|1e02|4851)", "ab67616d000082c1", url or "")


def _album_embed(ydl, aid):
    """Nome, artista do álbum, capa e total de faixas (página pública do player do Spotify)."""
    with _trava:
        if aid in _cache_album:
            return _cache_album[aid]
    r = {}
    try:
        h = _ler(ydl, f"https://open.spotify.com/embed/album/{aid}")
        m = re.search(r'<script id="__NEXT_DATA__" type="application/json">(.*?)</script>', h, re.S)
        ent = json.loads(m.group(1))["props"]["pageProps"]["state"]["data"]["entity"]
        imgs = sorted((ent.get("visualIdentity") or {}).get("image") or [], key=lambda i: -(i.get("maxWidth") or 0))
        r = {"album": ent.get("name") or ent.get("title") or "", "album_artista": (ent.get("subtitle") or "").replace("\xa0", " "),
             "total": len(ent.get("trackList") or []), "capa": capa_grande(imgs[0]["url"]) if imgs else ""}
    except Exception:  # noqa: BLE001
        r = {}
    with _trava:
        _cache_album[aid] = r
    return r


def spotify_meta(ydl, sid):
    """Dados completos de uma faixa do Spotify pelo id. Devolve {} se não conseguir."""
    if not sid:
        return {}
    try:
        h = _ler(ydl, f"https://open.spotify.com/track/{sid}")
    except Exception:  # noqa: BLE001
        return {}

    def meta(nome):
        m = re.search(r'<meta (?:name|property)="%s" content="([^"]*)"' % re.escape(nome), h)
        return html.unescape(m.group(1)) if m else ""
    r = {}
    desc = meta("og:description")            # "Artista · Álbum · Song · 2022"
    partes = [p.strip() for p in desc.split("·")]
    if len(partes) >= 3:
        r["album"] = partes[1]
    n = meta("music:album:track")
    if n.isdigit():
        r["faixa_n"] = int(n)
    data = meta("music:release_date")
    if data:
        r["data"] = data[:10]
        r["ano"] = data[:4]
    capa = meta("og:image")
    if capa:
        r["capa"] = capa_grande(capa)
    alb = re.search(r"/album/([A-Za-z0-9]+)", meta("music:album"))
    if alb:
        a = _album_embed(ydl, alb.group(1))
        for k in ("album", "album_artista", "capa", "total"):
            if a.get(k):
                r[k] = a[k]
    if not r.get("album_artista"):
        r["album_artista"] = meta("music:musician_description").split(",")[0].strip()
    return r


_cache_genero = {}
_GENERICOS = {"music", "música", "musica", "other", "outros", "vários", ""}


def _norm(t):
    import unicodedata
    t = unicodedata.normalize("NFKD", re.sub(r"['’´`]", "", str(t or "").lower()))
    return re.sub(r"[^a-z0-9]+", " ", "".join(c for c in t if not unicodedata.combining(c))).strip()


def _json_url(url):
    import urllib.request
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=10) as r:  # noqa: S310
        return json.loads(r.read(2 * 1024 * 1024).decode("utf-8", "replace"))


def genero(artista, album="", titulo=""):
    """Gênero musical (ex.: Rock, MPB, Sertanejo, Pop) pela busca pública da Apple Music; se não achar, pelo Deezer."""
    import urllib.parse
    artista = (artista or "").split(",")[0].strip()
    if not artista:
        return ""
    chave = (_norm(artista), _norm(album) or _norm(titulo))
    if chave in _cache_genero:
        return _cache_genero[chave]
    achado = ""
    a_norm = _norm(artista)

    def do_artista(nome):
        n = _norm(nome)
        return bool(n) and (n == a_norm or a_norm in n or n in a_norm)
    buscas = []
    if album:
        buscas.append(("album", f"{artista} {album}"))
    if titulo:
        buscas.append(("song", f"{artista} {titulo}"))
    buscas.append(("musicArtist", artista))
    for entidade, termo in buscas:
        try:
            d = _json_url(f"https://itunes.apple.com/search?term={urllib.parse.quote(termo)}&media=music&entity={entidade}&limit=10&country=br&lang=pt_br")
        except Exception:  # noqa: BLE001
            continue
        for x in d.get("results") or []:
            g = (x.get("primaryGenreName") or "").strip()
            if g and _norm(g) not in _GENERICOS and do_artista(x.get("artistName")):
                achado = g
                break
        if achado:
            break
    if not achado and album:
        try:
            d = _json_url(f"https://api.deezer.com/search/album?q={urllib.parse.quote(artista + ' ' + album)}&limit=5")
            for x in d.get("data") or []:
                if do_artista((x.get("artist") or {}).get("name")):
                    g = ((_json_url(f"https://api.deezer.com/album/{int(x['id'])}").get("genres") or {}).get("data") or [{}])[0].get("name", "")
                    if g and _norm(g) not in _GENERICOS:
                        achado = g
                    break
        except Exception:  # noqa: BLE001
            pass
    _cache_genero[chave] = achado
    return achado


_cache_completar = {}


def _mesmo(a, b):
    a, b = _norm(a), _norm(b)
    return bool(a) and bool(b) and (a == b or a in b or b in a)


def completar(f):
    """0.50: preenche o que falta na música (álbum, artista do álbum, faixa, total, disco, data, gênero,
    capa grande, ISRC, gravadora) pela busca pública da Apple Music e do Deezer. Não troca o que já tem."""
    import urllib.parse
    artista = (f.get("artista") or "").split(",")[0].strip()
    titulo = re.sub(r"\s*[\(\[](?:official|oficial|clipe|video|vídeo|lyric|letra|audio|áudio)[^\)\]]*[\)\]]", "",
                    f.get("titulo") or "", flags=re.I).strip()
    if not artista or not titulo:
        return f
    chave = (_norm(artista), _norm(titulo), _norm(f.get("album")))
    achado = _cache_completar.get(chave)
    if achado is None:
        achado = {}
        try:
            d = _json_url("https://itunes.apple.com/search?term=" + urllib.parse.quote(f"{artista} {titulo}")
                          + "&media=music&entity=song&limit=15&country=br&lang=pt_br")
            boas = [x for x in d.get("results") or [] if _mesmo(x.get("artistName"), artista) and _mesmo(x.get("trackName"), titulo)]
            ruim = re.compile(r"ao vivo|live|ac[uú]stico|greatest|hits|best of|cole[cç][aã]o|the essential|karaok|remix", re.I)
            boas.sort(key=lambda x: (not _mesmo(x.get("collectionName"), f.get("album")) if f.get("album") else 0,
                                     bool(ruim.search(x.get("collectionName") or "")), x.get("releaseDate") or "9"))
            if boas:
                x = boas[0]
                capa = (x.get("artworkUrl100") or "").replace("100x100bb", "1200x1200bb")
                achado = {"album": x.get("collectionName") or "", "album_artista": x.get("collectionArtistName") or x.get("artistName") or "",
                          "faixa_n": x.get("trackNumber"), "total": x.get("trackCount"), "disco": x.get("discNumber"),
                          "discos": x.get("discCount"), "data": (x.get("releaseDate") or "")[:10],
                          "genero": x.get("primaryGenreName") if _norm(x.get("primaryGenreName")) not in _GENERICOS else "",
                          "capa": capa, "copyright": x.get("copyright") or ""}
        except Exception:  # noqa: BLE001
            pass
        try:
            d = _json_url("https://api.deezer.com/search?q=" + urllib.parse.quote(f'artist:"{artista}" track:"{titulo}"') + "&limit=5")
            x = next((x for x in d.get("data") or [] if _mesmo((x.get("artist") or {}).get("name"), artista) and _mesmo(x.get("title"), titulo)), None)
            if x:
                t = _json_url(f"https://api.deezer.com/track/{int(x['id'])}")
                al = t.get("album") or {}
                extra = {"isrc": t.get("isrc") or "", "album": al.get("title") or "", "faixa_n": t.get("track_position"),
                         "disco": t.get("disk_number"), "data": t.get("release_date") or "", "capa": al.get("cover_xl") or ""}
                try:
                    a2 = _json_url(f"https://api.deezer.com/album/{int(al['id'])}") if al.get("id") else {}
                    extra.update({"gravadora": a2.get("label") or "", "total": a2.get("nb_tracks"),
                                  "album_artista": (a2.get("artist") or {}).get("name") or ""})
                except Exception:  # noqa: BLE001
                    pass
                for k, v in extra.items():
                    if v and not achado.get(k):
                        achado[k] = v
        except Exception:  # noqa: BLE001
            pass
        _cache_completar[chave] = achado
    if achado and titulo != (f.get("titulo") or ""):
        f["titulo"] = titulo          # tira "(Official Video)" e parecidos do nome
    for k, v in achado.items():
        if v and not f.get(k):
            f[k] = v
    return f


def limpar_nome(t):
    t = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", str(t or "")).strip(" .")
    return t[:120] or "Sem nome"


def pasta_do_album(base, artista, album):
    if not album:
        return os.path.join(base, "Músicas avulsas")
    return os.path.join(base, limpar_nome(f"{artista} - {album}" if artista else album))


def baixar_capa(ydl, url):
    try:
        dados = _ler(ydl, url, binario=True)
        return dados if dados[:3] == b"\xff\xd8\xff" or dados[:8] == b"\x89PNG\r\n\x1a\n" else None
    except Exception:  # noqa: BLE001
        return None


def salvar_capa_na_pasta(pasta, capa):
    """cover.jpg na pasta do álbum (players e o Windows mostram como capa da pasta)."""
    if not capa:
        return
    alvo = os.path.join(pasta, "cover.jpg")
    if os.path.exists(alvo):
        return
    try:
        if capa[:3] != b"\xff\xd8\xff":
            import io

            from PIL import Image
            b = io.BytesIO()
            Image.open(io.BytesIO(capa)).convert("RGB").save(b, "JPEG", quality=92)
            capa = b.getvalue()
        with open(alvo, "wb") as f:
            f.write(capa)
    except Exception:  # noqa: BLE001
        pass


def gravar_tags(arquivo, f, capa=None):
    """Grava título, artista, álbum, artista do álbum, nº da faixa e do disco, data, gênero, compositor,
    gravadora, ISRC, copyright, letra e capa dentro do arquivo."""
    try:
        import mutagen  # noqa: F401
    except ImportError:
        return False
    ext = os.path.splitext(arquivo)[1].lower()
    titulo, artista = f.get("titulo") or "", f.get("artista") or ""
    album, aa, gen = f.get("album") or "", f.get("album_artista") or "", f.get("genero") or ""
    n, total, ano = f.get("faixa_n"), f.get("total"), f.get("data") or f.get("ano") or ""
    mime = "image/png" if capa and capa[:4] == b"\x89PNG" else "image/jpeg"
    disco, discos = f.get("disco"), f.get("discos")
    comp, grav, isrc = f.get("compositor") or "", f.get("gravadora") or "", f.get("isrc") or ""
    cop, letra = f.get("copyright") or "", f.get("letra") or ""
    try:
        if ext == ".mp3":
            from mutagen.id3 import APIC, ID3, TALB, TCON, TDRC, TIT2, TPE1, TPE2, TRCK, ID3NoHeaderError
            try:
                t = ID3(arquivo)
            except ID3NoHeaderError:
                t = ID3()
            for k, cls, v in (("TIT2", TIT2, titulo), ("TPE1", TPE1, artista), ("TALB", TALB, album),
                              ("TPE2", TPE2, aa), ("TDRC", TDRC, ano), ("TCON", TCON, gen)):
                if v:
                    t.setall(k, [cls(encoding=3, text=v)])
            if n:
                t.setall("TRCK", [TRCK(encoding=3, text=f"{n}/{total}" if total else str(n))])
            from mutagen.id3 import TCOM, TCOP, TPOS, TPUB, TSRC, USLT
            for k, cls, v in (("TCOM", TCOM, comp), ("TPUB", TPUB, grav), ("TSRC", TSRC, isrc), ("TCOP", TCOP, cop),
                              ("TPOS", TPOS, f"{disco}/{discos}" if disco and discos else str(disco or ""))):
                if v:
                    t.setall(k, [cls(encoding=3, text=v)])
            if letra:
                t.delall("USLT")
                t.add(USLT(encoding=3, lang="por", desc="", text=letra))
            if capa:
                t.delall("APIC")
                t.add(APIC(encoding=3, mime=mime, type=3, desc="Capa", data=capa))
            t.save(arquivo, v2_version=3)
        elif ext in (".m4a", ".mp4", ".aac"):
            from mutagen.mp4 import MP4, MP4Cover
            t = MP4(arquivo)
            for k, v in (("\xa9nam", titulo), ("\xa9ART", artista), ("\xa9alb", album), ("aART", aa), ("\xa9day", ano), ("\xa9gen", gen)):
                if v:
                    t[k] = [v]
            if n:
                t["trkn"] = [(int(n), int(total or 0))]
            if disco:
                t["disk"] = [(int(disco), int(discos or 0))]
            for k, v in (("\xa9wrt", comp), ("cprt", cop), ("\xa9lyr", letra)):
                if v:
                    t[k] = [v]
            from mutagen.mp4 import MP4FreeForm
            for k, v in (("ISRC", isrc), ("LABEL", grav)):
                if v:
                    t["----:com.apple.iTunes:" + k] = [MP4FreeForm(v.encode("utf-8"))]
            if capa:
                t["covr"] = [MP4Cover(capa, MP4Cover.FORMAT_PNG if mime == "image/png" else MP4Cover.FORMAT_JPEG)]
            t.save()
        elif ext in (".flac", ".opus", ".ogg"):
            import base64

            from mutagen import File
            from mutagen.flac import Picture
            t = File(arquivo)
            if t is None:
                return False
            if t.tags is None:
                t.add_tags()
            for k, v in (("title", titulo), ("artist", artista), ("album", album), ("albumartist", aa), ("date", ano), ("genre", gen)):
                if v:
                    t[k] = [v]
            if n:
                t["tracknumber"] = [str(n)]
                if total:
                    t["tracktotal"] = [str(total)]
            for k, v in (("discnumber", str(disco or "")), ("disctotal", str(discos or "")), ("composer", comp),
                         ("organization", grav), ("isrc", isrc), ("copyright", cop), ("lyrics", letra)):
                if v:
                    t[k] = [v]
            if capa:
                p = Picture()
                p.type, p.mime, p.desc, p.data = 3, mime, "Capa", capa
                if ext == ".flac":
                    t.clear_pictures()
                    t.add_picture(p)
                else:
                    t["metadata_block_picture"] = [base64.b64encode(p.write()).decode()]
            t.save()
        else:
            return False
        return True
    except Exception:  # noqa: BLE001
        return False
