"""Visualizador do Baixador: abre PSD, SVG, PDF, AI, e-books, imagens e textos só para ver.

Uso: baixador.exe --ver "arquivo"   (o botão direito e o "Abrir com" do Windows chamam assim)
As setas ← → passam para o arquivo anterior/seguinte da mesma pasta, como no app Fotos.
"""
import base64
import io
import os
import sys
import tempfile

IMG_DIRETO = {"jpg": "image/jpeg", "jpeg": "image/jpeg", "jfif": "image/jpeg", "png": "image/png",
              "gif": "image/gif", "webp": "image/webp", "bmp": "image/bmp", "svg": "image/svg+xml",
              "ico": "image/x-icon", "avif": "image/avif"}
IMG_PIL = {"psd", "tif", "tiff", "heic", "heif", "tga", "dds", "pcx", "ppm"}
DOCS = {"pdf", "ai", "epub", "mobi", "fb2", "xps", "oxps", "cbz"}
TEXTO = {"txt", "md", "json", "xml", "csv", "log", "ini", "cfg", "yml", "yaml", "py", "js", "css",
         "html", "htm", "bat", "ps1", "sql", "srt", "vtt"}
OFFICE = {"docx", "doc", "odt", "rtf", "xlsx", "xls", "ods", "pptx", "ppt", "odp"}
TODOS = set(IMG_DIRETO) | IMG_PIL | DOCS | TEXTO | OFFICE
MAX_LADO = 6000          # imagens maiores que isso são reduzidas só para mostrar
MAX_TEXTO = 3_000_000


def _ext(c):
    return os.path.splitext(c)[1].lstrip(".").lower()


def _data_url(mime, dados):
    return f"data:{mime};base64," + base64.b64encode(dados).decode()


class VisualizadorApi:
    def __init__(self, caminho, tema="escuro"):
        self._janela = None
        self._tema = tema
        self._doc = None
        self._temp = None
        self._definir(os.path.abspath(caminho))

    # ---------------------------------------------------------------- arquivos da pasta
    def _definir(self, caminho):
        self._caminho = caminho
        pasta = os.path.dirname(caminho)
        try:
            nomes = sorted((n for n in os.listdir(pasta) if _ext(n) in TODOS), key=str.lower)
        except OSError:
            nomes = [os.path.basename(caminho)]
        self._lista = [os.path.join(pasta, n) for n in nomes] or [caminho]
        try:
            self._i = [c.lower() for c in self._lista].index(caminho.lower())
        except ValueError:
            self._lista.insert(0, caminho)
            self._i = 0

    def _fechar_doc(self):
        if self._doc is not None:
            try:
                self._doc.close()
            except Exception:  # noqa: BLE001
                pass
            self._doc = None

    # ---------------------------------------------------------------- chamadas da tela
    def abrir(self, passo=0):
        """passo = -1 / +1 vai para o arquivo anterior / seguinte da pasta."""
        if passo and len(self._lista) > 1:
            self._i = (self._i + passo) % len(self._lista)
            self._caminho = self._lista[self._i]
        self._fechar_doc()
        c = self._caminho
        e = _ext(c)
        d = {"nome": os.path.basename(c), "caminho": c, "ext": e.upper(), "tema": self._tema,
             "posicao": f"{self._i + 1} de {len(self._lista)}" if len(self._lista) > 1 else ""}
        try:
            d["tamanho"] = os.path.getsize(c)
        except OSError:
            d["tamanho"] = 0
        if self._janela:
            try:
                self._janela.set_title(f"{d['nome']} — Visualizador")
            except Exception:  # noqa: BLE001
                pass
        try:
            if e in IMG_DIRETO:
                with open(c, "rb") as f:
                    dados = f.read()
                d.update(tipo="imagem", src=_data_url(IMG_DIRETO[e], dados))
                if e != "svg":
                    d.update(self._medidas(io.BytesIO(dados)))
            elif e in IMG_PIL:
                d.update(tipo="imagem", **self._imagem_pil(c))
            elif e in DOCS:
                d.update(tipo="paginas", **self._abrir_doc(c))
            elif e in OFFICE:
                d.update(tipo="paginas", **self._abrir_office(c))
            elif e in TEXTO:
                with open(c, "rb") as f:
                    bruto = f.read(MAX_TEXTO + 1)
                texto = None
                for cod in ("utf-8-sig", "cp1252", "latin-1"):
                    try:
                        texto = bruto[:MAX_TEXTO].decode(cod)
                        break
                    except UnicodeDecodeError:
                        continue
                d.update(tipo="texto", texto=texto, cortado=len(bruto) > MAX_TEXTO)
            else:
                d.update(tipo="erro", erro="O visualizador ainda não abre esse tipo de arquivo.")
        except Exception as ex:  # noqa: BLE001
            d.update(tipo="erro", erro=f"Não consegui abrir este arquivo. ({str(ex)[:160]})")
        return d

    def _medidas(self, fp):
        try:
            from PIL import Image
            with Image.open(fp) as im:
                return {"largura": im.width, "altura": im.height}
        except Exception:  # noqa: BLE001
            return {}

    def _imagem_pil(self, c):
        from PIL import Image
        try:
            import pillow_heif
            pillow_heif.register_heif_opener()
        except ImportError:
            pass
        im = Image.open(c)
        larg, alt = im.size
        im.load()
        if im.mode not in ("RGB", "RGBA", "L", "LA"):
            im = im.convert("RGBA" if "A" in im.mode else "RGB")
        if max(im.size) > MAX_LADO:
            im.thumbnail((MAX_LADO, MAX_LADO))
        buf = io.BytesIO()
        im.save(buf, "PNG", compress_level=1)
        return {"src": _data_url("image/png", buf.getvalue()), "largura": larg, "altura": alt}

    def _abrir_doc(self, c):
        import pymupdf
        doc = pymupdf.open(c, filetype="pdf") if _ext(c) == "ai" else pymupdf.open(c)
        if doc.needs_pass:
            doc.close()
            raise RuntimeError("este PDF tem senha")
        self._doc = doc
        return {"paginas": doc.page_count, "tamanhos": [[round(p.rect.width), round(p.rect.height)] for p in doc]}

    def _abrir_office(self, c):
        import office
        if not office.programa_para(_ext(c), "pdf"):
            raise RuntimeError("para ver documentos do Office é preciso ter o Microsoft Office "
                               "ou o LibreOffice instalado")
        if self._temp is None:
            self._temp = tempfile.mkdtemp(prefix="baixador-ver-")
        saida = os.path.join(self._temp, f"{self._i}-{os.getpid()}.pdf")
        office.converter(c, saida, "pdf")
        return self._abrir_doc(saida)

    def pagina(self, n, largura_px):
        """Desenha a página n com a largura pedida (em pixels de tela)."""
        if self._doc is None:
            return ""
        import pymupdf
        pg = self._doc[int(n)]
        zoom = max(0.1, min(8.0, float(largura_px) / max(1, pg.rect.width)))
        pix = pg.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False)
        return _data_url("image/png", pix.tobytes("png"))

    def mostrar_na_pasta(self):
        if os.name == "nt":
            import subprocess
            subprocess.Popen(["explorer", "/select,", self._caminho])

    def abrir_com(self):
        """Abre a janela "Abrir com" do Windows para escolher outro programa."""
        if os.name == "nt":
            import subprocess
            subprocess.Popen(["rundll32.exe", "shell32.dll,OpenAs_RunDLL", self._caminho])

    def fechar(self):
        if self._janela:
            self._janela.destroy()


def abrir_janela(caminho, recurso, tema="escuro", icone=None):
    import webview
    api = VisualizadorApi(caminho, tema)
    html = recurso("ui", "visualizador.html")
    fundo = "#fbfaf7" if tema == "claro" else ("#000000" if tema == "contraste" else "#0f0f0f")
    janela = webview.create_window(f"{os.path.basename(caminho)} — Visualizador", url=html, js_api=api,
                                   width=1120, height=820, min_size=(480, 360), background_color=fundo)
    api._janela = janela
    webview.start(icon=icone, debug=bool(os.environ.get("BAIXADOR_DEBUG")))
    api._fechar_doc()
    if api._temp:
        import shutil
        shutil.rmtree(api._temp, ignore_errors=True)


if __name__ == "__main__":
    abrir_janela(sys.argv[1], lambda *p: os.path.join(os.path.dirname(os.path.abspath(__file__)), *p))


def principal(caminho, app="Baixador"):
    """Chamado por 'baixador.exe --ver arquivo'."""
    import json
    bases = []
    if getattr(sys, "frozen", False):
        bases += [getattr(sys, "_MEIPASS", ""), os.path.dirname(sys.executable)]
    bases.append(os.path.dirname(os.path.abspath(__file__)))

    def recurso(*partes):
        for b in bases:
            c = os.path.join(b, *partes)
            if b and os.path.exists(c):
                return c
        return None

    tema = "escuro"
    try:
        cfg = os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~/.config"), app, "config.json")
        with open(cfg, encoding="utf-8") as f:
            tema = json.load(f).get("tema", "escuro")
    except (OSError, ValueError):
        pass
    if os.name != "nt":
        icone = recurso("icone.png")
    else:
        icone = None if getattr(sys, "frozen", False) else recurso("icone.ico")
    abrir_janela(caminho, recurso, tema, icone)
