"""Sincronizar clipe com a música (0.55).

Junta o clipe oficial (vídeo) com o áudio da música e tira do vídeo o que não faz parte dela
(introdução falada, cenas no meio, créditos). O vídeo final começa e termina com a música e a
boca do cantor bate com o áudio.

Como funciona:
1. Os dois áudios são extraídos em mono, 8000 Hz (PCM 16 bits) e lidos com numpy.
2. Correlação cruzada por FFT (só numpy) acha onde a música começa dentro do clipe.
3. Janelas de 10 s da música, a cada 15 s, são procuradas no clipe perto da posição prevista
   (±8 s). Se o deslocamento é sempre o mesmo, é um corte só; se muda no meio, o vídeo é
   dividido em trechos e só as partes que estão na música entram (trim + concat).
4. Se o clipe acaba antes da música: final em silêncio/fade -> o áudio é cortado ali; senão o
   último quadro fica parado até a música acabar.
5. O vídeo é recodificado (o corte precisa cair no quadro exato), com o encoder da placa de
   vídeo quando houver (NVIDIA, AMD, Intel) ou x264.
6. No fim, o resultado é conferido: o erro de sincronia precisa ficar abaixo de 1 quadro.
"""
import os
import subprocess
import tempfile
import threading
import unicodedata

import numpy as np

from conversor import SEM_JANELA, _bin, sondar, tipo_de
from ferramentas_pdf import _pasta, nome_livre

SR = 8000                    # amostras por segundo na análise
JANELA = 10.0                # segundos de música em cada conferência
PASSO = 15.0                 # distância entre as janelas conferidas
BUSCA = 8.0                  # procura cada janela até 8 s antes/depois do previsto
TOLERANCIA = 0.020           # deslocamentos que diferem menos de 20 ms são o mesmo
NOTA_MINIMA = 0.25           # correlação normalizada mínima para confiar num trecho
NOTA_GLOBAL = 0.15           # ... e para a busca inicial
SILENCIO_DB = -60.0          # final da música abaixo disso é silêncio/fade
ERRO_MAX = 0.040             # 1 quadro a 25 fps


class ErroSinc(Exception):
    pass


def _nada(*_a, **_k):
    return False


# ------------------------------------------------------------------ caminhos e ffmpeg
def caminho_ok(c):
    """Caminho absoluto, com os acentos na forma que o Windows guarda (NFC) quando ela existe.
    Os argumentos vão sempre numa lista, sem shell, para os acentos não se perderem."""
    c = os.path.abspath(str(c or ""))
    nfc = unicodedata.normalize("NFC", c)
    if nfc != c and os.path.exists(nfc):
        return nfc
    if os.path.exists(c):
        return c
    nfd = unicodedata.normalize("NFD", c)
    return nfd if os.path.exists(nfd) else nfc


def _ffmpeg():
    f = _bin("ffmpeg")
    if not f:
        raise ErroSinc("ffmpeg não encontrado.")
    return f


class _Processo:
    """Roda o ffmpeg; `cancelado()` mata o processo na hora."""

    def __init__(self, cmd, cancelado, saida_binaria=False):
        self.cmd, self.cancelado, self.binaria = cmd, cancelado, saida_binaria

    def rodar(self, ao_ler_linha=None):
        p = subprocess.Popen(self.cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL,
                             creationflags=SEM_JANELA)
        erros, dados = [], []
        threading.Thread(target=lambda: erros.append(p.stderr.read()), daemon=True).start()
        try:
            if self.binaria:
                while True:
                    if self.cancelado():
                        raise ErroSinc("Cancelado.")
                    bloco = p.stdout.read(1 << 16)
                    if not bloco:
                        break
                    dados.append(bloco)
            else:
                for linha in p.stdout:
                    if self.cancelado():
                        raise ErroSinc("Cancelado.")
                    if ao_ler_linha:
                        ao_ler_linha(linha)
        except ErroSinc:
            p.kill()
            p.wait()
            raise
        p.wait()
        if p.returncode != 0:
            msg = (erros[0] if erros else b"").decode("utf-8", "replace").strip().splitlines()
            raise ErroSinc("O ffmpeg falhou: " + (msg[-1] if msg else "erro desconhecido"))
        return b"".join(dados)


def ler_audio(caminho, cancelado=_nada, inicio=None, duracao=None):
    """Áudio em mono, 8000 Hz, float32 entre -1 e 1."""
    cmd = [_ffmpeg(), "-hide_banner", "-nostdin", "-loglevel", "error"]
    if inicio:
        cmd += ["-ss", f"{inicio:.3f}"]
    cmd += ["-i", caminho_ok(caminho)]
    if duracao:
        cmd += ["-t", f"{duracao:.3f}"]
    cmd += ["-vn", "-ac", "1", "-ar", str(SR), "-f", "s16le", "pipe:1"]
    bruto = _Processo(cmd, cancelado, saida_binaria=True).rodar()
    if len(bruto) < SR * 2:
        raise ErroSinc(f"Não consegui ler o som de “{os.path.basename(caminho)}” (sem áudio?).")
    return np.frombuffer(bruto[: len(bruto) // 2 * 2], dtype="<i2").astype(np.float32) / 32768.0


# ------------------------------------------------------------------ correlação (só numpy)
def _prox_pot2(n):
    return 1 << (int(n) - 1).bit_length()


def correlacao(a, b):
    """r[k] = soma a[k+i]*b[i] para k em [-(len(b)-1), len(a)-1]. Devolve (r, menor_k)."""
    n = _prox_pot2(len(a) + len(b))
    r = np.fft.irfft(np.fft.rfft(a, n) * np.conj(np.fft.rfft(b, n)), n)
    # k >= 0 no começo, k < 0 no fim (volta circular)
    r = np.concatenate([r[n - (len(b) - 1):], r[: len(a)]]) if len(b) > 1 else r[: len(a)]
    return r, -(len(b) - 1)


def _nota(a, b, k):
    """Correlação normalizada de b com a deslocado k amostras (só a parte que se sobrepõe)."""
    i0, j0 = max(0, k), max(0, -k)
    n = min(len(a) - i0, len(b) - j0)
    if n < SR // 8:
        return 0.0
    x, y = a[i0:i0 + n], b[j0:j0 + n]
    x = x - x.mean()
    y = y - y.mean()
    d = float(np.sqrt((x * x).sum() * (y * y).sum()))
    return float((x * y).sum() / d) if d > 0 else 0.0


def achar_inicio(clipe, musica):
    """Onde a música começa no clipe, em amostras (pode ser negativo), e a nota."""
    a = clipe - clipe.mean()
    b = musica - musica.mean()
    r, k0 = correlacao(a, b)
    melhor = int(np.argmax(r)) + k0
    return melhor, _nota(clipe, musica, melhor)


def _energia_acumulada(x):
    return np.concatenate([[0.0], np.cumsum(x.astype(np.float64) ** 2)])


def achar_janela(clipe, musica, t_musica, previsto, cum=None):
    """Procura JANELA s da música (começando em t_musica) no clipe, perto do deslocamento previsto.
    Devolve (deslocamento em s, nota) ou None se a janela da música for silêncio."""
    i = int(t_musica * SR)
    w = musica[i:i + int(JANELA * SR)]
    if len(w) < SR * 2 or float(np.sqrt(np.mean(w * w))) < 1e-3:
        return None
    w = w - w.mean()
    centro = int((t_musica + previsto) * SR)
    ini = max(0, centro - int(BUSCA * SR))
    fim = min(len(clipe), centro + int(BUSCA * SR) + len(w))
    trecho = clipe[ini:fim]
    if len(trecho) < len(w):
        return None
    r, k0 = correlacao(trecho, w)
    validos = r[-k0:-k0 + len(trecho) - len(w) + 1]          # só os deslocamentos com a janela inteira dentro
    if cum is None:
        cum = _energia_acumulada(clipe)
    e = cum[ini + len(w):ini + len(trecho) + 1] - cum[ini:ini + len(trecho) - len(w) + 1]
    norma = np.sqrt(np.maximum(e, 1e-12) * float((w * w).sum()))
    notas = validos / norma
    k = int(np.argmax(notas))
    return (ini + k) / SR - t_musica, float(notas[k])


def _pontuar(clipe, musica, centro, desloc, dur=0.5):
    """Semelhança de um pedaço curto da música (centrado em `centro`) com o clipe, num deslocamento."""
    i = int((centro - dur / 2) * SR)
    j = i + int(desloc * SR)
    n = int(dur * SR)
    if i < 0 or j < 0 or i + n > len(musica) or j + n > len(clipe):
        return -1.0
    return _nota(clipe[j:j + n], musica[i:i + n], 0)


def _ponto_de_troca(clipe, musica, t_a, t_b, d_a, d_b):
    """Entre t_a e t_b (tempo da música), onde o deslocamento passa de d_a para d_b: o ponto que
    melhor separa "antes vale d_a" de "depois vale d_b" (pedaços de 0,5 s, a cada 20 ms)."""
    ts = np.arange(t_a, t_b, 0.02)
    if not len(ts):
        return round(t_b, 3)
    dif = np.array([_pontuar(clipe, musica, t, d_a) - _pontuar(clipe, musica, t, d_b) for t in ts])
    # escolhe o corte que maximiza (soma antes) - (soma depois)
    acum = np.concatenate([[0.0], np.cumsum(dif)])
    total = acum[-1]
    melhor = int(np.argmax(acum - (total - acum)))
    return round(float(t_a + melhor * 0.02), 3)


def mapear(clipe, musica, progresso=lambda *a: None, cancelado=_nada):
    """Trechos [(inicio_musica, fim_musica, deslocamento)], deslocamento inicial e notas."""
    progresso("Analisando: procurando onde a música começa no clipe…", 8)
    k, nota = achar_inicio(clipe, musica)
    if nota < NOTA_GLOBAL:
        raise ErroSinc("Não achei esta música dentro do clipe (o som é muito diferente). Confira se são a mesma "
                       "música e a mesma versão.")
    desloc = k / SR
    dur_m = len(musica) / SR
    dur_clipe = len(clipe) / SR
    cum = _energia_acumulada(clipe)
    janelas = []                                    # (t_musica, deslocamento, nota)
    t, total = 0.0, max(1.0, dur_m - JANELA)
    while t + JANELA <= dur_m + 0.01:
        if cancelado():
            raise ErroSinc("Cancelado.")
        progresso(f"Analisando: conferindo {int(t // 60)}:{int(t % 60):02d} da música…", 10 + 25 * t / total)
        previsto = janelas[-1][1] if janelas else desloc
        # janela que, no lugar previsto, já passa do começo ou do fim do clipe: não dá para conferir
        fora = t + previsto < 0 or t + previsto + JANELA > dur_clipe
        achado = None if fora else achar_janela(clipe, musica, t, previsto, cum)
        if achado:
            d, n = achado
            if True:
                if n < NOTA_MINIMA:
                    raise ErroSinc(f"Não consegui achar com certeza o trecho da música em {int(t // 60)}:{int(t % 60):02d} "
                                   f"dentro do clipe (semelhança {n:.0%}). Pode ser outra versão da música; o app não "
                                   "vai chutar.")
                janelas.append((t, d, n))
        t += PASSO
    if not janelas:
        janelas = [(0.0, desloc, nota)]
    # agrupa janelas seguidas com o mesmo deslocamento
    grupos = [[janelas[0]]]
    for j in janelas[1:]:
        if abs(j[1] - grupos[-1][-1][1]) < TOLERANCIA:
            grupos[-1].append(j)
        else:
            grupos.append([j])
    trechos = []
    inicio = 0.0
    for g, prox in zip(grupos, grupos[1:] + [None]):
        d = float(np.median([x[1] for x in g]))
        if prox is None:
            trechos.append([inicio, dur_m, d])
            break
        d2 = float(np.median([x[1] for x in prox]))
        troca = _ponto_de_troca(clipe, musica, g[-1][0], prox[0][0] + JANELA, d, d2)
        trechos.append([inicio, troca, d])
        inicio = troca
    # um corte só: usa o deslocamento exato da busca inicial se ele bate com as janelas
    if len(trechos) == 1 and abs(trechos[0][2] - desloc) < TOLERANCIA:
        trechos[0][2] = desloc
    return trechos, desloc, [x[2] for x in janelas]


def _db(x):
    return 20 * np.log10(max(float(np.sqrt(np.mean(x * x))) if len(x) else 0.0, 1e-9))


def pico_db(x, bloco=0.1):
    """O trecho de 100 ms mais alto, em dB."""
    n = int(bloco * SR)
    if len(x) < n:
        return _db(x)
    m = len(x) // n
    rms = np.sqrt(np.mean(x[: m * n].reshape(m, n) ** 2, axis=1))
    return 20 * np.log10(max(float(rms.max()), 1e-9))


# ------------------------------------------------------------------ encoder de vídeo
ENCODERS = [
    ("hevc_nvenc", ["-c:v", "hevc_nvenc", "-preset", "p7", "-tune", "hq", "-rc", "vbr", "-cq", "19", "-b:v", "0", "-tag:v", "hvc1"]),
    ("hevc_amf", ["-c:v", "hevc_amf", "-quality", "quality", "-rc", "cqp", "-qp_i", "19", "-qp_p", "19", "-tag:v", "hvc1"]),
    ("hevc_qsv", ["-c:v", "hevc_qsv", "-preset", "veryslow", "-global_quality", "19", "-tag:v", "hvc1"]),
    ("libx264", ["-c:v", "libx264", "-crf", "18", "-preset", "medium", "-pix_fmt", "yuv420p"]),
]
_encoder = None


def escolher_encoder(cancelado=_nada):
    """O primeiro encoder que funciona neste PC (placa NVIDIA, AMD, Intel; senão x264)."""
    global _encoder
    if _encoder:
        return _encoder
    for nome, args in ENCODERS:
        cmd = [_ffmpeg(), "-hide_banner", "-nostdin", "-loglevel", "error", "-f", "lavfi", "-i",
               "color=c=black:s=320x240:r=25:d=0.4", "-frames:v", "8"] + args + ["-f", "null", "-"]
        try:
            _Processo(cmd, cancelado).rodar()
            _encoder = (nome, args)
            return _encoder
        except ErroSinc as e:
            if "Cancelado" in str(e):
                raise
    raise ErroSinc("Nenhum codificador de vídeo funcionou neste PC.")


# ------------------------------------------------------------------ o trabalho todo
def _separar(arquivos):
    videos = [a for a in arquivos if tipo_de(a) == "video"]
    audios = [a for a in arquivos if tipo_de(a) == "audio"]
    if len(videos) != 1 or len(audios) != 1:
        raise ErroSinc("Escolha 2 arquivos: o vídeo (clipe) e o áudio da música.")
    return caminho_ok(videos[0]), caminho_ok(audios[0])


def _info_video(caminho):
    info = sondar(caminho)
    v = next((s for s in info.get("streams", []) if s.get("codec_type") == "video"), None)
    if not v:
        raise ErroSinc("O vídeo escolhido não tem imagem.")
    try:
        num, den = (v.get("avg_frame_rate") or v.get("r_frame_rate") or "25/1").split("/")
        fps = float(num) / float(den or 1) or 25.0
    except (ValueError, ZeroDivisionError):
        fps = 25.0
    try:
        dur = float(info.get("format", {}).get("duration") or v.get("duration") or 0)
    except (TypeError, ValueError):
        dur = 0.0
    return {"fps": fps, "dur": dur}


def _num(x, casas=1):
    return f"{x:.{casas}f}".replace(".", ",")


def _fmt(t):
    t = max(0.0, t)
    return f"{int(t // 60)}:{t % 60:06.3f}".replace(".", ",")


def sincronizar(arquivos, op=None, destino="", progresso=None, cancelado=None):
    op = op or {}
    progresso = progresso or (lambda *a, **k: None)
    cancelado = cancelado or _nada
    video, audio = _separar(arquivos)
    progresso("Analisando: lendo o som dos dois arquivos…", 2)
    iv = _info_video(video)
    clipe = ler_audio(video, cancelado)
    musica = ler_audio(audio, cancelado)
    dur_clipe = len(clipe) / SR
    dur_m = len(musica) / SR
    trechos, desloc, notas = mapear(clipe, musica, progresso, cancelado)

    # fim: o clipe acaba antes da música?
    ultimo = trechos[-1]
    fim_video_m = dur_clipe - ultimo[2]           # até onde (tempo da música) há imagem
    congelar, dur_final, rel = 0.0, dur_m, []
    if fim_video_m < dur_m - 0.05:
        resto = musica[int(fim_video_m * SR):]
        if pico_db(resto) < SILENCIO_DB:
            dur_final = fim_video_m
            rel.append({"estado": "info", "texto": f"O clipe acaba {_num(dur_m - fim_video_m)} s antes da música, mas ali a música já é silêncio: o final foi cortado."})
        else:
            congelar = dur_m - fim_video_m
            rel.append({"estado": "info", "texto": f"O clipe acaba {_num(congelar)} s antes da música: a última imagem fica parada até a música terminar."})
    ultimo[1] = min(ultimo[1], dur_final)
    trechos = [t for t in trechos if t[1] - t[0] > 0.04]
    inicio_antes = max(0.0, -trechos[0][2])        # a música começa antes do clipe: segura a 1ª imagem

    # saída
    pasta = _pasta(destino, video)
    base = os.path.splitext(os.path.basename(video))[0]
    saida = nome_livre(pasta, f"{base} (Sincronizado)", ".mp4")
    nome_enc, args_enc = escolher_encoder(cancelado)
    progresso("Gerando o vídeo…", 40)

    cmd = [_ffmpeg(), "-hide_banner", "-nostdin", "-y", "-progress", "pipe:1", "-nostats", "-loglevel", "error"]
    if len(trechos) == 1 and not inicio_antes:
        cmd += ["-ss", f"{trechos[0][0] + trechos[0][2]:.4f}", "-i", video, "-i", audio]
        filtros = f"tpad=stop_mode=clone:stop_duration={congelar:.3f}" if congelar else ""
        if filtros:
            cmd += ["-vf", filtros]
        cmd += ["-map", "0:v:0", "-map", "1:a:0"]
    else:
        partes, rotulos = [], []
        for n, (a, b, d) in enumerate(trechos):
            s, e = max(0.0, a + d), b + d
            partes.append(f"[0:v]trim=start={s:.4f}:end={e:.4f},setpts=PTS-STARTPTS[v{n}]")
            rotulos.append(f"[v{n}]")
        cadeia = ";".join(partes) + ";" + "".join(rotulos) + f"concat=n={len(rotulos)}:v=1:a=0"
        extra = []
        if inicio_antes:
            extra.append(f"tpad=start_mode=clone:start_duration={inicio_antes:.3f}")
        if congelar:
            extra.append(f"tpad=stop_mode=clone:stop_duration={congelar:.3f}")
        cadeia += ("," + ",".join(extra) if extra else "") + "[v]"
        cmd += ["-i", video, "-i", audio, "-filter_complex", cadeia, "-map", "[v]", "-map", "1:a:0"]
    cmd += args_enc + ["-c:a", "aac", "-b:a", "320k", "-t", f"{dur_final:.3f}", "-shortest",
                       "-map_metadata", "-1", "-movflags", "+faststart", saida]

    def ler(linha):
        if linha.startswith(b"out_time_us=") or linha.startswith(b"out_time_ms="):
            try:
                t = int(linha.split(b"=")[1]) / 1e6
            except ValueError:
                return
            pct = min(99.0, t / max(dur_final, 0.1) * 100)
            progresso(f"Gerando o vídeo… {pct:.0f}%", 40 + pct * 0.5)

    try:
        _Processo(cmd, cancelado).rodar(ler)
    except ErroSinc:
        try:
            os.remove(saida)
        except OSError:
            pass
        raise

    # conferência
    progresso("Conferindo a sincronia…", 93)
    try:
        erro = conferir(saida, video, trechos, cancelado)
    except ErroSinc:
        raise
    except Exception as e:  # noqa: BLE001
        raise ErroSinc(f"Não consegui conferir o resultado: {e}") from e
    if erro > ERRO_MAX:
        raise ErroSinc(f"O resultado ficou {erro * 1000:.0f} ms fora de sincronia (mais de 1 quadro). "
                       f"O arquivo ficou salvo para você ver: {os.path.basename(saida)}.")
    info_saida = _info_video(saida)
    rel = [{"estado": "ok", "texto": f"A música começa em {_fmt(trechos[0][0] + trechos[0][2])} do clipe."},
           *([{"estado": "info", "texto": f"O clipe tem partes fora da música no meio: {len(trechos)} trechos foram juntados."}]
             if len(trechos) > 1 else []),
           *rel,
           {"estado": "ok", "texto": f"Vídeo final: {_num(info_saida['dur'])} s · erro de sincronia {_num(erro * 1000)} ms "
                                     f"(1 quadro = {1000 / iv['fps']:.0f} ms) · {nome_enc}."}]
    return {"criados": [saida], "relatorio": rel, "aviso": "",
            "desloc": trechos[0][0] + trechos[0][2], "trechos": trechos, "erro": erro, "duracao": info_saida["dur"],
            "encoder": nome_enc}


def conferir(saida, video, trechos, cancelado=_nada):
    """Compara o áudio do vídeo gerado com o áudio original do clipe, no lugar certo de cada trecho.
    Devolve o maior erro (s)."""
    pior = 0.0
    for a, b, d in trechos:
        meio = a + max(0.0, (b - a) / 2 - 5)
        dur = min(10.0, b - a)
        if dur < 2:
            continue
        # posição na saída: soma das durações dos trechos anteriores
        antes = sum(min(bb, b) - aa for aa, bb, _ in trechos if aa < a)
        pos_saida = antes + (meio - a) + max(0.0, -trechos[0][2])
        x = ler_audio(saida, cancelado, inicio=max(0.0, pos_saida), duracao=dur)
        y = ler_audio(video, cancelado, inicio=max(0.0, meio + d - 1.0), duracao=dur + 2.0)
        r, k0 = correlacao(y - y.mean(), x - x.mean())
        k = int(np.argmax(r)) + k0                      # onde x cai dentro de y (esperado: 1 s)
        pior = max(pior, abs(k / SR - 1.0))
    return pior
