"""Motor do YouTube (yt-dlp) que se atualiza sozinho, sem reinstalar o app.

O app já vem com um yt-dlp dentro. Quando sai um mais novo, ele é baixado da página oficial do
yt-dlp no GitHub (arquivo "yt-dlp", conferido pelo SHA-256 publicado junto) para
%APPDATA%\\Baixador\\motor e passa a valer na próxima vez que o app abrir. Se o motor baixado der
qualquer problema ao carregar, o app volta para o que veio dentro dele e apaga o baixado.
"""
import hashlib
import importlib.abc
import json
import os
import re
import sys
import tempfile
import time
import urllib.request
import zipfile
import zipimport

BASE = "https://github.com/yt-dlp/yt-dlp/releases"
NOMES = ("yt_dlp", "yt_dlp_ejs")
_carregado = {"de": "embutido", "versao": "", "erro": ""}


def _pasta():
    base = os.environ.get("APPDATA") or os.path.join(os.path.expanduser("~"), ".config")
    return os.path.join(base, "Baixador", "motor")


def _ler_info():
    try:
        with open(os.path.join(_pasta(), "motor.json"), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _gravar_info(info):
    os.makedirs(_pasta(), exist_ok=True)
    tmp = os.path.join(_pasta(), "motor.json.tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(info, f, ensure_ascii=False, indent=2)
    os.replace(tmp, os.path.join(_pasta(), "motor.json"))


def numero(v):
    """'2026.12.12' -> (2026, 12, 12); para comparar versões."""
    return tuple(int(x) for x in re.findall(r"\d+", v or "")) or (0,)


def _sha256(caminho):
    h = hashlib.sha256()
    with open(caminho, "rb") as f:
        for bloco in iter(lambda: f.read(1 << 20), b""):
            h.update(bloco)
    return h.hexdigest()


class _Achador(importlib.abc.MetaPathFinder):
    """Fica na frente de tudo (inclusive do que veio empacotado) para os módulos do yt-dlp."""

    def __init__(self, arquivo):
        self.arquivo = arquivo
        self._zi = {}

    def find_spec(self, nome, path=None, target=None):
        partes = nome.split(".")
        if partes[0] not in NOMES:
            return None
        pasta = os.path.join(self.arquivo, *partes[:-1]) if len(partes) > 1 else self.arquivo
        zi = self._zi.get(pasta)
        if zi is None:
            try:
                zi = self._zi[pasta] = zipimport.zipimporter(pasta)
            except zipimport.ZipImportError:
                return None
        try:
            return zi.find_spec(nome)
        except Exception:  # noqa: BLE001
            return None


def _limpar_modulos():
    for m in list(sys.modules):
        if m.split(".")[0] in NOMES:
            del sys.modules[m]


def carregar():
    """Chamado antes do primeiro `import yt_dlp`. Usa o motor baixado se ele for mais novo e
    carregar direito; senão fica o que veio no app."""
    info = _ler_info()
    arq = info.get("arquivo") and os.path.join(_pasta(), info["arquivo"])
    if not arq or not os.path.isfile(arq):
        return _carregado
    achador = _Achador(arq)
    sys.meta_path.insert(0, achador)
    try:
        if info.get("sha256") and _sha256(arq) != info["sha256"]:
            raise RuntimeError("arquivo do motor alterado")
        import yt_dlp  # noqa: F401
        from yt_dlp.version import __version__ as v
        yt_dlp.YoutubeDL({"quiet": True, "no_warnings": True}).close()
        if not str(getattr(yt_dlp, "__file__", "")).startswith(arq):
            raise RuntimeError("o motor baixado não foi usado")
        _carregado.update(de="baixado", versao=v)
    except Exception as e:  # noqa: BLE001  volta para o embutido e esquece o baixado
        try:
            sys.meta_path.remove(achador)
        except ValueError:
            pass
        _limpar_modulos()
        _carregado.update(de="embutido", erro=str(e)[:200])
        try:
            os.remove(arq)
        except OSError:
            pass
        try:
            _gravar_info({"falhou": info.get("versao"), "erro": str(e)[:200], "checado": info.get("checado", 0)})
        except OSError:
            pass
    return _carregado


def estado(versao_em_uso):
    info = _ler_info()
    return {"em_uso": versao_em_uso, "de": _carregado["de"], "baixada": info.get("versao") if info.get("arquivo") else "",
            "checado": info.get("checado", 0), "erro": _carregado.get("erro") or info.get("erro", "")}


class _Anotar(urllib.request.HTTPRedirectHandler):
    """Guarda os endereços por onde o pedido passou (o GitHub leva 'latest' para a versão)."""

    def __init__(self):
        self.passou = []

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        self.passou.append(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _abrir(url, tempo=30, anotar=None):
    req = urllib.request.Request(url, headers={"User-Agent": "Baixador"})
    if anotar is None:
        return urllib.request.urlopen(req, timeout=tempo)
    return urllib.request.build_opener(anotar).open(req, timeout=tempo)


def ultima_versao():
    """Versão mais nova publicada (pelo endereço para onde 'latest' leva, sem usar a API)."""
    anotar = _Anotar()
    with _abrir(f"{BASE}/latest/download/SHA2-256SUMS", anotar=anotar) as r:
        somas = r.read().decode("utf-8", "replace")
    m = None
    for u in anotar.passou:
        m = re.search(r"/releases/download/([^/?]+)/", u) or m
    if not m:
        raise RuntimeError("não consegui ler a versão mais nova")
    tag = m.group(1)
    s = re.search(r"^([0-9a-f]{64})\s+\*?yt-dlp\s*$", somas, re.M)
    if not s:
        raise RuntimeError("sem a soma de conferência do motor")
    return tag, s.group(1)


def atualizar(versao_em_uso, forcar=False, progresso=None):
    """Baixa o motor mais novo se houver. Devolve {"novo": versão} / {"ok": True, "atual": True} / {"erro"}."""
    info = _ler_info()
    agora = time.time()
    if not forcar and agora - info.get("checado", 0) < 20 * 3600:
        return {"ok": True, "pulado": True}
    try:
        tag, soma = ultima_versao()
    except Exception as e:  # noqa: BLE001
        return {"erro": f"Não consegui ver se há motor novo: {str(e)[:120]}"}
    info["checado"] = agora
    tem = max(numero(versao_em_uso), numero(info.get("versao")) if info.get("arquivo") else (0,))
    if numero(tag) <= tem or (info.get("falhou") == tag and not forcar):
        _gravar_info(info)
        return {"ok": True, "atual": True, "versao": tag}
    os.makedirs(_pasta(), exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=_pasta(), suffix=".baixando")
    os.close(fd)
    try:
        if progresso:
            progresso(f"Baixando o motor {tag}…")
        with _abrir(f"{BASE}/download/{tag}/yt-dlp", 120) as r, open(tmp, "wb") as f:
            while True:
                b = r.read(1 << 16)
                if not b:
                    break
                f.write(b)
        if _sha256(tmp) != soma:
            raise RuntimeError("o arquivo baixado não confere")
        with zipfile.ZipFile(tmp) as z:
            if "yt_dlp/version.py" not in z.namelist() or z.testzip() is not None:
                raise RuntimeError("arquivo do motor incompleto")
        nome = f"yt-dlp-{re.sub(r'[^0-9.]', '', tag)}.zip"
        os.replace(tmp, os.path.join(_pasta(), nome))
        antigo = info.get("arquivo")
        _gravar_info({"versao": tag, "arquivo": nome, "sha256": soma, "checado": agora})
        if antigo and antigo != nome and _carregado["de"] != "baixado":
            try:
                os.remove(os.path.join(_pasta(), antigo))
            except OSError:
                pass
        return {"novo": tag}
    except Exception as e:  # noqa: BLE001
        _gravar_info(info)
        return {"erro": f"Não consegui baixar o motor novo: {str(e)[:120]}"}
    finally:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass


def limpar_antigos():
    """Apaga motores velhos que ficaram (o em uso e o anotado ficam)."""
    info = _ler_info()
    try:
        for n in os.listdir(_pasta()):
            if n.startswith("yt-dlp-") and n != info.get("arquivo"):
                try:
                    os.remove(os.path.join(_pasta(), n))
                except OSError:
                    pass
    except OSError:
        pass
