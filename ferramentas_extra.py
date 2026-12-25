"""
Baixador — aba "Ferramentas" (em teste).

Ferramentas do dia a dia que combinam com o resto do app, todas feitas no computador:
  • Comprimir arquivos    (vídeo, música, imagem, PDF, Word/Excel/PowerPoint — no MESMO formato)
  • Cortar vídeo ou música do PC
  • Diminuir imagens      (redimensionar e compactar em lote)
  • Aumentar imagem       (upscale com IA Real-ESRGAN; sem placa de vídeo compatível, modo simples)
  • Formato do vídeo      (9:16, 16:9, 1:1, 4:5 — cortando, seguindo o elemento principal ou com fundo)
  • QR Code               (de um link, texto ou Wi-Fi)
  • GIF                   (de um vídeo, com cores boas)
  • Figurinha do WhatsApp (imagem, GIF ou vídeo → WebP 512x512 dentro dos limites do WhatsApp)

Cada ferramenta recebe (arquivos, opcoes, destino, progresso, cancelado) e devolve a lista de
arquivos criados — ou um dicionário {"criados", "aviso", "tamanho_original"}. O original nunca
é alterado.
"""
import os
import re

import conversor
from conversor import AUDIO, ErroConversao, _duracao, _rodar_ffmpeg, sondar, tipo_de
from ferramentas_pdf import ErroPDF, _base, _pasta, nome_livre


class ErroFerramenta(ErroPDF):
    """Erro com mensagem simples para mostrar na tela."""


def _nada():
    return False


def tempo_digitado(t):
    """Aceita o tempo sem os dois pontos: '130' = 1:30, '1713' = 17:13, '11713' = 1:17:13,
    '17 13' = 17:13. Com 1 ou 2 números é segundos ('45', '90'). Devolve o texto com ':'."""
    t = (str(t or "")).strip()
    if re.fullmatch(r"\d{3,6}", t):
        s, resto = t[-2:], t[:-2]
        return (f"{resto[:-2]}:{resto[-2:]}:{s}" if len(resto) > 2 else f"{resto}:{s}")
    if re.fullmatch(r"\d+(\s+\d{1,2}){1,2}", t):
        return re.sub(r"\s+", ":", t)
    return t


def _ler_tempo(t):
    t = tempo_digitado(t).replace(",", ".")
    if not t:
        return None
    if not re.fullmatch(r"\d+(\.\d+)?|\d+:\d{1,2}(\.\d+)?|\d+:\d{1,2}:\d{1,2}(\.\d+)?", t):
        raise ErroFerramenta(f"Tempo inválido: “{t}”. Use minutos:segundos (ex.: 1:30).")
    s = 0.0
    for p in t.split(":"):
        s = s * 60 + float(p)
    return s


def _so(arquivos, tipos, nome):
    bons = [a for a in arquivos if tipo_de(a) in tipos]
    if not bons:
        raise ErroFerramenta(f"Nenhum arquivo serve para esta ferramenta (precisa ser {nome}).")
    return bons


def _ext(a):
    return os.path.splitext(a)[1].lower().lstrip(".")


# ======================================================================= comprimir
# Diminui o arquivo SEM mudar o formato: um .mp4 continua .mp4, um .docx continua .docx...
NIVEIS_COMP = {
    #          crf x264, crf vp9, maior lado do vídeo, fator de bitrate, qualidade jpg, maior lado imagem
    "leve":   dict(crf=24, vp9=34, lado=0, fator=0.75, jpg=85, webp=82, heic=72, img_lado=0, png_cores=0, doc_lado=3000),
    "medio":  dict(crf=27, vp9=37, lado=1920, fator=0.55, jpg=75, webp=72, heic=62, img_lado=0, png_cores=256, doc_lado=2000),
    "forte":  dict(crf=31, vp9=41, lado=1280, fator=0.38, jpg=62, webp=58, heic=50, img_lado=2560, png_cores=256, doc_lado=1400),
}
AUDIO_COMP = {  # extensão: (codec, {nível: bitrate})
    "mp3": ("libmp3lame", {"leve": 192, "medio": 128, "forte": 96}),
    "m4a": ("aac", {"leve": 160, "medio": 128, "forte": 96}),
    "aac": ("aac", {"leve": 160, "medio": 128, "forte": 96}),
    "ogg": ("libvorbis", {"leve": 160, "medio": 112, "forte": 80}),
    "oga": ("libvorbis", {"leve": 160, "medio": 112, "forte": 80}),
    "opus": ("libopus", {"leve": 128, "medio": 96, "forte": 64}),
    "wma": ("wmav2", {"leve": 160, "medio": 128, "forte": 96}),
    "ac3": ("ac3", {"leve": 256, "medio": 192, "forte": 128}),
}
ZIP_OFFICE = {"docx", "docm", "xlsx", "xlsm", "pptx", "pptm", "ppsx", "odt", "ods", "odp", "epub"}


class _Pular(Exception):
    """O arquivo não tem como ficar menor no mesmo formato (o motivo vai para o aviso)."""


def _bitrate(info, tipo):
    for s in info.get("streams") or []:
        if s.get("codec_type") == tipo and s.get("bit_rate"):
            try:
                return int(s["bit_rate"])
            except ValueError:
                pass
    try:
        return int(info.get("format", {}).get("bit_rate") or 0)
    except ValueError:
        return 0


def _comp_video(a, saida, nv, alvo_mb, progresso, cancelado, rotulo, trecho=None):
    """trecho=(início, duração): só um pedaço, para a prévia (a saída é .mp4 ou .webm)."""
    info = sondar(a)
    dur = _duracao(info)
    ext = _ext(a)
    v = next((s for s in info.get("streams") or [] if s.get("codec_type") == "video"
              and not (s.get("disposition") or {}).get("attached_pic")), None)
    if not v:
        raise _Pular("não tem imagem de vídeo")
    aud = next((s for s in info.get("streams") or [] if s.get("codec_type") == "audio"), None)
    args = ["-i", a, "-map", "0:v:0", "-map", "0:a?", "-map_metadata", "0"]
    if trecho:
        if ext in ("wmv", "mpeg", "mpg", "vob"):
            raise _Pular("a prévia não funciona com este formato de vídeo")
        args = ["-ss", f"{trecho[0]:.2f}", "-t", f"{trecho[1]:.2f}", "-i", a, "-map", "0:v:0", "-map", "0:a:0?"]
    filtros = []
    if nv["lado"]:
        L = nv["lado"]
        filtros.append(f"scale='if(gte(iw,ih),min({L},iw),-2)':'if(gte(iw,ih),-2,min({L},ih))'")
    filtros.append("scale=trunc(iw/2)*2:trunc(ih/2)*2")
    args += ["-vf", ",".join(filtros)]
    vbr_orig = _bitrate(info, "video") or 0
    abr_orig = _bitrate(info, "audio") if aud else 0

    def kbps_alvo(audio_kbps):
        return max(120, int(alvo_mb * 8 * 1024 * 0.94 / dur) - audio_kbps)

    if ext == "webm":
        args += ["-c:v", "libvpx-vp9", "-row-mt", "1", "-deadline", "good", "-cpu-used", "4"]
        args += (["-b:v", f"{kbps_alvo(96)}k"] if alvo_mb and dur else ["-crf", str(nv["vp9"]), "-b:v", "0"])
        args += ["-c:a", "libopus", "-b:a", "96k" if nv is not NIVEIS_COMP["forte"] else "64k"]
    elif ext == "wmv" or ext in ("mpeg", "mpg", "vob"):
        if not vbr_orig:
            vbr_orig = max(800_000, int(os.path.getsize(a) * 8 / max(dur, 1)) - (abr_orig or 192_000))
        kb = kbps_alvo(128) if alvo_mb and dur else int(vbr_orig * nv["fator"] / 1000)
        if ext == "wmv":
            args += ["-c:v", "wmv2", "-b:v", f"{kb}k", "-c:a", "wmav2", "-b:a", "128k"]
        else:
            args += ["-c:v", "mpeg2video", "-b:v", f"{kb}k", "-maxrate", f"{int(kb * 1.5)}k",
                     "-bufsize", f"{kb * 2}k", "-c:a", "mp2", "-b:a", "192k"]
    else:
        args += ["-c:v", "libx264", "-preset", "medium", "-pix_fmt", "yuv420p"]
        if alvo_mb and dur:
            kb = kbps_alvo(128)
            args += ["-b:v", f"{kb}k", "-maxrate", f"{int(kb * 1.3)}k", "-bufsize", f"{kb * 2}k"]
        else:
            args += ["-crf", str(nv["crf"])]
        if ext == "avi":
            args += ["-c:a", "libmp3lame", "-b:a", "160k"]
        elif aud and aud.get("codec_name") == "aac" and 0 < abr_orig <= 170_000:
            args += ["-c:a", "copy"]
        else:
            args += ["-c:a", "aac", "-b:a", "128k" if nv is not NIVEIS_COMP["forte"] else "96k"]
        if ext == "mkv" and not trecho:
            args[args.index("-map_metadata"):args.index("-map_metadata")] = ["-map", "0:s?"]
            args += ["-c:s", "copy"]
        if ext in ("mp4", "m4v", "mov", "3gp") and not trecho:
            args += ["-movflags", "+faststart"]
    args.append(saida)
    _rodar_ffmpeg(args, dur, progresso, cancelado, rotulo)


def _comp_audio(a, saida, nivel, progresso, cancelado, rotulo):
    info = sondar(a)
    dur = _duracao(info)
    ext = _ext(a)
    aud = next((s for s in info.get("streams") or [] if s.get("codec_type") == "audio"), None)
    if not aud:
        raise _Pular("não tem som")
    args = ["-i", a, "-map", "0:a:0"]
    if ext in conversor.CAPA_OK:
        args += ["-map", "0:v?", "-c:v", "copy", "-disposition:v", "attached_pic"]
    args += ["-map_metadata", "0"]
    if ext in AUDIO_COMP:
        codec, taxas = AUDIO_COMP[ext]
        kb = taxas[nivel]
        orig = _bitrate(info, "audio")
        if orig and orig <= kb * 1000 * 1.05:
            raise _Pular(f"já está leve ({orig // 1000} kbps)")
        args += ["-c:a", codec, "-b:a", f"{kb}k"]
    elif ext == "flac":
        args += ["-c:a", "flac", "-compression_level", "12"]
    elif ext in ("wav", "aiff", "aif"):
        bits = int(aud.get("bits_per_sample") or aud.get("bits_per_raw_sample") or 16)
        taxa = int(aud.get("sample_rate") or 44100)
        nova_taxa = 44100 if nivel == "forte" else 48000
        if bits <= 16 and taxa <= nova_taxa:
            raise _Pular("um WAV de 16 bits só fica menor mudando de formato (use o Converter para MP3 ou FLAC)")
        args += ["-c:a", "pcm_s16le" if ext == "wav" else "pcm_s16be"]
        if taxa > nova_taxa:
            args += ["-ar", str(nova_taxa)]
    else:
        raise _Pular("este formato de áudio não tem como diminuir sem mudar de formato")
    args.append(saida)
    _rodar_ffmpeg(args, dur, progresso, cancelado, rotulo)


def _imagem_bytes(im, ext, nv, info_orig=None):
    """Salva a imagem 'im' de novo no mesmo formato, mais leve. Devolve os bytes."""
    import io

    from PIL import Image
    info_orig = info_orig or {}
    extra = {}
    if info_orig.get("icc_profile"):
        extra["icc_profile"] = info_orig["icc_profile"]
    if info_orig.get("exif") and ext in ("jpg", "jpeg", "webp", "png"):
        extra["exif"] = info_orig["exif"]
    lado = nv.get("_lado", nv["img_lado"])
    if lado and max(im.size) > lado and not getattr(im, "is_animated", False):
        im = im.copy()
        im.thumbnail((lado, lado), Image.LANCZOS)
    buf = io.BytesIO()
    if ext in ("jpg", "jpeg", "jfif", "jpe"):
        if im.mode not in ("RGB", "L", "CMYK"):
            im = conversor._sem_transparencia(im)
        im.save(buf, "JPEG", quality=nv["jpg"], optimize=True, progressive=True, **extra)
    elif ext == "png":
        if nv["png_cores"] and im.mode in ("RGB", "RGBA"):
            metodo = Image.Quantize.FASTOCTREE
            try:
                from PIL import features
                if features.check("libimagequant"):
                    metodo = Image.Quantize.LIBIMAGEQUANT
            except Exception:  # noqa: BLE001
                pass
            im = im.quantize(nv["png_cores"], method=metodo, dither=Image.Dither.FLOYDSTEINBERG)
        im.save(buf, "PNG", optimize=True, **extra)
    elif ext == "webp":
        if getattr(im, "is_animated", False):
            im.save(buf, "WEBP", save_all=True, quality=nv["webp"], method=6)
        else:
            im.save(buf, "WEBP", quality=nv["webp"], method=6, **extra)
    elif ext == "gif":
        if getattr(im, "is_animated", False):
            im.save(buf, "GIF", save_all=True, optimize=True, loop=im.info.get("loop", 0),
                    duration=im.info.get("duration", 100), disposal=2)
        else:
            im.save(buf, "GIF", optimize=True)
    elif ext in ("tif", "tiff"):
        im.save(buf, "TIFF", compression="tiff_adobe_deflate", **{k: v for k, v in extra.items() if k == "icc_profile"})
    elif ext in ("heic", "heif"):
        try:
            import pillow_heif
            pillow_heif.register_heif_opener()
        except ImportError as e:
            raise _Pular("falta o componente de HEIC") from e
        im.save(buf, "HEIF", quality=nv["heic"])
    else:
        raise _Pular("este formato de imagem não tem compressão (use o Converter para JPG ou PNG)")
    return buf.getvalue()


def _comp_imagem(a, saida, nv):
    from PIL import Image
    ext = _ext(a)
    if ext in ("heic", "heif"):
        try:
            import pillow_heif
            pillow_heif.register_heif_opener()
        except ImportError:
            pass
    try:
        im = Image.open(a)
        im.load()
    except Exception as e:  # noqa: BLE001
        raise _Pular("não consegui abrir a imagem") from e
    dados = _imagem_bytes(im, ext, nv, im.info)
    with open(saida, "wb") as f:
        f.write(dados)


def _comp_zip(a, saida, nv, progresso, cancelado):
    """Word, Excel, PowerPoint, OpenDocument e EPUB são pastas compactadas: as fotos de dentro
    são recomprimidas (sem mudar o nome delas) e o pacote é fechado na compressão máxima."""
    import io
    import zipfile

    from PIL import Image
    nv = dict(nv, _lado=nv["doc_lado"])
    with zipfile.ZipFile(a) as zin:
        itens = zin.infolist()
        with zipfile.ZipFile(saida, "w") as zout:
            for n, it in enumerate(itens, 1):
                if cancelado():
                    raise ErroFerramenta("Cancelado.")
                dados = zin.read(it.filename)
                e = it.filename.rsplit(".", 1)[-1].lower() if "." in it.filename else ""
                if e in ("jpg", "jpeg", "png") and len(dados) > 30_000:
                    try:
                        im = Image.open(io.BytesIO(dados))
                        im.load()
                        novo = _imagem_bytes(im, e, nv, im.info)
                        if len(novo) < len(dados) * 0.95:
                            dados = novo
                    except Exception:  # noqa: BLE001
                        pass
                    progresso(f"Diminuindo as imagens de dentro… {n}/{len(itens)}", None)
                novo_it = zipfile.ZipInfo(it.filename, date_time=it.date_time)
                novo_it.external_attr = it.external_attr
                if it.filename == "mimetype":           # ODF/EPUB: precisa ser o 1º e sem compressão
                    novo_it.compress_type = zipfile.ZIP_STORED
                    zout.writestr(novo_it, dados)
                else:
                    novo_it.compress_type = zipfile.ZIP_DEFLATED
                    zout.writestr(novo_it, dados, compresslevel=9)


def comprimir(arquivos, op, destino, progresso, cancelado=_nada):
    nivel = op.get("nivel") if op.get("nivel") in NIVEIS_COMP else "medio"
    nv = NIVEIS_COMP[nivel]
    alvo_mb = float(op.get("alvo") or 0)
    tipos = {"video", "audio", "imagem", "pdf", "documento", "planilha", "apresentacao", "ebook"}
    lista = _so(arquivos, tipos, "vídeo, música, imagem, PDF ou documento do Office")
    criados, pulados, antes = [], [], 0
    for n, a in enumerate(lista, 1):
        if cancelado():
            raise ErroFerramenta("Cancelado.")
        nome = os.path.basename(a)
        rotulo = f"[{n}/{len(lista)}] {nome}"
        progresso(rotulo, (n - 1) * 100 / len(lista))
        ext = _ext(a)
        tipo = tipo_de(a)
        saida = nome_livre(_pasta(destino, a), f"{_base(a)} (comprimido)", "." + ext)
        try:
            if tipo == "video":
                _comp_video(a, saida, nv, alvo_mb, progresso, cancelado, f"{rotulo}:")
            elif tipo == "audio":
                _comp_audio(a, saida, nivel, progresso, cancelado, f"{rotulo}:")
            elif tipo == "imagem":
                _comp_imagem(a, saida, nv)
            elif tipo == "pdf":
                import ferramentas_pdf
                feito = ferramentas_pdf.comprimir([a], {"nivel": nivel}, destino,
                                                  lambda t, p=None: progresso(f"{rotulo}: {t}", p))[0]
                if feito != saida:
                    os.replace(feito, saida)
            elif ext in ZIP_OFFICE:
                _comp_zip(a, saida, nv, progresso, cancelado)
            else:
                raise _Pular("formato antigo do Office (.doc/.xls/.ppt): salve como .docx/.xlsx/.pptx antes")
        except _Pular as e:
            pulados.append(f"{nome}: {e}")
            continue
        except ErroConversao as e:
            if str(e) == "Cancelado.":
                raise
            pulados.append(f"{nome}: {e}")
            continue
        if not os.path.exists(saida):
            continue
        orig = os.path.getsize(a)
        if os.path.getsize(saida) >= orig * 0.98:      # não ficou menor: não deixa uma cópia inútil
            os.remove(saida)
            pulados.append(f"{nome}: já estava bem compactado")
            continue
        criados.append(saida)
        antes += orig
    if not criados and pulados:
        raise ErroFerramenta("Nenhum arquivo ficou menor. " + " · ".join(pulados[:4]))
    aviso = ""
    if pulados:
        aviso = f"{len(pulados)} não diminuíram: " + " · ".join(pulados[:4]) + (" …" if len(pulados) > 4 else "")
    return {"criados": criados, "aviso": aviso, "tamanho_original": antes}

# ======================================================================= cortar
def cortar(arquivos, op, destino, progresso, cancelado=_nada):
    ini, fim = _ler_tempo(op.get("inicio")), _ler_tempo(op.get("fim"))
    ini = ini or 0
    if fim is not None and fim <= ini:
        raise ErroFerramenta("O fim precisa ser depois do começo.")
    if not ini and fim is None:
        raise ErroFerramenta("Digite o começo e/ou o fim do pedaço que quer guardar.")
    exato = op.get("modo") == "exato"
    criados = []
    for n, a in enumerate(_so(arquivos, {"video", "audio"}, "vídeo ou música"), 1):
        info = sondar(a)
        dur = _duracao(info)
        if dur and ini >= dur:
            raise ErroFerramenta(f"“{os.path.basename(a)}” tem só {int(dur // 60)}:{int(dur % 60):02d}.")
        ext = "." + _ext(a)
        saida = nome_livre(_pasta(destino, a), f"{_base(a)} (cortado)", ext)
        args = ["-ss", f"{ini:.3f}", "-i", a]
        if fim is not None:
            args += ["-t", f"{fim - ini:.3f}"]
        args += ["-map", "0", "-map_metadata", "0"]
        if exato and tipo_de(a) == "video":
            args += ["-c:v", "libx264", "-crf", "18", "-preset", "medium", "-pix_fmt", "yuv420p",
                     "-c:a", "aac", "-b:a", "256k", "-sn"]
            if ext not in (".mp4", ".mkv", ".mov", ".m4v"):
                saida = os.path.splitext(saida)[0] + ".mp4"
        elif exato:
            codec = AUDIO.get(_ext(a))
            args += (codec[1] if codec and codec[1] else ["-c:a", "pcm_s16le"]) + ["-vn"]
        else:
            args += ["-c", "copy", "-avoid_negative_ts", "make_zero"]
        args.append(saida)
        total = (fim if fim is not None else dur) - ini
        _rodar_ffmpeg(args, total, progresso, cancelado, f"[{n}] Cortando {os.path.basename(a)}…")
        criados.append(saida)
    return criados


# ======================================================================= imagens menores
def imagens_menores(arquivos, op, destino, progresso, cancelado=_nada):
    from PIL import Image, ImageOps
    lado = int(op.get("lado") or 1920)
    qualidade = int(op.get("qualidade") or 85)
    formato = op.get("formato") or "igual"
    lista = _so(arquivos, {"imagem"}, "imagem")
    criados = []
    for n, a in enumerate(lista, 1):
        if cancelado():
            raise ErroFerramenta("Cancelado.")
        progresso(f"[{n}/{len(lista)}] {os.path.basename(a)}", (n - 1) * 100 / len(lista))
        im = conversor._abrir_imagem(a)
        im = ImageOps.exif_transpose(im)
        if lado and max(im.size) > lado:
            im.thumbnail((lado, lado), Image.LANCZOS)
        ext = _ext_menor(a, formato)
        saida = nome_livre(_pasta(destino, a), f"{_base(a)} (menor)", "." + ext)
        with open(saida, "wb") as f:
            f.write(_menor_bytes(im, ext, qualidade))
        criados.append(saida)
    return criados


def _ext_menor(a, formato):
    ext = _ext(a) if formato == "igual" else formato
    if ext in ("jpeg", "jpe"):
        ext = "jpg"
    return ext if ext in ("jpg", "png", "webp") else "jpg"


def _menor_bytes(im, ext, qualidade):
    import io

    from PIL import Image
    buf = io.BytesIO()
    icc = im.info.get("icc_profile")
    extra = {"icc_profile": icc} if icc else {}
    if ext == "jpg":
        if im.mode not in ("RGB", "L"):
            im = conversor._sem_transparencia(im)
        im.save(buf, "JPEG", quality=qualidade, optimize=True, progressive=True, **extra)
    elif ext == "webp":
        im.save(buf, "WEBP", quality=qualidade, method=6, **extra)
    else:
        if qualidade < 90 and im.mode in ("RGB", "RGBA"):
            im = im.quantize(256, method=Image.FASTOCTREE, dither=Image.FLOYDSTEINBERG)
        im.save(buf, "PNG", optimize=True, **extra)
    return buf.getvalue()


# ======================================================================= aumentar imagem
# IA: Real-ESRGAN (realesrgan-ncnn-vulkan, licença BSD-3), que roda na placa de vídeo por Vulkan.
# Se não tiver o programa ou a placa não aceitar, usa o modo simples (Lanczos + nitidez).
_realesrgan = None
LADO_MAX_SAIDA = 16000


REALESRGAN_URL = ("https://github.com/xinntao/Real-ESRGAN/releases/download/v0.2.5.0/"
                  "realesrgan-ncnn-vulkan-20220424-windows.zip")
REALESRGAN_SHA256 = "abc02804e17982a3be33675e4d471e91ea374e65b70167abc09e31acb412802d"
REALESRGAN_ARQUIVOS = ("realesrgan-ncnn-vulkan.exe", "vcomp140.dll", "models/realesr-animevideov3-x2.bin",
                       "models/realesr-animevideov3-x2.param", "models/realesrgan-x4plus-anime.bin",
                       "models/realesrgan-x4plus-anime.param", "models/realesrgan-x4plus.bin",
                       "models/realesrgan-x4plus.param")


def pasta_realesrgan():
    """Onde a IA de aumentar fica quando é baixada na primeira vez (não vem mais no instalador)."""
    base = os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA") or os.path.expanduser("~")
    return os.path.join(base, "Baixador", "realesrgan")


def usar_realesrgan(caminho):
    global _realesrgan
    if not (caminho and os.path.isfile(caminho)):
        c = os.path.join(pasta_realesrgan(), "realesrgan-ncnn-vulkan.exe")
        caminho = c if os.path.isfile(c) else None
    _realesrgan = caminho


def baixar_realesrgan(progresso, cancelado=_nada):
    """Baixa a IA (Real-ESRGAN, 45 MB, do GitHub oficial) na primeira vez que alguém aumenta uma
    imagem. Confere o arquivo e guarda só o que o app usa. Devolve o caminho do .exe ou None."""
    import hashlib
    import tempfile
    import urllib.request
    import zipfile
    if os.name != "nt":
        return None
    destino = pasta_realesrgan()
    exe = os.path.join(destino, "realesrgan-ncnn-vulkan.exe")
    if os.path.isfile(exe):
        return exe
    fd, tmp = tempfile.mkstemp(suffix=".zip")
    os.close(fd)
    try:
        req = urllib.request.Request(REALESRGAN_URL, headers={"User-Agent": "Baixador"})
        with urllib.request.urlopen(req, timeout=60) as r, open(tmp, "wb") as f:
            total = int(r.headers.get("Content-Length") or 0) or 45474481
            feito, h = 0, hashlib.sha256()
            while True:
                if cancelado():
                    raise ErroFerramenta("Cancelado.")
                b = r.read(1 << 16)
                if not b:
                    break
                f.write(b)
                h.update(b)
                feito += len(b)
                progresso(f"Baixando a IA de aumentar (só na primeira vez)… {feito * 100 // total}%", feito * 100 / total)
        if h.hexdigest() != REALESRGAN_SHA256:
            raise RuntimeError("o arquivo baixado não confere")
        parcial = destino + ".parcial"
        import shutil
        shutil.rmtree(parcial, ignore_errors=True)
        with zipfile.ZipFile(tmp) as z:
            for nome in REALESRGAN_ARQUIVOS:
                alvo = os.path.join(parcial, *nome.split("/"))
                os.makedirs(os.path.dirname(alvo), exist_ok=True)
                with z.open(nome) as a, open(alvo, "wb") as b:
                    shutil.copyfileobj(a, b)
        shutil.rmtree(destino, ignore_errors=True)
        os.replace(parcial, destino)
        return exe
    finally:
        try:
            os.remove(tmp)
        except OSError:
            pass


def _upscale_ia(im, escala, tipo, progresso, cancelado, rotulo):
    """Devolve a imagem aumentada pela IA ou levanta RuntimeError (aí usa o modo simples)."""
    import shutil
    import subprocess
    import tempfile

    from PIL import Image
    if not _realesrgan:
        raise RuntimeError("sem IA")
    pasta_exe = os.path.dirname(_realesrgan)
    modelos = os.path.join(pasta_exe, "models")
    if tipo == "desenho" and escala == 2:
        modelo, s = "realesr-animevideov3", 2
    elif tipo == "desenho":
        modelo, s = "realesrgan-x4plus-anime", 4
    else:
        modelo, s = "realesrgan-x4plus", 4
    tmp = tempfile.mkdtemp(prefix="baixador_up_")
    try:
        ent, sai = os.path.join(tmp, "entrada.png"), os.path.join(tmp, "saida.png")
        im.save(ent, "PNG")
        cmd = [_realesrgan, "-i", ent, "-o", sai, "-n", modelo, "-s", str(s), "-m", modelos, "-f", "png"]
        p = subprocess.Popen(cmd, cwd=pasta_exe, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                             creationflags=conversor.SEM_JANELA)
        resto = b""
        while True:
            pedaco = p.stdout.read(64)
            if not pedaco:
                break
            if cancelado():
                p.kill()
                p.wait()
                raise ErroFerramenta("Cancelado.")
            resto = (resto + pedaco)[-400:]
            m = re.findall(rb"(\d+(?:\.\d+)?)%", resto)
            if m:
                progresso(f"{rotulo} melhorando com IA… {float(m[-1]):.0f}%", None)
        p.wait()
        if p.returncode != 0 or not os.path.exists(sai):
            raise RuntimeError("a IA não rodou")
        out = Image.open(sai)
        out.load()
        if s != escala:
            w, h = im.size
            out = out.resize((w * escala, h * escala), Image.LANCZOS)
        return out
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _upscale_simples(im, escala):
    from PIL import Image, ImageFilter
    w, h = im.size
    out = im.resize((w * escala, h * escala), Image.LANCZOS)
    alfa = out.getchannel("A") if out.mode == "RGBA" else None
    base = out.convert("RGB") if out.mode not in ("RGB", "L") else out
    base = base.filter(ImageFilter.UnsharpMask(radius=1.2 * escala, percent=70, threshold=2))
    if alfa is not None:
        base = base.convert("RGBA")
        base.putalpha(alfa)
    return base


def aumentar(arquivos, op, destino, progresso, cancelado=_nada):
    from PIL import ImageOps
    escala = 4 if str(op.get("escala")) == "4" else 2
    tipo = op.get("tipo") or "foto"
    lista = _so(arquivos, {"imagem"}, "imagem")
    criados, avisos = [], []
    if not _realesrgan and op.get("modo") != "simples":
        try:
            usar_realesrgan(baixar_realesrgan(progresso, cancelado))
        except ErroFerramenta:
            raise
        except Exception as e:  # noqa: BLE001  sem internet etc.: segue no modo simples
            avisos.append(f"não consegui baixar a IA agora ({str(e)[:80]}); usei o modo simples")
    for n, a in enumerate(lista, 1):
        if cancelado():
            raise ErroFerramenta("Cancelado.")
        nome = os.path.basename(a)
        rotulo = f"[{n}/{len(lista)}] {nome}:"
        progresso(f"{rotulo} preparando…", (n - 1) * 100 / len(lista))
        im = ImageOps.exif_transpose(conversor._abrir_imagem(a))
        if im.mode not in ("RGB", "RGBA"):
            im = im.convert("RGBA" if "A" in im.getbands() or im.mode == "P" else "RGB")
        esc = escala
        while esc > 1 and max(im.size) * esc > LADO_MAX_SAIDA:
            esc //= 2
        if esc < 2:
            avisos.append(f"{nome}: já é grande demais para aumentar")
            continue
        if esc != escala:
            avisos.append(f"{nome}: aumentei só {esc}x (ficaria grande demais)")
        try:
            out = _upscale_ia(im, esc, tipo, progresso, cancelado, rotulo)
            modo = "IA"
        except RuntimeError as e:
            if _realesrgan:
                avisos.append(f"{nome}: a IA não funcionou nesta placa de vídeo ({e}); usei o modo simples")
            progresso(f"{rotulo} aumentando (modo simples)…", None)
            out = _upscale_simples(im, esc)
            modo = "simples"
        ext = _ext(a)
        if ext in ("jpeg", "jfif", "jpe"):
            ext = "jpg"
        if ext not in ("jpg", "png", "webp", "tif", "tiff", "bmp"):
            ext = "png"
        saida = nome_livre(_pasta(destino, a), f"{_base(a)} ({esc}x)", "." + ext)
        if ext == "jpg":
            if out.mode != "RGB":
                out = conversor._sem_transparencia(out)
            out.save(saida, "JPEG", quality=95, subsampling=0, optimize=True)
        elif ext == "webp":
            out.save(saida, "WEBP", quality=95, method=5)
        elif ext in ("tif", "tiff"):
            out.save(saida, "TIFF", compression="tiff_adobe_deflate")
        elif ext == "bmp":
            out.convert("RGB").save(saida, "BMP")
        else:
            out.save(saida, "PNG", compress_level=6)
        criados.append(saida)
        if modo == "simples" and not _realesrgan and n == 1:
            avisos.insert(0, "Feito no modo simples: a IA (Real-ESRGAN) não pôde ser baixada agora; tente de novo com internet")
    if not criados:
        raise ErroFerramenta(" · ".join(avisos) or "Nada foi feito.")
    return {"criados": criados, "aviso": " · ".join(avisos)}

# ======================================================================= QR Code
def qrcode(arquivos, op, destino, progresso, cancelado=_nada):
    try:
        import segno
    except ImportError as e:
        raise ErroFerramenta("Falta o componente de QR Code. Rode o GERAR_EXE.bat de novo.") from e
    tipo = op.get("tipo") or "link"
    if tipo == "wifi":
        rede = (op.get("rede") or "").strip()
        if not rede:
            raise ErroFerramenta("Digite o nome da rede Wi-Fi.")
        senha = op.get("senha_wifi") or ""
        def esc(t):
            return re.sub(r'([\\;,:"])', r"\\\1", t)
        dados = f"WIFI:T:{'WPA' if senha else 'nopass'};S:{esc(rede)};" + (f"P:{esc(senha)};" if senha else "") + ";"
        qr = segno.make(dados, error="m", micro=False)
        nome = f"QR Wi-Fi {rede}"
    else:
        texto = (op.get("texto") or "").strip()
        if not texto:
            raise ErroFerramenta("Digite o link ou o texto do QR Code.")
        if tipo == "link" and not re.match(r"[a-z]+://", texto, re.I) and "." in texto and " " not in texto:
            texto = "https://" + texto
        qr = segno.make(texto, error="m", micro=False)
        nome = "QR " + re.sub(r"^https?://(www\.)?", "", texto)[:40]
    pasta = os.path.abspath(destino) if destino else os.path.join(os.path.expanduser("~"), "Downloads")
    os.makedirs(pasta, exist_ok=True)
    criados = []
    png = nome_livre(pasta, nome, ".png")
    qr.save(png, scale=int(op.get("tamanho") or 16), border=4, dark="#000", light="#fff")
    criados.append(png)
    if op.get("svg"):
        svg = nome_livre(pasta, nome, ".svg")
        qr.save(svg, scale=10, border=4)
        criados.append(svg)
    return criados


def reenquadrar(arquivos, op, destino, progresso, cancelado=_nada):
    import reenquadrar as rq
    return rq.reenquadrar(_so(arquivos, {"video"}, "vídeo"), op, destino, progresso, cancelado)


# ======================================================================= GIF e figurinha do WhatsApp
def video_para_gif(a, saida, progresso, cancelado=_nada, largura=480, fps=15, rotulo=""):
    """GIF com paleta própria (cores bem melhores que o padrão). Sem som, repetindo."""
    dur = _duracao(sondar(a))
    filtro = (f"[0:v:0]fps={fps},scale='min({largura},iw)':-2:flags=lanczos,split[a][b];"
              "[a]palettegen=stats_mode=diff[p];[b][p]paletteuse=dither=sierra2_4a:diff_mode=rectangle")
    _rodar_ffmpeg(["-i", a, "-filter_complex", filtro, "-an", "-loop", "0", saida],
                  dur, progresso, cancelado, f"{rotulo}Criando o GIF…")
    return saida


FIG_LADO = 512
FIG_MAX_ANIM = 500 * 1024        # limites do WhatsApp para figurinhas
FIG_MAX_PARADA = 100 * 1024
FIG_MAX_SEG = 10


def _fig_quadros_imagem(a, encaixe):
    """Quadros (RGBA 512x512) e duração de cada um, de uma imagem parada ou animada (GIF/WebP)."""
    from PIL import Image, ImageOps, ImageSequence
    im = Image.open(a)
    quadros, tempos, total = [], [], 0
    for q in ImageSequence.Iterator(im):
        d = int(q.info.get("duration") or im.info.get("duration") or 100)
        d = max(d, 20)
        q = ImageOps.exif_transpose(q.convert("RGBA"))
        if encaixe == "preencher":
            q = ImageOps.fit(q, (FIG_LADO, FIG_LADO), Image.LANCZOS)
        else:
            q.thumbnail((FIG_LADO, FIG_LADO), Image.LANCZOS)
            fundo = Image.new("RGBA", (FIG_LADO, FIG_LADO), (0, 0, 0, 0))
            fundo.paste(q, ((FIG_LADO - q.width) // 2, (FIG_LADO - q.height) // 2), q)
            q = fundo
        quadros.append(q)
        tempos.append(d)
        total += d
        if total >= FIG_MAX_SEG * 1000:
            break
    return quadros, tempos


def _fig_salvar_pil(quadros, tempos, saida):
    """Salva com Pillow, baixando a qualidade (e depois pulando quadros) até caber no limite."""
    if len(quadros) == 1:
        for q in (90, 80, 70, 60, 50, 40, 30, 20):
            quadros[0].save(saida, "WEBP", quality=q, method=6)
            if os.path.getsize(saida) <= FIG_MAX_PARADA:
                return saida
        return saida
    pulo = 1
    while True:
        qs = quadros[::pulo]
        ts = [sum(tempos[i:i + pulo]) for i in range(0, len(tempos), pulo)]
        for q in (80, 65, 50, 38, 28):
            qs[0].save(saida, "WEBP", save_all=True, append_images=qs[1:], duration=ts, loop=0,
                       quality=q, method=4, minimize_size=True)
            if os.path.getsize(saida) <= FIG_MAX_ANIM:
                return saida
        if len(qs) <= 4:
            return saida
        pulo += 1


def _fig_caixa(encaixe, transparente=True):
    if encaixe == "preencher":
        return f"scale={FIG_LADO}:{FIG_LADO}:force_original_aspect_ratio=increase:flags=lanczos,crop={FIG_LADO}:{FIG_LADO}"
    cor = "black@0" if transparente else "black"
    return (f"scale={FIG_LADO}:{FIG_LADO}:force_original_aspect_ratio=decrease:flags=lanczos,"
            f"{'format=rgba,' if transparente else ''}pad={FIG_LADO}:{FIG_LADO}:(ow-iw)/2:(oh-ih)/2:color={cor}")


def _ler_segundos(txt):
    """'90', '1:30', '0:05', '1,5' -> segundos; vazio -> 0; inválido -> None."""
    txt = str(txt or "").strip().replace(",", ".")
    if not txt:
        return 0.0
    if re.fullmatch(r"\d{3,6}", txt):                     # 130 = 1:30 (como no Trecho)
        txt = f"{txt[:-4]}:{txt[-4:-2]}:{txt[-2:]}" if len(txt) > 4 else f"{txt[:-2]}:{txt[-2:]}"
    seg = 0.0
    try:
        for p in txt.split(":")[:3]:
            seg = seg * 60 + float(p or 0)
    except ValueError:
        return None
    return seg if seg >= 0 else None


def _fig_trecho(a, inicio, duracao):
    dur = _duracao(sondar(a)) or FIG_MAX_SEG
    inicio = max(0.0, min(float(inicio or 0), max(0.0, dur - 0.5)))
    seg = min(float(duracao or FIG_MAX_SEG), FIG_MAX_SEG)
    return inicio, max(0.5, min(seg, dur - inicio))


def _fig_video(a, saida, encaixe, progresso, cancelado, rotulo, inicio=0.0, duracao=FIG_MAX_SEG):
    inicio, t_max = _fig_trecho(a, inicio, duracao)
    caixa = _fig_caixa(encaixe)
    # (quadros por segundo, qualidade, segundos): começa bonito e vai deixando mais leve até caber nos 500 KB
    tentativas = [(15, 70, FIG_MAX_SEG), (15, 50, FIG_MAX_SEG), (12, 40, FIG_MAX_SEG), (10, 30, 8),
                  (10, 25, 6), (8, 20, 5)]
    n = 0
    while n < len(tentativas):
        fps, q, seg = tentativas[n]
        t = min(seg, t_max)
        # a saída "null" (primeira) só serve para o ffmpeg contar os quadros: o WebP só é gravado no fim
        args = ["-ss", f"{inicio:.3f}", "-t", f"{t:.3f}", "-i", a,
                "-filter_complex", f"[0:v]fps={fps},{caixa},split[n][w]", "-map", "[n]", "-f", "null", "-",
                "-map", "[w]", "-an", "-c:v", "libwebp_anim", "-lossless", "0", "-q:v", str(q), "-compression_level", "4",
                "-loop", "0", "-f", "webp", saida]
        txt = "Criando a figurinha…" if n == 0 else f"Ficou pesada para o WhatsApp, deixando mais leve ({n + 1}ª tentativa)…"
        _rodar_ffmpeg(args, t, progresso, cancelado, f"{rotulo}{txt}", quadros=max(1, int(t * fps)))
        tam = os.path.getsize(saida)
        if tam <= FIG_MAX_ANIM:
            break
        n += 2 if tam > FIG_MAX_ANIM * 2 else 1          # muito acima: pula uma tentativa
    return saida


def _fig_video_com_som(a, pasta, encaixe, progresso, cancelado, rotulo, inicio=0.0, duracao=FIG_MAX_SEG):
    """O WhatsApp não aceita som em figurinha: este é um vídeo curto quadrado (com o som) para mandar junto."""
    inicio, t = _fig_trecho(a, inicio, duracao)
    saida = nome_livre(pasta, f"{_base(a)} (figurinha com som)", ".mp4")
    args = ["-ss", f"{inicio:.3f}", "-t", f"{t:.3f}", "-i", a, "-vf", _fig_caixa(encaixe, False) + ",format=yuv420p",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-c:a", "aac", "-b:a", "128k",
            "-movflags", "+faststart", saida]
    _rodar_ffmpeg(args, t, progresso, cancelado, f"{rotulo}Criando o vídeo com som…")
    return saida


def figurinha_um(a, destino, progresso, cancelado=_nada, encaixe="inteiro", rotulo="", inicio=0.0,
                 duracao=FIG_MAX_SEG):
    """Figurinha do WhatsApp: WebP 512x512 (animada até 500 KB e 10 s; parada até 100 KB)."""
    saida = nome_livre(_pasta(destino, a), f"{_base(a)} (figurinha)", ".webp")
    t = tipo_de(a)
    if t == "imagem":
        progresso(f"{rotulo}Criando a figurinha…", None)
        quadros, tempos = _fig_quadros_imagem(a, encaixe)
        return _fig_salvar_pil(quadros, tempos, saida)
    if t == "video":
        return _fig_video(a, saida, encaixe, progresso, cancelado, rotulo, inicio, duracao)
    raise ErroFerramenta(f"“{os.path.basename(a)}” não é imagem, GIF nem vídeo.")


def figurinha(arquivos, op, destino, progresso, cancelado=_nada):
    lista = _so(arquivos, {"imagem", "video"}, "imagem, GIF ou vídeo")
    inicio = _ler_segundos(op.get("inicio"))
    if inicio is None:
        raise ErroFerramenta("O tempo em “Começar em” não está certo. Exemplos: 0:05, 1:30 ou 90.")
    duracao = float(op.get("duracao") or FIG_MAX_SEG)
    encaixe = op.get("encaixe") or "inteiro"
    criados = []
    for n, a in enumerate(lista, 1):
        rot = f"[{n}/{len(lista)}] " if len(lista) > 1 else ""
        criados.append(figurinha_um(a, destino, progresso, cancelado, encaixe, rot, inicio, duracao))
        if op.get("com_som") and tipo_de(a) == "video":
            criados.append(_fig_video_com_som(a, os.path.dirname(criados[-1]), encaixe, progresso, cancelado,
                                              rot, inicio, duracao))
    return criados


def gif(arquivos, op, destino, progresso, cancelado=_nada):
    lista = _so(arquivos, {"video"}, "vídeo")
    largura = int(op.get("largura") or 480)
    fps = int(op.get("fps") or 15)
    criados = []
    for n, a in enumerate(lista, 1):
        rot = f"[{n}/{len(lista)}] " if len(lista) > 1 else ""
        saida = nome_livre(_pasta(destino, a), _base(a), ".gif")
        criados.append(video_para_gif(a, saida, progresso, cancelado, largura, fps, rot))
    return criados


def numero_whatsapp(txt):
    """Só os dígitos, com o código do país (Brasil = 55 se vier só DDD + número)."""
    d = re.sub(r"\D", "", txt or "")
    if len(d) in (10, 11):
        d = "55" + d
    return d if 11 <= len(d) <= 15 else ""


def enviar_figurinha_para_mim(caminho, numero):
    """Abre a conversa com o próprio número no WhatsApp do PC, cola a figurinha e envia
    (como se a pessoa apertasse Ctrl+V e Enter). Só aperta as teclas se a janela da frente for
    o WhatsApp. Devolve "enviado", "colado" (abriu e colou, falta o Enter) ou "copiado"."""
    import ctypes
    import subprocess
    import time
    if os.name != "nt" or not numero:
        return "copiado"
    env = dict(os.environ, BX_ARQ=os.path.abspath(caminho))
    subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command",
                    "Set-Clipboard -LiteralPath $env:BX_ARQ"],
                   env=env, timeout=20, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), check=False)
    u32 = ctypes.windll.user32

    def titulo_frente():
        h = u32.GetForegroundWindow()
        buf = ctypes.create_unicode_buffer(256)
        u32.GetWindowTextW(h, buf, 256)
        return buf.value or ""

    def no_whatsapp():
        if "whatsapp" in titulo_frente().lower():
            return True
        h = u32.FindWindowW(None, "WhatsApp")
        if h:
            u32.ShowWindow(h, 9)                      # restaura se estiver minimizado
            u32.SetForegroundWindow(h)
            time.sleep(0.4)
        return "whatsapp" in titulo_frente().lower()

    def teclas(*cods):
        for c in cods:
            u32.keybd_event(c, 0, 0, 0)
        for c in reversed(cods):
            u32.keybd_event(c, 0, 2, 0)

    try:
        os.startfile(f"whatsapp://send?phone={numero}")  # noqa: S606
    except OSError:
        return "copiado"                                  # sem o app do WhatsApp para Windows
    fim = time.time() + 15
    while time.time() < fim and not no_whatsapp():
        time.sleep(0.5)
    if not no_whatsapp():
        return "copiado"
    time.sleep(2.5)                                       # a conversa termina de abrir
    if not no_whatsapp():
        return "copiado"
    teclas(0x11, 0x56)                                    # Ctrl+V
    time.sleep(2.0)                                       # aparece a figurinha pronta para enviar
    if not no_whatsapp():
        return "colado"
    teclas(0x0D)                                          # Enter
    return "enviado"


def copiar_arquivo_e_abrir_whatsapp(caminho):
    """Põe o ARQUIVO na área de transferência (como Ctrl+C no Explorer) e abre o WhatsApp.
    Devolve "app", "web" ou "" (só copiou)."""
    import subprocess
    if os.name != "nt":
        return ""
    env = dict(os.environ, BX_ARQ=os.path.abspath(caminho))
    subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command",
                    "Set-Clipboard -LiteralPath $env:BX_ARQ"],
                   env=env, timeout=20, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                   check=False)
    try:
        os.startfile("whatsapp:")  # noqa: S606  (app do WhatsApp para Windows)
        return "app"
    except OSError:
        import webbrowser
        webbrowser.open("https://web.whatsapp.com/")
        return "web"

FERRAMENTAS = {
    "f_comprimir": comprimir, "f_cortar": cortar, "f_imagens_menores": imagens_menores,
    "f_aumentar": aumentar, "f_formato_video": reenquadrar, "f_qrcode": qrcode,
    "f_gif": gif, "f_figurinha": figurinha, "f_legendar": lambda *a: _legendar(*a), "f_fundo": lambda *a: _fundo(*a),
    "f_transcrever": lambda *a: _transcrever(*a),
    "f_sincronizar": lambda *a: _sincronizar(*a),
    "f_receitas": lambda *a: _receita(*a),
    **{k: (lambda k: lambda *a: _marca(k, *a))(k) for k in
       ("f_vetorizar", "f_kit", "f_redes", "f_cmyk", "f_grafica", "f_fundos", "f_manual")},
    **{k: (lambda k: lambda *a: _amb2(k, *a))(k) for k in ("f_painel", "f_pintar", "f_lumi", "f_caderno", "f_apresentar")},
}


def _receita(arquivos, op, destino, progresso, cancelado):
    import receitas
    try:
        return receitas.rodar(arquivos, op.get("passos") or [], destino, progresso, cancelado)
    except receitas.ErroReceita as e:
        raise ErroFerramenta(str(e)) from e


def _amb2(ferr, *a):
    import ambientes2
    return ambientes2.FERRAMENTAS[ferr](*a)


def _marca(ferr, *a):
    import marca
    return marca.FERRAMENTAS[ferr](*a)


def _transcrever(arquivos, op, destino, progresso, cancelado):
    import texto
    try:
        return texto.transcrever_arquivos(arquivos, op, destino, progresso, cancelado)
    except texto.ErroTexto as e:
        raise ErroFerramenta(str(e)) from e


def _legendar(arquivos, op, destino, progresso, cancelado):
    import legendas
    try:
        return legendas.legendar(arquivos, op, destino, progresso, cancelado)
    except legendas.ErroLegenda as e:
        raise ErroFerramenta(str(e)) from e


def _sincronizar(arquivos, op, destino, progresso, cancelado):
    import sincronizar
    try:
        return sincronizar.sincronizar(arquivos, op, destino, progresso, cancelado)
    except sincronizar.ErroSinc as e:
        raise ErroFerramenta(str(e)) from e


def _fundo(arquivos, op, destino, progresso, cancelado):
    import fundo
    try:
        return fundo.tirar_fundo(arquivos, op, destino, progresso, cancelado)
    except fundo.ErroFundo as e:
        raise ErroFerramenta(str(e)) from e


def executar(ferramenta, arquivos, opcoes, destino="", progresso=None, cancelado=None):
    f = FERRAMENTAS.get(ferramenta)
    if not f:
        raise ErroFerramenta("Ferramenta desconhecida.")
    progresso = progresso or (lambda *a, **k: None)
    try:
        r = f(list(arquivos or []), dict(opcoes or {}), destino, progresso, cancelado or _nada)
        return r if isinstance(r, dict) else {"criados": r}
    except ErroConversao as e:
        raise ErroFerramenta(str(e)) from e
    except (ErroPDF, ErroFerramenta):
        raise
    except Exception as e:  # noqa: BLE001
        raise ErroFerramenta(f"Não deu certo: {str(e)[:200]}") from e


# ======================================================================= prévias (antes e depois)
LADO_ZOOM = 520          # pedaço mostrado em tamanho real na comparação


def _url_imagem(im, formato="PNG"):
    import base64
    import io
    if im.mode not in ("RGB", "RGBA", "L"):
        im = im.convert("RGBA")
    buf = io.BytesIO()
    if formato == "JPEG":
        im.convert("RGB").save(buf, "JPEG", quality=85)
        tipo = "jpeg"
    else:
        im.save(buf, "PNG", compress_level=1)
        tipo = "png"
    return f"data:image/{tipo};base64," + base64.b64encode(buf.getvalue()).decode()


def _caixa(w, h, fx, fy, lado):
    cw, ch = min(w, lado), min(h, lado)
    x0 = int(min(max(0, fx * w - cw / 2), w - cw))
    y0 = int(min(max(0, fy * h - ch / 2), h - ch))
    return x0, y0, x0 + cw, y0 + ch


def _tam(n):
    n = float(n)
    for u in ("bytes", "KB", "MB", "GB"):
        if n < 1024 or u == "GB":
            return (f"{n:.0f} {u}" if u in ("bytes", "KB") else f"{n:.1f} {u}".replace(".", ","))
        n /= 1024


def _pct_menor(antes, depois):
    if not antes:
        return ""
    p = round((1 - depois / antes) * 100)
    return f"{p}% menor" if p > 0 else ("do mesmo tamanho" if p == 0 else f"{-p}% maior")


def previa(ferramenta, caminho, op, fx=0.5, fy=0.5, pasta="", cancelado=_nada):
    """Antes e depois de uma ferramenta num arquivo, sem salvar nada na pasta do usuário.
    Imagens: devolve dois pedaços iguais (antes/depois) em tamanho real + a imagem inteira pequena.
    Vídeos: grava duas amostras curtas (antes/depois) em 'pasta'."""
    from PIL import Image, ImageOps
    if not caminho or not os.path.isfile(caminho):
        raise ErroFerramenta("Arquivo não encontrado.")
    tipo = tipo_de(caminho)
    if ferramenta == "f_comprimir" and tipo == "video":
        return _previa_video_comp(caminho, op, pasta, cancelado)
    if ferramenta == "f_fundo" and tipo == "imagem":
        return _previa_fundo(caminho, op, cancelado)
    if tipo != "imagem" or ferramenta not in ("f_comprimir", "f_imagens_menores", "f_aumentar"):
        return {"tipo": "nenhuma"}
    tam_orig = os.path.getsize(caminho)
    try:
        bruto = conversor._abrir_imagem(caminho)
        bruto.load()
    except Exception as e:  # noqa: BLE001
        raise ErroFerramenta("Não consegui abrir a imagem.") from e
    im = ImageOps.exif_transpose(bruto)
    if im.mode not in ("RGB", "RGBA", "L"):
        im = im.convert("RGBA" if "A" in im.getbands() or im.mode == "P" else "RGB")
    w, h = im.size
    r = {"tipo": "imagem", "aviso": ""}
    if ferramenta == "f_aumentar":
        esc = 4 if str(op.get("escala")) == "4" else 2
        while esc > 1 and max(w, h) * esc > LADO_MAX_SAIDA:
            esc //= 2
        if esc < 2:
            raise ErroFerramenta("Esta imagem já é grande demais para aumentar.")
        cx = _caixa(w, h, fx, fy, max(48, LADO_ZOOM // esc))
        pedaco = im.crop(cx)
        pw, ph = pedaco.size
        antes = pedaco.resize((pw * esc, ph * esc), Image.BICUBIC)
        try:
            depois = _upscale_ia(pedaco, esc, op.get("tipo") or "foto", lambda *a: None, cancelado, "")
            modo = "com IA"
        except RuntimeError:
            depois = _upscale_simples(pedaco, esc)
            modo = "modo simples"
            r["aviso"] = ("A IA não está instalada neste PC: a prévia e o resultado usam o modo simples."
                          if not _realesrgan else "A IA não rodou nesta placa de vídeo: usei o modo simples.")
        r.update(antes=_url_imagem(antes), depois=_url_imagem(depois),
                 rot_antes="Ampliado normal", rot_depois=f"Aumentado {modo}",
                 info_antes=f"{w} × {h}", info_depois=f"{w * esc} × {h * esc} ({esc}x)")
    else:
        cx = _caixa(w, h, fx, fy, LADO_ZOOM)
        if ferramenta == "f_comprimir":
            nv = NIVEIS_COMP.get(op.get("nivel"), NIVEIS_COMP["medio"])
            try:
                dados = _imagem_bytes(bruto, _ext(caminho), nv, bruto.info)
            except _Pular as e:
                raise ErroFerramenta(f"Prévia indisponível: {e}.") from e
        else:
            lado = int(op.get("lado") or 1920)
            menor = im.copy()
            if lado and max(menor.size) > lado:
                menor.thumbnail((lado, lado), Image.LANCZOS)
            dados = _menor_bytes(menor, _ext_menor(caminho, op.get("formato") or "igual"), int(op.get("qualidade") or 85))
        import io
        res = Image.open(io.BytesIO(dados))
        res.load()
        res = ImageOps.exif_transpose(res) if ferramenta == "f_comprimir" else res
        rw, rh = res.size
        if (rw, rh) != (w, h):
            sx, sy = rw / w, rh / h
            res_crop = res.crop((round(cx[0] * sx), round(cx[1] * sy), round(cx[2] * sx), round(cx[3] * sy)))
            res_crop = res_crop.convert("RGBA" if res_crop.mode in ("RGBA", "LA", "P") else "RGB")
            res_crop = res_crop.resize((cx[2] - cx[0], cx[3] - cx[1]), Image.BICUBIC)
        else:
            res_crop = res.crop(cx)
        n = len(dados)
        r.update(antes=_url_imagem(im.crop(cx)), depois=_url_imagem(res_crop),
                 rot_antes="Antes", rot_depois="Depois",
                 info_antes=f"{w} × {h} · {_tam(tam_orig)}",
                 info_depois=f"{rw} × {rh} · {_tam(n)} ({_pct_menor(tam_orig, n)})")
        if ferramenta == "f_comprimir" and n >= tam_orig * 0.98:
            r["aviso"] = "Esta imagem já está bem comprimida: não fica menor, então ela será pulada."
    mini = im.copy()
    mini.thumbnail((360, 360))
    r.update(mini=_url_imagem(mini, "JPEG"),
             caixa=[cx[0] / w, cx[1] / h, cx[2] / w, cx[3] / h])
    return r


_mascaras = {}


def _previa_fundo(caminho, op, cancelado):
    """Tirar o fundo: a imagem inteira (reduzida), antes e depois; a máscara fica guardada para mudar as opções na hora."""
    from PIL import Image, ImageOps

    import fundo
    with Image.open(caminho) as im:
        im = ImageOps.exif_transpose(im)
        im.load()
    w, h = im.size
    peq = im.copy()
    peq.thumbnail((1000, 1000), Image.LANCZOS)
    chave = (caminho, os.path.getmtime(caminho))
    if chave not in _mascaras:
        _mascaras.clear()
        _mascaras[chave] = fundo.mascara(peq, None, cancelado)
    res = fundo.aplicar(peq, _mascaras[chave], op.get("fundo") or "transparente", op.get("cor") or "#ffffff",
                        bool(op.get("recortar")))
    if res.mode == "RGBA":
        x = fundo.xadrez(res.size, 12)
        x.paste(res, (0, 0), res)
        res = x
    antes = peq.convert("RGB")
    if res.size != antes.size:                    # recortado: mostra o recorte em cima do quadriculado do mesmo tamanho
        caixa = fundo.xadrez(antes.size, 12) if (op.get("fundo") or "transparente") == "transparente" else Image.new("RGB", antes.size, "#222")
        res.thumbnail(antes.size)
        caixa.paste(res, ((antes.width - res.width) // 2, (antes.height - res.height) // 2))
        res = caixa
    mini = peq.copy()
    mini.thumbnail((360, 360))
    return {"tipo": "imagem", "aviso": "Arraste a linha branca para comparar.", "antes": _url_imagem(antes, "JPEG"),
            "depois": _url_imagem(res, "JPEG"), "rot_antes": "Antes", "rot_depois": "Sem fundo",
            "info_antes": f"{w} × {h}", "info_depois": "PNG transparente" if (op.get("fundo") or "transparente") == "transparente" else "com fundo novo",
            "mini": _url_imagem(mini, "JPEG"), "caixa": [0, 0, 1, 1]}


def _previa_video_comp(a, op, pasta, cancelado):
    import hashlib
    nivel = op.get("nivel") if op.get("nivel") in NIVEIS_COMP else "medio"
    nv = NIVEIS_COMP[nivel]
    alvo_mb = float(op.get("alvo") or 0)
    info = sondar(a)
    dur = _duracao(info)
    if not dur:
        raise ErroFerramenta("Não consegui ler a duração do vídeo.")
    amostra = min(4.0, dur)
    ini = max(0.0, min(dur - amostra, dur * 0.4 - amostra / 2))
    st = os.stat(a)
    chave = hashlib.sha1(f"{os.path.abspath(a)}|{st.st_mtime}|{st.st_size}".encode()).hexdigest()[:12]
    ext_saida = "webm" if _ext(a) == "webm" else "mp4"
    antes = os.path.join(pasta, f"{chave}_antes.mp4")
    depois = os.path.join(pasta, f"{chave}_{nivel}_{alvo_mb:g}.{ext_saida}")
    nada = lambda *x: None  # noqa: E731
    if not os.path.exists(antes):
        _rodar_ffmpeg(["-ss", f"{ini:.2f}", "-t", f"{amostra:.2f}", "-i", a, "-map", "0:v:0", "-map", "0:a:0?",
                       "-c:v", "libx264", "-preset", "veryfast", "-crf", "14", "-pix_fmt", "yuv420p",
                       "-c:a", "aac", "-b:a", "192k", antes + ".tmp.mp4"], amostra, nada, cancelado, "")
        os.replace(antes + ".tmp.mp4", antes)
    if not os.path.exists(depois):
        try:
            _comp_video(a, depois + ".tmp." + ext_saida, nv, alvo_mb, nada, cancelado, "", trecho=(ini, amostra))
        except _Pular as e:
            raise ErroFerramenta(f"Prévia indisponível: {e}.") from e
        os.replace(depois + ".tmp." + ext_saida, depois)
    estimado = os.path.getsize(depois) * dur / amostra
    v = next((s for s in info.get("streams") or [] if s.get("codec_type") == "video"), {}) or {}
    w, h = int(v.get("width") or 0), int(v.get("height") or 0)
    L = nv["lado"]
    w2, h2 = w, h
    if L and max(w, h) > L:
        f = L / max(w, h)
        w2, h2 = int(w * f) // 2 * 2, int(h * f) // 2 * 2
    tam = st.st_size
    r = {"tipo": "video", "antes": antes, "depois": depois, "ini": ini, "dur_amostra": amostra,
         "rot_antes": "Antes", "rot_depois": "Depois",
         "info_antes": f"{w} × {h} · {_tam(tam)}",
         "info_depois": f"{w2} × {h2} · cerca de {_tam(estimado)} ({_pct_menor(tam, estimado)})", "aviso": ""}
    if estimado >= tam * 0.98:
        r["aviso"] = "Este vídeo já está bem comprimido: deve ficar do mesmo tamanho (aí ele é pulado)."
    return r
