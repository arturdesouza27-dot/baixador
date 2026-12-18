"""Ferramentas de organizar arquivos: arrumar pasta, achar repetidos, renomear vários, arrumar músicas e ZIP.

Tudo que move ou renomeia guarda um registro para "Desfazer"."""
import hashlib
import json
import os
import re
import shutil
import time
import zipfile

WIN = os.name == "nt"

TIPOS = [
    ("Imagens", "jpg jpeg png gif webp bmp tif tiff heic heif raw cr2 nef arw dng svg ico avif"),
    ("Vídeos", "mp4 mkv mov avi webm wmv m4v 3gp flv ts mpg mpeg"),
    ("Músicas", "mp3 m4a wav flac ogg opus wma aac aiff mid midi"),
    ("PDFs", "pdf"),
    ("Documentos", "doc docx odt rtf txt md epub pages"),
    ("Planilhas", "xls xlsx ods csv numbers"),
    ("Apresentações", "ppt pptx odp key"),
    ("Compactados", "zip rar 7z tar gz bz2 xz tgz"),
    ("Instaladores", "exe msi msix appx dmg apk iso"),
    ("Design", "psd ai indd cdr afdesign afphoto fig sketch xd eps skp dwg dxf blend obj fbx stl ttf otf woff woff2"),
]
_EXT = {e: nome for nome, exts in TIPOS for e in exts.split()}
MESES = ["01 Janeiro", "02 Fevereiro", "03 Março", "04 Abril", "05 Maio", "06 Junho", "07 Julho", "08 Agosto",
         "09 Setembro", "10 Outubro", "11 Novembro", "12 Dezembro"]
MUSICA_EXT = {".mp3", ".m4a", ".flac", ".ogg", ".opus", ".wma", ".aac", ".wav"}
_PROIBIDO = re.compile(r'[<>:"/\\|?*\x00-\x1f]')

_registro = None   # caminho do arquivo com o último "desfazer" (definido pelo app)


class ErroArquivos(Exception):
    pass


def definir_registro(caminho):
    global _registro
    _registro = caminho


def limpo(nome):
    nome = _PROIBIDO.sub("", nome or "").strip().rstrip(". ")
    return nome[:120] or "Sem nome"


def _livre(destino):
    """Se já existe um arquivo com esse nome, acrescenta (2), (3)…"""
    if not os.path.exists(destino):
        return destino
    base, ext = os.path.splitext(destino)
    n = 2
    while os.path.exists(f"{base} ({n}){ext}"):
        n += 1
    return f"{base} ({n}){ext}"


def _arquivos(pasta):
    try:
        with os.scandir(pasta) as it:
            return sorted((e for e in it if e.is_file(follow_symlinks=False) and not e.name.startswith(".")
                           and e.name.lower() not in ("desktop.ini", "thumbs.db")), key=lambda e: e.name.lower())
    except OSError as e:
        raise ErroArquivos(f"Não consegui abrir a pasta: {e}") from e


def _mover(pares, titulo):
    """pares: [(de, para)]. Move tudo, guarda o desfazer e devolve o resultado."""
    feitos, erros = [], []
    for de, para in pares:
        try:
            os.makedirs(os.path.dirname(para), exist_ok=True)
            para = _livre(para) if os.path.normcase(de) != os.path.normcase(para) else para
            if de.lower() == para.lower() and de != para:      # só muda maiúsculas: no Windows passa por um nome temporário
                tmp = de + ".tmp-baixador"
                os.rename(de, tmp)
                de_real = tmp
            else:
                de_real = de
            shutil.move(de_real, para)
            feitos.append([de, para])
        except OSError as e:
            erros.append(f"{os.path.basename(de)}: {e.strerror or e}")
    if feitos and _registro:
        try:
            os.makedirs(os.path.dirname(_registro), exist_ok=True)
            with open(_registro, "w", encoding="utf-8") as f:
                json.dump({"titulo": titulo, "quando": time.time(), "feitos": feitos}, f, ensure_ascii=False)
        except OSError:
            pass
    return {"movidos": len(feitos), "erros": erros[:20], "feitos": feitos[:500]}


def ultimo():
    """O que dá para desfazer agora (ou None)."""
    try:
        with open(_registro, encoding="utf-8") as f:
            r = json.load(f)
        return {"titulo": r["titulo"], "quando": r["quando"], "quantos": len(r["feitos"])}
    except (OSError, ValueError, KeyError, TypeError):
        return None


def desfazer():
    try:
        with open(_registro, encoding="utf-8") as f:
            r = json.load(f)
    except (OSError, ValueError, TypeError):
        raise ErroArquivos("Não há nada para desfazer.") from None
    voltou, erros, pastas = 0, [], set()
    for de, para in reversed(r.get("feitos", [])):
        try:
            if os.path.exists(para) and not os.path.exists(de):
                os.makedirs(os.path.dirname(de), exist_ok=True)
                shutil.move(para, de)
                voltou += 1
                pastas.add(os.path.dirname(para))
        except OSError as e:
            erros.append(f"{os.path.basename(para)}: {e.strerror or e}")
    for p in sorted(pastas, key=len, reverse=True):     # tira as pastas que ficaram vazias
        try:
            os.removedirs(p)
        except OSError:
            pass
    try:
        os.remove(_registro)
    except OSError:
        pass
    return {"voltaram": voltou, "erros": erros[:20]}


# ------------------------------------------------------------------ arrumar uma pasta
def arrumar_plano(pasta, modo="tipo"):
    pares = []
    for e in _arquivos(pasta):
        if e.name.endswith((".crdownload", ".part", ".tmp")):
            continue
        if modo == "data":
            t = time.localtime(e.stat().st_mtime)
            sub = os.path.join(str(t.tm_year), MESES[t.tm_mon - 1])
        else:
            sub = _EXT.get(os.path.splitext(e.name)[1].lower().lstrip("."), "Outros")
        pares.append((e.path, os.path.join(pasta, sub, e.name)))
    return pares


def arrumar(pasta, modo="tipo", fazer=False):
    pares = arrumar_plano(pasta, modo)
    if not fazer:
        grupos = {}
        for de, para in pares:
            g = os.path.relpath(os.path.dirname(para), pasta)
            grupos.setdefault(g, []).append(os.path.basename(de))
        return {"pasta": pasta, "total": len(pares),
                "grupos": [{"nome": g.replace(os.sep, " › "), "quantos": len(l), "exemplos": l[:4]}
                           for g, l in sorted(grupos.items())]}
    return _mover(pares, "Arrumar " + os.path.basename(pasta.rstrip("\\/")))


# ------------------------------------------------------------------ repetidos
def _hash(caminho, cancelado, parcial=False):
    h = hashlib.blake2b(digest_size=20)
    with open(caminho, "rb") as f:
        if parcial:
            h.update(f.read(65536))
        else:
            while True:
                if cancelado and cancelado():
                    raise ErroArquivos("Parou.")
                b = f.read(1 << 20)
                if not b:
                    break
                h.update(b)
    return h.hexdigest()


def repetidos(pasta, subpastas=True, minimo=1, cancelado=None, progresso=None):
    por_tam, n, t0 = {}, 0, time.time()
    for raiz, dirs, nomes in os.walk(pasta):
        dirs[:] = [d for d in dirs if not d.startswith(".") and d not in ("$RECYCLE.BIN", "System Volume Information", "Repetidos (para apagar)")]
        for nome in nomes:
            if cancelado and cancelado():
                return {"cancelado": True, "grupos": [], "arquivos": n}
            c = os.path.join(raiz, nome)
            try:
                st = os.stat(c)
            except OSError:
                continue
            if st.st_size >= minimo and os.path.isfile(c):
                por_tam.setdefault(st.st_size, []).append((c, st.st_mtime))
                n += 1
                if progresso and n % 500 == 0:
                    progresso(n, time.time() - t0)
        if not subpastas:
            break
    grupos = []
    candidatos = [(tam, l) for tam, l in por_tam.items() if len(l) > 1]
    for tam, lista in candidatos:
        rapido = {}
        for c, m in lista:
            try:
                rapido.setdefault(_hash(c, cancelado, parcial=True), []).append((c, m))
            except (OSError, ErroArquivos):
                if cancelado and cancelado():
                    return {"cancelado": True, "grupos": grupos, "arquivos": n}
        for l2 in rapido.values():
            if len(l2) < 2:
                continue
            cheio = {}
            for c, m in l2:
                try:
                    k = _hash(c, cancelado) if tam > 65536 else "p"
                except ErroArquivos:
                    return {"cancelado": True, "grupos": grupos, "arquivos": n}
                except OSError:
                    continue
                cheio.setdefault(k, []).append((c, m))
            for l3 in cheio.values():
                if len(l3) > 1:
                    l3.sort(key=lambda x: x[1])     # o mais antigo primeiro: costuma ser o original
                    grupos.append({"tamanho": tam, "arquivos": [
                        {"caminho": c, "nome": os.path.basename(c), "pasta": os.path.dirname(c),
                         "data": time.strftime("%d/%m/%Y %H:%M", time.localtime(m))} for c, m in l3]})
    grupos.sort(key=lambda g: g["tamanho"] * (len(g["arquivos"]) - 1), reverse=True)
    return {"pasta": pasta, "arquivos": n, "grupos": grupos[:500],
            "sobra": sum(g["tamanho"] * (len(g["arquivos"]) - 1) for g in grupos)}


def _lixeira_win(caminhos):
    import ctypes
    from ctypes import wintypes

    class SHFILEOPSTRUCTW(ctypes.Structure):
        _fields_ = [("hwnd", wintypes.HWND), ("wFunc", wintypes.UINT), ("pFrom", wintypes.LPCWSTR),
                    ("pTo", wintypes.LPCWSTR), ("fFlags", ctypes.c_ushort), ("fAnyOperationsAborted", wintypes.BOOL),
                    ("hNameMappings", ctypes.c_void_p), ("lpszProgressTitle", wintypes.LPCWSTR)]
    FO_DELETE, FOF_SILENT, FOF_NOCONFIRMATION, FOF_ALLOWUNDO, FOF_NOERRORUI = 3, 4, 16, 64, 1024
    op = SHFILEOPSTRUCTW(None, FO_DELETE, "\0".join(caminhos) + "\0\0", None,
                         FOF_SILENT | FOF_NOCONFIRMATION | FOF_ALLOWUNDO | FOF_NOERRORUI, False, None, None)
    return ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op)) == 0


def para_lixeira(caminhos, base=None):
    """No Windows vai para a Lixeira (dá para recuperar). Nos outros sistemas, para uma pasta 'Repetidos (para apagar)'."""
    caminhos = [os.path.abspath(c) for c in caminhos if c and os.path.isfile(c)]
    if not caminhos:
        return {"apagados": 0, "liberado": 0, "erros": []}
    tam = sum(os.path.getsize(c) for c in caminhos)
    if WIN:
        ok = _lixeira_win(caminhos)
        sobrou = [c for c in caminhos if os.path.exists(c)]
        livre = tam - sum(os.path.getsize(c) for c in sobrou)
        return {"apagados": len(caminhos) - len(sobrou), "liberado": livre, "lixeira": True,
                "erros": [] if ok else [f"{len(sobrou)} arquivo(s) não foram para a Lixeira."]}
    destino = os.path.join(base or os.path.dirname(caminhos[0]), "Repetidos (para apagar)")
    r = _mover([(c, os.path.join(destino, os.path.basename(c))) for c in caminhos], "Repetidos")
    return {"apagados": r["movidos"], "liberado": tam, "pasta": destino, "erros": r["erros"]}


# ------------------------------------------------------------------ renomear vários
def renomear_plano(caminhos, regra):
    modo = regra.get("modo", "numerar")
    base, inicio = (regra.get("nome") or "").strip(), int(regra.get("inicio") or 1)
    digitos = max(len(str(inicio + len(caminhos) - 1)), int(regra.get("digitos") or 2))
    de, por = regra.get("de") or "", regra.get("por") or ""
    pares = []
    for i, c in enumerate(caminhos):
        nome, ext = os.path.splitext(os.path.basename(c))
        if modo == "numerar":
            novo = f"{base} {str(inicio + i).zfill(digitos)}".strip() if base else str(inicio + i).zfill(digitos)
        elif modo == "trocar":
            if not de:
                novo = nome
            elif regra.get("maiusculas_iguais"):
                novo = nome.replace(de, por)
            else:
                novo = re.sub(re.escape(de), lambda _m: por, nome, flags=re.I)
        elif modo == "data":
            try:
                t = time.localtime(os.path.getmtime(c))
            except OSError:
                t = time.localtime()
            novo = time.strftime("%Y-%m-%d %H.%M.%S", t) + (f" {base}" if base else "")
        elif modo == "caixa":
            caixa = regra.get("caixa", "frase")
            novo = (nome.upper() if caixa == "maiusculas" else nome.lower() if caixa == "minusculas"
                    else nome.title() if caixa == "titulo" else nome[:1].upper() + nome[1:].lower())
        elif modo == "inicio_fim":
            novo = f"{regra.get('antes') or ''}{nome}{regra.get('depois') or ''}"
        else:
            novo = nome
        novo = limpo(novo) + (ext.lower() if regra.get("ext_minuscula") else ext)
        pares.append((c, os.path.join(os.path.dirname(c), novo)))
    # nomes repetidos dentro do próprio lote ganham (2), (3)…
    vistos = {}
    saida = []
    for de_c, para in pares:
        k = para.lower()
        if k in vistos:
            vistos[k] += 1
            b, e = os.path.splitext(para)
            para = f"{b} ({vistos[k]}){e}"
        else:
            vistos[k] = 1
        saida.append((de_c, para))
    return saida


def renomear(caminhos, regra, fazer=False):
    pares = renomear_plano([c for c in caminhos if os.path.isfile(c)], regra)
    if not fazer:
        return {"itens": [{"de": os.path.basename(a), "para": os.path.basename(b)} for a, b in pares[:300]],
                "total": len(pares), "iguais": sum(1 for a, b in pares if a == b)}
    pares = [(a, b) for a, b in pares if a != b]
    # duas passadas: primeiro nomes temporários, assim A→B e B→A não se atrapalham
    tmp = []
    for a, b in pares:
        t = a + f".ren{len(tmp)}.tmp"
        try:
            os.rename(a, t)
            tmp.append((a, t, b))
        except OSError:
            pass
    feitos = []
    for a, t, b in tmp:
        try:
            alvo = _livre(b)
            os.rename(t, alvo)
            feitos.append([a, alvo])
        except OSError:
            os.rename(t, a)
    if feitos and _registro:
        try:
            with open(_registro, "w", encoding="utf-8") as f:
                json.dump({"titulo": "Renomear", "quando": time.time(), "feitos": feitos}, f, ensure_ascii=False)
        except OSError:
            pass
    return {"movidos": len(feitos), "erros": [f"{os.path.basename(a)} não mudou" for a, *_ in pares[len(feitos):]][:20],
            "feitos": feitos[:500]}


def da_pasta(pasta):
    return [e.path for e in _arquivos(pasta)]


# ------------------------------------------------------------------ arrumar músicas
def _tags(caminho):
    try:
        import mutagen
        m = mutagen.File(caminho, easy=True)
    except Exception:  # noqa: BLE001
        return {}
    if not m or not m.tags:
        return {}
    g = lambda k: (m.tags.get(k) or [""])[0].strip()  # noqa: E731
    return {"artista": g("albumartist") or g("artist"), "album": g("album"), "titulo": g("title"),
            "genero": g("genre"), "ano": g("date")[:4], "faixa": g("tracknumber").split("/")[0]}


def _capa(caminho):
    try:
        import mutagen
        m = mutagen.File(caminho)
    except Exception:  # noqa: BLE001
        return None
    if m is None:
        return None
    try:
        if hasattr(m, "pictures") and m.pictures:
            return m.pictures[0].data
        tags = m.tags or {}
        for k in list(tags.keys()):
            if str(k).startswith("APIC"):
                return tags[k].data
        if "covr" in tags and tags["covr"]:
            return bytes(tags["covr"][0])
    except Exception:  # noqa: BLE001
        return None
    return None


def _completar_pasta(pasta):
    """0.50: antes de arrumar, completa álbum, faixa, ano, gênero e capa das músicas que estão sem."""
    import musica
    n = 0
    for raiz, _dirs, nomes in os.walk(pasta):
        for nome in nomes:
            c = os.path.join(raiz, nome)
            if os.path.splitext(nome)[1].lower() not in MUSICA_EXT:
                continue
            t = _tags(c)
            if not t.get("artista") or not t.get("titulo") or (t.get("album") and t.get("genero") and t.get("faixa") and t.get("ano")):
                continue
            f = {"artista": t["artista"], "titulo": t["titulo"], "album": t.get("album") or ""}
            try:
                musica.completar(f)
            except Exception:  # noqa: BLE001
                continue
            novo = {k: v for k, v in f.items() if v and k not in ("artista", "titulo", "capa")
                    and not t.get({"faixa_n": "faixa", "data": "ano"}.get(k, k))}
            capa = None
            if f.get("capa") and _capa(c) is None:
                try:
                    import urllib.request
                    with urllib.request.urlopen(urllib.request.Request(f["capa"], headers={"User-Agent": "Mozilla/5.0"}), timeout=15) as r:  # noqa: S310
                        capa = r.read(10 * 1024 * 1024)
                except Exception:  # noqa: BLE001
                    capa = None
            if (novo or capa) and musica.gravar_tags(c, novo, capa):
                n += 1
    return n


def musicas(pasta, fazer=False, generos=True, renomear_faixas=True):
    plano, sem = [], []
    completadas = _completar_pasta(pasta) if fazer and generos else 0
    for raiz, _dirs, nomes in os.walk(pasta):
        for nome in sorted(nomes):
            c = os.path.join(raiz, nome)
            if os.path.splitext(nome)[1].lower() not in MUSICA_EXT:
                continue
            t = _tags(c)
            if not t.get("artista"):
                sem.append(nome)
                continue
            album = t.get("album") or "Sem álbum"
            sub = limpo(f"{t['artista']} - {album}")
            novo = nome
            if renomear_faixas and t.get("titulo"):
                n = t.get("faixa") or ""
                novo = limpo((f"{n.zfill(2)} " if n.isdigit() else "") + t["titulo"]) + os.path.splitext(nome)[1].lower()
            plano.append((c, os.path.join(pasta, sub, novo), t))
    if not fazer:
        grupos = {}
        for _c, para, t in plano:
            grupos.setdefault(os.path.basename(os.path.dirname(para)), []).append(t)
        return {"pasta": pasta, "total": len(plano), "sem_dados": sem[:30], "quantos_sem": len(sem),
                "grupos": [{"nome": g, "quantos": len(l), "genero": next((x["genero"] for x in l if x.get("genero")), ""),
                            "sem_genero": sum(1 for x in l if not x.get("genero"))} for g, l in sorted(grupos.items())]}
    r = _mover([(c, p) for c, p, _t in plano if os.path.normcase(c) != os.path.normcase(p)], "Arrumar músicas")
    destino = {os.path.normcase(a): b for a, b in r["feitos"]}
    capas, gens, cache = 0, 0, {}
    for c, p, t in plano:
        atual = destino.get(os.path.normcase(c), c if os.path.exists(c) else p)
        pasta_alb = os.path.dirname(atual)
        if not any(os.path.exists(os.path.join(pasta_alb, n)) for n in ("cover.jpg", "cover.png", "folder.jpg")):
            dados = _capa(atual)
            if dados:
                try:
                    ext = ".png" if dados[:4] == b"\x89PNG" else ".jpg"
                    with open(os.path.join(pasta_alb, "cover" + ext), "wb") as f:
                        f.write(dados)
                    capas += 1
                except OSError:
                    pass
        if generos and not t.get("genero"):
            k = (t["artista"].lower(), (t.get("album") or "").lower())
            if k not in cache:
                try:
                    import musica
                    cache[k] = musica.genero(t["artista"], t.get("album") or "", t.get("titulo") or "")
                except Exception:  # noqa: BLE001
                    cache[k] = ""
            if cache[k]:
                try:
                    import musica
                    if musica.gravar_tags(atual, {"genero": cache[k]}):
                        gens += 1
                except Exception:  # noqa: BLE001
                    pass
    r.update({"capas": capas, "generos": gens, "completadas": completadas, "sem_dados": len(sem)})
    return r


# ------------------------------------------------------------------ ZIP
def compactar(caminhos, destino_zip, progresso=None, cancelado=None):
    caminhos = [c for c in caminhos if os.path.exists(c)]
    if not caminhos:
        raise ErroArquivos("Escolha os arquivos ou pastas para compactar.")
    destino_zip = _livre(destino_zip)
    lista = []
    for c in caminhos:
        if os.path.isdir(c):
            raiz = os.path.dirname(os.path.abspath(c))
            for r, _d, ns in os.walk(c):
                for n in ns:
                    lista.append((os.path.join(r, n), os.path.relpath(os.path.join(r, n), raiz)))
        else:
            lista.append((c, os.path.basename(c)))
    usados = set()
    with zipfile.ZipFile(destino_zip, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for i, (c, nome) in enumerate(lista):
            if cancelado and cancelado():
                break
            if os.path.abspath(c) == os.path.abspath(destino_zip):
                continue
            b, e = os.path.splitext(nome)
            n = 2
            while nome.lower() in usados:
                nome = f"{b} ({n}){e}"
                n += 1
            usados.add(nome.lower())
            ja = os.path.splitext(c)[1].lower() in (".zip", ".rar", ".7z", ".jpg", ".jpeg", ".png", ".mp4", ".mp3", ".m4a", ".mkv", ".webm", ".gz")
            z.write(c, nome, compress_type=zipfile.ZIP_STORED if ja else zipfile.ZIP_DEFLATED)
            if progresso:
                progresso((i + 1) / len(lista))
    if cancelado and cancelado():
        try:
            os.remove(destino_zip)
        except OSError:
            pass
        raise ErroArquivos("Parou.")
    return destino_zip


def extrair(arquivo_zip, pasta=None, progresso=None):
    if not zipfile.is_zipfile(arquivo_zip):
        raise ErroArquivos("Esse arquivo não é um .zip (RAR e 7z ainda não abrem aqui).")
    pasta = pasta or _livre(os.path.splitext(arquivo_zip)[0])
    raiz = os.path.abspath(pasta)
    with zipfile.ZipFile(arquivo_zip) as z:
        nomes = z.infolist()
        if sum(i.file_size for i in nomes) > 50 * 1024 ** 3:
            raise ErroArquivos("Esse .zip abriria com mais de 50 GB. Não vou abrir por segurança.")
        for k, info in enumerate(nomes):
            alvo = os.path.abspath(os.path.join(raiz, info.filename))
            if not (alvo == raiz or alvo.startswith(raiz + os.sep)):
                continue     # nome com "../": pula, para não escrever fora da pasta
            if info.is_dir():
                os.makedirs(alvo, exist_ok=True)
                continue
            os.makedirs(os.path.dirname(alvo), exist_ok=True)
            with z.open(info) as src, open(alvo, "wb") as dst:
                shutil.copyfileobj(src, dst)
            if progresso:
                progresso((k + 1) / len(nomes))
    return raiz


def conteudo_zip(arquivo_zip):
    if not zipfile.is_zipfile(arquivo_zip):
        raise ErroArquivos("Esse arquivo não é um .zip.")
    with zipfile.ZipFile(arquivo_zip) as z:
        l = [i for i in z.infolist() if not i.is_dir()]
        return {"arquivos": len(l), "tamanho": sum(i.file_size for i in l), "nomes": [i.filename for i in l[:15]]}
