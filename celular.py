"""Mandar arquivos para o celular pela rede Wi-Fi de casa.

O PC abre um pequeno servidor na rede local. O celular lê o QR Code uma vez e deixa a página
aberta: tudo o que o PC mandar aparece lá e é baixado sozinho. A página também envia
arquivos do celular para o PC. O endereço tem um código secreto, então só quem leu o QR
consegue entrar. Nada passa pela internet.
"""
import json
import mimetypes
import os
import re
import secrets
import socket
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PORTA_PADRAO = 48650
_MAX_LISTA = 60


def ip_local():
    return ip_locais()[0]


def ip_locais():
    """Os endereços deste PC na rede de casa, o mais provável primeiro (não envia nada pela internet)."""
    candidatos = []
    for alvo in ("10.255.255.255", "192.168.255.255", "8.8.8.8"):
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.connect((alvo, 1))
            candidatos.append(s.getsockname()[0])
            s.close()
        except OSError:
            pass
    try:
        candidatos += [i[4][0] for i in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)]
    except OSError:
        pass

    def nota(ip):
        if ip.startswith("192.168."):
            return 0
        if ip.startswith("10."):
            return 1
        if re.match(r"172\.(1[6-9]|2\d|3[01])\.", ip):
            return 2
        return 9 if ip.startswith("127.") else 5
    candidatos = sorted(set(c for c in candidatos if not c.startswith("169.254.")), key=nota)
    return candidatos or ["127.0.0.1"]


def _nome_seguro(nome):
    nome = os.path.basename(str(nome or "").replace("\\", "/")).strip()
    nome = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", nome).strip(". ")
    return nome[:150] or "arquivo"


def _livre(caminho):
    if not os.path.exists(caminho):
        return caminho
    base, ext = os.path.splitext(caminho)
    n = 2
    while os.path.exists(f"{base} ({n}){ext}"):
        n += 1
    return f"{base} ({n}){ext}"


class Ponte:
    """O servidor. `aviso(tipo, **dados)` é chamado quando algo muda (para a tela do PC)."""

    def __init__(self, pasta_recebidos, aviso=None, porta=None, token=None, pin=None, ip=None, token_remoto=None):
        self.pasta_recebidos = pasta_recebidos
        self.aviso = aviso or (lambda *a, **k: None)
        self.token = token or secrets.token_urlsafe(9)
        # 0.52: código longo, só para o endereço de fora de casa (o túnel)
        self.token_remoto = token_remoto if token_remoto and len(token_remoto) >= 32 else secrets.token_urlsafe(32)
        self.tunel = None         # endereço https do túnel, quando ligado
        self.pin = pin if pin and re.fullmatch(r"\d{4}", str(pin)) else novo_pin()
        self.porta_pedida = porta or PORTA_PADRAO
        self.porta = None
        self.ip_pedido = ip
        self.ip = None
        self._erros_pin = []      # horários das tentativas erradas (trava depois de muitas)
        self.recebendo = None     # {"nome", "feito", "total"} enquanto o celular manda algo
        self._srv = None
        self._lista = []          # [{id, caminho, nome, tamanho, quando}]
        self._prox = 1
        self._visto = 0.0         # última vez que o celular apareceu
        self._aparelho = ""
        self._lock = threading.Lock()
        self.recebidos = []
        # 0.44: o celular também pede downloads, troca textos e escaneia documentos
        self.ao_pedir = None      # função(link, tipo) -> {"ok"} ou {"erro"}
        self.ao_texto = None      # função(texto): texto que veio do celular
        self.pedidos = []         # [{id, link, tipo, estado, titulo, pct, quando}]
        self.texto_pc = None      # {"id", "texto", "quando"}: texto que o PC mandou
        self._scans = {}          # sessão -> [caminhos das fotos]
        # 0.51: fila do PC, músicas, assinatura e ferramentas pelo celular
        self.ao_fila = None       # função() -> [{titulo, estado, pct, detalhe}]
        self.ao_musicas = None    # função() -> [caminhos]
        self.ao_assinatura = None  # função(png_bytes)
        self.ao_ferramenta = None  # função(caminho, receita_id, pid)
        self._musicas = {}        # id -> caminho (só o que a lista mostrou pode tocar)

    # ------------------------------------------------------------------ ligar/desligar
    def ligar(self):
        if self._srv:
            return self.info()
        ultimo = None
        # a porta 80 deixa o endereço curto (sem ":48650"); se estiver ocupada, usa a de sempre
        for porta in dict.fromkeys((80, self.porta_pedida, PORTA_PADRAO, 0)):
            try:
                self._srv = ThreadingHTTPServer(("0.0.0.0", porta), self._tratador())
                break
            except OSError as e:
                ultimo = e
        if not self._srv:
            raise RuntimeError(f"Não consegui abrir a conexão: {ultimo}")
        self._srv.daemon_threads = True
        self.porta = self._srv.server_address[1]
        ips = ip_locais()
        self.ip = self.ip_pedido if self.ip_pedido in ips else ips[0]
        threading.Thread(target=self._srv.serve_forever, daemon=True).start()
        return self.info()

    def desligar(self):
        if self._srv:
            try:
                self._srv.shutdown()
                self._srv.server_close()
            except Exception:  # noqa: BLE001
                pass
        self._srv = None

    @property
    def ligado(self):
        return self._srv is not None

    def endereco(self):
        return f"{self.endereco_curto()}/c/{self.token}/"

    def endereco_curto(self):
        return f"http://{self.ip}" + ("" if self.porta == 80 else f":{self.porta}")

    def conectado(self):
        return time.monotonic() - self._visto < 9

    def info(self):
        return {"ligado": self.ligado, "url": self.endereco() if self.ligado else "",
                "curto": self.endereco_curto().replace("http://", "") if self.ligado else "", "pin": self.pin,
                "ip": self.ip, "ips": ip_locais() if self.ligado else [],
                "recebendo": dict(self.recebendo) if self.recebendo else None,
                "conectado": self.conectado(), "aparelho": self._aparelho,
                "enviados": [self._publico(x) for x in self._lista][-20:][::-1],
                "pedidos": self.pedidos[-10:][::-1], "texto_pc": self.texto_pc,
                "recebidos": self.recebidos[-20:][::-1]}

    @staticmethod
    def _publico(x):
        return {k: x[k] for k in ("id", "nome", "tamanho", "quando", "caminho")} | {
            "baixado": x.get("baixado", False), "pct": _pct(x)}

    # ------------------------------------------------------------------ mandar
    def mandar(self, caminhos):
        novos = []
        with self._lock:
            for c in caminhos or []:
                if not c or not os.path.isfile(c):
                    continue
                if any(x["caminho"] == c and time.time() - x["quando"] < 5 for x in self._lista):
                    continue      # o mesmo arquivo duas vezes seguidas
                x = {"id": self._prox, "caminho": c, "nome": os.path.basename(c),
                     "tamanho": os.path.getsize(c), "quando": time.time()}
                self._prox += 1
                self._lista.append(x)
                novos.append(x)
            del self._lista[:-_MAX_LISTA]
        return [self._publico(x) for x in novos]

    def tirar(self, ident):
        with self._lock:
            self._lista = [x for x in self._lista if x["id"] != int(ident)]

    def mandar_texto(self, texto):
        texto = str(texto or "")[:100000]
        self.texto_pc = {"id": int(time.time() * 1000), "texto": texto, "quando": time.time()} if texto.strip() else None
        return self.texto_pc

    def novo_pedido(self, link, tipo):
        with self._lock:
            x = {"id": self._prox, "link": link, "tipo": tipo, "estado": "esperando", "titulo": link, "pct": 0,
                 "quando": time.time()}
            self._prox += 1
            self.pedidos.append(x)
            del self.pedidos[:-30]
        return x

    def atualizar_pedido(self, pid, **dados):
        for x in self.pedidos:
            if x["id"] == pid:
                x.update({k: v for k, v in dados.items() if v is not None})
                return

    def trocar_ip(self, ip):
        if ip in ip_locais():
            self.ip = self.ip_pedido = ip
        return self.info()

    def pin_certo(self, tentativa):
        agora = time.monotonic()
        self._erros_pin = [t for t in self._erros_pin if agora - t < 300]
        if len(self._erros_pin) >= 8:
            return None                                   # travado por 5 minutos
        if secrets.compare_digest(str(tentativa or "").strip(), self.pin):
            self._erros_pin.clear()
            return True
        self._erros_pin.append(agora)
        return False

    # ------------------------------------------------------------------ HTTP
    def _tratador(self):
        ponte = self

        class T(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"
            server_version = "Baixador"

            def log_message(self, *a):
                pass

            def _rota(self):
                partes = urllib.parse.urlsplit(self.path)
                pedacos = [p for p in partes.path.split("/") if p]
                # de fora de casa (pelo túnel) só vale o código longo; o PIN e o código curto, não
                remoto = bool(self.headers.get("Cf-Connecting-Ip") or self.headers.get("Cf-Ray")) or (
                    bool(ponte.tunel) and self.client_address[0] in ("127.0.0.1", "::1"))
                if not pedacos or pedacos == ["pin"]:
                    return ("#fora" if remoto else "#" + "/".join(pedacos)), {}
                if len(pedacos) < 2 or pedacos[0] != "c":
                    return None, {}
                certo = secrets.compare_digest(pedacos[1].encode(), ponte.token_remoto.encode()) or (
                    not remoto and secrets.compare_digest(pedacos[1].encode(), ponte.token.encode()))
                if not certo:
                    return None, {}
                return "/".join(pedacos[2:]), urllib.parse.parse_qs(partes.query)

            def _resp(self, codigo, corpo=b"", tipo="text/plain; charset=utf-8", extra=None):
                if isinstance(corpo, str):
                    corpo = corpo.encode("utf-8")
                self.send_response(codigo)
                self.send_header("Content-Type", tipo)
                self.send_header("Content-Length", str(len(corpo)))
                self.send_header("Cache-Control", "no-store")
                for k, v in (extra or {}).items():
                    self.send_header(k, v)
                self.end_headers()
                if self.command != "HEAD":
                    self.wfile.write(corpo)

            def _viu(self):
                antes = ponte.conectado()
                ponte._visto = time.monotonic()
                ua = self.headers.get("User-Agent", "")
                ponte._aparelho = ("iPhone" if "iPhone" in ua else "iPad" if "iPad" in ua
                                   else "Android" if "Android" in ua else "celular")
                if not antes:
                    ponte.aviso("celular", fase="conectou", aparelho=ponte._aparelho)

            def do_HEAD(self):
                self.do_GET()

            def do_GET(self):
                rota, q = self._rota()
                if rota is None:
                    return self._resp(404, "Endereço não encontrado. Leia o QR Code de novo no Baixador.")
                if rota == "#fora":
                    return self._resp(200, PAGINA_FORA, "text/html; charset=utf-8")
                if rota.startswith("#"):
                    return self._resp(200, PAGINA_PIN, "text/html; charset=utf-8")
                if rota == "":
                    return self._resp(200, PAGINA, "text/html; charset=utf-8")
                if rota == "lista":
                    self._viu()
                    with ponte._lock:
                        lista = [{"id": x["id"], "nome": x["nome"], "tamanho": x["tamanho"], "quando": x["quando"],
                                  "tipo": mimetypes.guess_type(x["nome"])[0] or "", "pct": _pct(x),
                                  "baixado": x.get("baixado", False)} for x in ponte._lista]
                    return self._resp(200, json.dumps({"arquivos": lista, "pedidos": ponte.pedidos[-10:],
                                                       "texto": ponte.texto_pc}), "application/json")
                if rota == "fila":
                    self._viu()
                    itens = ponte.ao_fila() if ponte.ao_fila else []
                    return self._resp(200, json.dumps({"itens": itens[:30]}), "application/json")
                if rota == "musicas":
                    self._viu()
                    caminhos = ponte.ao_musicas() if ponte.ao_musicas else []
                    ponte._musicas = {str(i): c for i, c in enumerate(caminhos)}
                    out = []
                    for i, c in enumerate(caminhos):
                        nome = os.path.splitext(os.path.basename(c))[0]
                        out.append({"id": str(i), "nome": nome, "pasta": os.path.basename(os.path.dirname(c))})
                    return self._resp(200, json.dumps({"itens": out}), "application/json")
                if rota == "receitas":
                    import receitas
                    return self._resp(200, json.dumps(receitas.catalogo()), "application/json")
                m = re.fullmatch(r"tocar/(\d+)(?:/.*)?", rota)
                if m:
                    c = ponte._musicas.get(m.group(1))
                    if not c or not os.path.isfile(c):
                        return self._resp(404, "Essa música não está mais lá.")
                    return self._arquivo({"caminho": c, "nome": os.path.basename(c)}, baixar=False)
                m = re.fullmatch(r"arq/(\d+)(?:/.*)?", rota)
                if m:
                    with ponte._lock:
                        x = next((x for x in ponte._lista if x["id"] == int(m.group(1))), None)
                    if not x or not os.path.isfile(x["caminho"]):
                        return self._resp(404, "Esse arquivo não está mais disponível.")
                    return self._arquivo(x, baixar="ver" not in q)
                return self._resp(404, "Não encontrado.")

            def _arquivo(self, x, baixar):
                tam = os.path.getsize(x["caminho"])
                ini, fim, cod = 0, tam - 1, 200
                faixa = re.fullmatch(r"bytes=(\d*)-(\d*)", self.headers.get("Range", "").strip())
                if faixa and tam:
                    a, b = faixa.groups()
                    if a:
                        ini, fim = int(a), min(int(b), tam - 1) if b else tam - 1
                    elif b:
                        ini = max(0, tam - int(b))
                    if ini > fim:
                        self.send_response(416)
                        self.send_header("Content-Range", f"bytes */{tam}")
                        self.send_header("Content-Length", "0")
                        self.end_headers()
                        return
                    cod = 206
                self.send_response(cod)
                self.send_header("Content-Type", mimetypes.guess_type(x["nome"])[0] or "application/octet-stream")
                self.send_header("Content-Length", str(fim - ini + 1))
                self.send_header("Accept-Ranges", "bytes")
                if cod == 206:
                    self.send_header("Content-Range", f"bytes {ini}-{fim}/{tam}")
                nome_q = urllib.parse.quote(x["nome"])
                self.send_header("Content-Disposition",
                                 f"{'attachment' if baixar else 'inline'}; filename*=UTF-8''{nome_q}")
                self.end_headers()
                if self.command == "HEAD":
                    return
                x["total"] = tam
                with open(x["caminho"], "rb") as f:
                    f.seek(ini)
                    falta = fim - ini + 1
                    while falta > 0:
                        bloco = f.read(min(1 << 18, falta))
                        if not bloco:
                            break
                        self.wfile.write(bloco)
                        falta -= len(bloco)
                        if baixar:
                            x["enviado"] = max(x.get("enviado", 0), fim + 1 - falta)
                if baixar and falta <= 0 and fim == tam - 1 and not x.get("baixado"):
                    x["baixado"] = True
                    ponte.aviso("celular", fase="baixou", nome=x["nome"], id=x["id"])

            def do_POST(self):
                rota, q = self._rota()
                if rota is None:
                    return self._resp(404, "Endereço não encontrado.")
                if rota == "#fora":
                    return self._resp(403, json.dumps({"erro": "De fora de casa, leia o QR Code no PC."}), "application/json")
                if rota == "#pin":
                    try:
                        tam = min(int(self.headers.get("Content-Length", "0")), 200)
                    except ValueError:
                        tam = 0
                    tentativa = self.rfile.read(tam).decode("utf-8", "ignore") if tam else ""
                    ok = ponte.pin_certo(tentativa)
                    if ok is None:
                        return self._resp(429, json.dumps({"erro": "Muitas tentativas erradas. Espere 5 minutos."}), "application/json")
                    if not ok:
                        return self._resp(403, json.dumps({"erro": "Código errado. Confira o número na tela do PC."}), "application/json")
                    return self._resp(200, json.dumps({"url": f"/c/{ponte.token}/"}), "application/json")
                if rota == "assinatura":
                    self._viu()
                    try:
                        tam = min(int(self.headers.get("Content-Length", "0")), 4 * 1024 * 1024)
                    except ValueError:
                        tam = 0
                    corpo = self.rfile.read(tam).decode("ascii", "ignore") if tam else ""
                    m = re.match(r"data:image/png;base64,([A-Za-z0-9+/=]+)$", corpo.strip())
                    if not m:
                        return self._resp(400, json.dumps({"erro": "Desenhe a assinatura primeiro."}), "application/json")
                    import base64
                    png = base64.b64decode(m.group(1))
                    if ponte.ao_assinatura:
                        ponte.ao_assinatura(png)
                    return self._resp(200, json.dumps({"ok": True}), "application/json")
                if rota in ("baixar", "texto", "scan_fim"):
                    self._viu()
                    try:
                        tam = min(int(self.headers.get("Content-Length", "0")), 200000)
                    except ValueError:
                        tam = 0
                    corpo = self.rfile.read(tam).decode("utf-8", "ignore") if tam else ""
                    if rota == "texto":
                        texto = corpo[:100000]
                        if not texto.strip():
                            return self._resp(400, json.dumps({"erro": "Escreva ou cole algum texto."}), "application/json")
                        if ponte.ao_texto:
                            ponte.ao_texto(texto)
                        return self._resp(200, json.dumps({"ok": True}), "application/json")
                    try:
                        d = json.loads(corpo or "{}")
                    except ValueError:
                        d = {}
                    if rota == "baixar":
                        link = str(d.get("link") or "").strip()[:2000]
                        tipo = d.get("tipo") if d.get("tipo") in ("Vídeo", "Áudio", "GIF") else "Vídeo"
                        if not link:
                            return self._resp(400, json.dumps({"erro": "Cole um link ou o nome de uma música."}), "application/json")
                        if not ponte.ao_pedir:
                            return self._resp(503, json.dumps({"erro": "O PC não está pronto para baixar."}), "application/json")
                        r = ponte.ao_pedir(link, tipo) or {}
                        return self._resp(200 if not r.get("erro") else 400, json.dumps(r), "application/json")
                    # scan_fim: junta as fotos num PDF
                    sessao = re.sub(r"[^A-Za-z0-9]", "", str(d.get("sessao") or ""))[:20]
                    fotos = ponte._scans.pop(sessao, [])
                    if not fotos:
                        return self._resp(400, json.dumps({"erro": "Nenhuma foto chegou."}), "application/json")
                    try:
                        pdf = fazer_pdf(fotos, os.path.join(ponte.pasta_recebidos, "Documentos escaneados"),
                                        d.get("nome") or "", d.get("modo") or "doc")
                    except Exception as e:  # noqa: BLE001
                        return self._resp(500, json.dumps({"erro": f"Não consegui fazer o PDF: {str(e)[:120]}"}), "application/json")
                    finally:
                        for f in fotos:
                            try:
                                os.remove(f)
                            except OSError:
                                pass
                    item = {"nome": os.path.basename(pdf), "caminho": pdf, "tamanho": os.path.getsize(pdf),
                            "pasta": os.path.dirname(pdf), "quando": time.time(), "paginas": len(fotos)}
                    ponte.recebidos.append(item)
                    ponte.aviso("celular", fase="recebeu", scan=True, **item)
                    return self._resp(200, json.dumps({"ok": True, "nome": item["nome"]}), "application/json")
                if rota != "enviar":
                    return self._resp(404, "Não encontrado.")
                self._viu()
                try:
                    tam = int(self.headers.get("Content-Length", "0"))
                except ValueError:
                    tam = 0
                nome = _nome_seguro(urllib.parse.unquote(self.headers.get("X-Nome", "")) or "arquivo")
                sessao = re.sub(r"[^A-Za-z0-9]", "", self.headers.get("X-Scan", ""))[:20]
                pasta = os.path.join(ponte.pasta_recebidos, ".escaneando") if sessao else ponte.pasta_recebidos
                receita = re.sub(r"[^a-z0-9_]", "", self.headers.get("X-Receita", ""))[:30]
                if self.headers.get("X-Pasta") == "fotos" and not sessao:
                    try:
                        quando = time.localtime(int(self.headers.get("X-Data", "0")) / 1000 or time.time())
                    except ValueError:
                        quando = time.localtime()
                    pasta = os.path.join(ponte.pasta_recebidos, "Fotos do celular", time.strftime("%Y-%m", quando))
                    ja = os.path.join(pasta, nome)
                    if os.path.isfile(ja) and os.path.getsize(ja) == tam:
                        falta = tam
                        while falta > 0:
                            bloco = self.rfile.read(min(1 << 18, falta))
                            if not bloco:
                                break
                            falta -= len(bloco)
                        return self._resp(200, json.dumps({"ok": True, "pulado": True}), "application/json")
                elif receita:
                    pasta = os.path.join(ponte.pasta_recebidos, "Ferramentas")
                if sessao and (tam > 40 * 1024 * 1024 or len(ponte._scans.get(sessao, [])) >= 100):
                    return self._resp(413, "Foto grande demais ou fotos demais.")
                os.makedirs(pasta, exist_ok=True)
                destino = _livre(os.path.join(pasta, nome))
                temp = destino + ".parcial"
                ponte.recebendo = {"nome": nome, "feito": 0, "total": tam}
                try:
                    with open(temp, "wb") as f:
                        falta = tam
                        while falta > 0:
                            bloco = self.rfile.read(min(1 << 18, falta))
                            if not bloco:
                                break
                            f.write(bloco)
                            falta -= len(bloco)
                            ponte.recebendo["feito"] = tam - falta
                    if falta > 0:
                        raise OSError("envio interrompido")
                    os.replace(temp, destino)
                except OSError as e:
                    try:
                        os.remove(temp)
                    except OSError:
                        pass
                    return self._resp(500, f"Não consegui salvar: {e}")
                finally:
                    ponte.recebendo = None
                if sessao:
                    ponte._scans.setdefault(sessao, []).append(destino)
                    return self._resp(200, json.dumps({"ok": True}), "application/json")
                item = {"nome": os.path.basename(destino), "caminho": destino, "tamanho": tam,
                        "pasta": os.path.dirname(destino), "quando": time.time()}
                if receita and ponte.ao_ferramenta:
                    x = ponte.novo_pedido(item["nome"], "Ferramenta")
                    ponte.atualizar_pedido(x["id"], estado="processando", titulo=item["nome"])
                    threading.Thread(target=ponte.ao_ferramenta, args=(destino, receita, x["id"]), daemon=True).start()
                    return self._resp(200, json.dumps({"ok": True, "nome": item["nome"], "pedido": x["id"]}), "application/json")
                ponte.recebidos.append(item)
                ponte.aviso("celular", fase="recebeu", **item)
                return self._resp(200, json.dumps({"ok": True, "nome": item["nome"]}), "application/json")

        return T


def _pct(x):
    """Quanto do arquivo o celular já recebeu (0 a 100)."""
    if x.get("baixado"):
        return 100
    tot = x.get("total") or x.get("tamanho") or 0
    return round(min(99, x.get("enviado", 0) * 100 / tot)) if tot else 0


def fazer_pdf(fotos, pasta, nome="", modo="doc"):
    """Fotos tiradas no celular viram um PDF. modo "doc": preto e branco limpo (papel branco, texto escuro)."""
    from PIL import Image, ImageFilter, ImageOps
    paginas = []
    for f in fotos:
        with Image.open(f) as im:
            im = ImageOps.exif_transpose(im)
            im.thumbnail((2400, 2400))
            if modo == "doc":
                g = ImageOps.grayscale(im)
                fundo = g.filter(ImageFilter.GaussianBlur(25))          # tira a sombra e o papel amarelado
                from PIL import ImageChops
                g = ImageChops.invert(ImageChops.subtract(fundo, g, scale=1, offset=0))
                g = ImageOps.autocontrast(g, cutoff=1)
                paginas.append(g.filter(ImageFilter.SHARPEN))
            else:
                paginas.append(ImageOps.autocontrast(im.convert("RGB"), cutoff=0.5))
    os.makedirs(pasta, exist_ok=True)
    nome = _nome_seguro(nome).removesuffix(".pdf") if nome else time.strftime("Documento %Y-%m-%d %Hh%M")
    destino = _livre(os.path.join(pasta, nome + ".pdf"))
    paginas[0].save(destino, "PDF", resolution=200, save_all=True, append_images=paginas[1:])
    return destino


def novo_pin():
    return f"{secrets.randbelow(10000):04d}"


# ---------------------------------------------------------------------- página do código (endereço curto)
PAGINA_FORA = """<!doctype html>
<html lang="pt-BR"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Baixador</title><style>body{margin:0;min-height:100vh;display:grid;place-items:center;background:#000;color:#f2f2f2;
font:16px/1.45 system-ui,sans-serif}main{width:min(22rem,88vw);text-align:center}h1{font:italic 600 2rem Georgia,serif}
p{color:#9a9a9a}</style></head><body><main><h1>Baixador</h1>
<p>Para entrar de fora de casa, leia o QR Code de <b>Usar fora de casa</b> no PC, em “Celular”.</p></main></body></html>"""

PAGINA_PIN = r"""<!doctype html>
<html lang="pt-BR"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="theme-color" content="#000000">
<title>Baixador</title>
<style>
 :root{color-scheme:dark}
 body{margin:0;min-height:100vh;display:grid;place-items:center;background:#000;color:#f2f2f2;font:16px/1.45 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif}
 main{width:min(22rem,88vw);text-align:center}
 h1{font:italic 600 2rem Georgia,serif;margin:0 0 .4rem}
 p{color:#9a9a9a;margin:0 0 1.4rem}
 input{width:100%;box-sizing:border-box;font:600 2.4rem/1 ui-monospace,Consolas,monospace;letter-spacing:.5em;text-align:center;padding:.6rem 0 .6rem .5em;background:#111;color:#fff;border:1px solid #444;border-radius:12px}
 input:focus{outline:2px solid #fff;border-color:#fff}
 button{margin-top:1rem;width:100%;font:inherit;font-weight:700;padding:.85rem;border:0;border-radius:12px;background:#fff;color:#000}
 #erro{color:#ff8a8a;min-height:1.4em;margin-top:.8rem}
</style></head><body><main>
<h1>Baixador</h1>
<p>Digite o código de 4 números que aparece no PC, em “Celular”.</p>
<form id="f"><input id="pin" inputmode="numeric" pattern="[0-9]*" maxlength="4" autocomplete="one-time-code" autofocus aria-label="Código">
<button>Entrar</button></form><div id="erro" role="alert"></div>
<script>
document.getElementById("f").onsubmit = async e => {
  e.preventDefault();
  const r = await fetch("/pin", { method: "POST", body: document.getElementById("pin").value });
  const d = await r.json().catch(() => ({}));
  if (r.ok && d.url) { localStorage.setItem("bx_url", d.url); location.replace(d.url); }
  else document.getElementById("erro").textContent = d.erro || "Não deu certo. Tente de novo.";
};
document.getElementById("pin").oninput = e => { if (e.target.value.length === 4) document.getElementById("f").requestSubmit(); };
</script></main></body></html>"""


# ---------------------------------------------------------------------- página do celular
PAGINA = r"""<!doctype html>
<html lang="pt-BR"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<meta name="theme-color" content="#000000">
<title>Baixador no celular</title>
<style>
 :root{color-scheme:dark}
 *{box-sizing:border-box}
 body{margin:0;background:#000;color:#f2f2f2;font:16px/1.45 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;padding:max(1rem,env(safe-area-inset-top)) 1rem 6rem}
 h1{font:italic 600 1.7rem Georgia,serif;margin:.2rem 0 .1rem}
 .sub{color:#9a9a9a;margin:0 0 1rem;font-size:.92rem}
 .estado{display:flex;align-items:center;gap:.5rem;font-size:.92rem;margin-bottom:1rem}
 .ponto{width:.7rem;height:.7rem;border-radius:50%;background:#e5484d}
 .ok .ponto{background:#30a46c}
 .caixa{border:1px solid #333;border-radius:14px;padding:1rem;margin-bottom:1rem}
 .caixa h2{font-size:.78rem;letter-spacing:.14em;text-transform:uppercase;color:#aaa;margin:0 0 .8rem}
 ul{list-style:none;margin:0;padding:0}
 li{display:flex;gap:.8rem;align-items:center;padding:.7rem 0;border-top:1px solid #222}
 li:first-child{border-top:0}
 .mini{width:3.4rem;height:3.4rem;border-radius:8px;background:#1a1a1a;flex:none;object-fit:cover;display:grid;place-items:center;font-size:.7rem;color:#888;text-transform:uppercase}
 .txt{flex:1;min-width:0}
 .nome{white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
 .det{color:#8a8a8a;font-size:.82rem}
 a.btn,button{font:inherit;color:#000;background:#fff;border:0;border-radius:10px;padding:.6rem .9rem;text-decoration:none;font-weight:600;flex:none}
 button.sec,a.sec{background:#222;color:#fff}
 .vazio{color:#777;font-style:italic;margin:0}
 .linha{display:flex;gap:.6rem;align-items:center;flex-wrap:wrap}
 label.sw{display:flex;gap:.6rem;align-items:center;font-size:.92rem;margin-top:.7rem}
 input[type=checkbox]{width:1.2rem;height:1.2rem}
 .barra{height:6px;background:#222;border-radius:3px;overflow:hidden;margin-top:.6rem}
 li .barra{margin-top:.35rem;height:4px}
 .barra i{display:block;height:100%;width:0;background:#fff;transition:width .2s}
 #aviso{position:fixed;left:1rem;right:1rem;bottom:max(1rem,env(safe-area-inset-bottom));background:#fff;color:#000;padding:.8rem 1rem;border-radius:12px;font-weight:600;transform:translateY(160%);transition:transform .25s}
 #aviso.on{transform:none}
 .novo{animation:pisca 1.2s ease 2}
 input[type=text],textarea,select{width:100%;font:inherit;background:#111;color:#fff;border:1px solid #444;border-radius:10px;padding:.7rem}
 textarea{min-height:5.5rem;resize:vertical}
 .seg{display:flex;border:1px solid #444;border-radius:10px;overflow:hidden;margin:.6rem 0}
 .seg button{flex:1;border-radius:0;background:transparent;color:#ccc;font-weight:500}
 .seg button[aria-pressed=true]{background:#fff;color:#000;font-weight:700}
 .larga{width:100%;margin-top:.2rem}
 .texto-pc{white-space:pre-wrap;word-break:break-word;background:#111;border-radius:10px;padding:.7rem;margin:.6rem 0;max-height:12rem;overflow:auto}
 .fotos{display:flex;gap:.5rem;flex-wrap:wrap;margin:.6rem 0}
 .fotos span{position:relative}
 .fotos img{width:4.2rem;height:5.6rem;object-fit:cover;border-radius:6px;display:block}
 .fotos b{position:absolute;left:.2rem;top:.1rem;font-size:.75rem;text-shadow:0 0 3px #000}
 .fotos button{position:absolute;right:-.3rem;top:-.3rem;padding:0;width:1.5rem;height:1.5rem;border-radius:50%;font-size:.9rem;line-height:1}
 nav.atalhos{display:flex;gap:.4rem;overflow-x:auto;margin:0 0 1rem;padding-bottom:.2rem}
 nav.atalhos a{flex:none;color:#ddd;border:1px solid #333;border-radius:99px;padding:.35rem .8rem;text-decoration:none;font-size:.88rem}
 @keyframes pisca{50%{background:#1c2a1f}}
</style></head><body>
<h1>Baixador</h1>
<p class="sub">Deixe esta página aberta. O que o PC mandar aparece aqui e é baixado sozinho.</p>
<div class="estado" id="estado"><span class="ponto"></span><span id="estadoTxt">Procurando o PC…</span></div>

<nav class="atalhos"><a href="#cxBaixar">Baixar</a><a href="#cxChegou">Chegou do PC</a><a href="#cxTexto">Copiar e colar</a><a href="#cxScan">Escanear</a><a href="#cxMandar">Mandar fotos</a><a href="#cxFila">Fila</a><a href="#cxMusicas">Músicas</a><a href="#cxAssinar">Assinar</a><a href="#cxFerr">Ferramentas</a></nav>

<div class="caixa" id="cxBaixar">
  <h2>Baixar no PC</h2>
  <input type="text" id="link" placeholder="Cole o link ou o nome da música" inputmode="url" autocomplete="off">
  <div class="seg" id="tipoSeg"><button type="button" data-t="Vídeo" aria-pressed="true">Vídeo</button><button type="button" data-t="Áudio" aria-pressed="false">Música</button><button type="button" data-t="GIF" aria-pressed="false">GIF</button></div>
  <button id="baixarBtn" class="larga">Baixar</button>
  <p class="det" style="margin:.5rem 0 0">O PC baixa e, quando terminar, o arquivo chega aqui em “Chegou do PC”.</p>
  <ul id="pedidos" style="margin-top:.5rem"></ul>
</div>

<div class="caixa" id="cxChegou">
  <h2>Chegou do PC</h2>
  <ul id="lista"></ul>
  <p class="vazio" id="vazio">Nada ainda. Mande alguma coisa pelo Baixador no PC.</p>
  <label class="sw"><input type="checkbox" id="auto" checked> Baixar sozinho quando chegar</label>
  <label class="sw"><input type="checkbox" id="acordado"> Não deixar a tela apagar</label>
</div>

<div class="caixa" id="cxTexto">
  <h2>Copiar e colar</h2>
  <div id="doPc" hidden><p class="det" style="margin:0">O PC mandou:</p><div class="texto-pc" id="textoPc"></div>
    <button id="copiarPc" class="larga">Copiar</button></div>
  <textarea id="texto" placeholder="Cole ou escreva aqui. Vai direto para a área de transferência do PC (é só dar Ctrl+V lá)."></textarea>
  <button id="textoBtn" class="larga sec" style="margin-top:.6rem">Mandar para o PC</button>
</div>

<div class="caixa" id="cxScan">
  <h2>Escanear documento</h2>
  <p class="det" style="margin:0 0 .6rem">Tire uma foto de cada página. O PC junta tudo num PDF.</p>
  <button id="fotoBtn" class="larga">Tirar foto da página</button>
  <input type="file" id="foto" accept="image/*" capture="environment" hidden>
  <div class="fotos" id="fotos"></div>
  <div id="scanFim" hidden>
    <select id="scanModo"><option value="doc">Documento (preto e branco)</option><option value="cor">Colorido</option></select>
    <input type="text" id="scanNome" placeholder="Nome do PDF (opcional)" style="margin-top:.6rem">
    <button id="scanBtn" class="larga" style="margin-top:.6rem">Fazer o PDF no PC</button>
  </div>
</div>

<div class="caixa" id="cxMandar">
  <h2>Mandar do celular para o PC</h2>
  <div class="linha"><button id="escolher">Escolher fotos ou arquivos</button></div>
  <input type="file" id="arqs" multiple hidden>
  <button id="fotosTodas" class="larga sec" style="margin-top:.6rem">Passar fotos e vídeos para o PC</button>
  <input type="file" id="fotosArqs" multiple accept="image/*,video/*" hidden>
  <p class="det" style="margin:.4rem 0 0">Escolha várias de uma vez (ou todas). Vão para “Fotos do celular”, separadas por mês; as que já estão no PC são puladas.</p>
  <div class="barra" id="barra" hidden><i></i></div>
  <p class="det" id="envioTxt" style="margin:.5rem 0 0"></p>
</div>
<div class="caixa" id="cxFila">
  <h2>Downloads no PC</h2>
  <ul id="fila"></ul>
  <p class="vazio" id="filaVazia">Nada baixando no PC agora.</p>
</div>

<div class="caixa" id="cxMusicas">
  <h2>Ouvir as músicas do PC</h2>
  <button id="musAbrir" class="larga sec">Ver as músicas</button>
  <div id="musCaixa" hidden>
    <input type="text" id="musBusca" placeholder="Procurar música ou pasta" autocomplete="off" style="margin:.6rem 0">
    <audio id="player" controls preload="none" style="width:100%"></audio>
    <p class="det" id="tocando" style="margin:.3rem 0 .4rem"></p>
    <ul id="musLista" style="max-height:22rem;overflow:auto"></ul>
  </div>
</div>

<div class="caixa" id="cxAssinar">
  <h2>Assinar com o dedo</h2>
  <p class="det" style="margin:0 0 .6rem">Assine aqui e a assinatura vai para o PC, pronta para pôr num PDF em “Assinar PDF”.</p>
  <canvas id="assin" style="width:100%;height:11rem;background:#fff;border-radius:10px;touch-action:none;display:block"></canvas>
  <div class="linha" style="margin-top:.6rem"><button id="assLimpar" class="sec">Limpar</button><button id="assMandar" style="flex:1">Mandar para o PC</button></div>
</div>

<div class="caixa" id="cxFerr">
  <h2>Ferramentas pelo celular</h2>
  <p class="det" style="margin:0 0 .6rem">Escolha o que fazer e os arquivos. O PC faz e o resultado chega aqui em “Chegou do PC”.</p>
  <select id="ferrSel"><option value="">Carregando…</option></select>
  <button id="ferrBtn" class="larga" style="margin-top:.6rem">Escolher arquivos e fazer</button>
  <input type="file" id="ferrArqs" multiple hidden>
  <ul id="ferrPedidos" style="margin-top:.5rem"></ul>
</div>

<div id="aviso" role="status"></div>
<script>
const base = location.pathname.replace(/\/?$/, "/");
const $ = s => document.querySelector(s);
const vistos = new Set(JSON.parse(localStorage.getItem("bx_vistos") || "[]"));
let primeira = true, falhas = 0, trava = null, tipo = localStorage.getItem("bx_tipo") || "Vídeo", ultTexto = +(localStorage.getItem("bx_texto") || 0);
const fotos = [];
$("#auto").checked = localStorage.getItem("bx_auto") !== "0";
$("#auto").onchange = e => localStorage.setItem("bx_auto", e.target.checked ? "1" : "0");
const tam = b => b < 1024 ? b + " B" : b < 1048576 ? (b / 1024).toFixed(0) + " KB" : b < 1073741824 ? (b / 1048576).toFixed(1) + " MB" : (b / 1073741824).toFixed(2) + " GB";
const esc = s => String(s).replace(/[&<>"]/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]));
function aviso(t) { const a = $("#aviso"); a.textContent = t; a.classList.add("on"); clearTimeout(aviso.t); aviso.t = setTimeout(() => a.classList.remove("on"), 3500); }
function baixar(a) {
  const l = document.createElement("a"); l.href = base + "arq/" + a.id + "/" + encodeURIComponent(a.nome); l.download = a.nome;
  document.body.appendChild(l); l.click(); l.remove();
}
function desenhar(arqs) {
  $("#vazio").hidden = arqs.length > 0;
  $("#lista").innerHTML = arqs.slice().reverse().map(a => {
    const img = /^image\//.test(a.tipo), ext = (a.nome.split(".").pop() || "").slice(0, 4);
    const mini = img ? `<img class="mini" src="${base}arq/${a.id}?ver=1" alt="" loading="lazy">` : `<span class="mini">${esc(ext)}</span>`;
    const andando = a.pct > 0 && a.pct < 100;
    return `<li data-id="${a.id}">${mini}<span class="txt"><div class="nome">${esc(a.nome)}</div>
      <div class="det">${tam(a.tamanho)}${a.baixado ? " · ✓ salvo" : andando ? ` · baixando ${a.pct}%` : ""}</div>
      ${andando ? `<div class="barra"><i style="width:${a.pct}%"></i></div>` : ""}</span>
      <a class="btn" href="${base}arq/${a.id}/${encodeURIComponent(a.nome)}" download="${esc(a.nome)}">Salvar</a></li>`;
  }).join("");
}
async function olhar() {
  try {
    const r = await fetch(base + "lista", { cache: "no-store" });
    if (!r.ok) throw 0;
    olhar.ultimo = await r.json();
    const { arquivos } = olhar.ultimo;
    falhas = 0; $("#estado").classList.add("ok"); $("#estadoTxt").textContent = "Conectado ao PC";
    desenhar(arquivos);
    pedidosDesenhar(olhar.ultimo.pedidos || []);
    textoDesenhar(olhar.ultimo.texto);
    const novos = arquivos.filter(a => !vistos.has(a.id));
    novos.forEach(a => vistos.add(a.id));
    localStorage.setItem("bx_vistos", JSON.stringify([...vistos].slice(-200)));
    if (!primeira && novos.length) {
      if (navigator.vibrate) navigator.vibrate(120);
      aviso(novos.length === 1 ? "Chegou: " + novos[0].nome : `Chegaram ${novos.length} arquivos`);
      novos.forEach(a => { const li = document.querySelector(`li[data-id="${a.id}"]`); li && li.classList.add("novo"); });
      if ($("#auto").checked) novos.forEach((a, i) => setTimeout(() => baixar(a), i * 900));
    }
    primeira = false;
    olhar.rapido = arquivos.some(a => a.pct > 0 && a.pct < 100) || (olhar.ultimo.pedidos || []).some(p => ["esperando", "baixando", "processando"].includes(p.estado));
  } catch (e) {
    if (++falhas > 1) { $("#estado").classList.remove("ok"); $("#estadoTxt").textContent = "Sem conexão com o PC. Ele está ligado e no mesmo Wi-Fi?"; }
  }
  setTimeout(olhar, document.hidden ? 4000 : olhar.rapido ? 700 : 2000);
}
olhar();
document.addEventListener("visibilitychange", () => { if (!document.hidden && $("#acordado").checked) acordar(); });
async function acordar() { try { trava = await navigator.wakeLock.request("screen"); } catch (e) {} }
$("#acordado").onchange = e => { if (e.target.checked) acordar(); else if (trava) { trava.release(); trava = null; } };
if (!("wakeLock" in navigator)) $("#acordado").parentElement.hidden = true;

/* baixar no PC */
const ESTADOS = { esperando: "na fila", baixando: "baixando", processando: "terminando", pronto: "✓ pronto, chegando aqui", pulado: "✓ já estava no PC", erro: "não deu certo", cancelado: "cancelado" };
function pedidosDesenhar(todos) {
  const fr = todos.filter(p => p.tipo === "Ferramenta"), l = todos.filter(p => p.tipo !== "Ferramenta");
  $("#ferrPedidos").innerHTML = fr.slice().reverse().slice(0, 6).map(p => `<li><span class="txt"><div class="nome">${esc(p.titulo || p.link)}</div>
    <div class="det">${p.estado === "processando" ? "o PC está fazendo…" : esc(ESTADOS[p.estado] || p.estado)}${p.erro ? " · " + esc(p.erro) : ""}</div></span></li>`).join("");
  $("#pedidos").innerHTML = l.slice().reverse().slice(0, 6).map(p => `<li><span class="txt"><div class="nome">${esc(p.titulo || p.link)}</div>
    <div class="det">${esc(ESTADOS[p.estado] || p.estado)}${p.estado === "baixando" && p.pct ? " " + Math.round(p.pct) + "%" : ""}${p.erro ? " · " + esc(p.erro) : ""}</div>
    ${p.estado === "baixando" ? `<div class="barra"><i style="width:${Math.round(p.pct || 0)}%"></i></div>` : ""}</span></li>`).join("");
}
function tipoMarcar() { document.querySelectorAll("#tipoSeg button").forEach(b => b.setAttribute("aria-pressed", b.dataset.t === tipo)); }
tipoMarcar();
document.querySelectorAll("#tipoSeg button").forEach(b => b.onclick = () => { tipo = b.dataset.t; localStorage.setItem("bx_tipo", tipo); tipoMarcar(); });
async function postar(rota, corpo) {
  const r = await fetch(base + rota, { method: "POST", body: typeof corpo === "string" ? corpo : JSON.stringify(corpo) });
  const d = await r.json().catch(() => ({}));
  if (!r.ok || d.erro) throw new Error(d.erro || "O PC não respondeu.");
  return d;
}
$("#baixarBtn").onclick = async () => {
  const link = $("#link").value.trim();
  if (!link) { aviso("Cole um link primeiro."); $("#link").focus(); return; }
  try { await postar("baixar", { link, tipo }); $("#link").value = ""; aviso("Pedido enviado. O PC está baixando."); olhar.rapido = true; }
  catch (e) { aviso(e.message); }
};
/* copiar e colar */
function textoDesenhar(t) {
  $("#doPc").hidden = !t;
  if (!t) return;
  if ($("#textoPc").textContent !== t.texto) $("#textoPc").textContent = t.texto;
  if (t.id > ultTexto) {
    if (!primeira) { if (navigator.vibrate) navigator.vibrate(80); aviso("O PC mandou um texto"); }
    ultTexto = t.id; localStorage.setItem("bx_texto", t.id);
  }
}
function copiarTexto(t) {
  if (navigator.clipboard && window.isSecureContext) return navigator.clipboard.writeText(t).then(() => true, () => copiarVelho(t));
  return Promise.resolve(copiarVelho(t));
}
function copiarVelho(t) {
  const a = document.createElement("textarea"); a.value = t; a.setAttribute("readonly", ""); a.style.position = "fixed"; a.style.opacity = "0";
  document.body.appendChild(a); a.select(); a.setSelectionRange(0, t.length); let ok = false;
  try { ok = document.execCommand("copy"); } catch (e) {}
  a.remove(); return ok;
}
$("#copiarPc").onclick = async () => {
  const ok = await copiarTexto($("#textoPc").textContent);
  if (ok) aviso("Copiado! É só colar."); else { const s = getSelection(), rg = document.createRange(); rg.selectNodeContents($("#textoPc")); s.removeAllRanges(); s.addRange(rg); aviso("Texto selecionado: toque em Copiar."); }
};
$("#textoBtn").onclick = async () => {
  const t = $("#texto").value;
  if (!t.trim()) { aviso("Escreva ou cole algum texto."); $("#texto").focus(); return; }
  try { await postar("texto", t); $("#texto").value = ""; aviso("Chegou no PC. Lá é só dar Ctrl+V."); } catch (e) { aviso(e.message); }
};
/* escanear */
function fotosDesenhar() {
  $("#fotos").innerHTML = fotos.map((f, i) => `<span><img src="${f.url}" alt="Página ${i + 1}"><b>${i + 1}</b><button type="button" data-i="${i}" aria-label="Tirar a página ${i + 1}">×</button></span>`).join("");
  $("#fotos").querySelectorAll("button").forEach(b => b.onclick = () => { URL.revokeObjectURL(fotos[+b.dataset.i].url); fotos.splice(+b.dataset.i, 1); fotosDesenhar(); });
  $("#scanFim").hidden = !fotos.length;
  $("#fotoBtn").textContent = fotos.length ? "Tirar foto da próxima página" : "Tirar foto da página";
}
$("#fotoBtn").onclick = () => $("#foto").click();
$("#foto").onchange = e => { for (const f of e.target.files) fotos.push({ f, url: URL.createObjectURL(f) }); e.target.value = ""; fotosDesenhar(); };
$("#scanBtn").onclick = async () => {
  const sessao = Math.random().toString(36).slice(2, 12), b = $("#scanBtn");
  b.disabled = true;
  try {
    for (const [i, x] of fotos.entries()) {
      b.textContent = `Mandando a página ${i + 1} de ${fotos.length}…`;
      const r = await fetch(base + "enviar", { method: "POST", headers: { "X-Nome": encodeURIComponent(`pagina ${String(i + 1).padStart(3, "0")}.jpg`), "X-Scan": sessao }, body: x.f });
      if (!r.ok) throw new Error("Não deu para mandar a página " + (i + 1));
    }
    b.textContent = "Fazendo o PDF…";
    const d = await postar("scan_fim", { sessao, modo: $("#scanModo").value, nome: $("#scanNome").value.trim() });
    fotos.splice(0).forEach(x => URL.revokeObjectURL(x.url)); $("#scanNome").value = ""; fotosDesenhar();
    aviso("✓ PDF pronto no PC: " + d.nome);
  } catch (e) { aviso(e.message); }
  b.disabled = false; b.textContent = "Fazer o PDF no PC";
};
/* mandar fotos */
$("#escolher").onclick = () => $("#arqs").click();
$("#arqs").onchange = async e => {
  const arqs = [...e.target.files]; e.target.value = "";
  const barra = $("#barra"), txt = $("#envioTxt"); barra.hidden = false;
  const total = arqs.reduce((s, a) => s + a.size, 0); let feito = 0, ok = 0;
  for (const [i, a] of arqs.entries()) {
    txt.textContent = `Mandando ${i + 1} de ${arqs.length}: ${a.name}`;
    try {
      await new Promise((res, rej) => {
        const x = new XMLHttpRequest(); x.open("POST", base + "enviar");
        x.setRequestHeader("X-Nome", encodeURIComponent(a.name));
        x.upload.onprogress = p => { barra.firstChild.style.width = ((feito + p.loaded) / Math.max(1, total) * 100) + "%"; };
        x.onload = () => x.status === 200 ? res() : rej(x.responseText); x.onerror = () => rej("sem conexão");
        x.send(a);
      });
      ok++;
    } catch (err) { aviso("Não deu para mandar " + a.name); }
    feito += a.size;
  }
  barra.firstChild.style.width = "100%";
  txt.textContent = ok === arqs.length ? `✓ ${ok} arquivo(s) chegaram no PC.` : `${ok} de ${arqs.length} chegaram no PC.`;
  setTimeout(() => { barra.hidden = true; barra.firstChild.style.width = 0; }, 1500);
};
/* 0.51: fila do PC */
async function filaOlhar() {
  try {
    const r = await (await fetch(base + "fila", { cache: "no-store" })).json(), l = r.itens || [];
    $("#filaVazia").hidden = l.length > 0;
    $("#fila").innerHTML = l.slice(0, 12).map(x => `<li><span class="txt"><div class="nome">${esc(x.titulo)}</div>
      <div class="det">${esc(ESTADOS[x.estado] || x.estado)}${x.estado === "baixando" && x.pct ? " " + Math.round(x.pct) + "%" : ""}${x.detalhe && x.estado !== "pronto" ? " · " + esc(x.detalhe) : ""}</div>
      ${x.estado === "baixando" ? `<div class="barra"><i style="width:${Math.round(x.pct || 0)}%"></i></div>` : ""}</span></li>`).join("");
    filaOlhar.rapido = l.some(x => ["esperando", "baixando", "processando"].includes(x.estado));
  } catch (e) {}
  setTimeout(filaOlhar, document.hidden ? 6000 : filaOlhar.rapido ? 1500 : 4000);
}
filaOlhar();
/* 0.51: ouvir as músicas do PC */
let mus = [], musVis = [], musAtual = -1;
async function musCarregar() {
  $("#musAbrir").textContent = "Carregando…";
  try { mus = (await (await fetch(base + "musicas", { cache: "no-store" })).json()).itens || []; }
  catch (e) { aviso("O PC não respondeu."); $("#musAbrir").textContent = "Ver as músicas"; return; }
  $("#musCaixa").hidden = false; $("#musAbrir").textContent = `Atualizar (${mus.length} músicas)`; musDesenhar();
}
function musDesenhar() {
  const q = $("#musBusca").value.trim().toLowerCase();
  musVis = mus.filter(m => !q || (m.nome + " " + m.pasta).toLowerCase().includes(q));
  $("#musLista").innerHTML = musVis.slice(0, 300).map((m, i) => `<li data-i="${i}" style="cursor:pointer"><span class="mini">♪</span><span class="txt"><div class="nome">${esc(m.nome)}</div><div class="det">${esc(m.pasta)}</div></span></li>`).join("")
    || '<p class="vazio">Nenhuma música na pasta de músicas do PC.</p>';
  $("#musLista").querySelectorAll("li").forEach(li => li.onclick = () => musTocar(+li.dataset.i));
}
function musTocar(i) {
  const m = musVis[i]; if (!m) return; musAtual = i;
  $("#player").src = base + "tocar/" + m.id + "/" + encodeURIComponent(m.nome); $("#player").play().catch(() => {});
  $("#tocando").textContent = "Tocando: " + m.nome;
  if ("mediaSession" in navigator) navigator.mediaSession.metadata = new MediaMetadata({ title: m.nome, album: m.pasta });
}
$("#player").onended = () => musTocar(musAtual + 1);
if ("mediaSession" in navigator) { navigator.mediaSession.setActionHandler("nexttrack", () => musTocar(musAtual + 1)); navigator.mediaSession.setActionHandler("previoustrack", () => musTocar(Math.max(0, musAtual - 1))); }
$("#musAbrir").onclick = musCarregar;
$("#musBusca").oninput = musDesenhar;
/* 0.51: assinar com o dedo */
const cv = $("#assin"), g2 = cv.getContext("2d"); let riscando = false, riscos = 0;
function cvTamanho() { const r = cv.getBoundingClientRect(), k = devicePixelRatio || 1; cv.width = r.width * k; cv.height = r.height * k; g2.scale(k, k); g2.lineWidth = 2.6; g2.lineCap = g2.lineJoin = "round"; g2.strokeStyle = "#111"; riscos = 0; }
cvTamanho(); addEventListener("resize", () => { if (!riscos) cvTamanho(); });
const pt = e => { const r = cv.getBoundingClientRect(); return [e.clientX - r.left, e.clientY - r.top]; };
cv.onpointerdown = e => { if (!cv.width || Math.abs(cv.width - cv.getBoundingClientRect().width * (devicePixelRatio || 1)) > 4 && !riscos) cvTamanho(); riscando = true; e.preventDefault(); cv.setPointerCapture(e.pointerId); const [x, y] = pt(e); g2.beginPath(); g2.moveTo(x, y); g2.lineTo(x + .1, y); g2.stroke(); riscos++; };
cv.onpointermove = e => { if (!riscando) return; const [x, y] = pt(e); g2.lineTo(x, y); g2.stroke(); riscos++; };
cv.onpointerup = cv.onpointercancel = () => { riscando = false; };
$("#assLimpar").onclick = () => { g2.clearRect(0, 0, cv.width, cv.height); riscos = 0; };
$("#assMandar").onclick = async () => {
  if (riscos < 3) { aviso("Assine no quadro branco primeiro."); return; }
  try { await postar("assinatura", cv.toDataURL("image/png")); aviso("✓ Assinatura no PC. Abra “Assinar PDF” lá."); } catch (e) { aviso(e.message); }
};
/* 0.51: ferramentas pelo celular */
(async () => {
  try {
    const c = await (await fetch(base + "receitas")).json(), so = ["comprimir", "conv_jpg", "conv_pdf", "conv_mp3", "menor_1920", "fundo", "gif", "vertical", "transcrever"];
    $("#ferrSel").innerHTML = `<option value="">O que fazer…</option><optgroup label="Receitas">${c.prontas.map(r => `<option value="${r.id}">${esc(r.nome)}</option>`).join("")}</optgroup>
      <optgroup label="Um passo só">${c.passos.filter(p => so.includes(p.id)).map(p => `<option value="${p.id}">${esc(p.nome)}</option>`).join("")}</optgroup>`;
  } catch (e) { $("#ferrSel").innerHTML = '<option value="">O PC não respondeu</option>'; }
})();
$("#ferrBtn").onclick = () => { if (!$("#ferrSel").value) { aviso("Escolha o que fazer primeiro."); return; } $("#ferrArqs").click(); };
$("#ferrArqs").onchange = async e => {
  const arqs = [...e.target.files], rec = $("#ferrSel").value; e.target.value = "";
  for (const [i, a] of arqs.entries()) {
    $("#ferrBtn").textContent = `Mandando ${i + 1} de ${arqs.length}…`;
    try {
      const r = await fetch(base + "enviar", { method: "POST", headers: { "X-Nome": encodeURIComponent(a.name), "X-Receita": rec }, body: a });
      if (!r.ok) throw 0;
    } catch (err) { aviso("Não deu para mandar " + a.name); }
  }
  $("#ferrBtn").textContent = "Escolher arquivos e fazer"; aviso("O PC está fazendo. O resultado chega em “Chegou do PC”."); olhar.rapido = true;
};
/* 0.51: puxar todas as fotos */
$("#fotosTodas").onclick = () => $("#fotosArqs").click();
$("#fotosArqs").onchange = async e => {
  const arqs = [...e.target.files]; e.target.value = "";
  const barra = $("#barra"), txt = $("#envioTxt"); barra.hidden = false;
  let ok = 0, pulou = 0;
  for (const [i, a] of arqs.entries()) {
    txt.textContent = `Mandando ${i + 1} de ${arqs.length}…`; barra.firstChild.style.width = (i / arqs.length * 100) + "%";
    try {
      const r = await fetch(base + "enviar", { method: "POST", headers: { "X-Nome": encodeURIComponent(a.name), "X-Pasta": "fotos", "X-Data": String(a.lastModified || 0) }, body: a });
      const d = await r.json().catch(() => ({})); if (!r.ok) throw 0; if (d.pulado) pulou++; else ok++;
    } catch (err) {}
  }
  barra.firstChild.style.width = "100%";
  txt.textContent = `✓ ${ok} foto(s) ou vídeo(s) no PC, em “Fotos do celular”, separados por mês.${pulou ? ` ${pulou} já estavam lá.` : ""}`;
  setTimeout(() => { barra.hidden = true; barra.firstChild.style.width = 0; }, 1500);
};
</script></body></html>"""
