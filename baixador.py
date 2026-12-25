"""
Baixador — vídeos e músicas do YouTube, YouTube Music e Spotify.

• YouTube / YouTube Music: vídeo ou playlist, vários formatos, inteiro ou só um trecho.
• Spotify: playlist, álbum ou música. O app lê a lista do Spotify e baixa cada música do
  YouTube Music (o áudio do Spotify tem DRM e não é usado).
• Listas de texto/CSV: uma música por linha ("Artista - Música").

Interface em HTML (pasta ui/) exibida pelo pywebview.
Uso:  python baixador.py
"""
import base64
import csv
import ctypes
import io
import json
import os
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import uuid
import urllib.parse
import webbrowser

APP_NOME = "Baixador"
AUMID = "Baixador.Baixador"   # identidade do app no Windows (avisos e barra de tarefas)
APP_ID = "Baixador.App.3"
VERSAO = "0"          # ainda em teste (beta): as versões saem como 0.12, 0.13…

if os.name == "nt":
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)
    except Exception:  # noqa: BLE001
        pass

# Botão direito do Explorador: "baixador.exe --acao comprimir arquivo.pdf" faz o trabalho e
# mostra só uma mensagem no fim, sem abrir a janela do app.
if len(sys.argv) >= 3 and sys.argv[1] == "--acao":
    import menu_contexto
    try:
        menu_contexto.rodar_linha_de_comando(sys.argv[1:])
    except Exception as _e:  # noqa: BLE001
        menu_contexto.caixa(f"Algo deu errado: {_e}", erro=True)
    sys.exit(0)

# "--abrir arquivo": abre o app já com o arquivo no Conversor (ou no PDF).
# Vários arquivos selecionados = várias chamadas; só a primeira abre a janela, com todos.
ARQUIVOS_INICIAIS = []
if len(sys.argv) >= 3 and sys.argv[1] == "--abrir" and os.path.isfile(sys.argv[2]):
    import menu_contexto
    ARQUIVOS_INICIAIS = menu_contexto.juntar_selecao("abrir", sys.argv[2], silencio=0.6)
    if ARQUIVOS_INICIAIS is None:
        sys.exit(0)

import diagnostico  # noqa: E402
diagnostico.iniciar("Baixador", APP_NOME, VERSAO)

# Visualizador: "baixador.exe --ver arquivo" abre só uma janela leve para ver PSD, SVG, PDF…
if len(sys.argv) >= 3 and sys.argv[1] == "--ver":
    try:
        import visualizador
        if diagnostico.conferir_webview2(APP_NOME):
            visualizador.principal(sys.argv[2], APP_NOME)
    except Exception as _e:  # noqa: BLE001
        diagnostico.erro_fatal(APP_NOME, _e, "Baixador")
    sys.exit(0)

# Usado na montagem do instalador: confere se as partes que carregam bibliotecas pesadas entraram
# no programa. Escreve o resultado no arquivo pedido e sai com 0 (tudo certo) ou 1.
if len(sys.argv) >= 3 and sys.argv[1] == "--testar-partes":
    _linhas, _ok = [], True
    for _m in ("legendas", "fundo", "celular", "recursos", "cad", "texto", "faster_whisper", "ctranslate2", "onnxruntime",
               "ezdxf", "ezdxf.addons.odafc", "segno", "cv2"):
        try:
            __import__(_m)
            _linhas.append(f"ok    {_m}")
        except Exception as _e:  # noqa: BLE001
            _ok = False
            _linhas.append(f"FALTA {_m}: {_e}")
    try:
        import cad as _cad
        _cad.salvar_blocos(["cama_casal"], os.path.join(os.path.dirname(os.path.abspath(sys.argv[2])), "teste_cad"))
        _linhas.append("ok    bloco DXF salvo")
    except Exception as _e:  # noqa: BLE001
        _ok = False
        _linhas.append(f"FALTA bloco DXF: {_e}")
    with open(sys.argv[2], "w", encoding="utf-8") as _f:
        _f.write("\n".join(_linhas) + "\n")
    sys.exit(0 if _ok else 1)

# Usado pelo GERAR_EXE.bat: liga/desliga o menu do botão direito sem abrir a janela
if len(sys.argv) >= 2 and sys.argv[1] in ("--instalar-menu", "--remover-menu"):
    import menu_contexto
    try:
        (menu_contexto.instalar if sys.argv[1] == "--instalar-menu" else menu_contexto.desinstalar)()
    except Exception as _e:  # noqa: BLE001
        print("Não consegui mexer no menu do botão direito:", _e)
    sys.exit(0)

# 0.64: motor do YouTube (yt-dlp) que se atualiza sozinho: usa o baixado, se for mais novo e carregar bem
import motor  # noqa: E402
try:
    motor.limpar_antigos()
    motor.carregar()
except Exception as _e:  # noqa: BLE001
    diagnostico.passo(f"motor: {_e}")

import yt_dlp  # noqa: E402
from yt_dlp.networking import Request  # noqa: E402
from yt_dlp.networking.exceptions import HTTPError  # noqa: E402


# ======================================================================= arquivos
def _pastas_base():
    pastas = []
    if getattr(sys, "frozen", False):
        pastas.append(getattr(sys, "_MEIPASS", ""))
        pastas.append(os.path.dirname(sys.executable))
    pastas.append(os.path.dirname(os.path.abspath(__file__)))
    return pastas


def recurso(*partes):
    for p in _pastas_base():
        c = os.path.join(p, *partes)
        if os.path.exists(c):
            return c
    return None


def limpar_cache_tela(guardar):
    """Depois de atualizar, a janela (WebView2) podia mostrar a tela antiga guardada no cache.
    Quando o número da versão muda, apaga só o cache (favoritas e escolhas ficam)."""
    import shutil
    marca = os.path.join(guardar, "versao_tela.txt")
    atual = str(numero_build())
    try:
        with open(marca, encoding="utf-8") as f:
            if f.read().strip() == atual:
                return
    except OSError:
        pass
    for raiz, dirs, _ in os.walk(guardar):
        for d in list(dirs):
            if d in ("Cache", "Code Cache", "GPUCache", "CacheStorage", "ScriptCache"):
                shutil.rmtree(os.path.join(raiz, d), ignore_errors=True)
                dirs.remove(d)
    try:
        with open(marca, "w", encoding="utf-8") as f:
            f.write(atual)
    except OSError:
        pass


REPO_ATUALIZACAO = "arturdesouza27-dot/baixador"   # de onde vêm as versões novas (GitHub Releases)


def numero_build():
    """Número da versão gerada pelo GitHub (o mesmo do "v8" da página). 0 = rodando pelo TESTAR.bat."""
    c = recurso("versao_build.txt")
    try:
        with open(c, encoding="utf-8-sig") as f:
            return int(f.read().strip())
    except (TypeError, OSError, ValueError):
        return 0


def achar_binario(nome, subpasta):
    exe = nome + (".exe" if os.name == "nt" else "")
    for p in _pastas_base():
        for pasta in (os.path.join(p, subpasta), p):
            c = os.path.join(pasta, exe)
            if os.path.isfile(c):
                return c
    return shutil.which(nome)


class _ServidorPrevia:
    """Servidor local (só 127.0.0.1) que entrega um vídeo do PC para a prévia da interface,
    com suporte a "Range" (para dar para pular no vídeo). Cada arquivo ganha um código aleatório."""

    def __init__(self):
        self.arquivos = {}
        self.porta = None
        self._trava = threading.Lock()

    def _iniciar(self):
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        dono = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _remoto(self, url, cab):
                """Repassa um vídeo da internet (com os cabeçalhos que o site pede e o "Range")."""
                import urllib.error
                import urllib.request
                pedido = dict(cab or {})
                faixa = re.match(r"bytes=(\d+)-(\d*)", self.headers.get("Range") or "bytes=0-")
                ini = int(faixa.group(1)) if faixa else 0
                fim = int(faixa.group(2)) if faixa and faixa.group(2) else ini + (8 << 20) - 1
                # pedaços de até 8 MB: o YouTube recusa pedidos "até o fim" de arquivos grandes
                pedido["Range"] = f"bytes={ini}-{min(fim, ini + (8 << 20) - 1)}"
                try:
                    r = urllib.request.urlopen(urllib.request.Request(url, headers=pedido), timeout=20)  # noqa: S310
                except urllib.error.HTTPError as e:
                    self.send_error(e.code)
                    return
                except Exception:  # noqa: BLE001
                    self.send_error(502)
                    return
                with r:
                    self.send_response(r.status)
                    for k in ("Content-Type", "Content-Length", "Content-Range", "Accept-Ranges"):
                        if r.headers.get(k):
                            self.send_header(k, r.headers[k])
                    self.send_header("Access-Control-Allow-Origin", "*")
                    self.end_headers()
                    try:
                        while True:
                            bloco = r.read(1 << 16)
                            if not bloco:
                                break
                            self.wfile.write(bloco)
                    except (BrokenPipeError, ConnectionError, OSError):
                        pass

            def do_GET(self):  # noqa: N802
                cod = self.path.split("/")[2] if self.path.count("/") >= 2 else ""
                caminho = dono.arquivos.get(cod)
                if isinstance(caminho, tuple):
                    self._remoto(*caminho)
                    return
                if not caminho or not os.path.isfile(caminho):
                    self.send_error(404)
                    return
                tam = os.path.getsize(caminho)
                ini, fim = 0, tam - 1
                m = re.match(r"bytes=(\d*)-(\d*)", self.headers.get("Range") or "")
                if m:
                    if m.group(1):
                        ini = int(m.group(1))
                        if m.group(2):
                            fim = min(int(m.group(2)), tam - 1)
                    elif m.group(2):
                        ini = max(0, tam - int(m.group(2)))
                    if ini > fim:
                        self.send_error(416)
                        return
                    self.send_response(206)
                    self.send_header("Content-Range", f"bytes {ini}-{fim}/{tam}")
                else:
                    self.send_response(200)
                ext = os.path.splitext(caminho)[1].lower()
                tipo = {".webm": "video/webm", ".mkv": "video/x-matroska", ".ogv": "video/ogg", ".m4a": "audio/mp4",
                        ".mp3": "audio/mpeg", ".wav": "audio/wav", ".ogg": "audio/ogg", ".opus": "audio/ogg",
                        ".flac": "audio/flac", ".aac": "audio/aac", ".ttf": "font/ttf",
                        ".otf": "font/otf"}.get(ext, "video/mp4")
                self.send_header("Content-Type", tipo)
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("Content-Length", str(fim - ini + 1))
                self.send_header("Access-Control-Allow-Origin", "*")
                self.end_headers()
                try:
                    with open(caminho, "rb") as f:
                        f.seek(ini)
                        falta = fim - ini + 1
                        while falta > 0:
                            bloco = f.read(min(1 << 20, falta))
                            if not bloco:
                                break
                            self.wfile.write(bloco)
                            falta -= len(bloco)
                except (BrokenPipeError, ConnectionError, OSError):
                    pass

        srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        srv.daemon_threads = True
        self.porta = srv.server_address[1]
        threading.Thread(target=srv.serve_forever, daemon=True).start()

    def url_remota(self, url, cabecalhos):
        with self._trava:
            if self.porta is None:
                self._iniciar()
            cod = uuid.uuid4().hex
            self.arquivos[cod] = (url, dict(cabecalhos or {}))
        return f"http://127.0.0.1:{self.porta}/v/{cod}/video.mp4"

    def url(self, caminho):
        with self._trava:
            if self.porta is None:
                self._iniciar()
            cod = next((k for k, v in self.arquivos.items() if v == caminho), None) or uuid.uuid4().hex
            self.arquivos[cod] = caminho
        return f"http://127.0.0.1:{self.porta}/v/{cod}/{urllib.parse.quote(os.path.basename(caminho))}"


def _acordado(ligar):
    """No Windows, pede para o PC não entrar em suspensão (ou libera de novo)."""
    if os.name != "nt":
        return
    try:
        import ctypes
        ES_CONTINUOUS, ES_SYSTEM_REQUIRED = 0x80000000, 0x00000001
        ctypes.windll.kernel32.SetThreadExecutionState(ES_CONTINUOUS | (ES_SYSTEM_REQUIRED if ligar else 0))
    except Exception:  # noqa: BLE001
        pass


def _dir_config(nome=APP_NOME):
    base = os.environ.get("APPDATA") or os.path.join(os.path.expanduser("~"), ".config")
    return os.path.join(base, nome)


def carregar_config():
    for nome in (APP_NOME, "Sintonia"):      # aproveita as configurações da versão antiga
        try:
            with open(os.path.join(_dir_config(nome), "config.json"), encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError):
            continue
    return {}


def salvar_config(cfg):
    try:
        os.makedirs(_dir_config(), exist_ok=True)
        with open(os.path.join(_dir_config(), "config.json"), "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
    except OSError:
        pass


# ======================================================================= formatos
def _video(height=None, container="mp4"):
    h = f"[height<={height}]" if height else ""
    if container == "mp4":
        fmt = f"bv*{h}[ext=mp4]+ba[ext=m4a]/bv*{h}+ba/b{h}"
    elif container == "webm":
        fmt = f"bv*{h}[ext=webm]+ba[ext=webm]/bv*{h}+ba/b{h}"
    else:
        fmt = f"bv*{h}+ba/b{h}"
    if h:
        fmt += "/bv*+ba/b"          # site sem a altura informada: pega o que tiver
    return {"format": fmt, "merge_output_format": container}


def _audio(codec, quality="0"):
    return {"format": "bestaudio/best",
            "postprocessors": [{"key": "FFmpegExtractAudio",
                                "preferredcodec": codec,
                                "preferredquality": quality}]}


FORMATOS = {
    "Vídeo": {
        "MP4 • Melhor qualidade": _video(None, "mp4"),
        "MP4 • 4K (2160p)": _video(2160, "mp4"),
        "MP4 • 1440p": _video(1440, "mp4"),
        "MP4 • 1080p (Full HD)": _video(1080, "mp4"),
        "MP4 • 720p (HD)": _video(720, "mp4"),
        "MP4 • 480p": _video(480, "mp4"),
        "MP4 • 360p": _video(360, "mp4"),
        "WEBM • Melhor qualidade": _video(None, "webm"),
        "MKV • Melhor qualidade": _video(None, "mkv"),
        "GIF animado (sem som)": _video(720, "mp4"),
    },
    "Áudio": {
        "MP3 • 320 kbps": _audio("mp3", "320"),
        "MP3 • 192 kbps": _audio("mp3", "192"),
        "MP3 • 128 kbps": _audio("mp3", "128"),
        "M4A (AAC)": _audio("m4a"),
        "OPUS": _audio("opus"),
        "FLAC (sem perdas)": _audio("flac"),
        "WAV (sem compressão)": _audio("wav"),
    },
    "GIF": {
        "GIF • boa qualidade": _video(720, "mp4"),
        "GIF • leve": _video(480, "mp4"),
    },
}
FORMATO_MUSICA_PADRAO = "MP3 • 320 kbps"
FORMATO_GIF = "GIF animado (sem som)"
FORMATOS_TELA = ("9:16", "16:9", "1:1", "4:5")


# ======================================================================= tempo
# ======================================================================= histórico
HIST_MAX = 3000


def _arquivo_historico():
    return os.path.join(_dir_config(), "historico.json")


def carregar_historico():
    try:
        with open(_arquivo_historico(), encoding="utf-8") as f:
            h = json.load(f)
        return h if isinstance(h, list) else []
    except (OSError, ValueError):
        return []


def salvar_historico(h):
    caminho = _arquivo_historico()
    tmp = caminho + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(h[-HIST_MAX:], f, ensure_ascii=False)
        os.replace(tmp, caminho)
    except OSError:
        pass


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


def ler_tempo(txt):
    """'90', '1:30', '130', '01:02:03' -> segundos. Vazio -> None."""
    txt = tempo_digitado(txt).replace(",", ".")
    if not txt:
        return None
    partes = txt.split(":")
    if len(partes) > 3:
        raise ValueError
    seg = 0.0
    for p in partes:
        v = float(p.strip() or "0")
        if v < 0:
            raise ValueError
        seg = seg * 60 + v
    return seg


def fmt_tempo(seg, arquivo=False):
    seg = int(seg)
    h, m, s = seg // 3600, seg % 3600 // 60, seg % 60
    if arquivo:
        return (f"{h}h" if h else "") + f"{m:02d}m{s:02d}s"
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


# ======================================================================= listas de texto
DUR_RE = re.compile(r"\s*[\[(](\d{1,2}:\d{2}(?::\d{2})?)[\])]\s*$")


def linha_para_faixa(linha):
    """'Artista - Música [3:45]' -> faixa. Sem ' - ', a linha inteira vira o título."""
    duracao = 0
    m = DUR_RE.search(linha)
    if m:
        duracao = ler_tempo(m.group(1)) or 0
        linha = linha[:m.start()]
    if " - " in linha:
        artista, titulo = linha.split(" - ", 1)
    else:
        artista, titulo = "", linha
    return {"titulo": titulo.strip(), "artista": artista.strip(), "duracao": duracao, "album": ""}


def ler_lista_arquivo(caminho):
    """Lê um CSV (Exportify, TuneMyMusic, Soundiiz…) ou TXT e devolve linhas
    'Artista - Música [m:ss]'."""
    with open(caminho, "rb") as f:
        bruto = f.read()
    for cod in ("utf-8-sig", "utf-16", "cp1252", "latin-1"):
        try:
            texto = bruto.decode(cod)
            break
        except UnicodeDecodeError:
            continue
    if not caminho.lower().endswith(".csv"):
        return [l.strip() for l in texto.splitlines() if l.strip()]
    try:
        dialeto = csv.Sniffer().sniff(texto[:4096], delimiters=",;\t")
    except csv.Error:
        dialeto = csv.excel
    linhas = list(csv.reader(io.StringIO(texto), dialeto))
    if not linhas:
        return []
    cab = [c.strip().lower() for c in linhas[0]]

    def coluna(*nomes):
        for n in nomes:
            for i, c in enumerate(cab):
                if c == n:
                    return i
        for n in nomes:
            for i, c in enumerate(cab):
                if n in c:
                    return i
        return None

    i_tit = coluna("track name", "nome da faixa", "título", "titulo", "title", "name", "song",
                   "música", "musica", "track")
    i_art = coluna("artist name(s)", "artist name", "artist", "artista", "artists", "creator")
    i_dur = coluna("duration (ms)", "track duration (ms)", "duration_ms", "duração", "duration")
    if i_tit is None:
        return [" - ".join(c for c in l if c).strip() for l in linhas if any(l)]
    saida = []
    for l in linhas[1:]:
        if len(l) <= i_tit or not l[i_tit].strip():
            continue
        artista = l[i_art].strip() if i_art is not None and len(l) > i_art else ""
        artista = artista.replace(";", ", ")
        dur = ""
        if i_dur is not None and len(l) > i_dur:
            v = l[i_dur].strip()
            try:
                seg = float(v) / 1000 if "ms" in cab[i_dur] or float(v) > 3600 else ler_tempo(v)
                if seg:
                    dur = f" [{fmt_tempo(seg)}]"
            except (ValueError, TypeError):
                pass
        saida.append(f"{artista} - {l[i_tit].strip()}{dur}" if artista else l[i_tit].strip() + dur)
    return saida


# ======================================================================= Spotify
SPOTIFY_RE = re.compile(
    r"open\.spotify\.com/(?:intl-[\w-]+/)?(?:embed/)?(track|album|playlist)/([A-Za-z0-9]+)")
SPOTIFY_URI_RE = re.compile(r"spotify:(track|album|playlist):([A-Za-z0-9]+)")


def spotify_id(linha):
    m = SPOTIFY_RE.search(linha) or SPOTIFY_URI_RE.search(linha)
    return m.groups() if m else None


def spotify_embed(ydl, tipo, sid):
    """Página pública do Spotify -> (nome, faixas). Mostra no máximo 100 faixas."""
    html = ydl.urlopen(f"https://open.spotify.com/embed/{tipo}/{sid}").read().decode("utf-8")
    m = re.search(r'<script id="__NEXT_DATA__" type="application/json">(.*?)</script>', html, re.S)
    if not m:
        raise RuntimeError("Não consegui ler o link do Spotify (privado ou a página mudou).")
    ent = json.loads(m.group(1))["props"]["pageProps"]["state"]["data"]["entity"]
    nome = ent.get("name") or ent.get("title") or "Spotify"
    album = nome if tipo == "album" else ""
    if tipo == "track":
        artistas = ", ".join(a["name"] for a in ent.get("artists") or [])
        return nome, [{"titulo": ent.get("title") or ent.get("name"), "artista": artistas,
                       "duracao": (ent.get("duration") or 0) / 1000, "album": "", "sid": ent.get("id") or sid}]
    return nome, [{"titulo": t.get("title"),
                   "artista": (t.get("subtitle") or "").replace("\xa0", " "),
                   "duracao": (t.get("duration") or 0) / 1000, "album": album,
                   "sid": (t.get("uri") or "").rsplit(":", 1)[-1] if (t.get("uri") or "").startswith("spotify:track:") else "",
                   "faixa_n": i + 1 if tipo == "album" else None}
                  for i, t in enumerate(ent.get("trackList") or []) if t.get("title")]


class SpotifyAPI:
    """API oficial do Spotify com as chaves do próprio usuário (opcional)."""

    def __init__(self, ydl, client_id, client_secret):
        self.ydl = ydl
        dados = urllib.parse.urlencode({"grant_type": "client_credentials"}).encode()
        auth = base64.b64encode(f"{client_id}:{client_secret}".encode()).decode()
        r = ydl.urlopen(Request("https://accounts.spotify.com/api/token", data=dados, headers={
            "Authorization": "Basic " + auth,
            "Content-Type": "application/x-www-form-urlencoded"}))
        self.token = json.loads(r.read())["access_token"]

    def _get(self, url):
        r = self.ydl.urlopen(Request(url, headers={"Authorization": "Bearer " + self.token}))
        return json.loads(r.read())

    def playlist(self, sid, progresso=None):
        nome = self._get(f"https://api.spotify.com/v1/playlists/{sid}?fields=name").get("name")
        faixas = []
        url = f"https://api.spotify.com/v1/playlists/{sid}/tracks?limit=100&additional_types=track"
        while url:
            pg = self._get(url)
            for it in pg.get("items") or []:
                t = it.get("track") or it.get("item")
                if not t or t.get("type", "track") != "track" or t.get("is_local"):
                    continue
                alb = t.get("album") or {}
                imgs = sorted(alb.get("images") or [], key=lambda i: -(i.get("width") or 0))
                faixas.append({
                    "titulo": t.get("name"),
                    "artista": ", ".join(a["name"] for a in t.get("artists") or []),
                    "duracao": (t.get("duration_ms") or 0) / 1000,
                    "album": alb.get("name") or "", "sid": t.get("id") or "",
                    "album_artista": ", ".join(a["name"] for a in alb.get("artists") or []),
                    "faixa_n": t.get("track_number"), "total": alb.get("total_tracks"),
                    "data": (alb.get("release_date") or "")[:10], "capa": imgs[0]["url"] if imgs else ""})
            if progresso:
                progresso(len(faixas), pg.get("total"))
            url = pg.get("next")
        return nome, faixas


# ======================================================================= busca
EVITAR = ("live", "ao vivo", "cover", "karaoke", "8d", "sped up", "slowed", "remix",
          "instrumental", "nightcore")


def _escolher(entradas, faixa, penal_posicao):
    melhor, melhor_nota = None, None
    titulo = faixa["titulo"].lower()
    for pos, e in enumerate(entradas or []):
        if not e or not e.get("id") or len(e["id"]) != 11:
            continue
        dur = e.get("duration")
        nota = (abs(dur - faixa["duracao"]) if dur and faixa["duracao"] else 30) + pos * penal_posicao
        nome = (e.get("title") or "").lower()
        if any(p in nome for p in EVITAR) and not any(p in titulo for p in EVITAR):
            nota += 40
        if melhor_nota is None or nota < melhor_nota:
            melhor, melhor_nota = e, nota
    return melhor, melhor_nota


def youtube_melhor_resultado(ydl_busca, faixa):
    """1º YouTube Music (aba Músicas: áudio oficial). Se nada bater, YouTube comum."""
    artista = faixa["artista"].split(",")[0].strip()
    busca = f"{artista} {faixa['titulo']}".strip()
    try:
        url = "https://music.youtube.com/search?q=" + urllib.parse.quote(busca) + "#songs"
        res = ydl_busca.extract_info(url, download=False)
        melhor, nota = _escolher((res.get("entries") or [])[:5], faixa, 2)
        sem_duracao = not faixa["duracao"]
        if melhor and nota is not None and (nota <= 7 or (sem_duracao and nota <= 40)):
            return f"https://music.youtube.com/watch?v={melhor['id']}", "YouTube Music"
    except Exception:  # noqa: BLE001
        pass
    termo = f"{artista} - {faixa['titulo']}" if artista else faixa["titulo"]
    res = ydl_busca.extract_info(f"ytsearch6:{termo} audio", download=False)
    melhor, _ = _escolher(res.get("entries"), faixa, 4)
    return (f"https://www.youtube.com/watch?v={melhor['id']}", "YouTube") if melhor else (None, None)


def limpar_erro(e):
    t = re.sub(r"\x1b\[[0-9;]*m", "", str(e)).replace("ERROR: ", "").strip()
    t = re.sub(r"\s*\(caused by .*\)\s*$", "", t, flags=re.S)
    return re.sub(r"^\[[\w:]+\]\s*[\w-]*:\s*", "", t)


ERROS_COMUNS = [
    (r"HTTP Error 404", "Link não encontrado (o vídeo foi apagado ou o endereço está errado)."),
    (r"HTTP Error 403", "O site recusou o download (acesso proibido). Tente de novo mais tarde."),
    (r"Private video|privado", "Vídeo privado: só o dono consegue ver."),
    (r"Video unavailable|This video is not available", "Vídeo indisponível (apagado ou bloqueado no seu país)."),
    (r"Sign in to confirm your age|age-restricted", "Vídeo com restrição de idade: entre na sua conta do YouTube em "
     "Configurações → Contas e use “Tentar de novo”."),
    (r"Sign in to confirm you.re not a bot", "O YouTube pediu uma verificação. Entre na sua conta do YouTube em "
     "Configurações → Contas e use “Tentar de novo”. Ou espere uns minutos."),
    (r"members-only|Join this channel", "Vídeo só para membros do canal."),
    (r"No video could be found in this tweet|There.s no video in this post|No video formats found.*(instagram|tiktok|twitter)",
     "Esse post não tem vídeo (só foto ou texto)."),
    (r"\[instagram\].*(login|rate.limit|not available|empty media)|Requested content is not available|rate-limit reached",
     "O Instagram pediu login. Entre na sua conta em Configurações → Contas e use “Tentar de novo”."),
    (r"--cookies|account authentication|requires authentication|login required|log in to|NSFW",
     "Esse site pediu login. Entre na sua conta em Configurações → Contas e use “Tentar de novo”."),
    (r"Unsupported URL", "Este site não é suportado."),
    (r"timed out|Read timed out|Connection reset", "A internet caiu ou ficou lenta. Use “Tentar de novo”."),
    (r"No space left", "O disco está cheio."),
]


def erro_amigavel(e):
    t = limpar_erro(e)
    for padrao, texto in ERROS_COMUNS:
        if re.search(padrao, t, re.I):
            return texto
    return t[:300]


class Cancelado(Exception):
    pass


class _LoggerMudo:
    """O yt-dlp escreve no console; no .exe sem console isso some. Os erros chegam
    pela exceção e aparecem no app."""
    def debug(self, msg): pass
    def info(self, msg): pass
    def warning(self, msg): pass
    def error(self, msg): pass


# ======================================================================= ponte com a interface
class Api:
    """Métodos chamados pela interface (ui/index.html) via window.pywebview.api.*
    Atributos começam com _ para o pywebview não tentar expô-los."""

    def __init__(self):
        self._janela = None
        self._cfg = carregar_config()
        self._baixando = False
        self._cancelar = False
        self._ffmpeg = achar_binario("ffmpeg", "ffmpeg")
        self._deno = achar_binario("deno", "deno")
        self._yt_jeito = None   # o plano B que funcionou quando o YouTube pediu verificação
        self._motor_forcado = 0.0
        self._fila_antiga = self._fila_ler()       # 0.64: fila que ficou de quando o app fechou
        self._fila_sujo = False
        self._fila_timer = None
        self._contas_janela = {}
        # Partes do yt-dlp (ex.: baixar só um trecho) ignoram "ffmpeg_location" e procuram
        # o ffmpeg só no PATH: a pasta dos binários embutidos vai para o PATH.
        for b in (self._ffmpeg, self._deno):
            if b:
                d = os.path.dirname(os.path.abspath(b))
                if d not in os.environ.get("PATH", "").split(os.pathsep):
                    os.environ["PATH"] = d + os.pathsep + os.environ.get("PATH", "")
        # fila de downloads
        self._lock = threading.RLock()
        self._fila = queue.Queue()
        self._itens = {}
        self._seq = 0
        self._produtores = 0
        self._trabalhadores = 0
        self._cancelados = set()
        self._resumo = {}
        self._hist_lock = threading.Lock()
        self._ocupado = False          # PDF / conversor
        self._conv_cancelar = False
        self._ferr_cancelar = False
        self._design_cancelar = False
        self._servidor = _ServidorPrevia()
        self._previa_gen = 0
        self._previa_gen_v = 0
        self._previa_gen_f = 0
        self._baixando_link = False
        self._minis = {}
        self._atualizacao = None
        self._ultimo_uso = time.time()
        if not self._cfg.get("v41_pasta"):           # 0.41: para de perguntar onde salvar (dá para religar)
            self._cfg["v41_pasta"] = True
            self._cfg["perguntar_pasta"] = False
            salvar_config(self._cfg)
        self._aplicar_pastas()
        threading.Thread(target=self._faxina, daemon=True).start()
        threading.Timer(15, self._motor_checar).start()
        self._vigia = None
        if self._cfg.get("agendados"):
            threading.Timer(5, self._agenda_vigiar).start()
        if any(v.get("ligada", True) for v in self._cfg.get("vigiadas") or []):
            threading.Timer(8, lambda: self.vigiadas("definir", self._cfg.get("vigiadas"))).start()
        import conversor
        conversor.usar_ffmpeg(self._ffmpeg)
        if os.name == "nt":
            try:
                import menu_contexto
                if not self._cfg.get("menu_decidido"):
                    # primeira vez: o menu do botão direito já vem ligado (dá para desligar no app)
                    menu_contexto.instalar()
                    self._cfg["menu_decidido"] = True
                    salvar_config(self._cfg)
                else:
                    menu_contexto.atualizar_se_mudou()
            except Exception:  # noqa: BLE001
                pass

    # ---------------------------------------------------------------- eventos -> UI
    def _emitir(self, tipo, **dados):
        self._pedido_andou(tipo, dados)
        self._auto_celular(tipo, dados)
        if not self._janela:
            return
        dados["tipo"] = tipo
        try:
            self._janela.evaluate_js(f"window.app && app.evento({json.dumps(dados)})")
        except Exception:  # noqa: BLE001
            pass

    def _log(self, texto, nivel=None):
        self._emitir("log", texto=texto, nivel=nivel)

    def _status(self, texto, detalhe=None, pct="manter"):
        d = {"texto": texto}
        if detalhe is not None:
            d["detalhe"] = detalhe
        if pct != "manter":
            d["pct"] = pct
        self._emitir("status", **d)

    # ---------------------------------------------------------------- chamadas da UI
    def estado_inicial(self):
        diagnostico.passo("interface pronta e conversando com o programa")
        pasta_padrao = os.path.join(os.path.expanduser("~"), "Downloads")
        return {
            "app": APP_NOME, "versao": VERSAO, "build": numero_build(),
            "formatos": {t: list(f) for t, f in FORMATOS.items()},
            "cfg": {
                "pasta": self._cfg.get("pasta") or pasta_padrao,
                "tipo": self._cfg.get("tipo", "Vídeo"),
                "formato": self._cfg.get("formato"),
                "tema": self._cfg.get("tema", "escuro"),
                "zoom": self._cfg.get("zoom", 100),
                "paralelos": self._cfg.get("paralelos", 2),
                "spotify_ok": bool(self._cfg.get("spotify_id") and self._cfg.get("spotify_secret")),
                "spotify_id": self._cfg.get("spotify_id", ""),
                "celular_auto": bool(self._cfg.get("celular_auto")),
                "perguntar_pasta": bool(self._cfg.get("perguntar_pasta", False)),
                "letras": bool(self._cfg.get("letras", True)),
                "sincronizar_auto": bool(self._cfg.get("sincronizar_auto", False)),
                "login_navegador": bool(self._cfg.get("login_navegador", True)),
                "pastas": self.pastas(),
            },
            "atualizado": "--atualizado" in sys.argv,
            "ffmpeg": bool(self._ffmpeg),
            "deno": bool(self._deno or shutil.which("node")),
            "windows": os.name == "nt",
            "menu": self.menu_estado(),
            "classico": self.menu_classico().get("ligado", False),
            "abrir": self._infos(ARQUIVOS_INICIAIS),
        }

    def salvar_preferencias(self, prefs):
        for k in ("pasta", "tipo", "formato", "tema", "zoom", "paralelos", "tela"):
            if k in prefs:
                self._cfg[k] = prefs[k]
        salvar_config(self._cfg)
        return True

    def _onde_salvar(self, sugestao):
        """Com "Perguntar onde salvar" ligado (padrão), abre a janela de escolher pasta antes de cada download.
        Devolve a pasta escolhida, ou None se a pessoa cancelar."""
        if not self._cfg.get("perguntar_pasta", False) or not self._janela:
            return sugestao
        inicio = self._cfg.get("ultima_pasta") or sugestao
        while inicio and not os.path.isdir(inicio):
            inicio = os.path.dirname(inicio)
        escolha = self.escolher_pasta(inicio or "")
        if not escolha:
            return None
        self._cfg["ultima_pasta"] = escolha
        salvar_config(self._cfg)
        return escolha

    # ---------------------------------------------------------------- onde salvar
    PASTAS = ("videos", "musicas", "design", "ferramentas", "capas")

    def _pastas(self):
        padrao = self._cfg.get("pasta") or os.path.join(os.path.expanduser("~"), "Downloads")
        p = dict(self._cfg.get("pastas") or {})
        return {"videos": p.get("videos") or padrao, "musicas": p.get("musicas") or padrao,
                "design": p.get("design") or "", "ferramentas": p.get("ferramentas") or "",
                "capas": p.get("capas") or ""}

    def _aplicar_pastas(self):
        import design
        design.PASTA_DESIGN = self._pastas()["design"] or None

    def pastas(self):
        import design
        r = self._pastas()
        r["design_padrao"] = design.pasta_downloads(padrao=True)
        r["capas_padrao"] = os.path.join(design.pasta_downloads(), "Capas")
        return r

    def definir_pasta(self, tipo, caminho=""):
        """Escolhe (ou limpa, com caminho vazio) a pasta de um tipo de coisa baixada."""
        if tipo not in self.PASTAS:
            return {"erro": "tipo desconhecido"}
        caminho = (caminho or "").strip()
        if caminho and not os.path.isdir(caminho):
            try:
                os.makedirs(caminho, exist_ok=True)
            except OSError as e:
                return {"erro": f"Pasta inválida: {e}"}
        self._cfg.setdefault("pastas", {})[tipo] = caminho
        if tipo == "videos" and caminho:
            self._cfg["pasta"] = caminho
        salvar_config(self._cfg)
        self._aplicar_pastas()
        return {"ok": True, "pastas": self.pastas()}

    def escolher_pasta_tipo(self, tipo):
        atual = self.pastas().get(tipo) or self.pastas().get("design_padrao") or ""
        escolha = self.escolher_pasta(atual)
        if not escolha:
            return {"cancelado": True}
        return self.definir_pasta(tipo, escolha)

    # ---------------------------------------------------------------- memória
    def _usou(self):
        self._ultimo_uso = time.time()

    def _faxina(self):
        """Parado há uns minutos: solta as IAs carregadas e devolve memória ao Windows."""
        import gc
        limpo = False
        while True:
            time.sleep(60)
            ocupado = self._ocupado or self._baixando or any(
                it.get("estado") in ("esperando", "baixando", "processando") for it in list(self._itens.values()))
            if ocupado:
                self._ultimo_uso, limpo = time.time(), False
                continue
            if limpo or time.time() - self._ultimo_uso < 180:
                continue
            for mod, nome in (("legendas", "_modelo_aberto"), ("fundo", "_sessao")):
                m = sys.modules.get(mod)
                if m is not None and getattr(m, nome, None):
                    getattr(m, nome).clear()
            m = sys.modules.get("texto")
            if m is not None:
                m._SIN = None
            self._minis.clear()
            gc.collect()
            if os.name == "nt":
                try:
                    h = ctypes.windll.kernel32.GetCurrentProcess()
                    ctypes.windll.psapi.EmptyWorkingSet(h)
                except Exception:  # noqa: BLE001
                    pass
            limpo = True

    def definir_opcao(self, chave, valor):
        """Opções simples guardadas no config.json (só as da lista)."""
        if chave not in ("letras", "sincronizar_auto", "login_navegador"):
            return False
        self._cfg[chave] = bool(valor)
        salvar_config(self._cfg)
        return True

    def perguntar_pasta(self, ligar):
        self._cfg["perguntar_pasta"] = bool(ligar)
        salvar_config(self._cfg)
        return True

    def escolher_pasta(self, atual=""):
        import webview
        tipo = getattr(getattr(webview, "FileDialog", None), "FOLDER", None) or webview.FOLDER_DIALOG
        r = self._dialogo(tipo, directory=atual or "")
        if r:
            return r[0] if isinstance(r, (list, tuple)) else r
        return None

    def abrir_pasta(self, p):
        try:
            os.makedirs(p, exist_ok=True)
            if os.name == "nt":
                os.startfile(p)  # noqa: S606
            elif sys.platform == "darwin":
                subprocess.Popen(["open", p])
            else:
                subprocess.Popen(["xdg-open", p])
            return True
        except OSError as e:
            return str(e)

    def abrir_link(self, url, fora=False):
        """Sites abrem numa janela do próprio app; o que for baixado nela vai direto para a pasta."""
        if not str(url or "").startswith("https://"):
            return
        if not fora and self._janela:
            try:
                self._abrir_site(url)
                return
            except Exception as e:  # noqa: BLE001
                diagnostico.passo(f"janela de site falhou: {e}")
        webbrowser.open(url)

    def _abrir_site(self, url):
        import webview
        j = getattr(self, "_site", None)
        if j is not None:
            try:
                j.load_url(url)
                j.restore()
                j.show()
                return
            except Exception:  # noqa: BLE001
                self._site = None
        j = webview.create_window(f"{APP_NOME} · site", url=url, width=1180, height=860, min_size=(600, 480),
                                  background_color="#0f0f0f", text_select=True)
        self._site = j

        def carregou():
            try:
                j.evaluate_js(JS_SITE)
            except Exception:  # noqa: BLE001
                pass
        j.events.loaded += carregou

        def fechou():
            self._site = None
        j.events.closed += fechou

    def _pasta_sites(self):
        import design
        pasta = os.path.join(design.pasta_downloads(), "Baixados de sites")
        os.makedirs(pasta, exist_ok=True)
        return pasta

    def _emitir_fora(self, tipo, **dados):
        """Avisa a tela por outra linha: os eventos do WebView2 chegam na linha da janela, e
        evaluate_js chamado de lá travaria esperando a própria janela."""
        if not getattr(self, "_fila_fora", None):
            self._fila_fora = queue.Queue()

            def laco():
                while True:
                    t, d = self._fila_fora.get()
                    self._emitir(t, **d)
            threading.Thread(target=laco, daemon=True).start()
        self._fila_fora.put((tipo, dados))

    def _download_de_site(self, args, escolhido=False):
        """Chamado pelo WebView2 quando um site começa um download. Se a pessoa já escolheu onde salvar
        (janela "Salvar como"), usa esse lugar; senão salva direto em Downloads/Baixados de sites."""
        if escolhido:
            destino = str(args.ResultFilePath)
        else:
            nome = os.path.basename(str(args.ResultFilePath or "")) or "arquivo"
            nome = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", nome).strip(" .") or "arquivo"
            base, ext = os.path.splitext(nome)
            pasta = self._pasta_sites()
            destino, n = os.path.join(pasta, nome), 2
            while os.path.exists(destino):
                destino = os.path.join(pasta, f"{base} ({n}){ext}")
                n += 1
            args.ResultFilePath = destino
        try:
            args.Handled = True                     # sem a janelinha de downloads do Edge
        except Exception:  # noqa: BLE001
            pass
        self._n_site = getattr(self, "_n_site", 0) + 1
        ident, op, ultimo = self._n_site, args.DownloadOperation, [0.0]
        self._emitir_fora("site_baixa", id=ident, nome=os.path.basename(destino), fase="baixando", pct=None, feito=0, total=0)

        def progresso(*_):
            try:
                agora = time.monotonic()
                if agora - ultimo[0] < 0.25:
                    return
                ultimo[0] = agora
                total = int(op.TotalBytesToReceive or 0)
                feito = int(op.BytesReceived or 0)
                self._emitir_fora("site_baixa", id=ident, nome=os.path.basename(destino), fase="baixando",
                             pct=round(feito * 100 / total) if total else None, feito=feito, total=total)
            except Exception:  # noqa: BLE001
                pass

        def estado(*_):
            try:
                st = str(op.State)
                if st.endswith("Completed"):
                    final = str(op.ResultFilePath or destino)
                    self._emitir_fora("site_baixa", id=ident, nome=os.path.basename(final), fase="pronto", pct=100,
                                 arquivo=final, pasta=os.path.dirname(final))
                elif st.endswith("Interrupted"):
                    self._emitir_fora("site_baixa", id=ident, nome=os.path.basename(destino), fase="erro",
                                 erro="O download foi interrompido pelo site.")
            except Exception:  # noqa: BLE001
                pass
        op.BytesReceivedChanged += progresso
        op.StateChanged += estado

    def importar_lista(self):
        import webview
        tipo = getattr(getattr(webview, "FileDialog", None), "OPEN", None) or webview.OPEN_DIALOG
        r = self._dialogo(
            tipo, file_types=("Listas de músicas (*.csv;*.txt)", "Todos os arquivos (*.*)"))
        if not r:
            return None
        caminho = r[0] if isinstance(r, (list, tuple)) else r
        try:
            linhas = ler_lista_arquivo(caminho)
        except Exception as e:  # noqa: BLE001
            return {"erro": f"Não consegui ler o arquivo: {e}"}
        return {"linhas": linhas, "arquivo": os.path.basename(caminho)}

    def testar_spotify(self, cid, sec):
        try:
            with yt_dlp.YoutubeDL({"quiet": True}) as y:
                SpotifyAPI(y, (cid or "").strip(), (sec or "").strip())
            return {"ok": True, "msg": "Chaves funcionando!"}
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "msg": f"Não funcionou: {limpar_erro(e)[:160]}"}

    def salvar_spotify(self, cid, sec):
        self._cfg["spotify_id"] = (cid or "").strip()
        if sec is not None and sec != "":
            self._cfg["spotify_secret"] = sec.strip()
        if not self._cfg["spotify_id"]:
            self._cfg["spotify_secret"] = ""
        salvar_config(self._cfg)
        return bool(self._cfg.get("spotify_id") and self._cfg.get("spotify_secret"))


    def spotify_lista(self, link):
        """Lê uma playlist/álbum do Spotify e devolve as músicas como linhas de texto
        ('Artista - Música [m:ss]'), para irem direto para a lista de downloads."""
        sp = spotify_id(link or "")
        if not sp or sp[0] == "track":
            return {"erro": "Não é um link de playlist ou álbum do Spotify."}
        tipo_sp, sid = sp
        try:
            with yt_dlp.YoutubeDL({"quiet": True, "no_warnings": True,
                                   "logger": _LoggerMudo()}) as y:
                nome, faixas = spotify_embed(y, tipo_sp, sid)
                completa, aviso = True, ""
                if tipo_sp == "playlist" and len(faixas) >= 100:
                    completa = False
                    cid, sec = self._cfg.get("spotify_id"), self._cfg.get("spotify_secret")
                    if cid and sec:
                        try:
                            n2, todas = SpotifyAPI(y, cid, sec).playlist(sid)
                            if todas:
                                nome, faixas, completa = n2 or nome, todas, True
                        except HTTPError as e:
                            aviso = ("O Spotify não libera a lista completa desta playlist para "
                                     "apps (playlists feitas pelo próprio Spotify)."
                                     if e.status in (403, 404) else
                                     f"A API do Spotify respondeu com erro ({e.status}).")
                        except Exception as e:  # noqa: BLE001
                            aviso = f"Não consegui usar as chaves do Spotify ({limpar_erro(e)[:100]})."
        except Exception as e:  # noqa: BLE001
            return {"erro": limpar_erro(e)[:200]}
        linhas = []
        for f in faixas:
            t = (f.get("titulo") or "").strip()
            if not t:
                continue
            a = (f.get("artista") or "").strip()
            d = int(f.get("duracao") or 0)
            linhas.append((f"{a} - {t}" if a else t) + (f" [{d // 60}:{d % 60:02d}]" if d else ""))
        return {"nome": nome, "linhas": linhas, "completa": completa, "aviso": aviso,
                "chaves": bool(self._cfg.get("spotify_id") and self._cfg.get("spotify_secret"))}
    def cancelar(self):
        if self._baixando:
            self._cancelar = True
            self._status("Cancelando…")
            with self._lock:
                for it in self._itens.values():
                    if it["estado"] == "esperando":
                        self._final(it, "cancelado")
        return True

    def cancelar_item(self, iid):
        with self._lock:
            it = self._itens.get(iid)
            if not it:
                return False
            self._cancelados.add(iid)
            if it["estado"] == "esperando":
                self._final(it, "cancelado")
        return True

    def tentar_de_novo(self, iid):
        with self._lock:
            it = self._itens.get(iid)
            if not it or it["estado"] not in ("erro", "cancelado"):
                return False
            if not self._baixando:
                self._nova_sessao()
                self._resumo["total"] = 1
            else:
                self._resumo[it["estado"]] = max(0, self._resumo.get(it["estado"], 0) - 1)
            self._cancelados.discard(iid)
            self._atualizar(it, estado="esperando", pct=0, detalhe="Na fila", erro="")
            self._fila.put(iid)
            self._garantir_trabalhadores(int(self._cfg.get("paralelos") or 2))
        return True

    def baixar_imagem_url(self, url):
        """Imagem arrastada de um site: baixa para Design → Imagens de sites e devolve o caminho."""
        import design
        url = str(url or "").strip()
        if not re.match(r"https?://", url, re.I):
            return {"erro": "Isso não é o link de uma imagem."}
        try:
            with yt_dlp.YoutubeDL({"quiet": True, "logger": _LoggerMudo()}) as ydl:
                r = ydl.urlopen(Request(url, headers={"User-Agent": "Mozilla/5.0"}))
                tipo = (r.headers.get("Content-Type") or "").split(";")[0].strip().lower()
                dados = r.read(40 * 1024 * 1024 + 1)
            if len(dados) > 40 * 1024 * 1024:
                return {"erro": "A imagem é grande demais (mais de 40 MB)."}
            ext = {"image/jpeg": ".jpg", "image/png": ".png", "image/gif": ".gif", "image/webp": ".webp",
                   "image/avif": ".avif", "image/bmp": ".bmp", "image/svg+xml": ".svg"}.get(tipo)
            if not ext:
                return {"erro": "O link não é de uma imagem."}
            nome = re.sub(r'[<>:"/\\|?*]', "_", os.path.splitext(os.path.basename(urllib.parse.urlparse(url).path))[0])[:80] or "imagem"
            pasta = os.path.join(design.pasta_downloads(), "Imagens de sites")
            os.makedirs(pasta, exist_ok=True)
            destino = os.path.join(pasta, nome + ext)
            n = 2
            while os.path.exists(destino):
                destino = os.path.join(pasta, f"{nome} ({n}){ext}")
                n += 1
            with open(destino, "wb") as f:
                f.write(dados)
            return {"caminho": destino, "tamanho": len(dados)}
        except Exception as e:  # noqa: BLE001
            return {"erro": f"Não consegui baixar a imagem: {str(e)[:120]}"}

    def capas_buscar(self, termo, tipo="tudo"):
        """Baixar capas: procura pelo nome ou lê o link."""
        import capas
        try:
            return capas.buscar(termo, tipo)
        except Exception as e:  # noqa: BLE001
            return {"erro": f"Não deu para buscar agora: {str(e)[:100]}"}

    def capa_baixar(self, item):
        """Baixa a capa escolhida para Design → Capas."""
        import capas
        import design
        try:
            if not isinstance(item, dict):
                return {"erro": "Capa inválida."}
            for k in ("grande", "reserva", "mini"):
                if item.get(k) and not re.match(r"https://", str(item[k])):
                    item[k] = None
            return capas.baixar(item, self._pastas()["capas"] or os.path.join(design.pasta_downloads(), "Capas"))
        except Exception as e:  # noqa: BLE001
            return {"erro": str(e)[:150]}

    def tirar_item(self, iid):
        """Tira um item que já terminou da lista (o arquivo baixado continua onde está)."""
        with self._lock:
            it = self._itens.get(iid)
            if it and it["estado"] in ("pronto", "erro", "cancelado", "pulado"):
                del self._itens[iid]
                return True
        return False

    def limpar_fila(self):
        """Tira da lista os itens que já terminaram."""
        with self._lock:
            for iid in [i for i, it in self._itens.items()
                        if it["estado"] in ("pronto", "erro", "cancelado", "pulado")]:
                del self._itens[iid]
        return True

    # ---------------------------------------------------------------- histórico
    def historico(self, busca=""):
        busca = (busca or "").strip().lower()
        with self._hist_lock:
            h = carregar_historico()
        r = []
        for e in reversed(h):
            if busca and busca not in (e.get("titulo", "") + " " + os.path.basename(e.get("arquivo", ""))).lower():
                continue
            e = dict(e)
            e["existe"] = bool(e.get("arquivo")) and os.path.exists(e["arquivo"])
            r.append(e)
            if len(r) >= 600:
                break
        return {"itens": r, "total": len(h)}

    def historico_remover(self, hid):
        with self._hist_lock:
            h = [e for e in carregar_historico() if e.get("id") != hid]
            salvar_historico(h)
        return True

    def historico_limpar(self):
        with self._hist_lock:
            salvar_historico([])
        return True

    # ---------------------------------------------------------------- 0.55: sincronizar clipe com a música
    @staticmethod
    def _norm_faixa(t):
        """Nome da faixa sem acento, sem "(Clipe Oficial)", "[id]" etc., para achar o vídeo e a música da mesma música."""
        import unicodedata
        t = unicodedata.normalize("NFD", str(t or "")).encode("ascii", "ignore").decode().lower()
        t = re.sub(r"\.[a-z0-9]{2,4}$", "", t)
        t = re.sub(r"\[[^\]]*\]|\([^)]*\)", " ", t)
        t = re.sub(r"\b(clipe|videoclipe|oficial|official|video|music|lyric|lyrics|audio|hd|4k)\b", " ", t)
        return re.sub(r"[^a-z0-9]+", " ", t).strip()

    @classmethod
    def _mesma_faixa(cls, a, b):
        na, nb = cls._norm_faixa(a), cls._norm_faixa(b)
        if min(len(na), len(nb)) < 4:
            return False
        if na in nb or nb in na:
            return True
        pa, pb = {w for w in na.split() if len(w) > 2}, {w for w in nb.split() if len(w) > 2}
        menor = min(len(pa), len(pb))
        return menor >= 2 and len(pa & pb) >= max(2, round(menor * 0.75))

    def _par_junto(self, it):
        """Vídeo e música da mesma faixa baixados juntos (o mesmo link com "vídeo e música juntos",
        ou o link do clipe e a música na mesma leva): quando os dois ficam prontos, sincroniza
        (se a pessoa marcou "Sincronizar com a música" ou ligou nas Configurações) ou oferece o botão."""
        lote = it.get("lote") or {}
        arq = it.get("arquivo") or ""
        if not lote.get("junto_id") or not arq or not os.path.isfile(arq):
            return
        import conversor
        lado = conversor.tipo_de(arq)
        if lado not in ("video", "audio"):
            return
        eu = {"arquivo": arq, "url": it.get("url") or "", "titulo": it.get("titulo") or os.path.basename(arq),
              "sinc": bool(lote.get("sincronizar"))}
        outro_lado = "audio" if lado == "video" else "video"
        with self._lock:
            leva = self.__dict__.setdefault("_pares_junto", {}).setdefault(lote["junto_id"], {"video": [], "audio": []})
            cands = leva[outro_lado]
            par = next((c for c in cands if eu["url"] and c["url"] == eu["url"]), None) or \
                next((c for c in cands if self._mesma_faixa(c["titulo"], eu["titulo"])
                      or self._mesma_faixa(os.path.basename(c["arquivo"]), os.path.basename(arq))), None)
            if not par:
                leva[lado].append(eu)
                return
            cands.remove(par)
        video, audio = (arq, par["arquivo"]) if lado == "video" else (par["arquivo"], arq)
        titulo = eu["titulo"] if lado == "video" else par["titulo"]
        if eu["sinc"] or par["sinc"] or self._cfg.get("sincronizar_auto"):
            self.sincronizar_par(video, audio)
        else:
            self._emitir("sinc", fase="oferta", video=video, audio=audio, titulo=titulo)

    def sincronizar_par(self, video, audio):
        """Sincroniza em segundo plano (uma de cada vez), avisando a tela pelo evento "sinc"."""
        import sincronizar
        sid = uuid.uuid4().hex[:8]
        titulo = os.path.splitext(os.path.basename(video))[0]
        self._emitir("sinc", fase="fila", id=sid, titulo=titulo)

        def rodar():
            with self.__dict__.setdefault("_sinc_lock", threading.Lock()):
                def prog(texto, pct=None):
                    self._emitir("sinc", fase="andando", id=sid, titulo=titulo, texto=texto, pct=pct)
                try:
                    r = sincronizar.sincronizar([video, audio], {}, "", prog)
                    self._emitir("sinc", fase="pronto", id=sid, titulo=titulo, arquivo=r["criados"][0],
                                 texto=" · ".join(x["texto"] for x in r["relatorio"]))
                    self._log(f"Sincronizado: {os.path.basename(r['criados'][0])}", "ok")
                except Exception as e:  # noqa: BLE001
                    self._emitir("sinc", fase="erro", id=sid, titulo=titulo, texto=str(e)[:300])
                    self._log(f"Sincronizar {titulo}: {str(e)[:200]}", "aviso")
        threading.Thread(target=rodar, daemon=True).start()
        return {"ok": True, "id": sid}

    def _registrar(self, it):
        e = {"id": uuid.uuid4().hex[:12], "titulo": it.get("titulo") or "", "arquivo": it.get("arquivo") or "",
             "pasta": it.get("pasta") or "", "tipo": it["tipo"], "url": it.get("url") or "",
             "refazer": it.get("refazer") or it.get("url") or "", "miniatura": it.get("miniatura") or "",
             "data": time.strftime("%Y-%m-%d %H:%M"), "tamanho": 0}
        try:
            e["tamanho"] = os.path.getsize(e["arquivo"]) if e["arquivo"] else 0
        except OSError:
            pass
        with self._hist_lock:
            h = carregar_historico()
            h.append(e)
            salvar_historico(h)

    def mostrar_arquivo(self, caminho):
        """Abre a pasta do arquivo com ele já selecionado."""
        if not caminho:
            return "Arquivo não encontrado."
        if not os.path.exists(caminho):
            pasta = os.path.dirname(caminho)
            return self.abrir_pasta(pasta) if os.path.isdir(pasta) else "O arquivo foi apagado ou movido."
        if os.name == "nt":
            subprocess.Popen(["explorer", "/select,", os.path.normpath(caminho)])
            return True
        return self.abrir_pasta(os.path.dirname(caminho))

    # ---------------------------------------------------------------- área de transferência e aviso
    def area_transferencia(self):
        """Texto copiado (só no Windows), para o app oferecer o link que você copiou."""
        if os.name != "nt":
            return ""
        try:
            u32, k32 = ctypes.windll.user32, ctypes.windll.kernel32
            u32.GetClipboardData.restype = ctypes.c_void_p
            k32.GlobalLock.restype = ctypes.c_void_p
            k32.GlobalLock.argtypes = [ctypes.c_void_p]
            k32.GlobalUnlock.argtypes = [ctypes.c_void_p]
            if not u32.IsClipboardFormatAvailable(13) or not u32.OpenClipboard(None):
                return ""
            try:
                h = u32.GetClipboardData(13)          # CF_UNICODETEXT
                if not h:
                    return ""
                ptr = k32.GlobalLock(h)
                try:
                    texto = ctypes.wstring_at(ptr) if ptr else ""
                finally:
                    k32.GlobalUnlock(h)
            finally:
                u32.CloseClipboard()
            return texto.strip()[:4000]
        except Exception:  # noqa: BLE001
            return ""

    def piscar(self):
        """Faz o ícone do Baixador piscar na barra de tarefas até você voltar para ele."""
        if os.name != "nt":
            return False
        try:
            from ctypes import wintypes

            class FLASHWINFO(ctypes.Structure):
                _fields_ = [("cbSize", wintypes.UINT), ("hwnd", wintypes.HWND), ("dwFlags", wintypes.DWORD),
                            ("uCount", wintypes.UINT), ("dwTimeout", wintypes.DWORD)]
            hwnd = ctypes.windll.user32.FindWindowW(None, APP_NOME)
            if not hwnd:
                return False
            fi = FLASHWINFO(ctypes.sizeof(FLASHWINFO), hwnd, 0x3 | 0xC, 0, 0)   # tudo, até ganhar o foco
            ctypes.windll.user32.FlashWindowEx(ctypes.byref(fi))
            return True
        except Exception:  # noqa: BLE001
            return False

    def notificar(self, titulo, texto):
        """Aviso do Windows (canto da tela) quando termina com o app minimizado."""
        if os.name != "nt":
            return False
        try:
            def x(t):
                return (str(t).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
                        .replace('"', "&quot;"))[:300]
            xml = (f'<toast><visual><binding template="ToastGeneric"><text>{x(titulo)}</text>'
                   f'<text>{x(texto)}</text></binding></visual></toast>')
            return self._toast(xml)
        except Exception:  # noqa: BLE001
            return False

    def _registrar_aumid(self):
        import winreg
        chave = rf"Software\Classes\AppUserModelId\{AUMID}"
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, chave) as k:
            winreg.SetValueEx(k, "DisplayName", 0, winreg.REG_SZ, APP_NOME)
            icone = recurso("icone.png")
            if icone:
                winreg.SetValueEx(k, "IconUri", 0, winreg.REG_SZ, os.path.abspath(icone))

    def _toast(self, xml):
        try:
            self._registrar_aumid()
            ps = ("[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] > $null;"
                  "[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime] > $null;"
                  "$d = New-Object Windows.Data.Xml.Dom.XmlDocument;"
                  f"$d.LoadXml('{xml.replace(chr(39), chr(39) * 2)}');"
                  "$t = New-Object Windows.UI.Notifications.ToastNotification $d;"
                  f"[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('{AUMID}').Show($t)")
            cod = base64.b64encode(ps.encode("utf-16-le")).decode()
            subprocess.Popen(["powershell", "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden",
                              "-EncodedCommand", cod], creationflags=0x08000000)
            return True
        except Exception:  # noqa: BLE001
            return False

    def infos_soltos(self, caminhos):
        """Arquivos arrastados para a janela (pastas: os arquivos de dentro)."""
        lista = []
        for c in caminhos or []:
            if os.path.isdir(c):
                lista += sorted(os.path.join(c, n) for n in os.listdir(c)
                                if os.path.isfile(os.path.join(c, n)))[:500]
            elif os.path.isfile(c):
                lista.append(c)
        return self._infos(lista)

    def ler_lista(self, caminho):
        try:
            return {"linhas": ler_lista_arquivo(caminho), "arquivo": os.path.basename(caminho)}
        except Exception as e:  # noqa: BLE001
            return {"erro": f"Não consegui ler o arquivo: {e}"}

    def info_video(self, url):
        """Título, duração e miniatura de um link, sem baixar (para a prévia e a barra do trecho)."""
        url = (url or "").strip()
        if not re.match(r"https?://", url, re.I):
            return {"erro": "Isso não é um link de vídeo."}
        opts = {"quiet": True, "no_warnings": True, "skip_download": True, "noplaylist": True,
                "logger": _LoggerMudo(),
                "js_runtimes": {"deno": {"path": self._deno} if self._deno else {}, "node": {}}}
        try:
            with yt_dlp.YoutubeDL(opts) as y:
                i = y.extract_info(url, download=False, process=False)
        except Exception as e:  # noqa: BLE001
            return {"erro": limpar_erro(e)[:200]}
        if not i or i.get("_type") in ("playlist", "multi_video"):
            return {"erro": "Esse link é uma playlist. A prévia funciona com um vídeo só."}
        mini = i.get("thumbnail")
        if not mini and i.get("thumbnails"):
            mini = (i["thumbnails"][-1] or {}).get("url")
        return {"titulo": i.get("title") or "", "duracao": i.get("duration"), "miniatura": mini or "",
                "site": i.get("extractor_key") or "", "id": i.get("id") or ""}

    def iniciar(self, p):
        """p = {linhas, tipo, formato, pasta, playlist, legendas, corte: {inicio, fim} | null}"""
        linhas = [l.strip() for l in p.get("linhas") or [] if l.strip()]
        if not linhas:
            return {"erro": "Cole pelo menos um link ou o nome de uma música."}
        pasta = p.get("pasta") or ""
        do_celular = p.get("_celular")              # 0.44: pedido feito pela página do celular
        if do_celular:
            pasta = self._pastas()["videos"]
        padrao = pasta
        if self._cfg.get("perguntar_pasta", False) and not do_celular and not p.get("_agendado"):
            pasta = self._onde_salvar(pasta)
            if not pasta:
                return {"erro": "Cancelado: nenhuma pasta escolhida.", "cancelado": True}
        try:
            os.makedirs(pasta, exist_ok=True)
        except OSError as e:
            return {"erro": f"Pasta inválida: {e}"}
        escolhida = pasta
        tipo = p.get("tipo") if p.get("tipo") in FORMATOS else "Vídeo"
        formato = p.get("formato") if p.get("formato") in FORMATOS[tipo] else next(iter(FORMATOS[tipo]))
        pasta_musica = pasta
        if not self._cfg.get("perguntar_pasta", False) or do_celular:      # 0.41: cada tipo na sua pasta (Configurações → Onde salvar)
            pp = self._pastas()
            pasta_musica = pp["musicas"]
            pasta = pp["musicas"] if tipo == "Áudio" else pp["videos"]
            try:
                os.makedirs(pasta, exist_ok=True)
                os.makedirs(pasta_musica, exist_ok=True)
            except OSError as e:
                return {"erro": f"Pasta inválida: {e}"}

        corte = None
        if p.get("corte"):
            try:
                ini = ler_tempo(p["corte"].get("inicio")) or 0
                fim = ler_tempo(p["corte"].get("fim"))
            except ValueError:
                return {"erro": "Tempo inválido. Use minutos:segundos (ex.: 1:30)."}
            if fim is not None and fim <= ini:
                return {"erro": "O fim do trecho precisa ser depois do começo."}
            if ini == 0 and fim is None:
                return {"erro": "Digite o começo e/ou o fim do trecho, ou desligue o corte."}
            corte = (ini, fim)

        try:
            paralelos = max(1, min(3, int(p.get("paralelos") or self._cfg.get("paralelos") or 2)))
        except (TypeError, ValueError):
            paralelos = 2
        self._cfg.update({"pasta": padrao or pasta, "tipo": tipo, "formato": formato, "paralelos": paralelos})
        salvar_config(self._cfg)

        # monta a fila de trabalhos
        trabalhos, faixas_spotify, buscas = [], [], {}
        grupo = None                       # "# Nome" = nome da pasta das músicas seguintes
        for l in linhas:
            if l.startswith("#"):
                grupo = l.lstrip("#").strip() or None
                continue
            sp = spotify_id(l)
            if sp and sp[0] == "track":
                faixas_spotify.append(sp[1])
            elif sp:
                trabalhos.append(("spotify", sp))
            elif re.match(r"https?://", l, re.I):
                trabalhos.append(("url", l))
            else:
                buscas.setdefault(grupo, []).append(l)
        if faixas_spotify:
            trabalhos.append(("spotify_faixas", list(dict.fromkeys(faixas_spotify))))
        for grupo, lista in buscas.items():
            trabalhos.append(("buscas", (grupo, lista)))
        if not trabalhos:
            return {"erro": "Cole pelo menos um link ou nome de música."}

        base = {
            "quiet": True, "no_warnings": True, "noprogress": True,
            "windowsfilenames": True, "logger": _LoggerMudo(),
            "js_runtimes": {"deno": {"path": self._deno} if self._deno else {}, "node": {}},
        }
        if self._ffmpeg:
            base["ffmpeg_location"] = os.path.dirname(self._ffmpeg)

        opts = dict(base)
        opts.update(FORMATOS[tipo][formato])
        opts["noplaylist"] = not p.get("playlist")
        sufixo = ""
        if corte:
            ini, fim = corte
            opts["download_ranges"] = yt_dlp.utils.download_range_func(
                None, [(ini, fim if fim is not None else float("inf"))])
            opts["force_keyframes_at_cuts"] = True
            sufixo = f" (trecho {fmt_tempo(ini, True)}-{fmt_tempo(fim, True) if fim else 'fim'})"
        opts["outtmpl"] = os.path.join(pasta, "%(title)s [%(id)s]" + sufixo + ".%(ext)s")
        if p.get("legendas"):
            opts.update({"writesubtitles": True, "writeautomaticsub": True,
                         "subtitleslangs": ["pt.*", "en.*"]})

        fmt_musica = formato if tipo == "Áudio" else FORMATO_MUSICA_PADRAO
        opts_musica = dict(base)
        opts_musica.update(FORMATOS["Áudio"][fmt_musica])
        opts_musica["postprocessors"] = opts_musica["postprocessors"] + [
            {"key": "FFmpegMetadata", "add_metadata": True}]
        opts_musica["noplaylist"] = True

        # 0.55: vídeo e música do mesmo link ficam ligados, para sincronizar depois
        so_videos = [l for l in linhas if l.startswith("#") or (re.match(r"https?://", l, re.I) and not spotify_id(l))]
        # toda leva de Vídeo ganha um id: o clipe e a música da mesma faixa, baixados juntos, viram um par
        junto_id = p.get("_junto_id") or (uuid.uuid4().hex[:10] if tipo == "Vídeo" else "")
        enq = p.get("enquadrar") if tipo == "Vídeo" else None
        if not (isinstance(enq, dict) and enq.get("formato") in FORMATOS_TELA):
            enq = None
        lote = {"opts": opts, "opts_musica": opts_musica, "pasta": pasta, "pasta_musica": pasta_musica, "corte": corte,
                "tipo": tipo, "playlist": bool(p.get("playlist")),
                "enquadrar": enq, "gif": tipo == "GIF" or (tipo == "Vídeo" and formato == FORMATO_GIF),
                "gif_leve": tipo == "GIF" and "leve" in formato, "celular": do_celular, "junto_id": junto_id,
                "sincronizar": bool(p.get("sincronizar")),
                # 0.64: para continuar a fila se o app fechar no meio
                "pedido": {**{k: p.get(k) for k in ("tipo", "formato", "legendas", "corte", "enquadrar", "sincronizar",
                                                    "paralelos", "_junto_id")},
                           "tipo": tipo, "formato": formato, "_junto_id": junto_id, "pasta": escolhida,
                           "playlist": False, "junto": False, "_agendado": True}}
        with self._lock:
            somando = self._baixando
            if not self._baixando:
                self._nova_sessao()
            self._produtores += 1
            threading.Thread(target=self._produzir, args=(trabalhos, lote), daemon=True).start()
            self._garantir_trabalhadores(paralelos)
        # 0.54: "vídeo e música": os mesmos itens também em áudio (na pasta de Músicas)
        # (nomes e Spotify já saem em áudio: só os links de vídeo ganham a cópia em música)
        if p.get("junto") and tipo == "Vídeo" and not lote["gif"] and any(not l.startswith("#") for l in so_videos):
            guardado = (self._cfg.get("tipo"), self._cfg.get("formato"))
            self.iniciar({**p, "linhas": so_videos, "_junto_id": junto_id, "tipo": "Áudio", "formato": FORMATO_MUSICA_PADRAO, "junto": False, "enquadrar": None,
                          "legendas": False, "pasta": escolhida, "_agendado": True})
            self._cfg["tipo"], self._cfg["formato"] = guardado
            salvar_config(self._cfg)
        return {"ok": True, "somado": somando}

    # ---------------------------------------------------------------- arquivos (PDF e conversor)
    def _infos(self, caminhos):
        import conversor
        import ferramentas_pdf
        r = []
        for c in caminhos:
            d = conversor.info(c)
            if d["tipo"] == "pdf":
                try:
                    d.update({k: v for k, v in ferramentas_pdf.info(c).items() if k not in ("nome", "caminho")})
                except Exception:  # noqa: BLE001
                    pass
            r.append(d)
        return r

    def _dialogo(self, dlg, **kw):
        """Abre a janela de escolher arquivos/pasta. O pywebview recusa filtros com vírgula, ponto,
        hífen etc. no nome: limpa o nome e, se ainda assim der erro, abre sem filtro (nunca trava)."""
        ft = kw.get("file_types")
        if ft:
            limpos = []
            for f in ft:
                m = re.match(r"^(.*?)\s*\((.*)\)\s*$", f)
                if not m:
                    continue
                nome = re.sub(r"\s+", " ", re.sub(r"[^\w ]", " ", m.group(1))).strip() or "Arquivos"
                limpos.append(f"{nome} ({m.group(2).replace(' ', '')})")
            kw["file_types"] = tuple(limpos)
        try:
            return self._janela.create_file_dialog(dlg, **kw)
        except ValueError as e:
            diagnostico.passo(f"filtro da janela de arquivos recusado: {e}")
            kw.pop("file_types", None)
            return self._janela.create_file_dialog(dlg, **kw)

    def escolher_arquivos(self, tipo="pdf", multiplo=True):
        import webview
        dlg = getattr(getattr(webview, "FileDialog", None), "OPEN", None) or webview.OPEN_DIALOG
        filtros = {
            "pdf": ("Arquivos PDF (*.pdf)",),
            "zip": ("Arquivos ZIP (*.zip)",),
            "imagem": ("Imagens (*.jpg;*.jpeg;*.png;*.bmp;*.gif;*.tif;*.tiff;*.webp;*.heic)",),
            "arte": ("Logo ou arte (*.png;*.jpg;*.jpeg;*.webp;*.tif;*.tiff;*.bmp;*.heic;*.pdf;*.svg)",),
            "video": ("Vídeos (*.mp4;*.mkv;*.mov;*.avi;*.webm;*.wmv;*.m4v;*.3gp;*.flv;*.ts)",),
            "visual": ("Imagens GIFs e vídeos (*.gif;*.jpg;*.jpeg;*.png;*.webp;*.bmp;*.heic;*.mp4;*.mkv;*.mov;"
                       "*.avi;*.webm;*.wmv;*.m4v;*.3gp)",),
            "midia": ("Vídeos e músicas (*.mp4;*.mkv;*.mov;*.avi;*.webm;*.wmv;*.m4v;*.3gp;*.mp3;*.m4a;"
                      "*.wav;*.flac;*.ogg;*.opus;*.wma;*.aac)",),
            "comprimivel": ("Vídeos músicas imagens PDF e Office (*.mp4;*.mkv;*.mov;*.avi;*.webm;*.wmv;*.m4v;"
                            "*.3gp;*.mp3;*.m4a;*.wav;*.flac;*.ogg;*.opus;*.wma;*.aac;*.jpg;*.jpeg;*.png;*.webp;"
                            "*.gif;*.tif;*.tiff;*.heic;*.pdf;*.docx;*.xlsx;*.pptx;*.odt;*.ods;*.odp;*.epub)",),
        }.get(tipo, ())
        r = self._dialogo(dlg, allow_multiple=bool(multiplo),
                                            file_types=filtros + ("Todos os arquivos (*.*)",))
        if not r:
            return []
        lista = [r] if isinstance(r, str) else list(r)
        if tipo in ("pdf", "imagem"):
            import ferramentas_pdf
            return [ferramentas_pdf.info(c) for c in lista]
        return self._infos(lista)

    def abrir_arquivo(self, caminho):
        if not caminho or not os.path.exists(caminho):
            return "Arquivo não encontrado."
        try:
            if os.name == "nt":
                os.startfile(caminho)  # noqa: S606
            elif sys.platform == "darwin":
                subprocess.Popen(["open", caminho])
            else:
                subprocess.Popen(["xdg-open", caminho])
            return True
        except OSError as e:
            return str(e)

    def _resultado(self, criados):
        saida = []
        for c in criados:
            try:
                tam = os.path.getsize(c)
            except OSError:
                tam = 0
            saida.append({"caminho": c, "nome": os.path.basename(c), "tamanho": tam, "pasta": os.path.dirname(c)})
        return saida

    def pdf_executar(self, ferramenta, arquivos, opcoes, destino=""):
        import ferramentas_pdf
        if self._ocupado or self._baixando:
            return {"erro": "Espere a tarefa atual terminar."}
        self._ocupado, self._ferr_cancelar = True, False
        if ferramenta.startswith("f_"):
            import ferramentas_extra
            ferramentas_extra.usar_realesrgan(achar_binario("realesrgan-ncnn-vulkan", "realesrgan"))
            modulo = ferramentas_extra
        else:
            modulo = ferramentas_pdf

        def progresso(texto, pct=None):
            self._emitir("pdf_status", texto=texto, pct=pct)

        def rodar():
            try:
                if modulo is ferramentas_pdf:
                    criados = modulo.executar(ferramenta, arquivos, opcoes, destino, progresso)
                else:
                    criados = modulo.executar(ferramenta, arquivos, opcoes, destino, progresso,
                                              lambda: self._ferr_cancelar)
                aviso, orig, relatorio = "", None, None
                if isinstance(criados, dict):
                    aviso, orig = criados.get("aviso") or "", criados.get("tamanho_original")
                    relatorio = criados.get("relatorio")
                    criados = criados.get("criados") or []
                if orig is None:
                    orig = sum(os.path.getsize(a) for a in arquivos if os.path.exists(a))
                self._emitir("pdf_fim", ok=True, arquivos=self._resultado(criados), tamanho_original=orig,
                             aviso=aviso, relatorio=relatorio)
            except ferramentas_pdf.ErroPDF as e:
                self._emitir("pdf_fim", ok=False, erro=str(e))
            except Exception as e:  # noqa: BLE001
                self._emitir("pdf_fim", ok=False, erro=f"Algo deu errado: {str(e)[:200]}")
            finally:
                self._ocupado = False

        threading.Thread(target=rodar, daemon=True).start()
        return {"ok": True}

    def ferr_cancelar(self):
        self._ferr_cancelar = True
        return True

    # ------------------------------------------------------------ prévia do "Formato do vídeo"
    def previa_link(self, url):
        """Prévia na hora de um link (antes de baixar): o vídeo toca direto do site, passando pelo
        servidor local. Devolve {url, titulo, duracao, w, h, miniatura} ou {erro, miniatura}."""
        url = (url or "").strip()
        if not re.match(r"https?://", url, re.I):
            return {"erro": "Isso não é um link de vídeo."}
        opts = {"quiet": True, "no_warnings": True, "skip_download": True, "noplaylist": True,
                "logger": _LoggerMudo(),
                # um arquivo só com imagem e som (H.264 primeiro, que o navegador toca)
                # (o YouTube quase não tem mais esse arquivo: aí vai só a imagem, sem som)
                "format": ("b[height<=720][vcodec^=avc1][acodec!=none][protocol^=http]/"
                           "bv*[height<=720][vcodec^=avc1][protocol^=http]/b[height<=720][ext=mp4][protocol^=http]/"
                           "bv*[height<=720][ext=mp4][protocol^=http]/b[protocol^=http]/bv*[protocol^=http]/b"),
                "js_runtimes": {"deno": {"path": self._deno} if self._deno else {}, "node": {}}}
        try:
            with yt_dlp.YoutubeDL(opts) as y:
                i = y.extract_info(url, download=False)
        except Exception as e:  # noqa: BLE001
            return {"erro": limpar_erro(e)[:200]}
        if not i:
            return {"erro": "Não consegui ler este link."}
        if i.get("_type") in ("playlist", "multi_video"):
            ents = [e for e in (i.get("entries") or []) if e]
            if not ents:
                return {"erro": "Esse link é uma playlist."}
            i = ents[0]
        mini = i.get("thumbnail") or ((i.get("thumbnails") or [{}])[-1] or {}).get("url") or ""
        base = {"titulo": i.get("title") or "", "duracao": i.get("duration"), "miniatura": mini}
        direto = i.get("url")
        if not direto and i.get("requested_formats"):
            direto = i["requested_formats"][0].get("url")
        if not direto or (i.get("protocol") or "").startswith(("m3u8", "http_dash")):
            return {**base, "erro": "Este site não deixa tocar antes de baixar."}
        return {**base, "url": self._servidor.url_remota(direto, i.get("http_headers")),
                "w": i.get("width"), "h": i.get("height"), "som": (i.get("acodec") or "none") != "none"}

    def previa_video(self, caminho, leve=False):
        """URL para tocar o vídeo na prévia. leve=True: faz uma cópia pequena em MP4 (para formatos
        que o navegador não toca, como MKV/AVI/WMV ou HEVC)."""
        import conversor
        import reenquadrar
        if not caminho or not os.path.isfile(caminho):
            return {"erro": "Arquivo não encontrado."}
        try:
            vid = reenquadrar.info_video(caminho)
        except Exception:  # noqa: BLE001
            try:                                  # música (sem imagem)
                info_a = conversor.sondar(caminho)
                vid = {"dur": conversor._duracao(info_a), "w": 0, "h": 0, "fps": 0}
            except Exception as e:  # noqa: BLE001
                return {"erro": str(e)[:200]}
        info = {"dur": vid["dur"], "w": vid["w"], "h": vid["h"], "fps": vid["fps"], "audio": not vid["w"]}
        if not leve:
            return {"url": self._servidor.url(caminho), **info}
        import hashlib
        import tempfile
        st = os.stat(caminho)
        chave = hashlib.sha1(f"{os.path.abspath(caminho)}|{st.st_mtime}|{st.st_size}".encode()).hexdigest()[:16]
        pasta = os.path.join(tempfile.gettempdir(), "baixador_previa")
        os.makedirs(pasta, exist_ok=True)
        saida = os.path.join(pasta, chave + (".m4a" if not vid["w"] else ".mp4"))
        if not os.path.exists(saida):
            self._previa_gen_v += 1
            gen = self._previa_gen_v
            try:
                imagem = ["-map", "0:v:0", "-map", "0:a:0?", "-vf", "scale=-2:'min(480,ih)'", "-c:v", "libx264",
                          "-preset", "veryfast", "-crf", "28", "-pix_fmt", "yuv420p"] if vid["w"] else ["-vn", "-map", "0:a:0"]
                tmp = saida[:-4] + ".tmp" + saida[-4:]
                conversor._rodar_ffmpeg(
                    ["-i", caminho] + imagem + ["-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart", tmp],
                    vid["dur"], lambda t, p=None: self._emitir("previa_status", texto="Preparando a prévia… " +
                                                                (f"{p:.0f}%" if p is not None else ""), pct=p),
                    lambda: gen != self._previa_gen_v, "")
                os.replace(tmp, saida)
            except Exception as e:  # noqa: BLE001
                return {"erro": "Não consegui preparar a prévia: " + str(e)[:150]}
        return {"url": self._servidor.url(saida), **info}

    def previa_trajetoria(self, caminho, formato, ajustes=None):
        """Para onde a "câmera" vai em cada momento (modo Seguir), em frações de 0 a 1."""
        import reenquadrar
        self._previa_gen += 1
        gen = self._previa_gen
        try:
            vid = reenquadrar.info_video(caminho)
            ultimo = [0.0]

            def progresso(t, pct=None):
                if time.time() - ultimo[0] > 0.2:
                    ultimo[0] = time.time()
                    self._emitir("previa_status", texto="Calculando para onde a câmera vai… " +
                                 (f"{pct * 2.5:.0f}%" if pct is not None else ""), pct=None if pct is None else pct * 2.5)
            cx, cy = reenquadrar.trajetoria(caminho, vid, formato, progresso, lambda: gen != self._previa_gen,
                                            aj=ajustes)
        except reenquadrar.Cancelado:
            return {"cancelado": True}
        except Exception as e:  # noqa: BLE001
            return {"erro": str(e)[:200]}
        passo = max(1, int(round(vid["fps"] / 10)))
        return {"fps": vid["fps"] / passo, "x": [round(float(v) / vid["w"], 4) for v in cx[::passo]],
                "y": [round(float(v) / vid["h"], 4) for v in cy[::passo]]}

    def previa_ferramenta(self, ferramenta, caminho, opcoes, fx=0.5, fy=0.5):
        """Antes e depois de uma ferramenta (Comprimir, Diminuir, Aumentar) num arquivo."""
        import tempfile

        import ferramentas_extra
        self._previa_gen_f += 1
        gen = self._previa_gen_f
        pasta = os.path.join(tempfile.gettempdir(), "baixador_previa")
        os.makedirs(pasta, exist_ok=True)
        ferramentas_extra.usar_realesrgan(achar_binario("realesrgan-ncnn-vulkan", "realesrgan"))
        try:
            r = ferramentas_extra.previa(ferramenta, caminho, opcoes or {}, float(fx), float(fy), pasta,
                                         lambda: gen != self._previa_gen_f)
        except Exception as e:  # noqa: BLE001
            if gen != self._previa_gen_f or "Cancelado" in str(e):
                return {"cancelado": True}
            return {"erro": str(e)[:240]}
        if gen != self._previa_gen_f:
            return {"cancelado": True}
        if r.get("tipo") == "video":
            r["antes"], r["depois"] = self._servidor.url(r["antes"]), self._servidor.url(r["depois"])
        return r

    def previa_paginas(self, caminhos, opcoes):
        """Imagens → PDF: as primeiras páginas como vão ficar."""
        import shutil as _sh
        import tempfile

        import ferramentas_pdf
        pasta = tempfile.mkdtemp(prefix="baixador_pdfprev_")
        try:
            criados = ferramentas_pdf.executar("imagens_pdf", list(caminhos or [])[:6], opcoes or {}, pasta)
            pdfc = criados[0] if isinstance(criados, list) else criados
            return {"paginas": [ferramentas_pdf.miniatura(pdfc, i, 220) for i in range(min(6, len(caminhos or [])))]}
        except Exception as e:  # noqa: BLE001
            return {"erro": str(e)[:200]}
        finally:
            ferramentas_pdf._cache_docs.clear()
            _sh.rmtree(pasta, ignore_errors=True)

    def imagem_previa(self, caminho, lado=1400):
        """Foto em tamanho de tela (JPEG em base64) para clicar em cima, sem mexer no arquivo."""
        try:
            import base64
            import io

            from PIL import ImageOps

            import conversor
            im = ImageOps.exif_transpose(conversor._abrir_imagem(caminho))
            im.thumbnail((int(lado), int(lado)))
            if im.mode not in ("RGB", "L"):
                im = conversor._sem_transparencia(im.convert("RGBA"))
            buf = io.BytesIO()
            im.convert("RGB").save(buf, "JPEG", quality=85)
            return {"previa": "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()}
        except Exception as e:  # noqa: BLE001
            return {"erro": str(e)}

    def miniatura(self, caminho):
        """Imagem pequena (foto ou quadro do vídeo) para a lista de arquivos."""
        try:
            st = os.stat(caminho)
        except OSError:
            return ""
        chave = (caminho, st.st_mtime, st.st_size)
        if chave in self._minis:
            return self._minis[chave]
        import base64
        import io

        import conversor
        tipo = conversor.tipo_de(caminho)
        url = ""
        try:
            if tipo == "imagem":
                from PIL import ImageOps
                im = ImageOps.exif_transpose(conversor._abrir_imagem(caminho))
                im.thumbnail((112, 112))
                if im.mode not in ("RGB", "L"):
                    im = conversor._sem_transparencia(im.convert("RGBA"))
                buf = io.BytesIO()
                im.convert("RGB").save(buf, "JPEG", quality=80)
                url = "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()
            elif tipo == "video" and self._ffmpeg:
                dur = conversor._duracao(conversor.sondar(caminho)) or 0
                p = subprocess.run([self._ffmpeg, "-v", "error", "-ss", f"{dur * 0.1:.2f}", "-i", caminho, "-frames:v", "1",
                                    "-vf", "scale=112:112:force_original_aspect_ratio=decrease", "-f", "image2pipe",
                                    "-c:v", "mjpeg", "-q:v", "5", "-"], capture_output=True, timeout=20,
                                   creationflags=conversor.SEM_JANELA)
                if p.stdout:
                    url = "data:image/jpeg;base64," + base64.b64encode(p.stdout).decode()
        except Exception:  # noqa: BLE001
            url = ""
        if len(self._minis) > 60:
            self._minis.pop(next(iter(self._minis)))
        self._minis[chave] = url
        return url

    def baixar_link_ferramenta(self, url, corte=None):
        """Baixa um vídeo de um link (YouTube, Instagram, TikTok…) para usar no "Formato do vídeo".
        Vai para a pasta de downloads escolhida; o andamento chega pelo evento "link_ferr"."""
        url = (url or "").strip()
        if not re.match(r"https?://", url, re.I):
            return {"erro": "Cole o link de um vídeo (começando com http)."}
        if self._baixando_link:
            return {"erro": "Já estou baixando um link. Espere terminar."}
        pasta = self._cfg.get("pasta") or os.path.join(os.path.expanduser("~"), "Downloads")
        faixa = None
        if corte:
            try:
                ini = ler_tempo(corte.get("inicio")) or 0
                fim = ler_tempo(corte.get("fim"))
            except ValueError:
                return {"erro": "Tempo do trecho inválido."}
            if (ini or fim) and (fim is None or fim > ini):
                faixa = (ini, fim)
        self._baixando_link = True

        def gancho(d):
            if d.get("status") == "downloading":
                tot = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
                pct = d.get("downloaded_bytes", 0) * 100 / tot if tot else None
                self._emitir("link_ferr", fase="baixando", pct=pct,
                             texto="Baixando o vídeo… " + (f"{pct:.0f}%" if pct is not None else ""))

        def rodar():
            opts = {"quiet": True, "no_warnings": True, "noprogress": True, "windowsfilenames": True,
                    "logger": _LoggerMudo(), "noplaylist": True, "progress_hooks": [gancho],
                    "js_runtimes": {"deno": {"path": self._deno} if self._deno else {}, "node": {}},
                    # H.264 (avc1) primeiro: a prévia toca direto, sem cópia leve
                    "format": ("bv*[height<=1080][vcodec^=avc1]+ba[ext=m4a]/bv*[height<=1080]+ba/"
                               "b[height<=1080]/bv*+ba/b"),
                    "merge_output_format": "mp4",
                    "outtmpl": os.path.join(pasta, "%(title).120B [%(id)s]" + (
                        f" (trecho {fmt_tempo(faixa[0], True)}-{fmt_tempo(faixa[1], True) if faixa[1] else 'fim'})"
                        if faixa else "") + ".%(ext)s")}
            if faixa:
                opts["download_ranges"] = yt_dlp.utils.download_range_func(
                    None, [(faixa[0], faixa[1] if faixa[1] is not None else float("inf"))])
                opts["force_keyframes_at_cuts"] = True
            if self._ffmpeg:
                opts["ffmpeg_location"] = os.path.dirname(self._ffmpeg)
            try:
                os.makedirs(pasta, exist_ok=True)
                self._emitir("link_ferr", fase="baixando", pct=None, texto="Lendo o link…")
                cortado = bool(faixa)
                try:
                    with yt_dlp.YoutubeDL(opts) as y:
                        info = y.extract_info(url, download=True)
                except Exception:  # noqa: BLE001
                    if not faixa:
                        raise
                    # o site não deixou baixar só o pedaço: baixa inteiro (o corte é feito depois)
                    diagnostico.passo("link_ferr: trecho falhou, baixando inteiro")
                    cortado = False
                    opts.pop("download_ranges", None)
                    opts.pop("force_keyframes_at_cuts", None)
                    opts["outtmpl"] = os.path.join(pasta, "%(title).120B [%(id)s].%(ext)s")
                    self._emitir("link_ferr", fase="baixando", pct=None, texto="Baixando o vídeo inteiro…")
                    with yt_dlp.YoutubeDL(opts) as y:
                        info = y.extract_info(url, download=True)
                rd = (info or {}).get("requested_downloads") or []
                arquivo = (rd[-1].get("filepath") if rd else None) or (info or {}).get("filepath") or ""
                if not arquivo or not os.path.isfile(arquivo):
                    raise RuntimeError("o arquivo baixado não apareceu na pasta")
                self._emitir("link_ferr", fase="pronto", texto=f"✓ Baixado: {os.path.basename(arquivo)}",
                             arquivos=self._infos([arquivo]), cortado=cortado)
            except Exception as e:  # noqa: BLE001
                msg = re.sub(r"\x1b\[[0-9;]*m", "", str(e)).replace("ERROR: ", "")
                self._emitir("link_ferr", fase="erro", texto=f"Não consegui baixar: {msg[:200]}")
            finally:
                self._baixando_link = False

        threading.Thread(target=rodar, daemon=True).start()
        return {"ok": True}

    def whatsapp_numero(self, novo=None):
        """Número do próprio WhatsApp (fica só no config deste PC). novo="" apaga."""
        import ferramentas_extra
        if novo is not None:
            n = ferramentas_extra.numero_whatsapp(novo)
            if novo and not n:
                return {"erro": "Número inválido. Use DDD + número, ex.: 11 91234-5678."}
            self._cfg["whatsapp"] = n
            salvar_config(self._cfg)
        n = self._cfg.get("whatsapp") or ""
        return {"numero": n, "mostrar": (f"+{n[:2]} {n[2:4]} …{n[-4:]}" if n else "")}

    def figurinha_whatsapp(self, caminho, encaixe="inteiro"):
        """Cria a figurinha (se ainda não for uma) e manda para a própria conversa no WhatsApp do PC.
        Sem número salvo (ou sem o app): copia o arquivo e abre o WhatsApp."""
        import ferramentas_extra
        if not caminho or not os.path.isfile(caminho):
            return {"erro": "Arquivo não encontrado."}
        try:
            fig = caminho
            if not caminho.lower().endswith("(figurinha).webp"):
                fig = ferramentas_extra.figurinha_um(caminho, "", lambda *a: None, encaixe=encaixe)
            numero = self._cfg.get("whatsapp") or ""
            envio = ferramentas_extra.enviar_figurinha_para_mim(fig, numero) if numero else "copiado"
            if envio != "copiado":
                return {"ok": True, "arquivo": fig, "nome": os.path.basename(fig), "envio": envio,
                        "tamanho": os.path.getsize(fig)}
            aberto = ferramentas_extra.copiar_arquivo_e_abrir_whatsapp(fig)
            return {"ok": True, "arquivo": fig, "nome": os.path.basename(fig), "aberto": aberto,
                    "envio": "copiado", "tamanho": os.path.getsize(fig)}
        except Exception as e:  # noqa: BLE001
            return {"erro": f"Não consegui criar a figurinha: {str(e)[:150]}"}

    # ------------------------------------------------------------ atualização automática
    def atualizacao_verificar(self):
        import urllib.error
        import urllib.request
        atual = numero_build()
        base = {"atual": atual, "windows": os.name == "nt", "dev": atual == 0}
        try:
            req = urllib.request.Request(f"https://api.github.com/repos/{REPO_ATUALIZACAO}/releases/latest",
                                         headers={"User-Agent": "Baixador", "Accept": "application/vnd.github+json"})
            with urllib.request.urlopen(req, timeout=15) as r:
                dados = json.load(r)
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return {**base, "erro": "Não achei a página de versões (ela precisa estar pública no GitHub)."}
            return {**base, "erro": f"O GitHub respondeu com erro {e.code}. Tente mais tarde."}
        except Exception:  # noqa: BLE001
            return {**base, "erro": "Sem internet, ou o GitHub não respondeu. Tente mais tarde."}
        m = re.match(r"v?(?:0\.)?(\d+)$", dados.get("tag_name") or "")     # "v0.12" (ou o antigo "v11")
        nova = int(m.group(1)) if m else 0
        exe = next((x for x in dados.get("assets") or [] if (x.get("name") or "").lower().endswith(".exe")), None)
        self._atualizacao = {"nova": nova, "url": exe and exe.get("browser_download_url"),
                             "tamanho": exe and exe.get("size"), "digest": (exe or {}).get("digest") or ""}
        notas = []                     # novidades da versão (lista "- ..." do NOVIDADES.md publicado junto)
        for linha in (dados.get("body") or "").splitlines():
            linha = linha.strip()
            if re.match(r"[-*•]\s+\S", linha):
                notas.append(re.sub(r"\*\*|__|`", "", linha[1:].strip())[:160])
        return {**base, "nova": nova, "tem": bool(exe) and nova > atual > 0,
                "tamanho": (exe or {}).get("size") or 0, "data": (dados.get("published_at") or "")[:10],
                "pagina": dados.get("html_url") or "", "notas": notas[:5]}

    def atualizacao_instalar(self):
        """Baixa o instalador novo, confere, roda em modo silencioso e fecha o app (ele abre de novo sozinho)."""
        info = self._atualizacao
        if not info or not info.get("url"):
            return {"erro": "Procure a atualização primeiro."}
        self._atualizacao_antes = dict(info)
        if os.name != "nt":
            return {"erro": "A atualização automática só funciona no Windows."}
        if self._baixando:
            return {"erro": "Espere os downloads terminarem (ou cancele) antes de atualizar."}

        def rodar():
            import hashlib
            import tempfile
            import urllib.request
            # Confere de novo qual é a mais nova AGORA: se saiu outra versão desde que o app abriu,
            # baixa direto ela (pula as do meio), em vez de instalar uma e logo pedir outra.
            self._emitir("atualizacao", fase="baixando", pct=0, texto="Procurando a versão mais nova…")
            novo = self.atualizacao_verificar()
            info = self._atualizacao if novo.get("tem") and (self._atualizacao or {}).get("url") else self._atualizacao_antes
            pasta = os.path.join(tempfile.gettempdir(), "baixador_atualizacao")
            os.makedirs(pasta, exist_ok=True)
            destino = os.path.join(pasta, f"Instalar Baixador 0.{info['nova']}.exe")
            try:
                req = urllib.request.Request(info["url"], headers={"User-Agent": "Baixador"})
                soma = hashlib.sha256()
                with urllib.request.urlopen(req, timeout=30) as r, open(destino + ".parte", "wb") as f:
                    total = int(r.headers.get("Content-Length") or info.get("tamanho") or 0)
                    feito, ultimo = 0, 0.0
                    while True:
                        bloco = r.read(1 << 18)
                        if not bloco:
                            break
                        f.write(bloco)
                        soma.update(bloco)
                        feito += len(bloco)
                        if time.time() - ultimo > 0.25:
                            ultimo = time.time()
                            pct = feito * 100 / total if total else None
                            self._emitir("atualizacao", fase="baixando", pct=pct,
                                         texto=f"Baixando a versão 0.{info['nova']}… " + (f"{pct:.0f}%" if pct is not None else ""))
                if total and feito < total:
                    raise RuntimeError("o download parou no meio")
                dig = info.get("digest") or ""
                if dig.startswith("sha256:") and dig[7:].lower() != soma.hexdigest():
                    raise RuntimeError("o arquivo baixado veio diferente do original")
                os.replace(destino + ".parte", destino)
            except Exception as e:  # noqa: BLE001
                try:
                    os.remove(destino + ".parte")
                except OSError:
                    pass
                self._emitir("atualizacao", fase="erro", texto=f"Não consegui baixar a atualização: {e}")
                return
            self._emitir("atualizacao", fase="instalando", pct=100, texto="Instalando… o Baixador vai fechar e abrir de novo sozinho.")
            # Um "ajudante" do Windows (PowerShell escondido) espera este app fechar, roda o instalador sem
            # janela nenhuma (/VERYSILENT), espera terminar e abre o Baixador de novo. O app sai na hora, sem
            # fechar a janela pelo .NET (era isso que mostrava o erro 'master').
            exe = sys.executable if getattr(sys, "frozen", False) else ""
            q = lambda t: "'" + str(t).replace("'", "''") + "'"     # noqa: E731  (texto entre aspas no PowerShell)
            ps = (f"Wait-Process -Id {os.getpid()} -Timeout 30 -ErrorAction SilentlyContinue; "
                  # -PassThru + WaitForExit: espera só o instalador (o "-Wait" esperaria também o app que ele abre)
                  f"$p = Start-Process -FilePath {q(destino)} -ArgumentList '/VERYSILENT','/SUPPRESSMSGBOXES','/NORESTART' -PassThru; "
                  "$p.WaitForExit(); "
                  "Start-Sleep -Seconds 2; ")
            if exe:
                ps += f"Start-Process -FilePath {q(exe)} -ArgumentList '--atualizado'"
            try:
                subprocess.Popen(["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                                  "-WindowStyle", "Hidden", "-Command", ps],
                                 creationflags=0x08000000 | 0x00000200, close_fds=True)   # SEM JANELA + NEW_PROCESS_GROUP
            except OSError:
                try:     # sem PowerShell: roda o instalador direto (ele mesmo abre o app no fim)
                    subprocess.Popen([destino, "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART"],
                                     creationflags=0x00000008 | 0x00000200, close_fds=True)
                except OSError as e:
                    self._emitir("atualizacao", fase="erro", texto=f"Não consegui abrir o instalador: {e}")
                    return
            time.sleep(0.4)
            os._exit(0)

        threading.Thread(target=rodar, daemon=True).start()
        return {"ok": True}

    # ------------------------------------------------------------ Design (em teste)
    def design_fontes_google(self, forcar=False):
        import design
        try:
            return {"itens": design.fontes_google(bool(forcar))}
        except design.ErroDesign as e:
            return {"erro": str(e)}
        except Exception as e:  # noqa: BLE001
            return {"erro": f"Não consegui carregar a lista: {str(e)[:150]}"}

    def design_fontes_pc(self):
        import design
        try:
            return {"itens": design.fontes_pc(True)}
        except Exception as e:  # noqa: BLE001
            return {"erro": f"Não consegui ler as fontes do PC: {str(e)[:150]}"}

    def design_instalar(self, familia):
        import design
        try:
            arqs = design.instalar_google(familia)
            return {"ok": True, "n": len(arqs)}
        except design.ErroDesign as e:
            return {"erro": str(e)}
        except Exception as e:  # noqa: BLE001
            return {"erro": f"Não consegui instalar: {str(e)[:150]}"}

    def design_instalar_arquivos(self, caminhos):
        import design
        fontes = [c for c in caminhos or [] if os.path.isfile(c) and c.lower().endswith((".ttf", ".otf", ".ttc"))]
        if not fontes:
            return {"erro": "Nenhum arquivo de fonte (.ttf, .otf)."}
        try:
            return {"ok": True, "n": len(design.instalar_arquivos(fontes))}
        except Exception as e:  # noqa: BLE001
            return {"erro": f"Não consegui instalar: {str(e)[:150]}"}

    def design_baixar_fonte(self, familia):
        import design
        try:
            base = self._onde_salvar(os.path.join(design.pasta_downloads(), "Fontes"))
            if not base:
                return {"erro": "Cancelado: nenhuma pasta escolhida.", "cancelado": True}
            pasta = os.path.join(base, re.sub(r'[<>:"/\\|?*]', "_", familia))
            arqs = design.baixar_familia(familia, pasta)
            return {"ok": True, "pasta": pasta, "n": len(arqs)}
        except design.ErroDesign as e:
            return {"erro": str(e)}
        except Exception as e:  # noqa: BLE001
            return {"erro": f"Não consegui baixar: {str(e)[:150]}"}

    def _design_imagem(self, origem):
        import design
        try:
            im = design.abrir_imagem(origem)
        except Exception:  # noqa: BLE001
            return {"erro": "Não consegui abrir essa imagem."}
        caminho = origem
        if isinstance(origem, str) and origem.startswith("data:"):
            import tempfile
            caminho = os.path.join(tempfile.gettempdir(), f"baixador_colada_{uuid.uuid4().hex[:8]}.png")
            im.save(caminho, "PNG")
        return {"caminho": caminho, "nome": os.path.basename(caminho), "previa": design.previa(im),
                "w": im.size[0], "h": im.size[1]}

    def design_fontes_site(self, site, busca="", texto="", pagina=1):
        import design
        try:
            return design.fontes_site(site, busca, texto, pagina)
        except design.ErroDesign as e:
            return {"erro": str(e)}
        except Exception as e:  # noqa: BLE001
            return {"erro": f"Não consegui carregar a lista: {str(e)[:150]}"}

    def design_instalar_site(self, site, ident, nome=""):
        import design
        try:
            return {"ok": True, "n": len(design.instalar_site(site, ident, nome))}
        except design.ErroDesign as e:
            return {"erro": str(e)}
        except Exception as e:  # noqa: BLE001
            return {"erro": f"Não consegui instalar: {str(e)[:150]}"}

    def design_baixar_site(self, site, ident, nome=""):
        import design
        try:
            base = self._onde_salvar(os.path.join(design.pasta_downloads(), "Fontes"))
            if not base:
                return {"erro": "Cancelado: nenhuma pasta escolhida.", "cancelado": True}
            pasta = os.path.join(base, re.sub(r'[<>:"/\\|?*]', "_", nome or ident).strip(". ") or ident)
            arqs = design.baixar_fonte_site(site, ident, pasta, nome)
            return {"ok": True, "pasta": pasta, "n": len(arqs)}
        except design.ErroDesign as e:
            return {"erro": str(e)}
        except Exception as e:  # noqa: BLE001
            return {"erro": f"Não consegui baixar: {str(e)[:150]}"}

    def design_previa_site(self, site, ident):
        """Endereço local do arquivo da fonte, para a amostra (Font Squirrel não tem imagem pronta)."""
        import design
        try:
            return {"url": self._servidor.url(design.previa_site(site, ident))}
        except Exception as e:  # noqa: BLE001
            return {"erro": str(e)[:150]}

    def design_texturas(self, site, busca="", categoria="", pagina=1, ordem="pop"):
        import design
        try:
            return design.texturas(site, busca, categoria, int(pagina or 1), ordem)
        except design.ErroDesign as e:
            return {"erro": str(e)}
        except Exception as e:  # noqa: BLE001
            return {"erro": f"Não consegui carregar as texturas: {str(e)[:150]}"}

    # ---------------------------------------------------------------- CAD: blocos e imagem -> DXF
    # ---------------------------------------------------------------- texto
    def texto_corrigir(self, txt, idioma="pt-BR"):
        import texto
        try:
            return {"achados": texto.corrigir(txt, idioma)}
        except texto.ErroTexto as e:
            return {"erro": str(e)}
        except Exception as e:  # noqa: BLE001
            return {"erro": f"Não consegui corrigir: {str(e)[:150]}"}

    def texto_ler(self, caminho):
        """Texto de um .txt, .md, .docx ou .pdf, para as ferramentas de texto."""
        import texto
        try:
            return {"texto": texto.ler_arquivo(caminho), "nome": os.path.basename(caminho)}
        except texto.ErroTexto as e:
            return {"erro": str(e)}
        except Exception as e:  # noqa: BLE001
            return {"erro": f"Não consegui ler o arquivo: {str(e)[:150]}"}

    def texto_abrir(self):
        import webview
        tipo = getattr(getattr(webview, "FileDialog", None), "OPEN", None) or webview.OPEN_DIALOG
        r = self._dialogo(tipo, file_types=("Textos (*.docx;*.txt;*.md;*.pdf;*.odt;*.rtf)", "Todos os arquivos (*.*)"))
        if not r:
            return None
        return self.texto_ler(r[0] if isinstance(r, (list, tuple)) else r)

    def texto_estrutura(self, txt):
        import texto
        return [{"nivel": b["nivel"], "texto": b["texto"], "especial": b["especial"]}
                for b in texto.estrutura(txt) if b["tipo"] == "titulo"]

    def texto_trabalho(self, txt, dados):
        """Trabalho nas normas ABNT, em Word (e PDF, se tiver o Word no PC)."""
        import design
        import texto
        pasta = self._onde_salvar(os.path.join(design.pasta_downloads(), "Textos"))
        if not pasta:
            return {"erro": "Cancelado: nenhuma pasta escolhida.", "cancelado": True}
        try:
            caminho = texto.trabalho_abnt(txt, dados or {}, pasta)
        except texto.ErroTexto as e:
            return {"erro": str(e)}
        except Exception as e:  # noqa: BLE001
            return {"erro": f"Não consegui criar o trabalho: {str(e)[:150]}"}
        arquivos, aviso = [caminho], ""
        try:
            import office
            if os.name == "nt" and office.disponiveis().get("word"):
                pdf = os.path.splitext(caminho)[0] + ".pdf" if (dados or {}).get("pdf") else None
                office.word_atualizar(caminho, pdf)
                if pdf and os.path.exists(pdf):
                    arquivos.append(pdf)
            else:
                aviso = ("Ao abrir no Word, clique em “Sim” para atualizar: assim os números de página aparecem "
                         "no sumário. (Sem o Word no computador, o PDF não é feito aqui; use Converter.)")
        except Exception as e:  # noqa: BLE001
            aviso = f"O trabalho foi salvo, mas não consegui atualizar o sumário pelo Word ({str(e)[:100]})."
        return {"arquivos": self._resultado(arquivos), "aviso": aviso}

    def texto_parafrasear(self, txt, forca="media"):
        import texto
        try:
            return {"pedacos": texto.parafrasear(txt, forca)}
        except texto.ErroTexto as e:
            return {"erro": str(e)}
        except Exception as e:  # noqa: BLE001
            return {"erro": f"Não consegui reescrever: {str(e)[:150]}"}

    def texto_salvar(self, txt, formato="docx", nome=""):
        import design
        import texto
        pasta = self._onde_salvar(os.path.join(design.pasta_downloads(), "Textos"))
        if not pasta:
            return {"erro": "Cancelado: nenhuma pasta escolhida.", "cancelado": True}
        try:
            c = texto.salvar(txt, formato, pasta, nome)
            return {"arquivos": self._resultado([c])}
        except texto.ErroTexto as e:
            return {"erro": str(e)}
        except Exception as e:  # noqa: BLE001
            return {"erro": f"Não consegui salvar: {str(e)[:150]}"}

    def cad_blocos(self):
        import cad
        return {"itens": cad.lista(), "dwg": cad.odafc_instalado(), "instalavel": os.name == "nt"}

    def cad_previa(self, ident, medidas=None):
        import cad
        try:
            return {"svg": cad.svg(ident, cad.desenho(ident, medidas or {})), "nome": cad.nome_com_medidas(ident, medidas or {})}
        except Exception as e:  # noqa: BLE001
            return {"erro": str(e)[:200]}

    def cad_instalar_dwg(self):
        """Baixa e instala o ODA File Converter (grátis). O Windows pede permissão de administrador."""
        import cad
        if cad.odafc_instalado():
            return {"ok": True}
        try:
            cad.instalar_oda(os.path.join(tempfile.gettempdir(), "Baixador"),
                             lambda pct: self._emitir("cad_dwg", fase="baixando", pct=pct))
            return {"ok": True}
        except cad.ErroCAD as e:
            return {"erro": str(e)}
        except Exception as e:  # noqa: BLE001
            return {"erro": f"Não consegui instalar o conversor DWG: {str(e)[:200]}"}

    def cad_salvar_blocos(self, ids, unidade="cm", formato="dxf", juntos=False, medidas=None):
        import cad
        import design
        try:
            pasta = self._onde_salvar(os.path.join(design.pasta_downloads(), "Blocos CAD"))
            if not pasta:
                return {"erro": "Cancelado: nenhuma pasta escolhida.", "cancelado": True}
            criados = cad.salvar_blocos(list(ids or []), pasta,
                                        unidade, formato, bool(juntos), dict(medidas or {}))
            return {"arquivos": self._resultado(criados)}
        except cad.ErroCAD as e:
            return {"erro": str(e)}
        except Exception as e:  # noqa: BLE001
            return {"erro": f"Não consegui salvar: {str(e)[:200]}"}

    def cad_imagem(self, caminho, largura=100, unidade="cm", modo="contorno", detalhe=50, inverter=False, formato="dxf"):
        import cad
        try:
            r = cad.imagem_para_dxf(caminho, os.path.dirname(caminho), float(largura or 100), unidade, modo,
                                    int(detalhe), bool(inverter), formato)
            r["arquivos"] = self._resultado([r["caminho"]])
            return r
        except cad.ErroCAD as e:
            return {"erro": str(e)}
        except Exception as e:  # noqa: BLE001
            return {"erro": f"Não consegui converter: {str(e)[:200]}"}

    # ---------------------------------------------------------------- ícones e fotos grátis
    def design_icones(self, busca, estilo="", pagina=0):
        import recursos
        try:
            return recursos.icones(busca, estilo, int(pagina or 0))
        except recursos.ErroRecurso as e:
            return {"erro": str(e)}
        except Exception as e:  # noqa: BLE001
            return {"erro": f"Não consegui buscar os ícones: {str(e)[:150]}"}

    def design_baixar_icone(self, ident, formato="png", cor="#000000", tamanho=512):
        import design
        import recursos
        try:
            pasta = self._onde_salvar(os.path.join(design.pasta_downloads(), "Ícones"))
            if not pasta:
                return {"erro": "Cancelado: nenhuma pasta escolhida.", "cancelado": True}
            c = recursos.baixar_icone(ident, formato, cor, tamanho, pasta)
            return {"caminho": c, "nome": os.path.basename(c), "pasta": os.path.dirname(c)}
        except recursos.ErroRecurso as e:
            return {"erro": str(e)}
        except Exception as e:  # noqa: BLE001
            return {"erro": f"Não consegui salvar o ícone: {str(e)[:150]}"}

    def design_fotos(self, busca, orientacao="", pagina=1):
        import recursos
        try:
            return recursos.fotos(busca, orientacao, int(pagina or 1))
        except recursos.ErroRecurso as e:
            return {"erro": str(e)}
        except Exception as e:  # noqa: BLE001
            return {"erro": f"Não consegui buscar as fotos: {str(e)[:150]}"}

    def design_baixar_foto(self, item):
        import design
        import recursos
        try:
            pasta = self._onde_salvar(os.path.join(design.pasta_downloads(), "Fotos grátis"))
            if not pasta:
                return {"erro": "Cancelado: nenhuma pasta escolhida.", "cancelado": True}
            c = recursos.baixar_foto(item or {}, pasta)
            return {"caminho": c, "nome": os.path.basename(c), "pasta": os.path.dirname(c)}
        except recursos.ErroRecurso as e:
            return {"erro": str(e)}
        except Exception as e:  # noqa: BLE001
            return {"erro": f"Não consegui baixar a foto: {str(e)[:150]}"}

    def design_baixar_textura(self, site, ident, nome="", resolucao="4K", tudo=False):
        """Baixa para Downloads/Texturas/<nome> (resolução). Avisa o andamento pelo evento "textura"."""
        import design
        nome_p = re.sub(r'[<>:"/\\|?*]', "_", nome or ident).strip(". ") or ident
        base = self._onde_salvar(os.path.join(design.pasta_downloads(), "Texturas"))
        if not base:
            return {"erro": "Cancelado: nenhuma pasta escolhida.", "cancelado": True}
        pasta = os.path.join(base, f"{nome_p} ({resolucao})")
        feito = [0, 0.0]

        def prog(n):
            feito[0] += n
            if time.time() - feito[1] > 0.4:
                feito[1] = time.time()
                self._emitir("textura", id=ident, mb=round(feito[0] / 1048576, 1))
        try:
            arqs = design.baixar_textura(site, ident, resolucao, pasta, bool(tudo), prog)
            skm, cm = None, None
            try:                                       # material pronto para o SketchUp
                import grafico
                cor = next((a for a in arqs if re.search(r"(_cor_|_color)", os.path.basename(a), re.I)), arqs[0])
                cm = design.tamanho_real_cm(site, ident) or 100
                skm = grafico.salvar_skm(cor, os.path.join(pasta, f"{nome_p} ({resolucao}).skm"), nome or ident, cm)
            except Exception as e:  # noqa: BLE001
                diagnostico.passo(f"não fiz o .skm de {ident}: {e}")
            return {"ok": True, "pasta": pasta, "arquivos": arqs, "n": len(arqs), "skm": skm, "cm": cm,
                    "mb": round(feito[0] / 1048576, 1)}
        except design.ErroDesign as e:
            return {"erro": str(e)}
        except Exception as e:  # noqa: BLE001
            return {"erro": f"Não consegui baixar: {str(e)[:150]}"}

    # ---------------------------------------------------------------- design gráfico e ambientes
    def _pasta_saida(self, *sub):
        import design
        return os.path.join(design.pasta_downloads(), *sub)

    def grafico_previa(self, tipo, op=None):
        import grafico
        op = op or {}
        try:
            im = grafico.textura_grafica(tipo, 700, op.get("cor", ""), op.get("cor2", ""), int(op.get("forca", 50)),
                                         int(op.get("escala", 50)), bool(op.get("transparente")), int(op.get("semente", 1)))
            return {"img": grafico.previa(im, 700)}
        except grafico.ErroGrafico as e:
            return {"erro": str(e)}
        except Exception as e:  # noqa: BLE001
            return {"erro": f"Não consegui gerar: {str(e)[:150]}"}

    def grafico_salvar(self, tipo, op=None, lado=3000):
        import grafico
        op = op or {}
        try:
            im = grafico.textura_grafica(tipo, int(lado), op.get("cor", ""), op.get("cor2", ""), int(op.get("forca", 50)),
                                         int(op.get("escala", 50)), bool(op.get("transparente")), int(op.get("semente", 1)))
            nome = f"{grafico.TEXTURAS_GRAFICAS[tipo]['nome']} {int(lado)}px"
            c = grafico.salvar(im, self._pasta_saida("Texturas", "Design gráfico"), nome,
                               "png" if im.mode == "RGBA" else "jpg")
            return {"ok": True, "caminho": c}
        except grafico.ErroGrafico as e:
            return {"erro": str(e)}
        except Exception as e:  # noqa: BLE001
            return {"erro": f"Não consegui salvar: {str(e)[:150]}"}

    def skp_opcoes(self):
        import grafico
        return {"tons": grafico.TONS_SKP, "acabamentos": grafico.ACABAMENTOS_SKP,
                "texturas": {k: v for k, v in grafico.TEXTURAS_GRAFICAS.items()}, "mockups": grafico.MOCKUPS}

    def skp_previa(self, cor, acabamento, semente=7):
        """Prévia já repetida 3×3, para ver que não aparece emenda."""
        import grafico
        from PIL import Image
        try:
            im, cm = grafico.cor_skp(cor, acabamento, 512, int(semente))
            t = Image.new("RGB", (1536, 1536))
            for i in range(3):
                for j in range(3):
                    t.paste(im, (i * 512, j * 512))
            return {"img": grafico.previa(t, 720), "cm": cm}
        except grafico.ErroGrafico as e:
            return {"erro": str(e)}
        except Exception as e:  # noqa: BLE001
            return {"erro": f"Não consegui gerar: {str(e)[:150]}"}

    def skp_salvar(self, cor, nome_cor, acabamento, lado=2048, semente=7):
        import grafico
        try:
            im, cm = grafico.cor_skp(cor, acabamento, int(lado), int(semente))
            acab = grafico.ACABAMENTOS_SKP[acabamento]['nome']
            nome = f"{nome_cor or cor} - {acab} ({cm} cm)"
            c = grafico.salvar(im, self._pasta_saida("Texturas", "SketchUp"), nome, "jpg")
            skm = grafico.salvar_skm(c, os.path.splitext(c)[0] + ".skm", f"{nome_cor or cor} - {acab}", cm)
            return {"ok": True, "caminho": c, "skm": skm, "cm": cm}
        except grafico.ErroGrafico as e:
            return {"erro": str(e)}
        except Exception as e:  # noqa: BLE001
            return {"erro": f"Não consegui salvar: {str(e)[:150]}"}

    def mockup_previa(self, tipo, arte, cor=""):
        import grafico
        try:
            return {"img": grafico.previa(grafico.mockup(tipo, arte, cor, 1100), 1100)}
        except grafico.ErroGrafico as e:
            return {"erro": str(e)}
        except Exception as e:  # noqa: BLE001
            return {"erro": f"Não consegui montar: {str(e)[:150]}"}

    def mockup_salvar(self, tipo, arte, cor=""):
        import grafico
        try:
            im = grafico.mockup(tipo, arte, cor, 3200)
            base = os.path.splitext(os.path.basename(arte))[0][:60]
            c = grafico.salvar(im, self._pasta_saida("Mockups"), f"{base} - {grafico.MOCKUPS[tipo]}", "jpg")
            return {"ok": True, "caminho": c}
        except grafico.ErroGrafico as e:
            return {"erro": str(e)}
        except Exception as e:  # noqa: BLE001
            return {"erro": f"Não consegui salvar: {str(e)[:150]}"}

    def grafico_galeria(self, site, tipo="mockup", categoria="", busca="", pagina=1):
        import grafico
        try:
            return grafico.galeria(site, tipo, categoria, busca, int(pagina or 1))
        except grafico.ErroGrafico as e:
            return {"erro": str(e)}
        except Exception as e:  # noqa: BLE001
            return {"erro": f"Não consegui carregar: {str(e)[:150]}"}

    # ---------------------------------------------------------------- computador
    def pc(self, acao, *args):
        """Ferramentas da categoria Computador: checkup, temporarios, limpar, espaco, cancelar, programas,
        desinstalar, inicio, definir_inicio, discos."""
        import computador as c
        try:
            if acao == "checkup":
                return {"itens": c.checkup()}
            if acao == "discos":
                return {"itens": c.discos()}
            if acao == "temporarios":
                return {"itens": c.temporarios()}
            if acao == "limpar":
                return c.limpar(list(args[0] or []))
            if acao == "cancelar":
                self._pc_cancelar = True
                return True
            if acao == "espaco":
                self._pc_cancelar = False
                return c.espaco(args[0], cancelado=lambda: self._pc_cancelar,
                                progresso=lambda n, t: self._emitir("pc_espaco", arquivos=n, segundos=round(t)))
            if acao == "programas":
                return {"itens": c.programas(), "windows": c.WIN}
            if acao == "desinstalar":
                return {"ok": c.desinstalar(args[0])}
            if acao == "inicio":
                return {"itens": c.inicializacao(), "windows": c.WIN}
            if acao == "definir_inicio":
                return {"ok": c.definir_inicio(args[0], bool(args[1]))}
        except Exception as e:  # noqa: BLE001
            return {"erro": str(e)[:300]}
        return {"erro": "Ação desconhecida."}

    # ------------------------------------------------------------ 0.49: playlist ou canal inteiro, escolhendo
    def listar_playlist(self, url, limite=500):
        """Lê os itens de uma playlist ou canal sem baixar: [{url, titulo, duracao, canal}]."""
        url = (url or "").strip()
        if not re.match(r"https?://", url, re.I):
            return {"erro": "Isso não é um link."}
        m = re.match(r"(https?://(?:www\.|m\.)?youtube\.com/(?:@[^/?#]+|channel/[^/?#]+|c/[^/?#]+|user/[^/?#]+))/?(?:featured)?/?$", url, re.I)
        if m:
            url = m.group(1) + "/videos"          # canal: a aba de vídeos
        opts = {"quiet": True, "no_warnings": True, "skip_download": True, "extract_flat": "in_playlist",
                "playlistend": int(limite or 500), "logger": _LoggerMudo(),
                "js_runtimes": {"deno": {"path": self._deno} if self._deno else {}, "node": {}}}
        try:
            with yt_dlp.YoutubeDL(opts) as y:
                i = y.extract_info(url, download=False)
        except Exception as e:  # noqa: BLE001
            return {"erro": limpar_erro(e)[:200]}
        if not i:
            return {"erro": "Não consegui ler este link."}
        itens = []
        for e in i.get("entries") or []:
            if not e:
                continue
            if e.get("_type") == "playlist" and e.get("entries"):      # canal com abas
                lista = [x for x in e["entries"] if x]
            else:
                lista = [e]
            for x in lista:
                u = x.get("url") or x.get("webpage_url") or ""
                if u and not u.startswith("http") and x.get("ie_key") == "Youtube":
                    u = "https://www.youtube.com/watch?v=" + u
                if not u:
                    continue
                itens.append({"url": u, "titulo": x.get("title") or u, "duracao": x.get("duration"),
                              "canal": x.get("channel") or x.get("uploader") or ""})
        if not itens:
            return {"erro": "Não achei vídeos nesse link."}
        return {"nome": i.get("title") or "Playlist", "itens": itens[: int(limite or 500)],
                "mais": len(itens) >= int(limite or 500)}

    # ------------------------------------------------------------ 0.50: escolher o vídeo certo pelo nome
    def pesquisar(self, termo, tipo="Vídeo"):
        """Resultados do YouTube (e do YouTube Music, para áudio) para a pessoa escolher o certo."""
        termo = (termo or "").strip()
        if not termo:
            return {"erro": "Escreva o nome."}
        faixa = linha_para_faixa(termo)
        opts = {"quiet": True, "no_warnings": True, "skip_download": True, "extract_flat": True, "playlistend": 8,
                "logger": _LoggerMudo(), "js_runtimes": {"deno": {"path": self._deno} if self._deno else {}, "node": {}}}
        itens, vistos, erro = [], set(), ""
        fontes = []
        if tipo == "Áudio":
            fontes.append(("YouTube Music", "https://music.youtube.com/search?q=" + urllib.parse.quote(termo) + "#songs"))
        fontes.append(("YouTube", f"ytsearch8:{termo}"))
        with yt_dlp.YoutubeDL(opts) as y:
            for fonte, alvo in fontes:
                try:
                    r = y.extract_info(alvo, download=False) or {}
                except Exception as e:  # noqa: BLE001
                    erro = limpar_erro(e)[:200]
                    continue
                for e in (r.get("entries") or [])[:8]:
                    if not e or not e.get("id") or e["id"] in vistos:
                        continue
                    vistos.add(e["id"])
                    base = "https://music.youtube.com/watch?v=" if fonte == "YouTube Music" else "https://www.youtube.com/watch?v="
                    mini = ((e.get("thumbnails") or [{}])[-1] or {}).get("url") or f"https://i.ytimg.com/vi/{e['id']}/mqdefault.jpg"
                    itens.append({"url": base + e["id"], "titulo": e.get("title") or "", "duracao": e.get("duration"),
                                  "canal": (e.get("channel") or e.get("uploader") or "").replace(" - Topic", ""),
                                  "miniatura": mini, "fonte": fonte, "_e": e})
        if not itens:
            return {"erro": erro or "Nada encontrado com esse nome."}
        melhor, _ = _escolher([i["_e"] for i in itens], faixa, 2)
        for i in itens:
            i["sugerido"] = bool(melhor) and i["_e"] is melhor
            i.pop("_e", None)
        itens.sort(key=lambda i: not i["sugerido"])
        return {"itens": itens[:12]}

    # ------------------------------------------------------------ 0.49: agendar downloads
    def agendar(self, acao="lista", dados=None):
        """acao: lista | novo ({quando: epoch, p: <o mesmo do iniciar>, resumo}) | tirar (id)."""
        lista = self._cfg.setdefault("agendados", [])
        if acao == "novo":
            d = dict(dados or {})
            quando = float(d.get("quando") or 0)
            if quando < time.time() - 60:
                return {"erro": "Escolha uma hora que ainda não passou."}
            p = dict(d.get("p") or {})
            if not [l for l in p.get("linhas") or [] if str(l).strip()]:
                return {"erro": "Cole pelo menos um link antes de agendar."}
            item = {"id": f"ag{int(time.time() * 1000)}", "quando": quando, "p": p,
                    "resumo": str(d.get("resumo") or "")[:120]}
            lista.append(item)
            salvar_config(self._cfg)
        elif acao == "tirar":
            self._cfg["agendados"] = lista = [x for x in lista if x.get("id") != dados]
            salvar_config(self._cfg)
        self._agenda_vigiar()
        return {"itens": sorted(lista, key=lambda x: x.get("quando", 0))}

    def _agenda_vigiar(self):
        tem = bool(self._cfg.get("agendados"))
        if tem and not getattr(self, "_agenda_fio", None):
            self._agenda_fio = threading.Thread(target=self._agenda_laco, daemon=True)
            self._agenda_fio.start()

    def _agenda_laco(self):
        _acordado(True)             # Windows: não deixa o PC dormir enquanto há algo agendado
        while True:
            time.sleep(15)
            agora = time.time()
            lista = self._cfg.get("agendados") or []
            vencidos = [x for x in lista if x.get("quando", 0) <= agora]
            if not vencidos:
                if not lista:
                    self._agenda_fio = None
                    _acordado(False)
                    return
                continue
            self._cfg["agendados"] = [x for x in lista if x not in vencidos]
            salvar_config(self._cfg)
            for x in vencidos:
                p = dict(x.get("p") or {})
                p["_agendado"] = True
                r = self.iniciar(p)
                self._emitir("agendado", ok=bool(r.get("ok")), resumo=x.get("resumo") or "",
                             erro=r.get("erro") or "")

    def receitas_catalogo(self):
        import receitas
        return receitas.catalogo()

    def vigiadas(self, acao="lista", lista=None):
        """Pastas vigiadas: [{pasta, passos, nome, ligada}]. Guardadas no config e ligadas ao abrir o app."""
        if acao == "definir":
            import receitas
            lista = [{"pasta": str(v.get("pasta") or ""), "passos": [str(x) for x in v.get("passos") or []],
                      "nome": str(v.get("nome") or "")[:80], "ligada": bool(v.get("ligada", True))}
                     for v in (lista or []) if v.get("pasta") and os.path.isdir(v.get("pasta"))][:10]
            self._cfg["vigiadas"] = lista
            salvar_config(self._cfg)
            if self._vigia is None:
                self._vigia = receitas.Vigia(lambda **d: self._emitir("vigiada", **d))
            self._vigia.definir(lista)
        return {"itens": self._cfg.get("vigiadas") or []}

    def arquivos(self, acao, *args):
        """Organizar arquivos: arrumar, repetidos, renomear, musicas, zip, extrair, desfazer."""
        import arquivos as a
        a.definir_registro(os.path.join(_dir_config(), "desfazer_arquivos.json"))
        try:
            if acao == "arrumar":
                return a.arrumar(args[0], args[1], bool(args[2]) if len(args) > 2 else False)
            if acao == "repetidos":
                self._arq_cancelar = False
                return a.repetidos(args[0], bool(args[1]) if len(args) > 1 else True,
                                   cancelado=lambda: self._arq_cancelar,
                                   progresso=lambda n, t: self._emitir("arq_prog", arquivos=n, segundos=round(t)))
            if acao == "cancelar":
                self._arq_cancelar = True
                return True
            if acao == "apagar":
                return a.para_lixeira(list(args[0] or []), args[1] if len(args) > 1 else None)
            if acao == "da_pasta":
                return {"itens": [{"caminho": c, "nome": os.path.basename(c), "tamanho": os.path.getsize(c)}
                                  for c in a.da_pasta(args[0])][:2000]}
            if acao == "renomear":
                return a.renomear(list(args[0] or []), dict(args[1] or {}), bool(args[2]) if len(args) > 2 else False)
            if acao == "musicas":
                return a.musicas(args[0], bool(args[1]) if len(args) > 1 else False,
                                 generos=bool(args[2]) if len(args) > 2 else True)
            if acao == "compactar":
                lista = list(args[0] or [])
                nome = a.limpo(args[1] or "") if len(args) > 1 and args[1] else \
                    (os.path.splitext(os.path.basename(lista[0].rstrip("\\/")))[0] if len(lista) == 1 else "Arquivos")
                destino = os.path.join(os.path.dirname(os.path.abspath(lista[0])), nome + ".zip") if lista else ""
                z = a.compactar(lista, destino, progresso=lambda p: self._emitir("arq_prog", pct=round(p * 100)))
                return {"criado": z, "tamanho": os.path.getsize(z)}
            if acao == "conteudo":
                return a.conteudo_zip(args[0])
            if acao == "extrair":
                p = a.extrair(args[0], progresso=lambda p: self._emitir("arq_prog", pct=round(p * 100)))
                return {"pasta": p}
            if acao == "letras":
                import letras
                return letras.por_letra([c for c in list(args[0] or []) if os.path.isfile(c)][:500],
                                        bool(args[1]) if len(args) > 1 else False)
            if acao == "ultimo":
                return {"ultimo": a.ultimo()}
            if acao == "desfazer":
                return a.desfazer()
        except a.ErroArquivos as e:
            return {"erro": str(e)}
        except Exception as e:  # noqa: BLE001
            return {"erro": str(e)[:300]}
        return {"erro": "Ação desconhecida."}

    def texturas_net(self, busca="", site="todos", pagina=1):
        import grafico
        try:
            return grafico.texturas_net(busca, site, pagina)
        except grafico.ErroGrafico as e:
            return {"erro": str(e)}
        except Exception as e:  # noqa: BLE001
            return {"erro": f"Não consegui buscar: {str(e)[:150]}"}

    def textura_net_baixar(self, site, ident, nome=""):
        """Baixa a imagem da textura (só a cor, para design) para Design → Texturas → <site>."""
        import design
        import grafico
        nomes = {"textureninja": "Texture Ninja", "ambientcg": "ambientCG", "polyhaven": "Poly Haven"}
        if site not in nomes:
            return {"erro": "Site desconhecido."}
        pasta = os.path.join(design.pasta_downloads(), "Texturas", nomes[site])
        try:
            if site == "textureninja":
                c = grafico.tn_baixar(ident, pasta)
            else:
                c = design.baixar_textura(site, ident, "4K", pasta, False)[0]
            return {"caminho": c, "tamanho": os.path.getsize(c)}
        except (grafico.ErroGrafico, design.ErroDesign) as e:
            return {"erro": str(e)}
        except Exception as e:  # noqa: BLE001
            return {"erro": f"Não consegui baixar: {str(e)[:150]}"}

    def textureholic_lista(self):
        import grafico
        try:
            return {"itens": grafico.textureholic(), "cores": grafico.TH_CORES}
        except grafico.ErroGrafico as e:
            return {"erro": str(e)}
        except Exception as e:  # noqa: BLE001
            return {"erro": f"Não consegui carregar: {str(e)[:150]}"}

    def textureholic_baixar(self, url, nome=""):
        import design
        import grafico
        try:
            c = grafico.textureholic_baixar(url, os.path.join(design.pasta_downloads(), "Texturas", "Textureholic"), nome)
            return {"caminho": c, "tamanho": os.path.getsize(c)}
        except grafico.ErroGrafico as e:
            return {"erro": str(e)}
        except Exception as e:  # noqa: BLE001
            return {"erro": f"Não consegui salvar: {str(e)[:150]}"}

    # ---------------------------------------------------------------- ambientes (arquitetura)
    def amb_opcoes(self):
        import ambientes as a
        return {"padroes": a.PADROES, "materiais": a.MATERIAIS, "madeiras": a.MADEIRAS,
                "predef": a.PREDEFINIDOS}

    def _piso(self, op, px):
        import ambientes as a
        return a.piso(op.get("padrao", "regua"), op.get("material", "madeira"), op.get("cor", "#a87b4f"),
                      float(op.get("larg", 20)), float(op.get("comp", 120)), float(op.get("junta", 2)),
                      op.get("cor_junta", "#3a3530"), int(op.get("variacao", 50)), float(op.get("amarracao", 0)),
                      px, int(op.get("semente", 5)))

    def amb_piso_previa(self, op):
        import grafico
        from PIL import Image
        try:
            im, tw, th = self._piso(op or {}, 640)
            t = Image.new("RGB", (im.width * 2, im.height * 2))
            for x in (0, im.width):
                for y in (0, im.height):
                    t.paste(im, (x, y))
            return {"img": grafico.previa(t, 760), "tw": tw, "th": th}
        except Exception as e:  # noqa: BLE001
            return {"erro": f"Não consegui desenhar: {str(e)[:150]}"}

    def amb_piso_salvar(self, op):
        import ambientes as a
        import grafico
        op = op or {}
        try:
            im, tw, th = self._piso(op, int(op.get("lado", 2048)))
            nome = (op.get("nome") or a.PADROES[op.get("padrao", "regua")]["nome"]).strip()
            fmt = lambda v: f"{v:g}".replace(".", ",")  # noqa: E731
            arq = f"{nome} {fmt(float(op.get('larg', 20)))}x{fmt(float(op.get('comp', 120)))} ({fmt(round(tw))}x{fmt(round(th))} cm)"
            c = grafico.salvar(im, self._pasta_saida("Texturas", "SketchUp", "Pisos"), arq, "jpg")
            skm = grafico.salvar_skm(c, os.path.splitext(c)[0] + ".skm", nome, tw, th)
            return {"ok": True, "caminho": c, "skm": skm, "tw": tw, "th": th}
        except Exception as e:  # noqa: BLE001
            return {"erro": f"Não consegui salvar: {str(e)[:150]}"}

    def amb_escolher_imagens(self, varias=True):
        import webview
        dlg = getattr(getattr(webview, "FileDialog", None), "OPEN", None) or webview.OPEN_DIALOG
        r = self._dialogo(dlg, allow_multiple=bool(varias), file_types=(
            "Imagens (*.jpg;*.jpeg;*.png;*.bmp;*.tif;*.tiff;*.webp;*.heic)", "Todos os arquivos (*.*)"))
        if not r:
            return []
        lista = [r] if isinstance(r, str) else list(r)
        return [{"caminho": c, "nome": os.path.splitext(os.path.basename(c))[0]} for c in lista]

    def _foto_op(self, op):
        op = op or {}
        return int(op.get("luz", 60)), int(op.get("emenda", 35)), int(op.get("relevo", 50))

    def amb_foto_previa(self, caminho, op=None):
        import ambientes as a
        import grafico
        from PIL import Image
        try:
            luz, em, rel = self._foto_op(op)
            r = a.foto_material(caminho, 640, luz, em, rel)
            c = r["cor"]
            t = Image.new("RGB", (1280, 1280))
            for x in (0, 640):
                for y in (0, 640):
                    t.paste(c, (x, y))
            return {"img": grafico.previa(t, 760), "normal": grafico.previa(r["normal"], 300),
                    "rug": grafico.previa(r["rugosidade"], 300)}
        except Exception as e:  # noqa: BLE001
            return {"erro": f"Não consegui: {str(e)[:150]}"}

    def amb_foto_salvar(self, caminho, op=None, nome="", cm=100, lado=2048):
        import ambientes as a
        import grafico
        try:
            luz, em, rel = self._foto_op(op)
            r = a.foto_material(caminho, int(lado), luz, em, rel)
            nome = (nome or os.path.splitext(os.path.basename(caminho))[0]).strip()
            pasta = self._pasta_saida("Texturas", "SketchUp", "Minhas fotos", re.sub(r'[<>:"/\\|?*]', "_", nome).strip(". ") or "material")
            os.makedirs(pasta, exist_ok=True)
            feitos = []
            for k, ext in (("cor", "jpg"), ("normal", "png"), ("rugosidade", "jpg"), ("altura", "jpg")):
                feitos.append(grafico.salvar(r[k], pasta, f"{nome} - {k}", ext))
            skm = grafico.salvar_skm(feitos[0], os.path.join(pasta, f"{nome} ({float(cm):g} cm).skm"), nome, float(cm))
            return {"ok": True, "caminho": feitos[0], "skm": skm, "pasta": pasta}
        except Exception as e:  # noqa: BLE001
            return {"erro": f"Não consegui salvar: {str(e)[:150]}"}

    def amb_hdris(self, categoria="", busca="", pagina=1, ordem="pop"):
        import ambientes as a
        try:
            return a.hdris(categoria, busca, int(pagina or 1), ordem)
        except Exception as e:  # noqa: BLE001
            return {"erro": str(e)[:200]}

    def amb_baixar_hdri(self, ident, nome="", resolucao="2k", fundos=True):
        import ambientes as a
        feito = [0, 0.0]

        def prog(n):
            feito[0] += n
            if time.time() - feito[1] > 0.4:
                feito[1] = time.time()
                self._emitir("hdri", id=ident, mb=round(feito[0] / 1048576, 1))
        try:
            base = self._onde_salvar(self._pasta_saida("Texturas", "Céus (HDRI)"))
            if not base:
                return {"erro": "Cancelado: nenhuma pasta escolhida.", "cancelado": True}
            pasta = os.path.join(base, re.sub(r'[<>:"/\\|?*]', "_", nome or ident))
            arqs = a.baixar_hdri(ident, resolucao, pasta, bool(fundos), prog)
            return {"ok": True, "pasta": pasta, "arquivos": arqs, "mb": round(feito[0] / 1048576, 1)}
        except Exception as e:  # noqa: BLE001
            return {"erro": f"Não consegui baixar: {str(e)[:150]}"}

    _render_cache = {}

    def amb_render_previa(self, caminho, op=None):
        import ambientes as a
        import grafico
        from PIL import Image, ImageOps
        try:
            if caminho not in self._render_cache:
                im = ImageOps.exif_transpose(Image.open(caminho)).convert("RGB")
                w, h = im.size
                im.thumbnail((1400, 1400), Image.LANCZOS)
                self._render_cache.clear()
                self._render_cache[caminho] = (im, w, h)
            im, w, h = self._render_cache[caminho]
            out = a.ajustar_render(im, op or {})
            return {"img": grafico.previa(out, 1400), "antes": grafico.previa(im, 1400), "w": w, "h": h}
        except Exception as e:  # noqa: BLE001
            return {"erro": f"Não consegui abrir: {str(e)[:150]}"}

    def amb_render_salvar(self, caminho, op=None):
        import ambientes as a
        from PIL import Image, ImageOps
        try:
            im = ImageOps.exif_transpose(Image.open(caminho)).convert("RGB")
            out = a.ajustar_render(im, op or {})
            base, ext = os.path.splitext(caminho)
            ext = ".png" if ext.lower() == ".png" else ".jpg"
            destino = f"{base} (ajustado){ext}"
            i = 2
            while os.path.exists(destino):
                destino = f"{base} (ajustado {i}){ext}"
                i += 1
            if ext == ".png":
                out.save(destino, "PNG")
            else:
                out.save(destino, "JPEG", quality=95, subsampling=0)
            return {"ok": True, "caminho": destino}
        except Exception as e:  # noqa: BLE001
            return {"erro": f"Não consegui salvar: {str(e)[:150]}"}

    def amb_prancha_previa(self, itens, titulo="", subtitulo="", tema="claro", formato="a3"):
        import ambientes as a
        import grafico
        try:
            return {"img": grafico.previa(a.prancha(itens or [], titulo, subtitulo, tema, formato), 1200)}
        except Exception as e:  # noqa: BLE001
            return {"erro": str(e)[:200]}

    def amb_prancha_salvar(self, itens, titulo="", subtitulo="", tema="claro", formato="a3", tipo="png"):
        import ambientes as a
        import grafico
        try:
            im = a.prancha(itens or [], titulo, subtitulo, tema, formato)
            pasta = self._pasta_saida("Pranchas")
            nome = (titulo or "Prancha de materiais").strip()
            if tipo == "pdf":
                c = grafico.salvar(im, pasta, nome, "jpg")
                pdf = os.path.splitext(c)[0] + ".pdf"
                im.convert("RGB").save(pdf, "PDF", resolution=300)
                os.remove(c)
                c = pdf
            else:
                c = grafico.salvar(im, pasta, nome, "png")
            return {"ok": True, "caminho": c}
        except Exception as e:  # noqa: BLE001
            return {"erro": f"Não consegui salvar: {str(e)[:150]}"}

    def design_escolher_imagem(self):
        import webview
        dlg = getattr(getattr(webview, "FileDialog", None), "OPEN", None) or webview.OPEN_DIALOG
        r = self._dialogo(dlg, allow_multiple=False, file_types=(
            "Imagens (*.jpg;*.jpeg;*.png;*.bmp;*.gif;*.tif;*.tiff;*.webp;*.heic)", "Todos os arquivos (*.*)"))
        if not r:
            return {}
        return self._design_imagem(r if isinstance(r, str) else r[0])

    def design_abrir_imagem(self, origem):
        """origem: caminho (arrastado) ou data:URL (colado com Ctrl+V)."""
        if not origem:
            return {"erro": "Nenhuma imagem."}
        return self._design_imagem(origem)

    def design_achar_fonte(self, caminho, caixa, texto, pc=True, google=True):
        import design
        self._design_cancelar = False
        ultimo = [0.0]

        def progresso(t, pct=None):
            agora = time.time()
            if agora - ultimo[0] > 0.15:
                ultimo[0] = agora
                self._emitir("design_status", texto=t, pct=pct)
        try:
            return design.achar_fonte(caminho, caixa, texto, bool(pc), bool(google), progresso,
                                      lambda: self._design_cancelar)
        except design.ErroDesign as e:
            return {"erro": str(e)}
        except Exception as e:  # noqa: BLE001
            return {"erro": f"Algo deu errado: {str(e)[:200]}"}

    def design_cancelar(self):
        self._design_cancelar = True
        return True

    def design_cores_imagem(self, caminho, n=6):
        import design
        try:
            return design.cores_da_imagem(caminho, int(n or 6))
        except Exception as e:  # noqa: BLE001
            return {"erro": f"Não consegui ler as cores: {str(e)[:150]}"}

    def design_paletas(self):
        return self._cfg.get("paletas") or []

    def design_salvar_paleta(self, nome, cores):
        cores = [c for c in (cores or []) if isinstance(c, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", c)][:12]
        if not cores:
            return {"erro": "A paleta está vazia."}
        lista = self._cfg.get("paletas") or []
        lista.insert(0, {"nome": (nome or "").strip()[:60] or f"Paleta {len(lista) + 1}", "cores": cores,
                         "quando": time.strftime("%Y-%m-%d %H:%M")})
        self._cfg["paletas"] = lista[:60]
        salvar_config(self._cfg)
        return self._cfg["paletas"]

    def design_apagar_paleta(self, i):
        lista = self._cfg.get("paletas") or []
        if 0 <= int(i) < len(lista):
            lista.pop(int(i))
            self._cfg["paletas"] = lista
            salvar_config(self._cfg)
        return lista

    def copiar(self, texto):
        """Copia texto para a área de transferência do Windows (sem depender do navegador)."""
        if os.name != "nt":
            return False
        try:
            import ctypes
            from ctypes import wintypes
            k32, u32 = ctypes.windll.kernel32, ctypes.windll.user32
            k32.GlobalAlloc.restype = wintypes.HGLOBAL
            k32.GlobalLock.restype = ctypes.c_void_p
            k32.GlobalLock.argtypes = [wintypes.HGLOBAL]
            u32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
            dados = (str(texto) + "\0").encode("utf-16-le")
            h = k32.GlobalAlloc(0x0042, len(dados))
            p = k32.GlobalLock(h)
            ctypes.memmove(p, dados, len(dados))
            k32.GlobalUnlock(h)
            if not u32.OpenClipboard(None):
                return False
            try:
                u32.EmptyClipboard()
                u32.SetClipboardData(13, h)
            finally:
                u32.CloseClipboard()
            return True
        except Exception:  # noqa: BLE001
            return False

    def conv_executar(self, itens, destino=""):
        """itens: [{"caminho": ..., "ext": "mp4"}, ...]"""
        import conversor
        if self._ocupado or self._baixando:
            return {"erro": "Espere a tarefa atual terminar."}
        itens = [i for i in itens if i.get("caminho") and i.get("ext")]
        if not itens:
            return {"erro": "Escolha os arquivos e o formato de cada um."}
        self._ocupado, self._conv_cancelar = True, False

        def rodar():
            feitos, erros = [], []
            try:
                for n, it in enumerate(itens):
                    if self._conv_cancelar:
                        break
                    nome = os.path.basename(it["caminho"])

                    def progresso(texto, pct=None, n=n, nome=nome):
                        geral = None if pct is None else (n + pct / 100) * 100 / len(itens)
                        self._emitir("conv_status", texto=f"{nome} — {texto}", pct=geral, item=n)

                    progresso("começando…", 0)
                    try:
                        criados = conversor.converter(it["caminho"], it["ext"], destino, progresso,
                                                      lambda: self._conv_cancelar)
                        feitos += criados
                        self._emitir("conv_item", item=n, ok=True, arquivos=self._resultado(criados))
                    except Exception as e:  # noqa: BLE001
                        erros.append(f"{nome}: {e}")
                        self._emitir("conv_item", item=n, ok=False, erro=str(e)[:300])
                self._emitir("conv_fim", arquivos=self._resultado(feitos), erros=erros,
                             cancelado=self._conv_cancelar)
            finally:
                self._ocupado = False

        threading.Thread(target=rodar, daemon=True).start()
        return {"ok": True}

    def conv_cancelar(self):
        self._conv_cancelar = True
        return True

    # ---------------------------------------------------------------- menu do botão direito
    def menu_estado(self):
        if os.name != "nt":
            return False
        try:
            import menu_contexto
            return bool(menu_contexto.instalado())
        except Exception:  # noqa: BLE001
            return False

    def menu_ativar(self, ligar):
        try:
            import menu_contexto
            if ligar:
                menu_contexto.instalar()
            else:
                menu_contexto.desinstalar()
            self._cfg["menu_decidido"] = True
            salvar_config(self._cfg)
            return {"ok": True, "menu": self.menu_estado()}
        except Exception as e:  # noqa: BLE001
            return {"erro": str(e)}

    def menu_classico(self, ligar=None):
        """Windows 11: mostra o menu completo direto, sem "Mostrar mais opções"."""
        if os.name != "nt":
            return {"ligado": False}
        try:
            import menu_contexto
            if ligar is None:
                return {"ligado": menu_contexto.classico_ligado()}
            return {"ligado": menu_contexto.classico(bool(ligar))}
        except Exception as e:  # noqa: BLE001
            return {"erro": str(e)}

    def reiniciar_explorador(self):
        try:
            import menu_contexto
            menu_contexto.reiniciar_explorador()
            return True
        except Exception as e:  # noqa: BLE001
            return str(e)

    # ---------------------------------------------------------------- visualizador e reorganizar
    def visualizar(self, caminho=None):
        """Abre o visualizador numa janela separada (outro processo, para não travar o app)."""
        if not caminho:
            import webview
            dlg = getattr(getattr(webview, "FileDialog", None), "OPEN", None) or webview.OPEN_DIALOG
            r = self._dialogo(dlg, allow_multiple=False, file_types=(
                "Arquivos que dá para ver (*.psd;*.svg;*.pdf;*.ai;*.jpg;*.jpeg;*.png;*.gif;*.webp;*.bmp;*.tif;*.tiff;"
                "*.heic;*.ico;*.tga;*.epub;*.mobi;*.xps;*.cbz;*.fb2;*.docx;*.doc;*.odt;*.rtf;*.xlsx;*.xls;*.pptx;*.ppt;*.txt;*.md;*.json;*.csv)",
                "Todos os arquivos (*.*)"))
            if not r:
                return None
            caminho = r[0] if isinstance(r, (list, tuple)) else r
        if getattr(sys, "frozen", False):
            cmd = [sys.executable, "--ver", caminho]
        else:
            cmd = [sys.executable, os.path.abspath(__file__), "--ver", caminho]
        subprocess.Popen(cmd, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) if not getattr(sys, "frozen", False) else 0)
        return True

    # ---------------------------------------------------------------- mandar para o celular
    def _auto_celular(self, tipo, dados):
        """Com a opção ligada, tudo o que o app baixa ou cria vai sozinho para o celular."""
        try:
            if not (getattr(self, "_celular", None) and self._celular.ligado):
                return
            auto = self._cfg.get("celular_auto")
            caminhos = []
            if tipo == "item" and dados.get("estado") == "pronto" and dados.get("arquivo"):
                it = self._itens.get(dados.get("id")) or {}
                if auto or (it.get("lote") or {}).get("celular"):    # pedido pelo celular: volta para ele
                    caminhos = [dados["arquivo"]]
            elif not auto:
                return
            elif tipo == "site_baixa" and dados.get("fase") == "pronto" and dados.get("arquivo"):
                caminhos = [dados["arquivo"]]
            elif tipo in ("pdf_fim", "conv_fim") and dados.get("arquivos"):
                caminhos = [a["caminho"] for a in dados["arquivos"]]
            if caminhos:
                novos = self._celular.mandar(caminhos)
                if novos and self._janela:
                    self._janela.evaluate_js(f"window.app && app.evento({json.dumps({'tipo': 'celular', 'fase': 'mandou', 'arquivos': novos})})")
        except Exception:  # noqa: BLE001
            pass

    def _pedido_andou(self, tipo, dados):
        """Um download pedido pelo celular mudou: a página do celular mostra o andamento."""
        if tipo != "item" or not getattr(self, "_celular", None):
            return
        try:
            it = self._itens.get(dados.get("id")) or {}
            pid = (it.get("lote") or {}).get("celular")
            if pid:
                self._celular.atualizar_pedido(pid, estado=dados.get("estado"), pct=dados.get("pct"),
                                               titulo=dados.get("titulo") or None, erro=dados.get("erro") or None)
        except Exception:  # noqa: BLE001
            pass

    def _pedido_celular(self, link, tipo):
        p = self._celular
        x = p.novo_pedido(link, tipo)
        try:
            r = self.iniciar({"linhas": [link], "tipo": tipo, "_celular": x["id"]})
        except Exception as e:  # noqa: BLE001
            r = {"erro": str(e)[:150]}
        if r.get("erro"):
            p.atualizar_pedido(x["id"], estado="erro", erro=r["erro"])
            return {"erro": r["erro"]}
        self._emitir("celular", fase="pedido", link=link, tipo_pedido=tipo)
        return {"ok": True, "id": x["id"]}

    def _texto_celular(self, texto):
        """Texto mandado pelo celular: já vai para a área de transferência do PC (é só dar Ctrl+V)."""
        copiado = self.copiar(texto)
        self._emitir("celular", fase="texto", texto=texto[:5000], copiado=bool(copiado))

    def celular_texto(self, texto=""):
        """Manda um texto para a página do celular. Sem texto, manda o que está copiado no PC."""
        p = getattr(self, "_celular", None)
        if not p or not p.ligado:
            r = self.celular_ligar()
            if r.get("erro"):
                return r
            p = self._celular
        texto = str(texto or "") or self.area_transferencia()
        if not str(texto).strip():
            return {"erro": "Não tem texto copiado no PC. Escreva na caixa ou copie algo antes."}
        return {"ok": True, "texto": p.mandar_texto(texto), "conectado": p.conectado()}

    def celular_roteador(self, ligar=True):
        """Conectar sem Wi-Fi: liga o Roteador Wi-Fi do Windows (Hotspot móvel) e devolve o nome, a senha e o QR da rede."""
        if os.name != "nt":
            return {"erro": "Só funciona no Windows."}
        script = r"""
$ErrorActionPreference = 'Stop'
try {
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$m = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]
function Esperar($op, $t) { $x = $m.MakeGenericMethod($t).Invoke($null, @($op)); $x.Wait(-1) | Out-Null; $x.Result }
$null = [Windows.Networking.Connectivity.NetworkInformation, Windows.Networking.Connectivity, ContentType = WindowsRuntime]
$null = [Windows.Networking.NetworkOperators.NetworkOperatorTetheringManager, Windows.Networking.NetworkOperators, ContentType = WindowsRuntime]
$perfil = [Windows.Networking.Connectivity.NetworkInformation]::GetInternetConnectionProfile()
if (-not $perfil) { $perfil = [Windows.Networking.Connectivity.NetworkInformation]::GetConnectionProfiles() | Where-Object { $_.NetworkAdapter } | Select-Object -First 1 }
if (-not $perfil) { throw 'sem_rede' }
$tm = [Windows.Networking.NetworkOperators.NetworkOperatorTetheringManager]::CreateFromConnectionProfile($perfil)
$res = ''
if ('LIGAR' -eq 'sim') {
  if ($tm.TetheringOperationalState -ne 'On') { $r = Esperar ($tm.StartTetheringAsync()) ([Windows.Networking.NetworkOperators.NetworkOperatorTetheringOperationResult]); $res = "$($r.Status) $($r.AdditionalErrorMessage)" }
} else {
  if ($tm.TetheringOperationalState -eq 'On') { $r = Esperar ($tm.StopTetheringAsync()) ([Windows.Networking.NetworkOperators.NetworkOperatorTetheringOperationResult]); $res = "$($r.Status)" }
}
$c = $tm.GetCurrentAccessPointConfiguration()
@{ estado = "$($tm.TetheringOperationalState)"; ssid = $c.Ssid; senha = $c.Passphrase; res = $res } | ConvertTo-Json -Compress
} catch { @{ erro = "$($_.Exception.Message)" } | ConvertTo-Json -Compress }
""".replace("'LIGAR'", "'sim'" if ligar else "'nao'")
        try:
            sai = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script],
                                 capture_output=True, text=True, timeout=60, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            d = json.loads((sai.stdout or "").strip().splitlines()[-1]) if (sai.stdout or "").strip() else {"erro": (sai.stderr or "")[:200]}
        except Exception as e:  # noqa: BLE001
            d = {"erro": str(e)[:200]}
        if d.get("erro") or (ligar and d.get("estado") != "On"):
            try:
                os.startfile("ms-settings:network-mobilehotspot")  # noqa: S606
            except Exception:  # noqa: BLE001
                pass
            return {"erro": "O Windows não deixou ligar sozinho. Abri a tela “Hotspot móvel” do Windows: ligue por lá e "
                            "depois aperte de novo “Conectar sem Wi-Fi”.", "manual": True}
        if not ligar:
            return {"ok": True, "ligado": False}
        ssid, senha = d.get("ssid") or "", d.get("senha") or ""
        def esc_wifi(t):
            return re.sub(r'([\\;,:"])', r"\\\1", t)
        qr = self._qr_svg(f"WIFI:T:WPA;S:{esc_wifi(ssid)};P:{esc_wifi(senha)};;")
        # o celular entra na rede do PC: a página passa a usar o endereço do roteador (192.168.137.1)
        time.sleep(2)
        p = self._ponte_celular()
        if not p.ligado:
            self.celular_ligar()
        import celular
        ips = celular.ip_locais()
        rot = next((i for i in ips if i.startswith("192.168.137.")), None)
        if rot:
            p.trocar_ip(rot)
            self._guardar_celular(p)
        info = self.celular_ligar()
        info.update({"roteador": True, "ssid": ssid, "senha": senha, "qr_wifi": qr})
        return info

    # ------------------------------------------------------------ 0.51: extras do celular
    def _fila_celular(self):
        with self._lock:
            itens = list(self._itens.values())[-30:]
        return [{"titulo": str(it.get("titulo") or it.get("url") or "")[:150], "estado": it.get("estado") or "",
                 "pct": it.get("pct"), "detalhe": str(it.get("detalhe") or "")[:120]} for it in reversed(itens)]

    def _musicas_celular(self):
        exts = (".mp3", ".m4a", ".aac", ".ogg", ".opus", ".flac", ".wav")
        achadas = []
        for raiz, dirs, nomes in os.walk(self._pastas()["musicas"]):
            dirs[:] = [d for d in dirs if not d.startswith(".")]
            for n in nomes:
                if n.lower().endswith(exts):
                    c = os.path.join(raiz, n)
                    try:
                        achadas.append((os.path.getmtime(c), c))
                    except OSError:
                        pass
            if len(achadas) > 3000:
                break
        return [c for _, c in sorted(achadas, reverse=True)[:2000]]

    def _assinatura_celular(self, png):
        import base64
        self._emitir("celular", fase="assinatura", img="data:image/png;base64," + base64.b64encode(png).decode())

    def _ferramenta_celular(self, caminho, receita_id, pid):
        """Arquivo que o celular mandou com uma receita: o PC faz e devolve o resultado para o celular."""
        import receitas
        p = self._celular
        pronta = next((r for r in receitas.PRONTAS if r["id"] == receita_id), None)
        passos = pronta["passos"] if pronta else ([receita_id] if receita_id in receitas.PASSOS else [])
        try:
            r = receitas.rodar([caminho], passos, os.path.join(os.path.dirname(caminho), "Prontos"))
            p.mandar(r["criados"])
            p.atualizar_pedido(pid, estado="pronto", pct=100,
                               titulo=", ".join(os.path.basename(c) for c in r["criados"])[:150])
            self._emitir("celular", fase="ferramenta", nome=os.path.basename(caminho), criados=[os.path.basename(c) for c in r["criados"]])
        except Exception as e:  # noqa: BLE001
            p.atualizar_pedido(pid, estado="erro", erro=str(e)[:150])

    def celular_usb(self):
        """Acha o endereço do PC no cabo USB (Android: Ancoragem USB; iPhone: Acesso Pessoal com cabo)."""
        import celular
        ips = celular.ip_locais()
        achado = ""
        if os.name == "nt":
            try:
                ps = ("Get-NetIPAddress -AddressFamily IPv4 | ForEach-Object { $a = Get-NetAdapter -InterfaceIndex $_.InterfaceIndex "
                      "-ErrorAction SilentlyContinue; if ($a -and $a.Status -eq 'Up' -and $a.InterfaceDescription -match "
                      "'NDIS|Apple Mobile|USB|Android') { $_.IPAddress } }")
                out = subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, text=True, timeout=20,
                                     creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
                achado = next((l.strip() for l in out.splitlines() if re.match(r"\d+\.\d+\.\d+\.\d+$", l.strip())), "")
            except Exception:  # noqa: BLE001
                achado = ""
        if not achado:
            achado = next((ip for ip in ips if ip.startswith(("192.168.42.", "172.20.10."))), "")
        if not achado:
            return {"erro": "Não achei o cabo. Ligue o cabo, e no celular ative a Ancoragem USB (Android) ou o Acesso Pessoal (iPhone)."}
        if achado not in ips:
            ips.append(achado)
        p = self._ponte_celular()
        if not p.ligado:
            p.ligar()
        p.ip = p.ip_pedido = achado
        info = p.info()
        info["qr"] = self._qr_svg(info["url"])
        info["usb"] = achado
        return info

    def _ponte_celular(self):
        import celular
        if not getattr(self, "_celular", None):
            dados = self._cfg.get("celular") or {}
            pasta = os.path.join(self._cfg.get("pasta") or os.path.join(os.path.expanduser("~"), "Downloads"),
                                 "Do celular")
            self._celular = celular.Ponte(pasta, aviso=self._emitir, porta=dados.get("porta"), token=dados.get("token"),
                                          pin=dados.get("pin"), ip=dados.get("ip"), token_remoto=dados.get("token_remoto"))
            self._celular.ao_pedir = self._pedido_celular
            self._celular.ao_texto = self._texto_celular
            self._celular.ao_fila = self._fila_celular
            self._celular.ao_musicas = self._musicas_celular
            self._celular.ao_assinatura = self._assinatura_celular
            self._celular.ao_ferramenta = self._ferramenta_celular
        return self._celular

    def celular_ligar(self):
        try:
            p = self._ponte_celular()
            info = p.ligar()
        except Exception as e:  # noqa: BLE001
            return {"erro": str(e)[:200]}
        self._guardar_celular(p)
        diagnostico.passo(f"celular: ligado na porta {p.porta}")
        info["qr"] = self._qr_svg(info["url"])
        info["auto"] = bool(self._cfg.get("celular_auto"))
        info["pasta"] = p.pasta_recebidos
        return self._com_fora(p, info)

    def _guardar_celular(self, p):
        novo = {"porta": p.porta, "token": p.token, "pin": p.pin, "ip": p.ip_pedido, "token_remoto": p.token_remoto}
        if self._cfg.get("celular") != novo:
            self._cfg["celular"] = novo
            salvar_config(self._cfg)

    def celular_trocar_ip(self, ip):
        p = getattr(self, "_celular", None)
        if not p or not p.ligado:
            return {"erro": "Ligue primeiro."}
        p.trocar_ip(ip)
        self._guardar_celular(p)
        return self.celular_ligar()

    def _qr_svg(self, texto):
        import base64
        import io
        import segno
        b = io.BytesIO()
        segno.make(texto, error="m", micro=False).save(b, kind="svg", scale=8, border=2, dark="#000", light="#fff")
        return "data:image/svg+xml;base64," + base64.b64encode(b.getvalue()).decode()

    def celular_estado(self):
        p = getattr(self, "_celular", None)
        if not p or not p.ligado:
            return {"ligado": False, "auto": bool(self._cfg.get("celular_auto"))}
        info = p.info()
        info["auto"] = bool(self._cfg.get("celular_auto"))
        info["pasta"] = p.pasta_recebidos
        return self._com_fora(p, info)

    def _com_fora(self, p, info):
        t = getattr(self, "_tunel", None)
        info["fora"] = ""
        if p.tunel and t and t.ligado:
            info["fora"] = f"{p.tunel}/c/{p.token_remoto}/"
            info["qr_fora"] = self._qr_svg(info["fora"])
        return info

    def celular_remoto(self, ligar=True):
        """Acesso de fora de casa: liga/desliga o túnel do Cloudflare para o servidor do celular."""
        import remoto
        t = getattr(self, "_tunel", None)
        p = getattr(self, "_celular", None)
        if not ligar:
            if t:
                t.desligar()
            if p:
                p.tunel = None
            diagnostico.passo("celular: fora de casa desligado")
            return {"ok": True}
        info = self.celular_ligar()
        if info.get("erro"):
            return info
        p = self._celular
        if not t:
            t = self._tunel = remoto.Tunel(os.path.join(_dir_config(), "ferramentas"), aviso=self._aviso_tunel)
            import atexit
            atexit.register(t.desligar)
        self._emitir("remoto", fase="ligando", pct=0)
        try:
            url = t.ligar(p.porta, progresso=lambda pct: self._emitir("remoto", fase="baixando", pct=pct))
        except Exception as e:  # noqa: BLE001
            p.tunel = None
            return {"erro": str(e)[:200]}
        p.tunel = url
        diagnostico.passo("celular: fora de casa ligado")
        self._guardar_celular(p)
        return self._com_fora(p, {"ok": True})

    def _aviso_tunel(self, tipo, **dados):
        p = getattr(self, "_celular", None)
        if p:
            p.tunel = None
        self._emitir(tipo, **dados)

    def celular_desligar(self):
        self.celular_remoto(False)
        p = getattr(self, "_celular", None)
        if p:
            p.desligar()
        return True

    def celular_novo_codigo(self):
        """Troca o código secreto: o celular antigo deixa de entrar e é preciso ler o QR de novo."""
        self.celular_remoto(False)
        p = getattr(self, "_celular", None)
        if p:
            p.desligar()
        self._celular = None
        self._cfg.pop("celular", None)
        import secrets
        import celular
        self._cfg["celular"] = {"porta": (p.porta if p else None), "token": secrets.token_urlsafe(9),
                                "pin": celular.novo_pin(), "ip": (p.ip_pedido if p else None)}
        salvar_config(self._cfg)
        return self.celular_ligar()

    def celular_auto(self, ligar):
        self._cfg["celular_auto"] = bool(ligar)
        salvar_config(self._cfg)
        return True

    def celular_mandar(self, caminhos):
        p = self._ponte_celular()
        if not p.ligado:
            r = self.celular_ligar()
            if r.get("erro"):
                return r
        return {"arquivos": p.mandar(caminhos), "conectado": p.conectado()}

    def celular_escolher(self):
        import webview
        dlg = getattr(getattr(webview, "FileDialog", None), "OPEN", None) or webview.OPEN_DIALOG
        r = self._dialogo(dlg, allow_multiple=True) if self._janela else None
        if not r:
            return {"arquivos": []}
        return self.celular_mandar([r] if isinstance(r, str) else list(r))

    def celular_tirar(self, ident):
        p = getattr(self, "_celular", None)
        if p:
            p.tirar(ident)
        return True

    def pdf_miniatura(self, caminho, pagina, largura=170):
        import ferramentas_pdf
        try:
            return ferramentas_pdf.miniatura(caminho, int(pagina), int(largura))
        except Exception:  # noqa: BLE001
            return ""

    # ---------------------------------------------------------------- assinatura (fica só neste PC)
    def _arq_assinatura(self):
        return os.path.join(_dir_config(), "assinatura.png")

    def assinatura_salva(self):
        import base64
        try:
            with open(self._arq_assinatura(), "rb") as f:
                return "data:image/png;base64," + base64.b64encode(f.read()).decode()
        except OSError:
            return ""

    def assinatura_salvar(self, dado):
        import base64
        try:
            if not dado:
                if os.path.exists(self._arq_assinatura()):
                    os.remove(self._arq_assinatura())
                return {"ok": True}
            os.makedirs(os.path.dirname(self._arq_assinatura()), exist_ok=True)
            with open(self._arq_assinatura(), "wb") as f:
                f.write(base64.b64decode(dado.split(",", 1)[1]))
            return {"ok": True}
        except Exception as e:  # noqa: BLE001
            return {"erro": str(e)[:200]}

    def assinatura_de_imagem(self):
        import webview

        import ferramentas_pdf
        dlg = getattr(getattr(webview, "FileDialog", None), "OPEN", None) or webview.OPEN_DIALOG
        r = self._dialogo(dlg, allow_multiple=False, file_types=("Imagens (*.png;*.jpg;*.jpeg;*.webp;*.bmp;*.heic)",))
        if not r:
            return {}
        try:
            return {"imagem": ferramentas_pdf.assinatura_de_imagem(r[0] if isinstance(r, (list, tuple)) else r)}
        except Exception as e:  # noqa: BLE001
            return {"erro": str(e)[:200]}

    # ---------------------------------------------------------------- execução
    # ================================================================ fila de downloads
    # Cada vídeo ou música vira um "item". Produtores leem os links (abrindo playlists e listas
    # do Spotify) e põem os itens na fila; 1 a 3 trabalhadores baixam ao mesmo tempo.
    def _nova_sessao(self):
        self._baixando, self._cancelar = True, False
        self._cancelados = set()
        self._resumo = {"total": 0, "pronto": 0, "erro": 0, "cancelado": 0, "pulado": 0}
        self._emitir("inicio")

    def _garantir_trabalhadores(self, n):
        while self._trabalhadores < n:
            self._trabalhadores += 1
            threading.Thread(target=self._trabalhar, daemon=True).start()

    def _publico(self, it):
        d = {k: it.get(k) for k in ("id", "titulo", "origem", "miniatura", "estado", "pct",
                                    "detalhe", "arquivo", "pasta", "erro")}
        d["midia"] = it["tipo"]
        return d

    def _atualizar(self, it, **mud):
        it.update(mud)
        it["_t"] = time.monotonic()
        self._emitir("item", **self._publico(it))
        if "estado" in mud:
            self._fila_marcar()

    def _novo_item(self, lote, tipo, **dados):
        with self._lock:
            self._seq += 1
            it = {"id": self._seq, "lote": lote, "tipo": tipo, "estado": "esperando", "pct": 0,
                  "detalhe": "Na fila", "titulo": "", "origem": "", "miniatura": "", "arquivo": "",
                  "pasta": "", "erro": ""}
            it.update(dados)
            self._itens[it["id"]] = it
            self._fila_marcar()
            self._resumo["total"] = self._resumo.get("total", 0) + 1
            self._emitir("item", **self._publico(it))
            if it["estado"] == "esperando":
                self._fila.put(it["id"])
            else:
                self._resumo[it["estado"]] = self._resumo.get(it["estado"], 0) + 1
            return it

    def _final(self, it, estado, **mud):
        """Marca o item como terminado (pronto, erro, cancelado ou pulado)."""
        with self._lock:
            if it["estado"] in ("pronto", "erro", "cancelado", "pulado"):
                return
            if estado == "pronto":
                mud.setdefault("detalhe", "Pronto")
            elif estado == "cancelado":
                mud.setdefault("detalhe", "Cancelado")
            self._resumo[estado] = self._resumo.get(estado, 0) + 1
            self._atualizar(it, estado=estado, pct=100 if estado in ("pronto", "pulado") else it.get("pct"), **mud)
            r = self._resumo
            feitos = r["pronto"] + r["erro"] + r["cancelado"] + r["pulado"]
            self._status(f"{feitos} de {r['total']} terminados", "", feitos * 100 / max(1, r["total"]))
        if estado == "pronto":
            self._log(f"{it['titulo']}", "ok")
            self._registrar(it)
            try:
                self._par_junto(it)
            except Exception as e:  # noqa: BLE001
                diagnostico.passo(f"sincronizar par: {e}")
        elif estado == "erro":
            self._log(f"{it['titulo'] or it.get('url') or 'item'} — {it.get('erro')}", "erro")

    def _busca_opts(self, lote):
        return {"quiet": True, "no_warnings": True, "extract_flat": True, "playlistend": 6,
                "js_runtimes": lote["opts"].get("js_runtimes"), "logger": _LoggerMudo()}

    def _produzir(self, trabalhos, lote):
        pasta = lote.get("pasta_musica") or lote["pasta"]
        try:
            with yt_dlp.YoutubeDL(self._busca_opts(lote)) as busca:
                for kind, valor in trabalhos:
                    if self._cancelar:
                        break
                    try:
                        if kind == "url":
                            self._expandir_url(valor, lote)
                            continue
                        if kind == "spotify":
                            tipo_sp, sid = valor
                            self._status("Lendo a lista do Spotify…", "", None)
                            nome, faixas = spotify_embed(busca, tipo_sp, sid)
                            if tipo_sp == "playlist" and len(faixas) >= 100:
                                nome, faixas = self._playlist_grande(busca, sid, nome, faixas)
                            destino = os.path.join(pasta, yt_dlp.utils.sanitize_filename(nome))
                            # 0.42: música avulsa e álbum vão para a pasta do álbum; playlist fica na pasta dela
                            itens = [{"faixa": f, "por_album": tipo_sp != "playlist"} for f in faixas]
                        elif kind == "spotify_faixas":
                            nome = "Músicas do Spotify"
                            destino = pasta
                            itens = [{"spotify": sid, "por_album": True} for sid in valor]
                        else:
                            grupo, linhas = valor
                            nome = grupo or "Músicas"
                            destino = os.path.join(pasta, yt_dlp.utils.sanitize_filename(nome))
                            itens = []
                            for l in linhas:
                                f = linha_para_faixa(l)
                                f["album"] = grupo or ""
                                itens.append({"faixa": f})
                        if not itens:
                            raise RuntimeError("Nenhuma música encontrada (playlist vazia ou privada?).")
                        self._log(f"🎧 {nome}: {len(itens)} música(s) → pasta “{os.path.basename(destino)}”")
                        for d in itens:
                            f = d.get("faixa")
                            rot = (f"{f['artista']} - {f['titulo']}" if f["artista"] else f["titulo"]) if f else "Música do Spotify"
                            self._novo_item(lote, "musica", titulo=rot, origem=nome, destino=destino,
                                            refazer=rot if f else f"https://open.spotify.com/track/{d['spotify']}", **d)
                    except Exception as e:  # noqa: BLE001
                        rot = valor if isinstance(valor, str) else ("Spotify" if "spotify" in kind else "Lista")
                        self._novo_item(lote, "video", titulo=rot, url=valor if isinstance(valor, str) else "",
                                        estado="erro", erro=erro_amigavel(e), detalhe="Não deu certo")
        finally:
            with self._lock:
                self._produtores -= 1

    PLAYLIST_RE = re.compile(r"[?&]list=|/playlist|/sets/|/album/", re.I)

    def _expandir_url(self, url, lote):
        """Playlist do YouTube vira um item por vídeo; link comum vira um item só."""
        corte = lote["corte"]
        origem = ""
        if corte:
            a, b = corte
            origem = f"Trecho {fmt_tempo(a)} até {fmt_tempo(b) if b else 'o fim'}"
        abrir = self.PLAYLIST_RE.search(url) and (lote["playlist"] or "v=" not in url)
        if abrir:
            self._status("Lendo a playlist…", "", None)
            o = {"quiet": True, "no_warnings": True, "extract_flat": "in_playlist", "logger": _LoggerMudo(),
                 "noplaylist": not lote["playlist"], "js_runtimes": lote["opts"].get("js_runtimes")}
            with yt_dlp.YoutubeDL(o) as y:
                info = y.extract_info(url, download=False)
            if info and info.get("_type") == "playlist":
                nome = info.get("title") or "Playlist"
                n = 0
                for e in info.get("entries") or []:
                    if not e:
                        continue
                    link = e.get("url") or e.get("webpage_url")
                    if not link:
                        continue
                    if not re.match(r"https?://", link) and e.get("ie_key") == "Youtube":
                        link = f"https://www.youtube.com/watch?v={link}"
                    mini = ((e.get("thumbnails") or [{}])[-1] or {}).get("url") or ""
                    self._novo_item(lote, "video", titulo=e.get("title") or link, url=link,
                                    origem=nome, miniatura=mini)
                    n += 1
                self._log(f"Playlist “{nome}”: {n} vídeo(s) na fila")
                return
        self._novo_item(lote, "video", titulo=url, url=url, origem=origem)

    def _trabalhar(self):
        busca = None
        try:
            while True:
                try:
                    iid = self._fila.get(timeout=0.4)
                except queue.Empty:
                    with self._lock:
                        if self._produtores == 0 and self._fila.empty():
                            self._trabalhadores -= 1
                            if self._trabalhadores == 0:
                                self._terminar()
                            return
                    continue
                it = self._itens.get(iid)
                if not it or it["estado"] != "esperando":
                    continue
                if self._cancelar or iid in self._cancelados:
                    self._final(it, "cancelado")
                    continue
                try:
                    if it["tipo"] == "musica":
                        if busca is None:
                            busca = yt_dlp.YoutubeDL(self._busca_opts(it["lote"]))
                        self._baixar_musica(it, busca)
                    else:
                        self._baixar_video(it)
                except Exception as e:  # noqa: BLE001
                    if isinstance(e, Cancelado) or self._cancelar or iid in self._cancelados:
                        self._final(it, "cancelado")
                    else:
                        self._final(it, "erro", erro=erro_amigavel(e), detalhe="Não deu certo")
                        self._talvez_motor(e, it.get("url") or "")
        except Exception:  # noqa: BLE001  (não deveria acontecer; não deixa a fila presa)
            with self._lock:
                self._trabalhadores -= 1
                if self._trabalhadores == 0 and self._produtores == 0:
                    self._terminar()
        finally:
            if busca is not None:
                try:
                    busca.close()
                except Exception:  # noqa: BLE001
                    pass

    def _terminar(self):
        self._baixando = False
        r = dict(self._resumo)
        self._emitir("fim", erros=r.get("erro", 0), cancelado=self._cancelar, prontos=r.get("pronto", 0),
                     pulados=r.get("pulado", 0), cancelados=r.get("cancelado", 0), total=r.get("total", 0))

    def _ganchos(self, it):
        def progresso(d):
            if self._cancelar or it["id"] in self._cancelados:
                raise Cancelado("Cancelado pelo usuário")
            if d["status"] == "downloading":
                if time.monotonic() - it.get("_t", 0) < 0.3:
                    return
                total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
                feito = d.get("downloaded_bytes") or 0
                pct = round(feito / total * 100, 1) if total else None
                partes = [f"{feito / 1_048_576:.1f}" + (f" de {total / 1_048_576:.1f}" if total else "") + " MB"]
                if d.get("speed"):
                    partes.append(f"{d['speed'] / 1_048_576:.1f} MB/s")
                if d.get("eta"):
                    partes.append(f"faltam {fmt_tempo(d['eta'])}")
                self._atualizar(it, estado="baixando", pct=pct, detalhe="  ·  ".join(partes))
            elif d["status"] == "finished":
                self._atualizar(it, estado="processando", pct=100, detalhe="Quase lá…")

        def pos(d):
            if d["status"] == "started" and it["estado"] != "processando":
                self._atualizar(it, estado="processando", detalhe="Convertendo…")
            fp = (d.get("info_dict") or {}).get("filepath")
            if d["status"] == "finished" and fp:
                it["_arquivo"] = fp
        return progresso, pos

    @staticmethod
    def _arquivo_final(it, info):
        fp = it.get("_arquivo")
        if not fp and info:
            rd = info.get("requested_downloads") or []
            fp = (rd[-1].get("filepath") if rd else None) or info.get("filepath")
        return fp or ""

    @staticmethod
    def _mini(info):
        m = info.get("thumbnail")
        if not m and info.get("thumbnails"):
            m = (info["thumbnails"][-1] or {}).get("url")
        return m or ""

    GIF_DIRETO = re.compile(r"https?://(?:[\w-]+\.)?(?:giphy\.com|tenor\.com|gfycat\.com)/|\.gif(?:\?|$)", re.I)

    def _gif_direto(self, it):
        """Giphy, Tenor ou link .gif: baixa o GIF original (melhor que converter o vídeo deles)."""
        url = it["url"]
        self._atualizar(it, estado="baixando", pct=None, detalhe="Procurando o GIF…")
        with yt_dlp.YoutubeDL({"quiet": True, "logger": _LoggerMudo()}) as ydl:
            def ler(u):
                return ydl.urlopen(Request(u, headers={"User-Agent": "Mozilla/5.0"})).read(60 * 1024 * 1024)
            alvo, nome = None, "gif"
            m = re.search(r"giphy\.com/(?:gifs|stickers|media)/(?:[\w-]*-)?([A-Za-z0-9]{6,})", url)
            if m:
                alvo, nome = f"https://i.giphy.com/media/{m.group(1)}/giphy.gif", "giphy " + m.group(1)
            elif re.search(r"\.gif(?:\?|$)", url, re.I):
                alvo = url
                nome = os.path.splitext(os.path.basename(urllib.parse.urlparse(url).path))[0] or "gif"
            else:
                h = ler(url).decode("utf-8", "replace")
                g = re.search(r'https://media\d*\.tenor\.com/[^"\s<>]+?\.gif', h) or \
                    re.search(r'<meta[^>]+property="og:image"[^>]+content="([^"]+\.gif[^"]*)"', h)
                if g:
                    alvo = g.group(1) if g.lastindex else g.group(0)
                t = re.search(r"<title>([^<]{1,120})", h)
                nome = t.group(1).split("|")[0].strip() if t else "gif"
            if not alvo:
                return False
            dados = ler(alvo)
        if dados[:4] != b"GIF8":
            return False
        pasta = it["lote"]["pasta"]
        os.makedirs(pasta, exist_ok=True)
        base = yt_dlp.utils.sanitize_filename(nome)[:100] or "gif"
        destino, n = os.path.join(pasta, base + ".gif"), 2
        while os.path.exists(destino):
            destino, n = os.path.join(pasta, f"{base} ({n}).gif"), n + 1
        with open(destino, "wb") as f:
            f.write(dados)
        self._atualizar(it, titulo=base)
        self._final(it, "pronto", arquivo=destino, pasta=pasta)
        return True

    def _completar_musica(self, f, duracao=None):
        """0.50: todos os dados (álbum, faixa, disco, data, gênero, capa grande, ISRC, gravadora) e a letra."""
        import musica
        try:
            musica.completar(f)
        except Exception:  # noqa: BLE001
            pass
        if self._cfg.get("letras", True) and not f.get("letra"):
            try:
                import letras
                r = letras.buscar(f.get("artista"), f.get("titulo"), f.get("album"), duracao)
                if r:
                    f["letra"], f["_letra"] = r["texto"], r
            except Exception:  # noqa: BLE001
                pass

    def _salvar_lrc(self, arquivo, f):
        if f.get("_letra") and arquivo and os.path.isfile(arquivo):
            import letras
            letras.salvar_lrc(arquivo, f["_letra"], f.get("artista"), f.get("titulo"))

    def _tags_audio(self, it, info, arquivo):
        """Música baixada por link (YouTube Music…): capa e informações dentro do arquivo; com álbum, vai para a pasta dele."""
        import io

        import musica
        f = {"titulo": info.get("track") or info.get("title") or "", "artista": info.get("artist") or (info.get("uploader") or "").replace(" - Topic", ""),
             "album": info.get("album") or "", "album_artista": info.get("album_artist") or "",
             "faixa_n": info.get("track_number"), "ano": str(info.get("release_year") or "") or (info.get("upload_date") or "")[:4]}
        g = info.get("genre") or (info.get("genres") or [""])[0] or ""
        try:
            f["genero"] = musica.genero(f["album_artista"] or f["artista"], f["album"], f["titulo"]) if f["artista"] else ""
        except Exception:  # noqa: BLE001
            f["genero"] = ""
        f["genero"] = f["genero"] or (g if g and g.lower() not in ("music", "música") else "")
        self._completar_musica(f, info.get("duration"))
        capa = None
        if f.get("capa"):
            with yt_dlp.YoutubeDL({"quiet": True, "logger": _LoggerMudo()}) as ydl:
                capa = musica.baixar_capa(ydl, f["capa"]) or None
        mini = None if capa else self._mini(info)
        if mini:
            with yt_dlp.YoutubeDL({"quiet": True, "logger": _LoggerMudo()}) as ydl:
                bruto = musica.baixar_capa(ydl, mini) or None
            if bruto:
                try:       # miniatura do YouTube é deitada: corta o quadrado do meio (capa de música)
                    from PIL import Image
                    im = Image.open(io.BytesIO(bruto)).convert("RGB")
                    w, h = im.size
                    if abs(w - h) > 4:
                        lado = min(w, h)
                        im = im.crop(((w - lado) // 2, (h - lado) // 2, (w + lado) // 2, (h + lado) // 2))
                    b = io.BytesIO()
                    im.save(b, "JPEG", quality=92)
                    capa = b.getvalue()
                except Exception:  # noqa: BLE001
                    capa = None
        musica.gravar_tags(arquivo, f, capa)
        if f["album"] and it.get("lote", {}).get("tipo") == "Áudio" and not it.get("lote", {}).get("playlist"):
            pasta = musica.pasta_do_album(it["lote"].get("pasta_musica") or os.path.dirname(arquivo),
                                          f["album_artista"] or f["artista"].split(",")[0].strip(), f["album"])
            try:
                os.makedirs(pasta, exist_ok=True)
                novo = os.path.join(pasta, os.path.basename(arquivo))
                if not os.path.exists(novo):
                    os.replace(arquivo, novo)
                    arquivo = novo
                musica.salvar_capa_na_pasta(pasta, capa)
            except OSError:
                pass
        self._salvar_lrc(arquivo, f)
        return arquivo

    # ---------------------------------------------------------------- 0.64: fila que continua
    def _fila_arquivo(self):
        return os.path.join(_dir_config(), "fila.json")

    def _fila_ler(self):
        try:
            with open(self._fila_arquivo(), encoding="utf-8") as f:
                d = json.load(f)
            return [g for g in d.get("grupos", []) if g.get("linhas")]
        except (OSError, ValueError, AttributeError):
            return []

    def _fila_marcar(self):
        self._fila_sujo = True
        if self._fila_timer is None:
            self._fila_timer = threading.Timer(1.5, self._fila_salvar)
            self._fila_timer.daemon = True
            self._fila_timer.start()

    def _fila_grupos(self):
        """O que ainda falta baixar, agrupado por pedido, em linhas que o "iniciar" entende."""
        grupos = {}
        with self._lock:
            for iid in sorted(self._itens):
                it = self._itens[iid]
                lote = it.get("lote") or {}
                if it.get("estado") not in ("esperando", "baixando", "processando") or not lote.get("pedido"):
                    continue
                g = grupos.setdefault(id(lote), {"p": lote["pedido"], "linhas": [], "titulos": [], "_grupo": None})
                if it["tipo"] == "musica":
                    linha = it.get("refazer") or it.get("titulo")
                    origem = it.get("origem") or ""
                    if origem and origem != "Músicas do Spotify" and not re.match(r"https?://", linha or "") and origem != g["_grupo"]:
                        g["linhas"].append("# " + origem)
                        g["_grupo"] = origem
                else:
                    linha = it.get("url")
                if linha:
                    g["linhas"].append(linha)
                    g["titulos"].append(it.get("titulo") or linha)
        return [{k: v for k, v in g.items() if k != "_grupo"} for g in grupos.values() if g["linhas"]]

    def _fila_salvar(self):
        self._fila_timer = None
        if not self._fila_sujo:
            return
        self._fila_sujo = False
        grupos = self._fila_grupos() + list(self._fila_antiga)
        try:
            if grupos:
                os.makedirs(_dir_config(), exist_ok=True)
                tmp = self._fila_arquivo() + ".tmp"
                with open(tmp, "w", encoding="utf-8") as f:
                    json.dump({"grupos": grupos, "quando": time.time()}, f, ensure_ascii=False)
                os.replace(tmp, self._fila_arquivo())
            elif os.path.exists(self._fila_arquivo()):
                os.remove(self._fila_arquivo())
        except OSError:
            pass

    def fila_guardada(self):
        """Downloads que ficaram na fila quando o app fechou (para perguntar se continua)."""
        tit = [t for g in self._fila_antiga for t in g.get("titulos", [])]
        n = sum(len([l for l in g["linhas"] if not l.startswith("#")]) for g in self._fila_antiga)
        return {"n": n, "titulos": tit[:5]}

    def fila_retomar(self):
        grupos, self._fila_antiga = self._fila_antiga, []
        r = {"ok": True}
        for g in grupos:
            ped = dict(g["p"])
            if not ped.get("pasta") or not os.path.isdir(ped["pasta"]):
                ped["pasta"] = self._pastas()["musicas" if ped.get("tipo") == "Áudio" else "videos"]
            res = self.iniciar({**ped, "linhas": g["linhas"]})
            if res.get("erro"):
                r = res
        self._fila_marcar()
        return r

    def fila_descartar(self):
        self._fila_antiga = []
        self._fila_marcar()
        return True

    # ---------------------------------------------------------------- 0.64: motor do YouTube
    def _motor_checar(self, forcar=False):
        try:
            from yt_dlp.version import __version__ as v
            r = motor.atualizar(v, forcar=forcar)
            if r.get("novo"):
                self._emitir("motor", novo=r["novo"])
            return r
        except Exception as e:  # noqa: BLE001
            return {"erro": str(e)[:150]}

    def motor_estado(self):
        from yt_dlp.version import __version__ as v
        return motor.estado(v)

    def motor_atualizar(self):
        r = self._motor_checar(forcar=True)
        r["estado"] = self.motor_estado()
        return r

    QUEBROU_YT = re.compile(r"Unable to extract|Signature extraction|nsig|Requested format is not available|"
                            r"Precondition check failed|HTTP Error 403|Unable to download API page", re.I)

    def _talvez_motor(self, erro, url):
        """O YouTube mudou e o download quebrou: procura um motor novo na hora (no máximo a cada 30 min)."""
        if not self.QUEBROU_YT.search(str(erro)) or not re.search(r"youtu\.?be", url or "", re.I):
            return
        if time.time() - self._motor_forcado < 1800:
            return
        self._motor_forcado = time.time()
        threading.Thread(target=self._motor_checar, kwargs={"forcar": True}, daemon=True).start()

    def reiniciar_app(self):
        """Fecha e abre o app de novo (para valer o motor novo)."""
        try:
            self._fila_sujo = True
            self._fila_salvar()
            if getattr(sys, "frozen", False):
                cmd = [sys.executable]
            else:
                cmd = [sys.executable, os.path.abspath(__file__)]
            kw = {"creationflags": 0x00000008 | 0x00000200} if os.name == "nt" else {"start_new_session": True}
            subprocess.Popen(cmd, close_fds=True, **kw)
            threading.Timer(0.3, lambda: self._janela and self._janela.destroy()).start()
            return {"ok": True}
        except Exception as e:  # noqa: BLE001
            return {"erro": str(e)[:150]}

    # ---------------------------------------------------------------- 0.64: contas (login dentro do app)
    CONTAS = {
        "youtube": ("YouTube", "https://accounts.google.com/ServiceLogin?service=youtube&continue="
                    "https%3A%2F%2Fwww.youtube.com%2F", "youtube.com", ("SID", "__Secure-3PSID")),
        "instagram": ("Instagram", "https://www.instagram.com/accounts/login/", "instagram.com", ("sessionid",)),
        "x": ("X (Twitter)", "https://x.com/i/flow/login", "x.com", ("auth_token",)),
        "tiktok": ("TikTok", "https://www.tiktok.com/login", "tiktok.com", ("sessionid", "sid_tt")),
    }

    def _conta_arquivo(self, site):
        return os.path.join(_dir_config(), "contas", f"{site}.txt")

    def _conta_cookies(self, site):
        c = self._conta_arquivo(site)
        return c if os.path.isfile(c) else None

    @staticmethod
    def _site_de(url):
        h = (urllib.parse.urlparse(url or "").hostname or "").lower()
        for site, dom in (("youtube", "youtube.com"), ("youtube", "youtu.be"), ("instagram", "instagram.com"),
                          ("x", "x.com"), ("x", "twitter.com"), ("tiktok", "tiktok.com")):
            if h == dom or h.endswith("." + dom):
                return site
        return None

    def contas_estado(self):
        return {s: {"nome": v[0], "ok": bool(self._conta_cookies(s))} for s, v in self.CONTAS.items()}

    def conta_sair(self, site):
        try:
            os.remove(self._conta_arquivo(site))
        except OSError:
            pass
        if site == "youtube" and self._yt_jeito == "sua conta do YouTube":
            self._yt_jeito = None
        return self.contas_estado()

    @staticmethod
    def _cookies_netscape(cookies, host):
        """Cookies do pywebview (SimpleCookie) no formato que o yt-dlp lê (cookies.txt)."""
        from email.utils import parsedate_to_datetime
        agora = int(time.time())
        linhas = ["# Netscape HTTP Cookie File", "# Baixador: login feito dentro do app", ""]
        for c in cookies:
            for nome, m in c.items():
                dom = m["domain"] or ("." + host)
                try:
                    exp = int(parsedate_to_datetime(m["expires"]).timestamp())
                except Exception:  # noqa: BLE001
                    exp = 0
                if exp <= agora:
                    exp = agora + 30 * 86400
                linhas.append("\t".join([dom, "TRUE" if dom.startswith(".") else "FALSE", m["path"] or "/",
                                         "TRUE" if m["secure"] else "FALSE", str(exp), nome, m.value]))
        return "\n".join(linhas) + "\n"

    def conta_entrar(self, site):
        """Abre uma janela com a página de login do site. Quando a pessoa entra, guarda o login
        (cookies) só neste computador, em %APPDATA%\\Baixador\\contas, e fecha a janela."""
        if site not in self.CONTAS:
            return {"erro": "Site desconhecido."}
        import webview
        nome, url, host, precisa = self.CONTAS[site]
        velha = self._contas_janela.get(site)
        if velha:
            try:
                velha.destroy()
            except Exception:  # noqa: BLE001
                pass
        try:
            w = webview.create_window(f"Entrar no {nome} — Baixador", url, width=520, height=760,
                                      background_color="#0f0f0f")
        except Exception as e:  # noqa: BLE001
            return {"erro": f"Não consegui abrir a janela de login: {str(e)[:120]}"}
        self._contas_janela[site] = w
        fechada = threading.Event()
        try:
            w.events.closed += lambda: fechada.set()
        except Exception:  # noqa: BLE001
            pass

        def vigiar():
            fim = time.time() + 15 * 60
            while time.time() < fim and not fechada.is_set():
                time.sleep(1.5)
                try:
                    atual = w.get_current_url() or ""
                    h = (urllib.parse.urlparse(atual).hostname or "").lower()
                    if not (h == host or h.endswith("." + host)):
                        continue
                    cookies = w.get_cookies() or []
                    nomes = {n for c in cookies for n in c.keys()}
                    if not any(n in nomes for n in precisa):
                        continue
                    time.sleep(2)            # deixa o site terminar de gravar os outros cookies
                    cookies = w.get_cookies() or cookies
                    caminho = self._conta_arquivo(site)
                    os.makedirs(os.path.dirname(caminho), exist_ok=True)
                    with open(caminho, "w", encoding="utf-8") as f:
                        f.write(self._cookies_netscape(cookies, host))
                    diagnostico.passo(f"conta: login no {nome} guardado ({len(cookies)} cookies)")
                    self._emitir("conta", site=site, nome=nome, ok=True)
                    try:
                        w.destroy()
                    except Exception:  # noqa: BLE001
                        pass
                    return
                except Exception as e:  # noqa: BLE001
                    diagnostico.passo(f"conta {site}: {e}")
            if not self._conta_cookies(site):
                self._emitir("conta", site=site, nome=nome, ok=False)
        threading.Thread(target=vigiar, daemon=True).start()
        return {"ok": True}

    BOT_YT = re.compile(r"confirm you.re not a bot|Sign in to confirm|age-restricted|inappropriate for some users", re.I)

    def _jeitos_yt(self):
        """Planos para quando o YouTube pede "confirme que não é um robô":
        outro tipo de acesso e, se a pessoa deixar, o login que ela já tem no navegador."""
        jeitos = [({"extractor_args": {"youtube": {"player_client": ["tv_simply", "web_embedded", "android_vr"]}}},
                   "outro tipo de acesso")]
        conta = self._conta_cookies("youtube")
        if conta:
            jeitos.insert(0, ({"cookiefile": conta}, "sua conta do YouTube"))
        if self._cfg.get("login_navegador", True):
            loc, roam = os.environ.get("LOCALAPPDATA", ""), os.environ.get("APPDATA", "")
            casa = os.path.expanduser("~")
            nav = [("firefox", "Firefox", [os.path.join(roam, "Mozilla", "Firefox", "Profiles"),
                                           os.path.join(casa, ".mozilla", "firefox")]),
                   ("edge", "Edge", [os.path.join(loc, "Microsoft", "Edge", "User Data")]),
                   ("chrome", "Chrome", [os.path.join(loc, "Google", "Chrome", "User Data"),
                                         os.path.join(casa, ".config", "google-chrome")]),
                   ("brave", "Brave", [os.path.join(loc, "BraveSoftware", "Brave-Browser", "User Data")]),
                   ("opera", "Opera", [os.path.join(roam, "Opera Software", "Opera Stable")])]
            for chave, nome, pastas in nav:
                if any(p and os.path.isdir(p) for p in pastas):
                    jeitos.append(({"cookiesfrombrowser": (chave,)}, f"login do {nome}"))
        if self._yt_jeito:   # o que funcionou da última vez vai primeiro
            jeitos.sort(key=lambda j: j[1] != self._yt_jeito)
        return jeitos

    def _ler_link(self, opts, url, it):
        """extract_info com plano B. Devolve (ydl, info); quem chama usa `with ydl:`."""
        def tentar(extra):
            o = dict(opts)
            o.update(extra)
            y = yt_dlp.YoutubeDL(o)
            try:
                return y, y.extract_info(url, download=False)
            except BaseException:
                y.close()
                raise
        jeitos = self._jeitos_yt()
        if self._yt_jeito:   # já sabemos que o normal está bloqueado: começa pelo que deu certo
            for extra, rotulo in jeitos:
                if rotulo == self._yt_jeito:
                    try:
                        return tentar(extra)
                    except Exception:  # noqa: BLE001
                        self._yt_jeito = None
                    break
        try:
            return tentar({})
        except Exception as e:  # noqa: BLE001
            if not self.BOT_YT.search(str(e)):
                raise
            primeiro = e
        for extra, rotulo in jeitos:
            if self._cancelar or it["id"] in self._cancelados:
                raise Cancelado()
            self._atualizar(it, detalhe=f"O YouTube pediu verificação: tentando com {rotulo}…")
            try:
                r = tentar(extra)
                self._yt_jeito = rotulo
                diagnostico.passo(f"youtube: verificação contornada com {rotulo}")
                return r
            except Exception as e:  # noqa: BLE001
                diagnostico.passo(f"youtube: {rotulo} não serviu: {limpar_erro(e)[:120]}")
        raise primeiro

    def _baixar_video(self, it):
        lote = it["lote"]
        if lote.get("gif") and self.GIF_DIRETO.search(it.get("url") or ""):
            try:
                if self._gif_direto(it):
                    return
            except Exception as e:  # noqa: BLE001
                diagnostico.passo(f"gif direto: {e}")
        opts = dict(lote["opts"])
        prog, pos = self._ganchos(it)
        opts["progress_hooks"], opts["postprocessor_hooks"] = [prog], [pos]
        self._atualizar(it, estado="baixando", pct=None, detalhe="Lendo o link…")
        site = self._site_de(it["url"])
        if site in ("instagram", "x", "tiktok") and self._conta_cookies(site):
            opts["cookiefile"] = self._conta_cookies(site)     # 0.64: login feito dentro do app
        ydl, info = self._ler_link(opts, it["url"], it)
        with ydl:
            if not info:
                raise RuntimeError("Não consegui ler este link.")
            self._atualizar(it, titulo=info.get("title") or it["titulo"],
                            miniatura=self._mini(info) or it.get("miniatura", ""),
                            url=info.get("webpage_url") or it["url"])
            info = ydl.process_ie_result(info, download=True)
        arquivo = "" if info.get("_type") == "playlist" else self._arquivo_final(it, info)
        if arquivo and os.path.isfile(arquivo) and (lote.get("enquadrar") or lote.get("gif")):
            arquivo = self._depois_do_video(it, arquivo)
        if arquivo and os.path.isfile(arquivo) and lote.get("tipo") == "Áudio":
            try:
                self._atualizar(it, estado="processando", pct=None, detalhe="Pondo a capa e as informações…")
                arquivo = self._tags_audio(it, info, arquivo)
            except Exception as e:  # noqa: BLE001
                diagnostico.passo(f"capa da música: {e}")
        pasta = os.path.dirname(arquivo) if arquivo else lote["pasta"]
        self._final(it, "pronto", arquivo=arquivo, pasta=pasta)

    def _depois_do_video(self, it, arquivo):
        """Formato da tela (9:16…) e/ou GIF, depois de baixar. Fica só o arquivo final."""
        import ferramentas_extra
        lote = it["lote"]
        cancelado = lambda: self._cancelar or it["id"] in self._cancelados  # noqa: E731

        def prog(txt, pct=None):
            if time.monotonic() - it.get("_t", 0) >= 0.3 or pct is None:
                self._atualizar(it, estado="processando", pct=pct, detalhe=txt)

        enq = lote.get("enquadrar")
        try:
            if enq:
                import reenquadrar
                aj = {"seguir_o": enq.get("seguir_o") if enq.get("seguir_o") != "escolher" else "auto",
                      "zoom": max(100, min(400, float(enq.get("zoom") or 100))) / 100,
                      "pos": enq.get("pos")}
                modo = enq.get("modo") if enq.get("modo") in ("seguir", "centro", "fundo") else "seguir"
                novo = reenquadrar.reenquadrar_um(arquivo, enq["formato"], modo, enq.get("tamanho") or "rede",
                                                  "", prog, cancelado, aj=aj)
                self._apagar(arquivo)
                arquivo = novo
            if lote.get("gif"):
                saida = os.path.splitext(arquivo)[0] + ".gif"
                ferramentas_extra.video_para_gif(arquivo, saida, prog, cancelado, **({"largura": 360, "fps": 12} if lote.get("gif_leve") else {"largura": 640}))
                self._apagar(arquivo)
                arquivo = saida
        except ferramentas_extra.ErroConversao as e:
            if cancelado():
                raise Cancelado("Cancelado pelo usuário") from None
            raise RuntimeError(str(e)) from None
        return arquivo

    @staticmethod
    def _apagar(c):
        try:
            os.remove(c)
        except OSError:
            pass

    def _baixar_musica(self, it, busca):
        import musica
        lote = it["lote"]
        destino = it["destino"]
        f = it.get("faixa")
        if f is None:
            self._atualizar(it, estado="baixando", pct=None, detalhe="Lendo a música no Spotify…")
            f = spotify_embed(busca, "track", it["spotify"])[1][0]
            it["faixa"] = f
        if f.get("sid") and not f.get("_meta"):           # 0.42: álbum, nº da faixa, ano e capa
            self._atualizar(it, estado="baixando", pct=None, detalhe="Lendo o álbum…")
            m = musica.spotify_meta(busca, f["sid"])
            for k, v in m.items():
                if v and (not f.get(k) or k in ("capa", "album_artista", "total")):
                    f[k] = v
            f["_meta"] = True
        if it.get("por_album"):
            destino = it["destino"] = musica.pasta_do_album(it.setdefault("destino_base", destino), f.get("album_artista") or f.get("artista", "").split(",")[0].strip(),
                                                             f.get("album"))
        os.makedirs(destino, exist_ok=True)
        rotulo = f"{f['artista']} - {f['titulo']}" if f["artista"] else f["titulo"]
        it["refazer"] = rotulo
        alvo = yt_dlp.utils.sanitize_filename(rotulo).lower()
        for nome in os.listdir(destino):
            if os.path.splitext(nome)[0].lower() == alvo:
                self._final(it, "pulado", titulo=rotulo, detalhe="Já estava na pasta",
                            arquivo=os.path.join(destino, nome), pasta=destino)
                return
        self._atualizar(it, estado="baixando", pct=None, titulo=rotulo, detalhe="Procurando no YouTube Music…")
        link, fonte = youtube_melhor_resultado(busca, f)
        if not link:
            raise RuntimeError("não encontrada no YouTube Music nem no YouTube")
        opts = dict(lote["opts_musica"])
        opts["outtmpl"] = os.path.join(destino, "%(artist)s - %(track)s.%(ext)s")
        prog, pos = self._ganchos(it)
        opts["progress_hooks"], opts["postprocessor_hooks"] = [prog], [pos]
        ydl, info = self._ler_link(opts, link, it)
        with ydl:
            if not f["artista"]:
                f["artista"] = (info.get("artist") or info.get("uploader") or "").replace(" - Topic", "")
            info.update({"title": f["titulo"], "track": f["titulo"],
                         "artist": f["artista"] or "Desconhecido",
                         "artists": (f["artista"] or "Desconhecido").split(", "),
                         "creators": None, "album": f["album"] or None,
                         "album_artist": f.get("album_artista") or None, "track_number": f.get("faixa_n"),
                         "meta_date": f.get("data") or None, "description": None, "synopsis": None,
                         "genre": None, "genres": None, "categories": None, "tags": None})
            self._atualizar(it, miniatura=self._mini(info), url=link, detalhe=f"Encontrada no {fonte}")
            info = ydl.process_ie_result(info, download=True)
        arquivo = self._arquivo_final(it, info)
        if arquivo and os.path.isfile(arquivo):
            self._atualizar(it, estado="processando", pct=None, detalhe="Pondo a capa e as informações…")
            capa = musica.baixar_capa(busca, f["capa"]) if f.get("capa") else None
            if not f.get("genero"):
                try:
                    f["genero"] = musica.genero(f.get("album_artista") or f.get("artista"), f.get("album"), f.get("titulo"))
                except Exception:  # noqa: BLE001
                    pass
            self._completar_musica(f, f.get("duracao") or info.get("duration"))
            if not capa and f.get("capa"):
                capa = musica.baixar_capa(busca, f["capa"])
            musica.gravar_tags(arquivo, f, capa)
            self._salvar_lrc(arquivo, f)
            if it.get("por_album") and f.get("album"):
                musica.salvar_capa_na_pasta(destino, capa)
        self._final(it, "pronto", arquivo=arquivo, pasta=os.path.dirname(arquivo) if arquivo else destino)

    def _playlist_grande(self, ydl_busca, sid, nome, faixas):
        cid, sec = self._cfg.get("spotify_id"), self._cfg.get("spotify_secret")
        if not (cid and sec):
            self._log("Esta playlist tem mais de 100 músicas e o Spotify só mostra as 100 "
                      "primeiras. Para pegar todas, veja “Playlists grandes” no menu Spotify.",
                      "aviso")
            return nome, faixas
        self._status("Playlist grande: lendo a lista completa…", "", None)
        try:
            api = SpotifyAPI(ydl_busca, cid, sec)
            n2, todas = api.playlist(sid, lambda n, t: self._status(
                f"Lendo a lista completa do Spotify… {n}/{t or '?'}"))
            if todas:
                return n2 or nome, todas
        except HTTPError as e:
            if e.status in (403, 404):
                self._log("O Spotify não libera a lista completa desta playlist para apps "
                          "(playlists feitas pelo próprio Spotify). Baixando as 100 primeiras.",
                          "aviso")
            else:
                self._log(f"Erro na API do Spotify ({e.status}); baixando as 100 primeiras.",
                          "aviso")
        except Exception as e:  # noqa: BLE001
            self._log(f"Não consegui usar as chaves do Spotify ({limpar_erro(e)[:120]}); "
                      "baixando as 100 primeiras.", "aviso")
        return nome, faixas


def icone_janela():
    """No Windows a janela só aceita ícone .ico (com .png ela não abre).
    No .exe, None faz a janela usar o ícone gravado no próprio .exe."""
    if os.name != "nt":
        return recurso("icone.png")
    if getattr(sys, "frozen", False):
        return None
    return recurso("icone.ico")


JS_SITE = r"""(() => {
  if (window.__bxVoltar) return; window.__bxVoltar = 1;
  const b = document.createElement("button");
  b.textContent = "\u2190 Voltar"; b.title = "Voltar (Alt + \u2190)";
  b.style.cssText = "position:fixed;left:12px;bottom:12px;z-index:2147483647;font:600 14px system-ui,sans-serif;" +
    "padding:8px 14px;border-radius:999px;border:1px solid #444;background:#111;color:#fff;cursor:pointer;opacity:.9;box-shadow:0 4px 16px rgba(0,0,0,.35)";
  b.onclick = () => history.back();
  (document.body || document.documentElement).appendChild(b);
  addEventListener("keydown", e => { if (e.altKey && e.key === "ArrowLeft") { e.preventDefault(); history.back(); } });
})();"""


def ligar_downloads(api):
    """Downloads feitos na janela de site vão direto para Downloads/Baixados de sites, sem perguntar."""
    ec = sys.modules.get("webview.platforms.edgechromium")
    if not ec or not hasattr(ec, "EdgeChrome") or getattr(ec.EdgeChrome, "_baixador", False):
        return
    original = ec.EdgeChrome.on_download_starting

    def baixando(self, sender, args):
        try:
            if api._cfg.get("perguntar_pasta", False):
                original(self, sender, args)            # janela "Salvar como" (começa em Downloads)
                if args.Cancel:
                    return
                api._download_de_site(args, escolhido=True)
                return
            api._download_de_site(args)
        except Exception as e:  # noqa: BLE001
            diagnostico.passo(f"download de site: {e}")
            original(self, sender, args)
    ec.EdgeChrome.on_download_starting = baixando
    ec.EdgeChrome._baixador = True


def ligar_soltar(janela, api):
    """Arrastar arquivos para dentro da janela: o pywebview entrega o caminho completo."""
    try:
        ligar_downloads(api)
    except Exception as e:  # noqa: BLE001
        diagnostico.passo(f"downloads de site indisponíveis: {e}")
    try:
        from webview.dom import DOMEventHandler
    except Exception:  # noqa: BLE001
        return

    def soltar(e):
        try:
            arquivos = [f.get("pywebviewFullPath") for f in (e.get("dataTransfer") or {}).get("files") or []
                        if isinstance(f, dict)]
            arquivos = [a for a in arquivos if a][:500]
            if arquivos:
                api._emitir("soltar", arquivos=api.infos_soltos(arquivos))
        except Exception as erro:  # noqa: BLE001
            diagnostico.passo(f"soltar: {erro}")

    # Só o "drop" vai para o Python. O dragenter/dragover ficam na tela (JS): mandar cada movimento
    # do mouse para cá travava o app ao arrastar.
    try:
        janela.dom.document.events.drop += DOMEventHandler(soltar, True, False)
    except Exception as e:  # noqa: BLE001
        diagnostico.passo(f"arrastar e soltar indisponível: {e}")


def ja_aberto_depois_de_atualizar():
    """Depois de atualizar, o instalador e o ajudante da atualização abrem o app: só o primeiro fica."""
    if os.name != "nt" or "--atualizado" not in sys.argv:
        return False
    try:
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.CreateMutexW.restype = ctypes.c_void_p
        main._mutex = k.CreateMutexW(None, False, "Local\\BaixadorAtualizado")
        if ctypes.get_last_error() != 183:                 # 183 = já existe
            return False
        u = ctypes.windll.user32
        h = u.FindWindowW(None, APP_NOME)
        if h:
            u.ShowWindow(h, 9)                             # restaura se estiver minimizada
            u.SetForegroundWindow(h)
        return True
    except Exception:  # noqa: BLE001
        return False


def main():
    if ja_aberto_depois_de_atualizar():
        return
    if os.name == "nt":
        try:   # mesmo nome nos avisos do Windows e na barra de tarefas
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(AUMID)
        except Exception:  # noqa: BLE001
            pass
    diagnostico.passo("carregando o componente de janela (pywebview)…")
    import webview
    diagnostico.passo("pywebview carregado")
    if not diagnostico.conferir_webview2(APP_NOME):
        return
    api = Api()
    html = recurso("ui", "index.html")
    diagnostico.passo(f"tela: {html}")
    if not html:
        raise RuntimeError("A pasta 'ui' não foi encontrada junto do programa.")
    try:   # links de "nova guia" ficam dentro do app; downloads permitidos (salvos direto, ver ligar_downloads)
        webview.settings["ALLOW_DOWNLOADS"] = True
        webview.settings["OPEN_EXTERNAL_LINKS_IN_BROWSER"] = False
    except Exception:  # noqa: BLE001
        pass
    janela = webview.create_window(
        APP_NOME, url=html, js_api=api, width=1000, height=880, min_size=(720, 640),
        background_color="#0f0f0f", text_select=True)
    api._janela = janela
    janela.events.shown += lambda: diagnostico.passo("janela apareceu na tela")
    janela.events.loaded += lambda: diagnostico.passo("página carregada")
    diagnostico.passo("abrindo a janela…")
    # private_mode=False: sem isso o WebView2 apaga o que a tela guarda (favoritas, tour, cor…) a cada vez que abre
    guardar = os.path.join(_dir_config(), "tela")
    try:
        os.makedirs(guardar, exist_ok=True)
    except OSError:
        guardar = None
    if guardar:
        limpar_cache_tela(guardar)
    webview.start(ligar_soltar, (janela, api), debug=bool(os.environ.get("BAIXADOR_DEBUG")),
                  icon=icone_janela(), private_mode=False, storage_path=guardar)
    diagnostico.passo("janela fechada, fim.")


if __name__ == "__main__":
    try:
        main()
    except Exception as e:  # noqa: BLE001
        diagnostico.erro_fatal(APP_NOME, e, "Baixador")
