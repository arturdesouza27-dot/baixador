"""
Baixador — "Formato do vídeo": deixa um vídeo em 9:16, 16:9, 1:1 ou 4:5.

Três jeitos:
  • centro   – corta o meio do vídeo (rápido, tudo pelo ffmpeg)
  • fundo    – não corta nada: o vídeo inteiro fica no meio e o resto é preenchido com
               uma cópia ampliada e desfocada dele mesmo
  • seguir   – a "câmera" acompanha o elemento principal: rostos primeiro (detector YuNet,
               do OpenCV); sem rosto, o que se mexe e o que mais chama a atenção na imagem
               (saliência espectral). A trajetória é suavizada para parecer um operador de
               câmera, e muda de lugar na hora em cada troca de cena.

O vídeo é lido e gravado pelo ffmpeg (por "canos"), então qualquer formato que ele abre serve.
"""
import os
import subprocess
import sys
import threading

import conversor
from conversor import ErroConversao, _bin, _duracao, _rodar_ffmpeg, sondar
from ferramentas_pdf import _base, _pasta, nome_livre

SEM_JANELA = conversor.SEM_JANELA

FORMATOS = {"9:16": (9, 16), "16:9": (16, 9), "1:1": (1, 1), "4:5": (4, 5)}
# tamanho "padrão das redes" de cada formato
TAMANHO_REDE = {"9:16": (1080, 1920), "16:9": (1920, 1080), "1:1": (1080, 1080), "4:5": (1080, 1350)}
LADO_ANALISE = 480          # o maior lado das imagens usadas para procurar o elemento principal
DETECTAR_POR_SEG = 6        # quantas vezes por segundo procura rostos / o elemento principal


class Cancelado(Exception):
    pass


def _par(n):
    return max(2, int(round(n / 2)) * 2)


def _fracao(txt):
    try:
        a, b = str(txt).split("/")
        return float(a) / float(b) if float(b) else 0.0
    except (ValueError, ZeroDivisionError):
        try:
            return float(txt)
        except (TypeError, ValueError):
            return 0.0


def info_video(caminho):
    info = sondar(caminho)
    v = next((s for s in info.get("streams") or [] if s.get("codec_type") == "video"
              and not (s.get("disposition") or {}).get("attached_pic")), None)
    if not v:
        raise ErroConversao(f"“{os.path.basename(caminho)}” não tem imagem de vídeo.")
    w, h = int(v.get("width") or 0), int(v.get("height") or 0)
    rot = 0
    for sd in v.get("side_data_list") or []:
        if "rotation" in sd:
            rot = int(float(sd["rotation"]))
    rot = rot or int(float((v.get("tags") or {}).get("rotate") or 0))
    if abs(rot) % 180 == 90:              # celular em pé: o ffmpeg já gira ao ler
        w, h = h, w
    fps = _fracao(v.get("avg_frame_rate")) or _fracao(v.get("r_frame_rate")) or 30.0
    fps = min(60.0, max(10.0, fps))
    audio = next((s for s in info.get("streams") or [] if s.get("codec_type") == "audio"), None)
    return {"w": w, "h": h, "fps": round(fps, 3), "dur": _duracao(info), "audio": audio}


def tamanho_recorte(w, h, formato, zoom=1.0):
    """Tamanho do pedaço cortado. zoom > 1 corta um pedaço menor (aproxima)."""
    rw, rh = FORMATOS[formato]
    w2, h2 = w - w % 2, h - h % 2
    if w / h > rw / rh:                    # sobra dos lados: corta na largura
        cw, ch = min(w2, _par(h * rw / rh)), h2
    else:
        cw, ch = w2, min(h2, _par(w * rh / rw))
    zoom = min(4.0, max(1.0, float(zoom or 1)))
    if zoom > 1.001:
        cw, ch = max(16, _par(cw / zoom)), max(16, _par(ch / zoom))
    return cw, ch


def _num(v, padrao, lo, hi):
    try:
        return min(hi, max(lo, float(v)))
    except (TypeError, ValueError):
        return padrao


def ajustes_limpos(aj):
    """Ajustes vindos da tela: o que seguir, zoom, posição fixa e a caixa desenhada na prévia."""
    aj = aj or {}
    r = {"seguir_o": aj.get("seguir_o") if aj.get("seguir_o") in ("auto", "rosto", "movimento", "escolher") else "auto",
         "zoom": _num(aj.get("zoom"), 1.0, 1.0, 4.0),
         "pos": (_num((aj.get("pos") or [0.5, 0.5])[0], 0.5, 0, 1), _num((aj.get("pos") or [0.5, 0.5])[1], 0.5, 0, 1)),
         "caixa": None, "t": _num(aj.get("t"), 0.0, 0, 1e7)}
    c = aj.get("caixa")
    if isinstance(c, (list, tuple)) and len(c) == 4:
        x0, y0, x1, y1 = (_num(v, 0, 0, 1) for v in c)
        if x1 - x0 > 0.01 and y1 - y0 > 0.01:
            r["caixa"] = (x0, y0, x1, y1)
    if r["seguir_o"] == "escolher" and not r["caixa"]:
        r["seguir_o"] = "auto"
    return r


# ======================================================================= análise
class _Detector:
    """Rostos pelo YuNet (modelo pequeno que vem junto); se faltar, pelo Haar do OpenCV."""

    def __init__(self, cv2, w, h):
        self.cv2, self.yunet, self.haar = cv2, None, None
        try:
            cv2.utils.logging.setLogLevel(cv2.utils.logging.LOG_LEVEL_ERROR)
        except Exception:  # noqa: BLE001
            pass
        modelo = _achar_modelo("rosto_yunet.onnx")
        if modelo and hasattr(cv2, "FaceDetectorYN"):
            try:
                self.yunet = cv2.FaceDetectorYN.create(modelo, "", (w, h), 0.62, 0.3, 5000)
            except Exception:  # noqa: BLE001
                self.yunet = None
        if self.yunet is None:
            xml = os.path.join(getattr(getattr(cv2, "data", None), "haarcascades", "") or "",
                               "haarcascade_frontalface_default.xml")
            if os.path.exists(xml):
                self.haar = cv2.CascadeClassifier(xml)

    def rostos(self, img, cinza):
        """Lista de (x, y, w, h, confiança)."""
        if self.yunet is not None:
            _, r = self.yunet.detect(img)
            return [] if r is None else [(float(a[0]), float(a[1]), float(a[2]), float(a[3]), float(a[14])) for a in r]
        if self.haar is not None:
            r = self.haar.detectMultiScale(cinza, 1.15, 6, minSize=(max(14, img.shape[0] // 18),) * 2)
            return [(float(x), float(y), float(w), float(h), 0.8) for x, y, w, h in r]
        return []


def _achar_modelo(nome):
    pastas = []
    if getattr(sys, "frozen", False):
        pastas += [getattr(sys, "_MEIPASS", ""), os.path.dirname(sys.executable)]
    pastas.append(os.path.dirname(os.path.abspath(__file__)))
    for p in pastas:
        c = os.path.join(p, "modelos", nome)
        if os.path.exists(c):
            return c
    return None


def _saliencia(np, cv2, cinza):
    """Mapa do que mais chama a atenção (Spectral Residual, Hou & Zhang 2007)."""
    g = cv2.resize(cinza, (64, 64), interpolation=cv2.INTER_AREA).astype(np.float32)
    f = np.fft.fft2(g)
    log_amp = np.log(np.abs(f) + 1e-6)
    resto = log_amp - cv2.blur(log_amp, (3, 3))
    s = np.abs(np.fft.ifft2(np.exp(resto + 1j * np.angle(f)))) ** 2
    s = cv2.GaussianBlur(s.astype(np.float32), (9, 9), 2.5)
    s = cv2.resize(s, (cinza.shape[1], cinza.shape[0]))
    return s / (s.max() + 1e-9)


def _centro_de_massa(np, mapa):
    m = mapa ** 2
    tot = m.sum()
    if tot <= 1e-9:
        return None
    ys, xs = np.indices(m.shape)
    return float((xs * m).sum() / tot), float((ys * m).sum() / tot)


def _ler_canos(proc, tamanho, cancelado):
    while True:
        if cancelado():
            raise Cancelado()
        dados = proc.stdout.read(tamanho)
        if not dados or len(dados) < tamanho:
            return
        yield dados


def analisar(caminho, vid, formato, progresso, cancelado, peso=40.0, aj=None):
    """Devolve, para cada quadro, o centro (x, y) do recorte em pixels do vídeo original."""
    import cv2
    import numpy as np
    aj = ajustes_limpos(aj)
    W, H, fps = vid["w"], vid["h"], vid["fps"]
    esc = LADO_ANALISE / max(W, H)
    aw, ah = _par(W * esc), _par(H * esc)
    cw, ch = tamanho_recorte(W, H, formato, aj["zoom"])
    if aj["seguir_o"] == "escolher":
        return _analisar_escolhido(np, cv2, caminho, vid, aj, esc, aw, ah, cw, ch, progresso, cancelado, peso)
    ffmpeg = _bin("ffmpeg")
    cmd = [ffmpeg, "-hide_banner", "-nostdin", "-loglevel", "error", "-i", caminho, "-an", "-sn",
           "-vf", f"fps={fps},scale={aw}:{ah}", "-f", "rawvideo", "-pix_fmt", "bgr24", "-"]
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, creationflags=SEM_JANELA,
                         bufsize=aw * ah * 3 * 4)
    det = _Detector(cv2, aw, ah)
    passo = max(1, int(round(fps / DETECTAR_POR_SEG)))
    total = max(1, int(vid["dur"] * fps))
    alvos, cortes = [], [0]          # alvos: (índice do quadro, x, y, confiança) em pixels da análise
    hist_ant, cinza_ant, ultimo = None, None, None
    i = 0
    try:
        for dados in _ler_canos(p, aw * ah * 3, cancelado):
            img = np.frombuffer(dados, np.uint8).reshape(ah, aw, 3)
            pequeno = cv2.resize(img, (64, 36), interpolation=cv2.INTER_AREA)
            hsv = cv2.cvtColor(pequeno, cv2.COLOR_BGR2HSV)
            hist = cv2.calcHist([hsv], [0, 1], None, [16, 8], [0, 180, 0, 256])
            cv2.normalize(hist, hist)
            corte = hist_ant is not None and cv2.compareHist(hist_ant, hist, cv2.HISTCMP_CORREL) < 0.45
            hist_ant = hist
            if corte:
                cortes.append(i)
                cinza_ant, ultimo = None, None
            if corte or i % passo == 0:
                cinza = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
                alvo = _alvo(np, cv2, det, img, cinza, cinza_ant, ultimo, cw * esc, ch * esc, aj["seguir_o"])
                if alvo:
                    alvos.append((i, *alvo))
                    ultimo = alvo
                cinza_ant = cinza
            i += 1
            if i % 15 == 0:
                pct = min(99.0, i * 100 / total)
                progresso(f"Procurando o elemento principal… {pct:.0f}%", pct * peso / 100)
    finally:
        if p.poll() is None:
            p.kill()
        p.wait()
    if i == 0:
        raise ErroConversao("Não consegui ler as imagens do vídeo.")
    return _trajetoria(np, alvos, cortes, i, esc, W, H, cw, ch, fps)


_cache_traj = {}


def trajetoria(caminho, vid, formato, progresso, cancelado, peso=40.0, aj=None):
    """analisar() com memória: a prévia e o "Mudar formato" usam a mesma análise."""
    a = ajustes_limpos(aj)
    try:
        st = os.stat(caminho)
        chave = (os.path.abspath(caminho), st.st_mtime, st.st_size, formato, a["seguir_o"], round(a["zoom"], 2),
                 tuple(round(v, 3) for v in a["caixa"]) if a["caixa"] and a["seguir_o"] == "escolher" else None,
                 round(a["t"], 2) if a["seguir_o"] == "escolher" else None)
    except OSError:
        chave = None
    if chave and chave in _cache_traj:
        return _cache_traj[chave]
    r = analisar(caminho, vid, formato, progresso, cancelado, peso, aj)
    if chave:
        if len(_cache_traj) > 8:
            _cache_traj.pop(next(iter(_cache_traj)))
        _cache_traj[chave] = r
    return r


def _alvo(np, cv2, det, img, cinza, cinza_ant, ultimo, cw, ch, seguir_o="auto"):
    ah, aw = cinza.shape
    min_lado = min(aw, ah) * 0.035
    rostos = [] if seguir_o == "movimento" else [r for r in det.rostos(img, cinza) if r[2] >= min_lado and r[4] >= 0.6]
    if rostos:
        def nota(r):
            area = r[2] * r[3] * r[4]
            if ultimo:                      # prefere quem já estava sendo seguido
                d = abs(r[0] + r[2] / 2 - ultimo[0]) / aw
                area *= 1.6 - min(0.6, d * 2)
            return area
        rostos.sort(key=nota, reverse=True)
        principal = rostos[0]
        grupo = [principal]
        # junta outros rostos grandes se couberem todos no recorte (ex.: duas pessoas conversando)
        for r in rostos[1:]:
            if r[2] * r[3] < principal[2] * principal[3] * 0.35:
                continue
            x0 = min(g[0] for g in grupo + [r])
            x1 = max(g[0] + g[2] for g in grupo + [r])
            if x1 - x0 < cw * 0.85:
                grupo.append(r)
        x0 = min(g[0] for g in grupo)
        x1 = max(g[0] + g[2] for g in grupo)
        y0 = min(g[1] for g in grupo)
        y1 = max(g[1] + g[3] for g in grupo)
        # o rosto fica um pouco acima do meio (como um fotógrafo enquadraria)
        return ((x0 + x1) / 2, (y0 + y1) / 2 + ch * 0.12, 1.0)
    if seguir_o == "rosto":
        return None                         # só rostos: sem rosto, a câmera fica onde estava
    sal = _saliencia(np, cv2, cinza)
    # leve preferência pelo centro: o elemento principal raramente está colado na borda
    ys, xs = np.indices(sal.shape)
    centro = np.exp(-(((xs - aw / 2) / (aw * 0.55)) ** 2 + ((ys - ah / 2) / (ah * 0.55)) ** 2))
    mapa = sal * (0.55 + 0.45 * centro)
    conf = 0.35
    if cinza_ant is not None:
        mov = cv2.GaussianBlur(cv2.absdiff(cinza, cinza_ant), (0, 0), 3).astype(np.float32)
        ativo = (mov > 12).mean()
        if 0.003 < ativo < 0.35:            # algo se mexe (e não é a câmera toda andando)
            mov /= mov.max() + 1e-9
            mapa = (0.15 * mapa + 0.85 * mov) if seguir_o == "movimento" else (0.4 * mapa + 0.6 * mov)
            conf = 0.6
    c = _centro_de_massa(np, mapa)
    return (c[0], c[1], conf) if c else None


def _analisar_escolhido(np, cv2, caminho, vid, aj, esc, aw, ah, cw, ch, progresso, cancelado, peso):
    """Segue o que a pessoa marcou na prévia (uma caixa num momento do vídeo).
    Antes desse momento a câmera fica parada no lugar marcado; depois, um rastreador (MIL, do
    OpenCV) acompanha. Se ele se perde (troca de cena, algo passa na frente), procura de novo pela
    aparência guardada e, enquanto não acha, a câmera espera parada."""
    W, H, fps = vid["w"], vid["h"], vid["fps"]
    x0, y0, x1, y1 = aj["caixa"]
    caixa = [x0 * aw, y0 * ah, max(8.0, (x1 - x0) * aw), max(8.0, (y1 - y0) * ah)]
    q_ini = int(aj["t"] * fps)
    ffmpeg = _bin("ffmpeg")
    cmd = [ffmpeg, "-hide_banner", "-nostdin", "-loglevel", "error", "-i", caminho, "-an", "-sn",
           "-vf", f"fps={fps},scale={aw}:{ah}", "-f", "rawvideo", "-pix_fmt", "bgr24", "-"]
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, creationflags=SEM_JANELA,
                         bufsize=aw * ah * 3 * 4)
    total = max(1, int(vid["dur"] * fps))
    passo = max(1, int(round(fps / 15)))       # ~15 vezes por segundo basta
    alvos = []
    rastreador, modelo, perdido = None, None, 0
    i = 0

    def centro(b):
        return b[0] + b[2] / 2, b[1] + b[3] / 2

    def procurar(img):
        """Acha o modelo guardado na imagem (correlação). Devolve a caixa ou None."""
        if modelo is None:
            return None
        mh, mw = modelo.shape[:2]
        if mh >= ah or mw >= aw:
            return None
        r = cv2.matchTemplate(img, modelo, cv2.TM_CCOEFF_NORMED)
        _, val, _, pos = cv2.minMaxLoc(r)
        return [float(pos[0]), float(pos[1]), float(mw), float(mh)] if val > 0.55 else None

    def novo(img, b):
        t = cv2.TrackerMIL_create()
        t.init(img, tuple(int(round(v)) for v in b))
        return t
    try:
        for dados in _ler_canos(p, aw * ah * 3, cancelado):
            if i < q_ini:
                i += 1
                if i % 30 == 0:
                    progresso("Indo até o ponto marcado…", min(99.0, i * 100 / total) * peso / 100)
                continue
            if (i - q_ini) % passo:
                i += 1
                continue
            img = np.frombuffer(dados, np.uint8).reshape(ah, aw, 3).copy()
            if rastreador is None and modelo is None:          # primeiro quadro: o que foi marcado
                bx = [int(round(v)) for v in caixa]
                bx[2] = min(bx[2], aw - bx[0])
                bx[3] = min(bx[3], ah - bx[1])
                modelo = img[bx[1]:bx[1] + bx[3], bx[0]:bx[0] + bx[2]].copy()
                rastreador = novo(img, bx)
                alvos.append((i, *centro(bx), 1.0))
            else:
                ok, b = rastreador.update(img) if rastreador is not None else (False, None)
                if ok and b[2] > 2 and b[3] > 2:
                    # confere de vez em quando se ainda é a mesma coisa
                    if (i - q_ini) % int(fps) < passo and modelo is not None:
                        x, y, w, h = (int(round(v)) for v in b)
                        pedaco = img[max(0, y):y + h, max(0, x):x + w]
                        if pedaco.shape[0] > 4 and pedaco.shape[1] > 4:
                            pedaco = cv2.resize(pedaco, (modelo.shape[1], modelo.shape[0]))
                            sim = float(cv2.matchTemplate(pedaco, modelo, cv2.TM_CCOEFF_NORMED)[0][0])
                            if sim < 0.15:
                                ok = False
                if ok:
                    alvos.append((i, *centro(b), 1.0))
                    perdido = 0
                else:
                    perdido += 1
                    achado = procurar(img) if perdido % 3 == 1 else None
                    if achado:
                        rastreador = novo(img, achado)
                        alvos.append((i, *centro(achado), 1.0))
                        perdido = 0
                    else:
                        rastreador = None
            i += 1
            if i % 15 == 0:
                pct = min(99.0, i * 100 / total)
                progresso(f"Seguindo o que você marcou… {pct:.0f}%", pct * peso / 100)
    finally:
        if p.poll() is None:
            p.kill()
        p.wait()
    if i == 0:
        raise ErroConversao("Não consegui ler as imagens do vídeo.")
    cx0, cy0 = centro(caixa)
    if q_ini > 0:                       # antes do ponto marcado: parado no lugar marcado
        alvos = [(0, cx0, cy0, 1.0), (max(0, q_ini - 1), cx0, cy0, 1.0)] + alvos
    return _trajetoria(np, alvos, [0], i, esc, W, H, cw, ch, fps, parar=False)


def _suavizar(np, v, janela):
    if len(v) < 3 or janela < 2:
        return v
    k = np.exp(-0.5 * (np.arange(-3 * janela, 3 * janela + 1) / janela) ** 2)
    k /= k.sum()
    pad = np.pad(v, (len(k) // 2,), mode="edge")
    return np.convolve(pad, k, mode="valid")[: len(v)]


def _mediana(np, v, n=5):
    if len(v) < n:
        return v
    pad = np.pad(v, (n // 2,), mode="edge")
    return np.array([np.median(pad[i:i + n]) for i in range(len(v))])


def _trajetoria(np, alvos, cortes, nquadros, esc, W, H, cw, ch, fps, parar=True):
    cx = np.full(nquadros, W / 2.0)
    cy = np.full(nquadros, H / 2.0)
    limites = cortes + [nquadros]
    a = np.array(alvos, dtype=float) if alvos else np.zeros((0, 4))
    for s in range(len(limites) - 1):
        ini, fim = limites[s], limites[s + 1]
        sel = a[(a[:, 0] >= ini) & (a[:, 0] < fim)] if len(a) else a
        if not len(sel):
            continue                       # cena sem nada: fica no centro
        q = sel[:, 0]
        for eixo, saida, total, rec in ((1, cx, W, cw), (2, cy, H, ch)):
            if rec >= total - 1:
                continue
            v = _mediana(np, sel[:, eixo] / esc)
            meio = rec / 2
            v = np.clip(v, meio, total - meio)
            # se o elemento quase não sai do lugar, a câmera fica parada (fica mais bonito)
            if parar and np.percentile(v, 95) - np.percentile(v, 5) < total * 0.07:
                saida[ini:fim] = float(np.median(v))
                continue
            quadros = np.arange(ini, fim)
            linha = np.interp(quadros, q, v)
            linha = _suavizar(np, linha, max(2, int(fps * 0.45)))
            linha = _suavizar(np, linha, max(2, int(fps * 0.25)))
            saida[ini:fim] = np.clip(linha, meio, total - meio)
    return cx, cy


# ======================================================================= gravar
def _args_audio(vid):
    a = vid.get("audio")
    if not a:
        return []
    if a.get("codec_name") == "aac":
        return ["-c:a", "copy"]
    return ["-c:a", "aac", "-b:a", "192k"]


def _gravar_seguindo(caminho, saida, vid, formato, tam_saida, cx, cy, progresso, cancelado, base_pct=40.0, zoom=1.0):
    import numpy as np
    W, H, fps = vid["w"], vid["h"], vid["fps"]
    cw, ch = tamanho_recorte(W, H, formato, zoom)
    ow, oh = tam_saida
    ffmpeg = _bin("ffmpeg")
    ler = subprocess.Popen([ffmpeg, "-hide_banner", "-nostdin", "-loglevel", "error", "-i", caminho, "-an", "-sn",
                            "-vf", f"fps={fps}", "-f", "rawvideo", "-pix_fmt", "bgr24", "-"],
                           stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, creationflags=SEM_JANELA,
                           bufsize=W * H * 3 * 2)
    cmd = [ffmpeg, "-hide_banner", "-nostdin", "-y", "-loglevel", "error",
           "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{cw}x{ch}", "-framerate", str(fps), "-i", "-",
           "-i", caminho, "-map", "0:v:0", "-map", "1:a:0?",
           "-vf", f"scale={ow}:{oh}:flags=lanczos,setsar=1,format=yuv420p",
           "-c:v", "libx264", "-preset", "medium", "-crf", "19", *_args_audio(vid),
           "-shortest", "-movflags", "+faststart", saida]
    gravar = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                              creationflags=SEM_JANELA)
    erros = []
    threading.Thread(target=lambda: erros.append(gravar.stderr.read().decode("utf-8", "replace")), daemon=True).start()
    n = len(cx)
    i = 0
    try:
        for dados in _ler_canos(ler, W * H * 3, cancelado):
            img = np.frombuffer(dados, np.uint8).reshape(H, W, 3)
            k = min(i, n - 1)
            x0 = int(round(cx[k] - cw / 2))
            y0 = int(round(cy[k] - ch / 2))
            x0 = max(0, min(W - cw, x0))
            y0 = max(0, min(H - ch, y0))
            try:
                gravar.stdin.write(np.ascontiguousarray(img[y0:y0 + ch, x0:x0 + cw]).tobytes())
            except (BrokenPipeError, OSError):
                break
            i += 1
            if i % 10 == 0:
                pct = min(99.0, i * 100 / max(1, n))
                progresso(f"Montando o vídeo… {pct:.0f}%", base_pct + pct * (100 - base_pct) / 100)
    except Cancelado:
        for pr in (ler, gravar):
            if pr.poll() is None:
                pr.kill()
        gravar.wait()
        try:
            os.remove(saida)
        except OSError:
            pass
        raise
    finally:
        if ler.poll() is None:
            ler.kill()
        ler.wait()
    try:
        gravar.stdin.close()
    except OSError:
        pass
    gravar.wait()
    if gravar.returncode != 0 or i == 0:
        try:
            os.remove(saida)
        except OSError:
            pass
        msg = (erros[0] if erros else "").strip().splitlines()
        raise ErroConversao("O ffmpeg não conseguiu montar o vídeo: " + (msg[-1] if msg else "erro desconhecido"))


def reenquadrar_um(caminho, formato, modo, tamanho, destino, progresso, cancelado, rotulo="", aj=None):
    if formato not in FORMATOS:
        formato = "9:16"
    aj = ajustes_limpos(aj)
    vid = info_video(caminho)
    W, H = vid["w"], vid["h"]
    if not W or not H:
        raise ErroConversao(f"Não consegui ler as medidas de “{os.path.basename(caminho)}”.")
    cw, ch = tamanho_recorte(W, H, formato, aj["zoom"])
    if tamanho == "original" and modo != "fundo":
        ow, oh = tamanho_recorte(W, H, formato)
    else:
        ow, oh = TAMANHO_REDE[formato]
    nome = formato.replace(":", "x")
    saida = nome_livre(_pasta(destino, caminho), f"{_base(caminho)} ({nome})", ".mp4")
    rot = (rotulo + " ") if rotulo else ""

    if abs(W / H - FORMATOS[formato][0] / FORMATOS[formato][1]) < 0.01 and aj["zoom"] <= 1.001:
        modo = "centro"                    # já está no formato: só ajusta o tamanho
    if modo == "fundo":
        filtro = (f"[0:v]split=2[a][b];"
                  f"[a]scale={ow}:{oh}:force_original_aspect_ratio=increase,crop={ow}:{oh},"
                  f"boxblur=luma_radius=min(h\\,w)/18:luma_power=2,eq=brightness=-0.06[fundo];"
                  f"[b]scale={ow}:{oh}:force_original_aspect_ratio=decrease:flags=lanczos,"
                  f"scale=trunc(iw/2)*2:trunc(ih/2)*2[frente];"
                  f"[fundo][frente]overlay=(W-w)/2:(H-h)/2,setsar=1,format=yuv420p[v]")
        args = ["-i", caminho, "-filter_complex", filtro, "-map", "[v]", "-map", "0:a:0?",
                "-c:v", "libx264", "-preset", "medium", "-crf", "19", *_args_audio(vid),
                "-movflags", "+faststart", saida]
        _rodar_ffmpeg(args, vid["dur"], progresso, cancelado, f"{rot}Montando o vídeo…")
        return saida
    if modo == "centro":
        px, py = aj["pos"]                 # onde a pessoa pôs o recorte (centro, de 0 a 1)
        x0 = int(min(max(0, px * W - cw / 2), W - cw)) // 2 * 2
        y0 = int(min(max(0, py * H - ch / 2), H - ch)) // 2 * 2
        filtro = (f"crop={cw}:{ch}:{x0}:{y0},scale={ow}:{oh}:flags=lanczos,"
                  "setsar=1,format=yuv420p")
        args = ["-i", caminho, "-map", "0:v:0", "-map", "0:a:0?", "-vf", filtro,
                "-c:v", "libx264", "-preset", "medium", "-crf", "19", *_args_audio(vid),
                "-movflags", "+faststart", saida]
        _rodar_ffmpeg(args, vid["dur"], progresso, cancelado, f"{rot}Cortando…")
        return saida

    try:
        import importlib
        importlib.import_module("cv2")
        importlib.import_module("numpy")
    except ImportError as e:
        raise ErroConversao("Falta o componente de visão (OpenCV). Rode o GERAR_EXE.bat de novo.") from e
    try:
        cx, cy = trajetoria(caminho, vid, formato, lambda t, p: progresso(rot + t, p), cancelado, aj=aj)
        _gravar_seguindo(caminho, saida, vid, formato, (ow, oh), cx, cy,
                         lambda t, p: progresso(rot + t, p), cancelado, zoom=aj["zoom"])
    except Cancelado:
        raise ErroConversao("Cancelado.") from None
    return saida


def reenquadrar(arquivos, op, destino, progresso, cancelado):
    formato = op.get("formato") or "9:16"
    modo = op.get("modo") or "seguir"
    tamanho = op.get("tamanho") or "rede"
    por_arquivo = op.get("ajustes") or {}
    criados = []
    for n, a in enumerate(arquivos, 1):
        rotulo = f"[{n}/{len(arquivos)}]" if len(arquivos) > 1 else ""
        aj = {"seguir_o": op.get("seguir_o"), "zoom": (op.get("zoom") or 100) / 100, **(por_arquivo.get(a) or {})}
        criados.append(reenquadrar_um(a, formato, modo, tamanho, destino, progresso, cancelado, rotulo, aj))
    return criados
