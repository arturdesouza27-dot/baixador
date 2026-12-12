"""Conversor de arquivos do Baixador: imagens, áudio, vídeo, documentos e e-books.

Princípio: manter a qualidade original sempre que possível.
- Vídeo/áudio: se o formato novo aceita o conteúdo como está, só troca a "embalagem"
  (sem recomprimir, sem perda e na hora). Quando precisa recomprimir, usa qualidade muito alta.
- Imagens: formatos sem perda (PNG, TIFF, WEBP sem perda) quando possível; JPG em qualidade
  máxima; mantém resolução, perfil de cor e dados da foto (EXIF).
- Documentos: usa o Microsoft Office ou o LibreOffice do próprio computador, que mantêm a
  formatação. PDF de imagens JPG/PNG guarda a imagem original, sem recomprimir.
"""
import json
import os
import re
import shutil
import subprocess

import office
from ferramentas_pdf import ErroPDF, abrir, nome_livre

SEM_JANELA = office.SEM_JANELA

TIPOS = {
    "imagem": {"jpg", "jpeg", "jfif", "png", "webp", "bmp", "gif", "tif", "tiff", "ico", "heic", "heif", "psd", "tga"},
    "audio": {"mp3", "m4a", "aac", "wav", "flac", "ogg", "oga", "opus", "wma", "aiff", "aif", "alac", "amr", "ac3"},
    "video": {"mp4", "mkv", "webm", "avi", "mov", "wmv", "flv", "m4v", "3gp", "mpeg", "mpg", "ts", "mts", "m2ts", "vob"},
    "pdf": {"pdf"},
    "documento": {"docx", "doc", "docm", "odt", "rtf", "txt", "md", "html", "htm"},
    "planilha": {"xlsx", "xls", "xlsm", "ods", "csv"},
    "apresentacao": {"pptx", "ppt", "pptm", "odp", "pps", "ppsx"},
    "ebook": {"epub", "mobi", "fb2", "xps", "oxps", "cbz", "svg", "ai"},
    "cad": {"dxf", "dwg"},
}
NOME_TIPO = {"imagem": "Imagem", "audio": "Áudio", "video": "Vídeo", "pdf": "PDF", "documento": "Documento",
             "planilha": "Planilha", "apresentacao": "Apresentação", "ebook": "E-book / outro",
             "cad": "Desenho CAD"}


class ErroConversao(Exception):
    pass


def ext_de(caminho):
    e = os.path.splitext(caminho)[1].lstrip(".").lower()
    return {"jpeg": "jpg", "jfif": "jpg", "tif": "tiff", "htm": "html", "heif": "heic", "aif": "aiff", "oga": "ogg"}.get(e, e)


def tipo_de(caminho):
    e = os.path.splitext(caminho)[1].lstrip(".").lower()
    for t, exts in TIPOS.items():
        if e in exts:
            return t
    return None


# ------------------------------------------------------------------ ffmpeg
_ffmpeg = None


def usar_ffmpeg(caminho):
    global _ffmpeg
    _ffmpeg = caminho


def _bin(nome):
    if _ffmpeg:
        c = os.path.join(os.path.dirname(_ffmpeg), nome + (".exe" if os.name == "nt" else ""))
        if os.path.exists(c):
            return c
    return shutil.which(nome)


def sondar(caminho):
    """Informações das trilhas (vídeo/áudio/legenda) do arquivo."""
    ffprobe = _bin("ffprobe")
    if not ffprobe:
        raise ErroConversao("ffprobe não encontrado (vem junto com o ffmpeg).")
    r = subprocess.run([ffprobe, "-v", "error", "-show_streams", "-show_format", "-of", "json", caminho],
                       capture_output=True, timeout=120, creationflags=SEM_JANELA)
    try:
        return json.loads(r.stdout.decode("utf-8", "replace") or "{}")
    except ValueError:
        return {}


def _apagar(c):
    try:
        os.remove(c)
    except OSError:
        pass


def _rodar_ffmpeg(args, duracao, progresso, cancelado, rotulo, quadros=None, cwd=None):
    """quadros: total de quadros esperado; usado quando o ffmpeg não informa o tempo (ex.: WebP animado)."""
    ffmpeg = _bin("ffmpeg")
    if not ffmpeg:
        raise ErroConversao("ffmpeg não encontrado.")
    cmd = [ffmpeg, "-hide_banner", "-nostdin", "-y", "-progress", "pipe:1", "-nostats", "-loglevel", "error"] + args
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=SEM_JANELA, cwd=cwd)
    import threading
    erros = []
    threading.Thread(target=lambda: erros.append(p.stderr.read().decode("utf-8", "replace")), daemon=True).start()
    for linha in p.stdout:
        if cancelado():
            p.kill()
            p.wait()
            _apagar(args[-1])
            raise ErroConversao("Cancelado.")
        if quadros:
            m = re.match(rb"frame=(\d+)", linha)
            if m:
                pct = min(99.0, int(m.group(1)) * 100 / quadros)
                progresso(f"{rotulo} {pct:.0f}%", pct)
            continue
        m = re.match(rb"out_time_(?:us|ms)=(\d+)", linha)
        if m and duracao:
            pct = min(99.0, int(m.group(1)) / 1e6 / duracao * 100)
            progresso(f"{rotulo} {pct:.0f}%", pct)
    p.wait()
    if p.returncode != 0:
        _apagar(args[-1])
        msg = (erros[0] if erros else "").strip().splitlines()
        raise ErroConversao("O ffmpeg não conseguiu converter: " + (msg[-1] if msg else "erro desconhecido"))


# compatibilidade de "embalagens" de vídeo: (vídeos aceitos, áudios aceitos); None = aceita tudo
EMBALAGEM = {
    "mp4": ({"h264", "hevc", "av1", "mpeg4", "vp9", "mpeg2video"}, {"aac", "mp3", "ac3", "eac3", "opus", "alac", "flac"}),
    "m4v": ({"h264", "hevc", "mpeg4"}, {"aac", "ac3", "eac3", "alac"}),
    "mov": ({"h264", "hevc", "prores", "mjpeg", "mpeg4"}, {"aac", "alac", "mp3", "ac3", "pcm_s16le", "pcm_s24le"}),
    "mkv": (None, None),
    "webm": ({"vp8", "vp9", "av1"}, {"opus", "vorbis"}),
    "avi": ({"mpeg4", "h264", "mjpeg", "msmpeg4v3", "mpeg2video"}, {"mp3", "ac3", "pcm_s16le"}),
}
LEGENDA_TEXTO = {"subrip", "ass", "ssa", "mov_text", "webvtt", "text"}
# áudio: (codec, argumentos de qualidade)
AUDIO = {
    "mp3": ("mp3", ["-c:a", "libmp3lame", "-b:a", "320k"]),
    "m4a": ("aac", ["-c:a", "aac", "-b:a", "256k"]),
    "flac": ("flac", ["-c:a", "flac", "-compression_level", "8"]),
    "ogg": ("vorbis", ["-c:a", "libvorbis", "-q:a", "8"]),
    "opus": ("opus", ["-c:a", "libopus", "-b:a", "256k"]),
    "wav": ("pcm", None),
}
CAPA_OK = {"mp3", "m4a", "flac"}


def _duracao(info):
    try:
        return float(info.get("format", {}).get("duration") or 0)
    except (TypeError, ValueError):
        return 0


def _audio(entrada, saida, ext, progresso, cancelado):
    info = sondar(entrada)
    trilhas = info.get("streams", [])
    aud = [s for s in trilhas if s.get("codec_type") == "audio"]
    if not aud:
        raise ErroConversao("Esse arquivo não tem som.")
    a0 = aud[0]
    codec, qualidade = AUDIO[ext]
    args = ["-i", entrada, "-map", "0:a:0", "-map_metadata", "0"]
    if codec != "pcm" and a0.get("codec_name") == codec:
        args += ["-c:a", "copy"]            # mesmo conteúdo: só troca a embalagem, sem perda
    elif codec == "pcm":
        bits = int(a0.get("bits_per_raw_sample") or a0.get("bits_per_sample") or 16)
        args += ["-c:a", "pcm_s24le" if bits > 16 else "pcm_s16le"]
    else:
        args += qualidade
    # capa do álbum (só em arquivos de áudio que já têm uma)
    capa = [s for s in trilhas if s.get("codec_type") == "video" and s.get("disposition", {}).get("attached_pic")]
    if capa and ext in CAPA_OK:
        args += ["-map", f"0:{capa[0]['index']}", "-c:v", "copy", "-disposition:v:0", "attached_pic"]
    if ext == "mp3":
        args += ["-id3v2_version", "3"]
    _rodar_ffmpeg(args + [saida], _duracao(info), progresso, cancelado, "Convertendo áudio…")


def _video(entrada, saida, ext, progresso, cancelado):
    info = sondar(entrada)
    trilhas = info.get("streams", [])
    vids = [s for s in trilhas if s.get("codec_type") == "video" and not s.get("disposition", {}).get("attached_pic")]
    auds = [s for s in trilhas if s.get("codec_type") == "audio"]
    subs = [s for s in trilhas if s.get("codec_type") == "subtitle"]
    if not vids:
        raise ErroConversao("Não achei imagem de vídeo nesse arquivo.")
    dur = _duracao(info)
    if ext == "gif":
        filtro = ("[0:v:0]fps=15,scale='min(960,iw)':-2:flags=lanczos,split[a][b];"
                  "[a]palettegen=stats_mode=diff[p];[b][p]paletteuse=dither=sierra2_4a")
        _rodar_ffmpeg(["-i", entrada, "-filter_complex", filtro, "-an", "-loop", "0", saida],
                      dur, progresso, cancelado, "Criando GIF…")
        return
    aceita_v, aceita_a = EMBALAGEM[ext]
    args = ["-i", entrada, "-map", f"0:{vids[0]['index']}", "-map", "0:a?", "-map_metadata", "0"]
    v = vids[0].get("codec_name")
    if aceita_v is None or v in aceita_v:
        args += ["-c:v", "copy"]
    elif ext == "webm":
        args += ["-c:v", "libvpx-vp9", "-crf", "20", "-b:v", "0", "-row-mt", "1", "-deadline", "good", "-cpu-used", "2"]
    else:
        args += ["-c:v", "libx264", "-crf", "16", "-preset", "medium", "-pix_fmt", "yuv420p"]
    if auds:
        if aceita_a is None or all(a.get("codec_name") in aceita_a for a in auds):
            args += ["-c:a", "copy"]
        elif ext == "webm":
            args += ["-c:a", "libopus", "-b:a", "192k"]
        elif ext == "avi":
            args += ["-c:a", "libmp3lame", "-b:a", "320k"]
        else:
            args += ["-c:a", "aac", "-b:a", "256k"]
    if subs and ext == "mkv":
        args += ["-map", "0:s?", "-c:s", "copy"]
    elif ext in ("mp4", "mov", "m4v"):
        texto = [s for s in subs if s.get("codec_name") in LEGENDA_TEXTO]
        for s in texto:
            args += ["-map", f"0:{s['index']}"]
        if texto:
            args += ["-c:s", "mov_text"]
    if ext in ("mp4", "mov", "m4v"):
        args += ["-movflags", "+faststart"]
    copia = "-c:v" in args and args[args.index("-c:v") + 1] == "copy"
    _rodar_ffmpeg(args + [saida], dur, progresso, cancelado,
                  "Trocando a embalagem (sem perder qualidade)…" if copia else "Convertendo vídeo…")


# ------------------------------------------------------------------ imagens
SEM_PERDA = {"png", "bmp", "tiff", "gif", "ico"}


def _abrir_imagem(caminho):
    from PIL import Image
    try:
        import pillow_heif
        pillow_heif.register_heif_opener()
    except ImportError:
        pass
    try:
        return Image.open(caminho)
    except Exception as e:  # noqa: BLE001
        raise ErroConversao(f"Não consegui abrir a imagem “{os.path.basename(caminho)}”.") from e


def _quadros(im):
    from PIL import ImageSequence
    return [f.copy() for f in ImageSequence.Iterator(im)] if getattr(im, "n_frames", 1) > 1 else [im]


def _sem_transparencia(im, fundo=(255, 255, 255)):
    from PIL import Image
    if im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info):
        im = im.convert("RGBA")
        base = Image.new("RGB", im.size, fundo)
        base.paste(im, mask=im.split()[-1])
        return base
    return im.convert("RGB") if im.mode != "RGB" else im


def _imagem(entrada, saida, ext):
    im = _abrir_imagem(entrada)
    origem = ext_de(entrada)
    extra = {}
    icc = im.info.get("icc_profile")
    exif = im.info.get("exif")
    if icc:
        extra["icc_profile"] = icc
    quadros = _quadros(im)
    anim = len(quadros) > 1
    dur = im.info.get("duration", 100)
    if ext == "pdf":
        return _imagens_pdf([entrada], saida)
    if ext == "jpg":
        img = _sem_transparencia(quadros[0] if quadros[0].mode != "CMYK" else quadros[0])
        if exif:
            extra["exif"] = exif
        img.save(saida, "JPEG", quality=95, subsampling=0, optimize=True, **extra)
    elif ext == "png":
        img = quadros[0]
        if img.mode == "CMYK":
            img = img.convert("RGB")
        if exif:
            extra["exif"] = exif
        img.save(saida, "PNG", optimize=False, compress_level=6, **extra)
    elif ext == "webp":
        if exif:
            extra["exif"] = exif
        sem_perda = origem in SEM_PERDA
        conv = [q.convert("RGBA") if q.mode not in ("RGB", "RGBA") else q for q in quadros]
        if sem_perda:
            extra["lossless"] = True
            extra["quality"] = 100
        else:
            extra["quality"] = 95
        extra["method"] = 6
        if anim:
            conv[0].save(saida, "WEBP", save_all=True, append_images=conv[1:], duration=dur, loop=0, **extra)
        else:
            conv[0].save(saida, "WEBP", **extra)
    elif ext == "bmp":
        img = quadros[0]
        img = img.convert("RGBA" if "A" in img.mode or "transparency" in img.info else "RGB")
        img.save(saida, "BMP")
    elif ext == "tiff":
        if exif:
            extra["exif"] = exif
        conv = [q if q.mode in ("RGB", "RGBA", "L", "CMYK") else q.convert("RGBA") for q in quadros]
        conv[0].save(saida, "TIFF", compression="tiff_lzw", save_all=anim, append_images=conv[1:], **extra)
    elif ext == "gif":
        if anim:
            quadros[0].save(saida, "GIF", save_all=True, append_images=quadros[1:], duration=dur, loop=0)
        else:
            img = quadros[0]
            img = img.convert("RGBA") if img.mode not in ("RGB", "RGBA", "P", "L") else img
            img.save(saida, "GIF")
    elif ext == "ico":
        img = quadros[0].convert("RGBA")
        lado = max(img.size)
        quadrado = __import__("PIL.Image", fromlist=["Image"]).new("RGBA", (lado, lado), (0, 0, 0, 0))
        quadrado.paste(img, ((lado - img.width) // 2, (lado - img.height) // 2))
        tam = [s for s in (16, 24, 32, 48, 64, 128, 256) if s <= lado] or [lado]
        quadrado.save(saida, "ICO", sizes=[(s, s) for s in tam])
    else:
        raise ErroConversao("Formato de imagem não suportado.")


def _imagens_pdf(entradas, saida):
    """Cada imagem vira uma página do tamanho dela. JPG e PNG entram como estão (sem recomprimir)."""
    import io
    import pymupdf
    doc = pymupdf.open()
    for c in entradas:
        bruto = open(c, "rb").read()
        im = _abrir_imagem(c)
        dpi = im.info.get("dpi", (96, 96))[0] or 96
        try:
            dpi = float(dpi)
        except (TypeError, ValueError):
            dpi = 96
        dpi = dpi if 30 <= dpi <= 1200 else 96
        for q in _quadros(im):
            w, h = q.size[0] * 72 / dpi, q.size[1] * 72 / dpi
            pg = doc.new_page(width=w, height=h)
            if ext_de(c) in ("jpg", "png") and getattr(im, "n_frames", 1) == 1 and im.mode != "CMYK":
                pg.insert_image(pg.rect, stream=bruto)
            else:
                buf = io.BytesIO()
                q2 = q.convert("RGBA") if q.mode not in ("RGB", "RGBA", "L") else q
                q2.save(buf, "PNG")
                pg.insert_image(pg.rect, stream=buf.getvalue())
    doc.save(saida, garbage=3, deflate=True)
    doc.close()


# ------------------------------------------------------------------ documentos
def _texto_para_pdf(entrada, saida):
    import html as h
    import pymupdf
    ext = ext_de(entrada)
    bruto = open(entrada, "rb").read()
    for cod in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            texto = bruto.decode(cod)
            break
        except UnicodeDecodeError:
            continue
    if ext == "html":
        corpo = texto
    elif ext == "md":
        linhas = []
        for l in texto.splitlines():
            m = re.match(r"^(#{1,6})\s+(.*)", l)
            if m:
                n = len(m.group(1))
                linhas.append(f"<h{n}>{h.escape(m.group(2))}</h{n}>")
            elif re.match(r"^\s*[-*]\s+", l):
                item = h.escape(re.sub(r"^\s*[-*]\s+", "", l))
                linhas.append(f"<p>• {item}</p>")
            elif l.strip():
                t = h.escape(l)
                t = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", t)
                t = re.sub(r"\*(.+?)\*", r"<i>\1</i>", t)
                linhas.append(f"<p>{t}</p>")
        corpo = "\n".join(linhas)
    else:
        corpo = f"<pre style='white-space: pre-wrap; font-family: sans-serif; font-size: 11pt'>{h.escape(texto)}</pre>"
    story = pymupdf.Story(corpo)
    escritor = pymupdf.DocumentWriter(saida)
    pagina = pymupdf.paper_rect("a4")
    area = pagina + (56, 56, -56, -56)
    mais = 1
    while mais:
        dev = escritor.begin_page(pagina)
        mais, _ = story.place(area)
        story.draw(dev)
        escritor.end_page()
    escritor.close()


def _docx_para_texto(entrada, saida):
    from docx import Document
    d = Document(entrada)
    partes = [p.text for p in d.paragraphs]
    for t in d.tables:
        for linha in t.rows:
            partes.append("\t".join(c.text for c in linha.cells))
    with open(saida, "w", encoding="utf-8") as f:
        f.write("\n".join(partes))


def _paginas_para_imagens(pdf_doc, pasta, base, ext, dpi=200):
    criados = []
    for i, pg in enumerate(pdf_doc):
        pix = pg.get_pixmap(dpi=dpi, alpha=False)
        c = nome_livre(pasta, f"{base} - página {i + 1}", "." + ext)
        if ext == "jpg":
            pix.save(c, jpg_quality=95)
        else:
            pix.save(c)
        criados.append(c)
    return criados


def abrir_documento(caminho):
    """PDF, e-books, XPS, SVG e Illustrator (.ai salvo com compatibilidade PDF)."""
    import pymupdf
    if ext_de(caminho) == "ai":
        return pymupdf.open(caminho, filetype="pdf")
    return pymupdf.open(caminho)


# ------------------------------------------------------------------ o que dá para fazer com cada arquivo
def destinos(caminho):
    """Lista de formatos para os quais este arquivo pode ser convertido NESTE computador."""
    t = tipo_de(caminho)
    o = ext_de(caminho)
    d = office.disponiveis()
    tem_office_lo = d["libreoffice"] or d["word"] or d["excel"] or d["powerpoint"]
    op = []

    def add(ext, rotulo, nota=""):
        if ext != o:
            op.append({"ext": ext, "rotulo": rotulo, "nota": nota})

    if t == "imagem":
        add("png", "PNG", "sem perda")
        add("jpg", "JPG", "qualidade máxima")
        add("webp", "WEBP", "sem perda" if o in SEM_PERDA else "qualidade máxima")
        add("tiff", "TIFF", "sem perda")
        add("bmp", "BMP", "sem perda")
        add("gif", "GIF", "256 cores")
        add("ico", "ICO (ícone)", "até 256 px")
        add("pdf", "PDF", "imagem original dentro")
    elif t == "audio":
        add("mp3", "MP3", "320 kbps")
        add("m4a", "M4A (AAC)", "256 kbps")
        add("flac", "FLAC", "sem perda")
        add("wav", "WAV", "sem perda")
        add("ogg", "OGG", "alta qualidade")
        add("opus", "OPUS", "256 kbps")
    elif t == "video":
        for e, r in (("mp4", "MP4"), ("mkv", "MKV"), ("mov", "MOV"), ("webm", "WEBM"), ("avi", "AVI")):
            add(e, r, "sem perda se der")
        add("gif", "GIF animado", "até 960 px")
        add("mp3", "Só o áudio: MP3", "320 kbps")
        add("m4a", "Só o áudio: M4A", "sem perda se der")
        add("flac", "Só o áudio: FLAC", "sem perda")
        add("wav", "Só o áudio: WAV", "sem perda")
    elif t == "pdf":
        add("docx", "Word (.docx)", "pelo Microsoft Word" if d["word"] else "conversão própria")
        add("jpg", "Imagens JPG", "uma por página")
        add("png", "Imagens PNG", "uma por página")
        add("txt", "Texto (.txt)")
    elif t == "documento":
        if o in ("txt", "md", "html") or tem_office_lo:
            add("pdf", "PDF", "pelo " + _quem(o, "pdf") if office.programa_para(o, "pdf") else "conversão própria")
        for e, r in (("docx", "Word (.docx)"), ("odt", "OpenDocument (.odt)"), ("rtf", "RTF"),
                     ("html", "Página web (.html)")):
            if office.programa_para(o, e):
                add(e, r, "pelo " + _quem(o, e))
        if o == "docx" or office.programa_para(o, "txt"):
            add("txt", "Texto (.txt)")
    elif t == "planilha":
        for e, r in (("pdf", "PDF"), ("xlsx", "Excel (.xlsx)"), ("ods", "OpenDocument (.ods)"), ("csv", "CSV")):
            if office.programa_para(o, e):
                add(e, r, "pelo " + _quem(o, e))
    elif t == "apresentacao":
        for e, r in (("pdf", "PDF"), ("pptx", "PowerPoint (.pptx)"), ("odp", "OpenDocument (.odp)")):
            if office.programa_para(o, e):
                add(e, r, "pelo " + _quem(o, e))
        if office.programa_para(o, "pdf"):
            add("png", "Imagens PNG", "uma por slide")
    elif t == "ebook" and o in ("svg", "ai"):
        add("png", "PNG", "alta resolução")
        add("jpg", "JPG", "alta resolução")
        add("pdf", "PDF", "vetorial, sem perda" if o == "svg" else "")
    elif t == "cad":
        import cad
        nota = "" if cad.odafc_instalado() else "precisa do conversor DWG (grátis): Design → CAD"
        add("dwg", "DWG (AutoCAD)", nota)
        add("dxf", "DXF", nota)
    elif t == "ebook":
        add("pdf", "PDF")
        add("jpg", "Imagens JPG", "uma por página")
        add("png", "Imagens PNG", "uma por página")
        add("txt", "Texto (.txt)")
    return op


def _quem(o, e):
    return {"word": "Word", "excel": "Excel", "powerpoint": "PowerPoint",
            "libreoffice": "LibreOffice"}.get(office.programa_para(o, e), "")


def info(caminho):
    t = tipo_de(caminho)
    d = {"caminho": caminho, "nome": os.path.basename(caminho), "tipo": t,
         "tipo_nome": NOME_TIPO.get(t, "Desconhecido"), "ext": ext_de(caminho), "tamanho": 0}
    try:
        d["tamanho"] = os.path.getsize(caminho)
    except OSError:
        pass
    d["destinos"] = destinos(caminho) if t else []
    if t in ("documento", "planilha", "apresentacao") and len(d["destinos"]) <= 1:
        d["aviso"] = "Instale o Microsoft Office ou o LibreOffice (gratuito) para mais opções."
    return d


# ------------------------------------------------------------------ converter
def converter(entrada, destino_ext, pasta="", progresso=None, cancelado=None):
    """Converte um arquivo. Devolve a lista de arquivos criados. O original nunca é alterado."""
    progresso = progresso or (lambda *_: None)
    cancelado = cancelado or (lambda: False)
    if not os.path.isfile(entrada):
        raise ErroConversao(f"Arquivo não encontrado: {entrada}")
    t = tipo_de(entrada)
    if destino_ext not in {d["ext"] for d in destinos(entrada)}:
        raise ErroConversao("Essa conversão não está disponível para esse arquivo.")
    pasta = os.path.abspath(pasta) if pasta else os.path.dirname(os.path.abspath(entrada))
    os.makedirs(pasta, exist_ok=True)
    base = os.path.splitext(os.path.basename(entrada))[0]
    unico = lambda: nome_livre(pasta, base, "." + destino_ext)  # noqa: E731

    if t == "cad":
        import cad
        progresso("Convertendo o desenho…", None)
        try:
            return [cad.converter_cad(entrada, destino_ext, pasta)]
        except cad.ErroCAD as e:
            raise ErroConversao(str(e)) from e
    if t == "imagem":
        progresso("Convertendo imagem…", None)
        s = unico()
        _imagem(entrada, s, destino_ext)
        return [s]
    if t == "audio" or (t == "video" and destino_ext in AUDIO):
        s = unico()
        _audio(entrada, s, destino_ext, progresso, cancelado)
        return [s]
    if t == "video":
        s = unico()
        _video(entrada, s, destino_ext, progresso, cancelado)
        return [s]
    if t == "pdf":
        import ferramentas_pdf as P
        if destino_ext == "docx":
            return P.pdf_para_word([entrada], {}, pasta, progresso)
        if destino_ext == "txt":
            return P.pdf_para_texto([entrada], {}, pasta, progresso)
        progresso("Criando as imagens…", None)
        doc = abrir(entrada)
        sub = os.path.join(pasta, f"{base} (imagens)")
        os.makedirs(sub, exist_ok=True)
        r = _paginas_para_imagens(doc, sub, base, destino_ext)
        doc.close()
        return r
    if t == "ebook":
        import pymupdf
        progresso("Convertendo…", None)
        try:
            doc = abrir_documento(entrada)
        except Exception as e:  # noqa: BLE001
            raise ErroConversao("Não consegui abrir esse arquivo.") from e
        if destino_ext == "pdf":
            s = unico()
            pdf = pymupdf.open("pdf", doc.convert_to_pdf())
            pdf.save(s, garbage=3, deflate=True)
            return [s]
        if destino_ext == "txt":
            s = unico()
            with open(s, "w", encoding="utf-8") as f:
                f.write("\n\n".join(pg.get_text() for pg in doc))
            return [s]
        if doc.page_count == 1:     # SVG, AI de uma prancheta…: um arquivo só, ao lado do original
            s = unico()
            pg = doc[0]
            zoom = max(1.0, 2400 / max(pg.rect.width, pg.rect.height, 1))  # ~2400 px no lado maior
            pix = pg.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=(destino_ext == "png"))
            pix.save(s, jpg_quality=95) if destino_ext == "jpg" else pix.save(s)
            return [s]
        sub = os.path.join(pasta, f"{base} (imagens)")
        os.makedirs(sub, exist_ok=True)
        return _paginas_para_imagens(doc, sub, base, destino_ext)
    # documentos, planilhas, apresentações
    o = ext_de(entrada)
    prog = office.programa_para(o, destino_ext if destino_ext != "png" else "pdf")
    if destino_ext == "pdf" and not prog and o in ("txt", "md", "html"):
        s = unico()
        _texto_para_pdf(entrada, s)
        return [s]
    if destino_ext == "txt" and o == "docx" and not prog:
        s = unico()
        _docx_para_texto(entrada, s)
        return [s]
    progresso(f"Convertendo com o {_quem(o, destino_ext if destino_ext != 'png' else 'pdf')}… (pode demorar)", None)
    if destino_ext == "png":  # slides -> PDF temporário -> imagens
        import tempfile
        import pymupdf
        with tempfile.TemporaryDirectory() as tmp:
            temp_pdf = os.path.join(tmp, "slides.pdf")
            office.converter(entrada, temp_pdf, "pdf")
            doc = pymupdf.open(temp_pdf)
            sub = os.path.join(pasta, f"{base} (slides)")
            os.makedirs(sub, exist_ok=True)
            r = _paginas_para_imagens(doc, sub, base, "png")
            doc.close()
            return r
    s = unico()
    try:
        office.converter(entrada, s, destino_ext)
    except office.ErroOffice as e:
        raise ErroConversao(str(e)) from e
    return [s]


def juntar_imagens_em_pdf(entradas, pasta=""):
    pasta = os.path.abspath(pasta) if pasta else os.path.dirname(os.path.abspath(entradas[0]))
    base = os.path.splitext(os.path.basename(entradas[0]))[0]
    if len(entradas) > 1:
        base += f" e mais {len(entradas) - 1}"
    s = nome_livre(pasta, base, ".pdf")
    _imagens_pdf(entradas, s)
    return s


__all__ = ["converter", "destinos", "info", "tipo_de", "usar_ffmpeg", "juntar_imagens_em_pdf",
           "ErroConversao", "ErroPDF"]
