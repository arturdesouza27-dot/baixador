"""Acesso de fora de casa (0.52).

Abre um túnel do Cloudflare ("quick tunnel", grátis e sem cadastro): o celular entra por um
endereço https://….trycloudflare.com que leva ao servidor do celular deste PC. O programa
`cloudflared` é baixado do GitHub oficial do Cloudflare na primeira vez e conferido (sha256).

Segurança: quem chega pelo túnel só entra com o código longo (`token_remoto`); o código de
4 números e o código curto da rede de casa não valem de fora (ver celular.Ponte._rota).
"""
import hashlib
import json
import os
import re
import subprocess
import threading
import time
import urllib.request

API = "https://api.github.com/repos/cloudflare/cloudflared/releases/latest"
SEM_JANELA = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _nome_binario():
    if os.name == "nt":
        return "cloudflared-windows-amd64.exe"
    return "cloudflared-linux-amd64"


class Tunel:
    def __init__(self, pasta_bin, aviso=None):
        self.pasta_bin = pasta_bin
        self.aviso = aviso or (lambda *a, **k: None)
        self.url = ""
        self._proc = None
        self._lock = threading.Lock()

    @property
    def ligado(self):
        return bool(self._proc and self._proc.poll() is None and self.url)

    def _caminho(self):
        return os.path.join(self.pasta_bin, "cloudflared" + (".exe" if os.name == "nt" else ""))

    def baixar(self, progresso=None):
        """Garante o cloudflared na pasta do app. Devolve o caminho."""
        destino = self._caminho()
        if os.path.isfile(destino) and os.path.getsize(destino) > 1_000_000:
            return destino
        os.makedirs(self.pasta_bin, exist_ok=True)
        nome = _nome_binario()
        link, esperado, total = f"https://github.com/cloudflare/cloudflared/releases/latest/download/{nome}", "", 0
        try:          # pela API vem também o sha256 para conferir
            req = urllib.request.Request(API, headers={"Accept": "application/vnd.github+json", "User-Agent": "Baixador"})
            with urllib.request.urlopen(req, timeout=30) as r:
                dados = json.load(r)
            asset = next((a for a in dados.get("assets") or [] if a.get("name") == nome), None)
            if asset:
                link = asset["browser_download_url"]
                esperado = (asset.get("digest") or "").removeprefix("sha256:").lower()
                total = asset.get("size") or 0
        except Exception:  # noqa: BLE001
            pass      # sem a API (limite do GitHub): baixa pelo link oficial direto
        tmp = destino + ".baixando"
        h = hashlib.sha256()
        feito = 0
        req = urllib.request.Request(link, headers={"User-Agent": "Baixador"})
        with urllib.request.urlopen(req, timeout=60) as r, open(tmp, "wb") as f:
            total = total or int(r.headers.get("Content-Length") or 0)
            while True:
                bloco = r.read(1 << 18)
                if not bloco:
                    break
                f.write(bloco)
                h.update(bloco)
                feito += len(bloco)
                if progresso and total:
                    progresso(feito * 100 // total)
        if esperado and h.hexdigest() != esperado:
            os.remove(tmp)
            raise RuntimeError("O programa do túnel veio diferente do original. Tente de novo.")
        if feito < 1_000_000:
            os.remove(tmp)
            raise RuntimeError("Não consegui baixar o programa do túnel. Confira a internet.")
        os.replace(tmp, destino)
        if os.name != "nt":
            os.chmod(destino, 0o755)
        return destino

    def ligar(self, porta, progresso=None, espera=45):
        """Liga o túnel para http://127.0.0.1:<porta>. Devolve o endereço https."""
        with self._lock:
            if self.ligado:
                return self.url
            self.desligar()
            exe = self.baixar(progresso)
            cmd = [exe, "tunnel", "--no-autoupdate", "--url", f"http://127.0.0.1:{porta}"]
            self._proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True,
                                          encoding="utf-8", errors="replace", creationflags=SEM_JANELA)
            achado = threading.Event()
            proc = self._proc

            def ler():
                for linha in proc.stderr:
                    m = re.search(r"https://[a-z0-9-]+\.trycloudflare\.com", linha)
                    if m and not self.url:
                        self.url = m.group(0)
                    if self.url and re.search(r"Registered tunnel connection", linha):
                        achado.set()
                achado.set()
                if self._proc is proc and self.url:
                    self.url = ""
                    self.aviso("remoto", fase="caiu")

            self.url = ""
            threading.Thread(target=ler, daemon=True).start()
            achado.wait(espera)
            if not self.url or proc.poll() is not None:
                self.desligar()
                raise RuntimeError("O túnel não abriu. Confira a internet do PC e tente de novo.")
            return self.url

    def desligar(self):
        p, self._proc, self.url = self._proc, None, ""
        if p and p.poll() is None:
            try:
                p.terminate()
                p.wait(5)
            except Exception:  # noqa: BLE001
                try:
                    p.kill()
                except Exception:  # noqa: BLE001
                    pass
