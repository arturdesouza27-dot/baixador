"""Legenda automática: a IA (Whisper, rodando no PC) escuta o vídeo e escreve a legenda.

Sai um .srt (para YouTube, editores e players) e, se quiser, o vídeo com a legenda gravada
na imagem, no estilo Reels/TikTok (poucas palavras por vez, a palavra falada destacada) ou
no estilo clássico (frases embaixo). O modelo da IA é baixado uma vez só, na primeira vez.
"""
import os
import re
import shutil
import tempfile
import urllib.request

from conversor import _duracao, _rodar_ffmpeg, sondar, tipo_de
from ferramentas_pdf import _base, _pasta, nome_livre

MODELOS = {   # qualidade -> (modelo, tamanho aproximado do download)
    "rapido": ("base", "145 MB"),
    "bom": ("small", "485 MB"),
    "melhor": ("medium", "1,5 GB"),
}
ARQS_MODELO = ("config.json", "tokenizer.json", "vocabulary.txt", "model.bin")
IDIOMAS = {"auto": None, "pt": "pt", "en": "en", "es": "es", "fr": "fr", "it": "it", "de": "de", "ja": "ja"}


class ErroLegenda(Exception):
    pass


def pasta_modelos():
    base = os.environ.get("APPDATA") or os.path.join(os.path.expanduser("~"), ".config")
    return os.path.join(base, "Baixador", "modelos")


def _baixar_modelo(qualidade, progresso, cancelado):
    nome, tam = MODELOS.get(qualidade, MODELOS["bom"])
    destino = os.path.join(pasta_modelos(), f"whisper-{nome}")
    if all(os.path.isfile(os.path.join(destino, a)) for a in ARQS_MODELO):
        return destino
    os.makedirs(destino, exist_ok=True)
    progresso(f"Baixando a IA de legendas ({tam}, só na primeira vez)…", None)
    for arq in ARQS_MODELO:
        final = os.path.join(destino, arq)
        if os.path.isfile(final):
            continue
        url = f"https://huggingface.co/Systran/faster-whisper-{nome}/resolve/main/{arq}"
        req = urllib.request.Request(url, headers={"User-Agent": "Baixador"})
        try:
            with urllib.request.urlopen(req, timeout=60) as r, open(final + ".parte", "wb") as f:
                total = int(r.headers.get("Content-Length") or 0)
                feito = 0
                while True:
                    if cancelado():
                        raise ErroLegenda("Cancelado.")
                    bloco = r.read(1 << 20)
                    if not bloco:
                        break
                    f.write(bloco)
                    feito += len(bloco)
                    if arq == "model.bin" and total:
                        pct = feito * 100 / total
                        progresso(f"Baixando a IA de legendas ({tam}, só na primeira vez)… {pct:.0f}%", pct)
            if total and os.path.getsize(final + ".parte") < total:
                raise ErroLegenda("o download da IA parou no meio")
            os.replace(final + ".parte", final)
        except ErroLegenda:
            raise
        except Exception as e:  # noqa: BLE001
            raise ErroLegenda(f"Não consegui baixar a IA de legendas (precisa de internet só na primeira vez): {e}") from e
    return destino


_modelo_aberto = {}


def _modelo(qualidade, progresso, cancelado):
    from faster_whisper import WhisperModel
    pasta = _baixar_modelo(qualidade, progresso, cancelado)
    if pasta not in _modelo_aberto:
        progresso("Preparando a IA…", None)
        _modelo_aberto.clear()
        _modelo_aberto[pasta] = WhisperModel(pasta, device="cpu", compute_type="int8",
                                             cpu_threads=max(1, (os.cpu_count() or 4) - 1))
    return _modelo_aberto[pasta]


def transcrever(arquivo, qualidade="bom", idioma="auto", traduzir=False, progresso=None, cancelado=None):
    """Lista de falas: [{"ini", "fim", "texto", "palavras": [(ini, fim, palavra), ...]}]."""
    progresso = progresso or (lambda *a: None)
    cancelado = cancelado or (lambda: False)
    modelo = _modelo(qualidade, progresso, cancelado)
    dur = _duracao(sondar(arquivo)) or 0
    tmp = tempfile.mkdtemp(prefix="baixador_leg_")
    try:
        wav = os.path.join(tmp, "audio.wav")        # 16 kHz mono: o que a IA usa
        _rodar_ffmpeg(["-i", arquivo, "-vn", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", wav],
                      dur, lambda *a: None, cancelado, "Lendo o áudio…")
        progresso("Ouvindo o vídeo… 0%", 0)
        import wave

        import numpy as np
        with wave.open(wav, "rb") as w:
            audio = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.float32) / 32768.0
        segs, info = modelo.transcribe(audio, language=IDIOMAS.get(idioma), task="translate" if traduzir else "transcribe",
                                       word_timestamps=True, vad_filter=True, beam_size=5,
                                       condition_on_previous_text=False)
        dur = dur or info.duration or 0
        falas = []
        for s in segs:
            if cancelado():
                raise ErroLegenda("Cancelado.")
            palavras = [(w.start, w.end, w.word.strip()) for w in (s.words or []) if w.word.strip()]
            falas.append({"ini": s.start, "fim": s.end, "texto": s.text.strip(), "palavras": palavras})
            if dur:
                pct = min(99.0, s.end * 100 / dur)
                progresso(f"Ouvindo o vídeo… {pct:.0f}%", pct)
        return falas, getattr(info, "language", "") or ""
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ------------------------------------------------------------------ montar as legendas
def _blocos_classicos(falas, max_car=42, max_seg=6.0):
    """Frases curtas (até 2 linhas de ~42 letras), como nas legendas de filme."""
    blocos = []
    for f in falas:
        ws = f["palavras"] or [(f["ini"], f["fim"], f["texto"])]
        atual = []
        for w in ws:
            texto = " ".join(x[2] for x in atual + [w])
            if atual and (len(texto) > max_car * 2 or w[1] - atual[0][0] > max_seg):
                blocos.append(atual)
                atual = []
            atual.append(w)
            if re.search(r"[.!?]$", w[2]) and len(" ".join(x[2] for x in atual)) > max_car * 0.6:
                blocos.append(atual)
                atual = []
        if atual:
            blocos.append(atual)
    saida = []
    for b in blocos:
        texto = " ".join(x[2] for x in b)
        if len(texto) > max_car:                      # quebra em 2 linhas no espaço mais perto do meio
            meio = len(texto) // 2
            esp = [m.start() for m in re.finditer(" ", texto)]
            if esp:
                c = min(esp, key=lambda i: abs(i - meio))
                texto = texto[:c] + "\n" + texto[c + 1:]
        saida.append((b[0][0], b[-1][1], texto, b))
    return saida


def _blocos_curtos(falas, max_pal=3, max_car=18):
    """Poucas palavras por vez (estilo Reels/TikTok)."""
    blocos = []
    for f in falas:
        atual = []
        for w in f["palavras"] or [(f["ini"], f["fim"], f["texto"])]:
            if atual and (len(atual) >= max_pal or len(" ".join(x[2] for x in atual + [w])) > max_car
                          or w[0] - atual[-1][1] > 0.6):
                blocos.append(atual)
                atual = []
            atual.append(w)
            if re.search(r"[.!?,]$", w[2]):
                blocos.append(atual)
                atual = []
        if atual:
            blocos.append(atual)
    return [(b[0][0], b[-1][1], " ".join(x[2] for x in b), b) for b in blocos]


def _t_srt(t):
    t = max(0.0, t)
    h, r = divmod(int(round(t * 1000)), 3600000)
    m, r = divmod(r, 60000)
    s, ms = divmod(r, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def _t_ass(t):
    t = max(0.0, t)
    cs = int(round(t * 100))
    h, r = divmod(cs, 360000)
    m, r = divmod(r, 6000)
    s, c = divmod(r, 100)
    return f"{h}:{m:02d}:{s:02d}.{c:02d}"


def escrever_srt(blocos, caminho):
    with open(caminho, "w", encoding="utf-8") as f:
        for n, (a, b, texto, _) in enumerate(blocos, 1):
            f.write(f"{n}\n{_t_srt(a)} --> {_t_srt(b)}\n{texto}\n\n")


def _ass_txt(t):
    return t.replace("\\", "").replace("{", "(").replace("}", ")").replace("\n", "\\N")


def escrever_ass(blocos, caminho, largura, altura, estilo="reels", posicao="baixo", cor="#FFD60A"):
    """Legenda gravada na imagem. reels: letras grandes, a palavra falada em destaque."""
    lado = min(largura, altura)
    rgb = cor.lstrip("#")
    destaque = f"&H00{rgb[4:6]}{rgb[2:4]}{rgb[0:2]}&"          # ASS usa BGR
    if estilo == "reels":
        tam, borda, sombra, negrito = round(lado * 0.085), max(3, round(lado * 0.009)), 0, -1
    else:
        tam, borda, sombra, negrito = round(lado * 0.052), max(2, round(lado * 0.004)), 1, 0
    alin = {"baixo": 2, "meio": 5, "cima": 8}.get(posicao, 2)
    margem_v = round(altura * (0.16 if estilo == "reels" else 0.06)) if alin != 5 else 0
    cab = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {largura}
PlayResY: {altura}
WrapStyle: 0
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Leg,Arial,{tam},&H00FFFFFF,&H00FFFFFF,&H00000000,&H80000000,{negrito},0,0,0,100,100,0,0,1,{borda},{sombra},{alin},{round(largura * 0.06)},{round(largura * 0.06)},{margem_v},1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    linhas = []
    for a, b, texto, ws in blocos:
        if estilo == "reels" and len(ws) > 1:
            # um evento por palavra: o bloco todo na tela, a palavra que está sendo dita em destaque
            for i, w in enumerate(ws):
                ini = w[0] if i else a
                fim = ws[i + 1][0] if i + 1 < len(ws) else b
                if fim <= ini:
                    continue
                partes = [(f"{{\\c{destaque}}}" + _ass_txt(x[2].upper()) + "{\\c&H00FFFFFF&}") if j == i
                          else _ass_txt(x[2].upper()) for j, x in enumerate(ws)]
                linhas.append(f"Dialogue: 0,{_t_ass(ini)},{_t_ass(fim)},Leg,,0,0,0,,{' '.join(partes)}")
        else:
            t = _ass_txt(texto.upper() if estilo == "reels" else texto)
            linhas.append(f"Dialogue: 0,{_t_ass(a)},{_t_ass(b)},Leg,,0,0,0,,{t}")
    with open(caminho, "w", encoding="utf-8-sig") as f:
        f.write(cab + "\n".join(linhas) + "\n")


def _gravar_no_video(video, ass, saida, progresso, cancelado, rotulo):
    """Grava a legenda na imagem (o áudio fica igual)."""
    dur = _duracao(sondar(video)) or 0
    pasta = os.path.dirname(ass)
    # o filtro "ass" do ffmpeg tropeça em "C:\" no caminho: roda dentro da pasta e usa só o nome
    video, saida = os.path.abspath(video), os.path.abspath(saida)
    args = ["-i", video, "-vf", f"ass={os.path.basename(ass)}", "-c:v", "libx264", "-preset", "medium", "-crf", "19",
            "-pix_fmt", "yuv420p", "-c:a", "copy", "-movflags", "+faststart", saida]
    _rodar_ffmpeg(args, dur, progresso, cancelado, f"{rotulo}Gravando a legenda no vídeo…", cwd=pasta)


def legendar(arquivos, op, destino, progresso, cancelado):
    lista = [a for a in arquivos if tipo_de(a) in ("video", "audio")]
    if not lista:
        raise ErroLegenda("Escolha um vídeo (ou uma música/áudio).")
    qualidade = op.get("qualidade") or "bom"
    idioma = op.get("idioma") or "auto"
    estilo = op.get("estilo") or "reels"
    saida = op.get("saida") or "video"
    criados = []
    for n, a in enumerate(lista, 1):
        rot = f"[{n}/{len(lista)}] " if len(lista) > 1 else ""

        def prog(t, p=None, rot=rot):
            progresso(rot + t, p)
        falas, lingua = transcrever(a, qualidade, idioma, bool(op.get("traduzir")), prog, cancelado)
        if not falas:
            raise ErroLegenda(f"Não ouvi fala em “{os.path.basename(a)}”.")
        pasta = _pasta(destino, a)
        base = _base(a)
        classicos = _blocos_classicos(falas)
        if saida in ("srt", "os_dois") or tipo_de(a) == "audio":
            srt = nome_livre(pasta, f"{base} (legenda)", ".srt")
            escrever_srt(classicos, srt)
            criados.append(srt)
        if saida in ("video", "os_dois") and tipo_de(a) == "video":
            info = sondar(a)
            vs = [s for s in info.get("streams", []) if s.get("codec_type") == "video"]
            w, h = (int(vs[0].get("width") or 1920), int(vs[0].get("height") or 1080)) if vs else (1920, 1080)
            rot_ = (vs[0].get("tags") or {}).get("rotate") if vs else None
            if str(rot_) in ("90", "270", "-90"):
                w, h = h, w
            tmp = tempfile.mkdtemp(prefix="baixador_ass_")
            try:
                ass = os.path.join(tmp, "legenda.ass")
                blocos = _blocos_curtos(falas) if estilo == "reels" else classicos
                escrever_ass(blocos, ass, w, h, estilo, op.get("posicao") or "baixo", op.get("cor") or "#FFD60A")
                mp4 = nome_livre(pasta, f"{base} (legendado)", ".mp4")
                _gravar_no_video(a, ass, mp4, prog, cancelado, "")
                criados.append(mp4)
            finally:
                shutil.rmtree(tmp, ignore_errors=True)
    return criados

