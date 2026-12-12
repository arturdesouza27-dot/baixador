"""Tirar o fundo de imagens com IA, no PC (modelo IS-Net, o mesmo do rembg; baixado uma vez só)."""
import os
import urllib.request

import numpy as np
from PIL import Image, ImageFilter, ImageOps

from ferramentas_pdf import _base, _pasta, nome_livre

MODELO_URL = "https://github.com/danielgatis/rembg/releases/download/v0.0.0/isnet-general-use.onnx"
MODELO_ARQ = "isnet-general-use.onnx"
LADO = 1024


class ErroFundo(Exception):
    pass


def _pasta_modelos():
    base = os.environ.get("APPDATA") or os.path.join(os.path.expanduser("~"), ".config")
    return os.path.join(base, "Baixador", "modelos")


def _baixar_modelo(progresso, cancelado):
    final = os.path.join(_pasta_modelos(), MODELO_ARQ)
    if os.path.isfile(final):
        return final
    os.makedirs(os.path.dirname(final), exist_ok=True)
    progresso("Baixando a IA que tira o fundo (170 MB, só na primeira vez)…", None)
    try:
        req = urllib.request.Request(MODELO_URL, headers={"User-Agent": "Baixador"})
        with urllib.request.urlopen(req, timeout=60) as r, open(final + ".parte", "wb") as f:
            total = int(r.headers.get("Content-Length") or 0)
            feito = 0
            while True:
                if cancelado():
                    raise ErroFundo("Cancelado.")
                bloco = r.read(1 << 20)
                if not bloco:
                    break
                f.write(bloco)
                feito += len(bloco)
                if total:
                    pct = feito * 100 / total
                    progresso(f"Baixando a IA que tira o fundo (170 MB, só na primeira vez)… {pct:.0f}%", pct)
        if total and os.path.getsize(final + ".parte") < total:
            raise ErroFundo("o download da IA parou no meio")
        os.replace(final + ".parte", final)
    except ErroFundo:
        raise
    except Exception as e:  # noqa: BLE001
        raise ErroFundo(f"Não consegui baixar a IA (precisa de internet só na primeira vez): {e}") from e
    return final


_sessao = {}


def _ia(progresso, cancelado):
    if "s" not in _sessao:
        import onnxruntime as ort
        caminho = _baixar_modelo(progresso, cancelado)
        progresso("Preparando a IA…", None)
        op = ort.SessionOptions()
        op.log_severity_level = 3
        _sessao["s"] = ort.InferenceSession(caminho, op, providers=["CPUExecutionProvider"])
    return _sessao["s"]


def mascara(img, progresso=None, cancelado=None):
    """Máscara 0-255 (L) do que é o objeto principal, no tamanho da imagem."""
    progresso = progresso or (lambda *a: None)
    cancelado = cancelado or (lambda: False)
    s = _ia(progresso, cancelado)
    rgb = img.convert("RGB")
    x = np.asarray(rgb.resize((LADO, LADO), Image.LANCZOS), dtype=np.float32) / 255.0
    x = (x - 0.5) / 1.0                                  # normalização do IS-Net
    x = x.transpose(2, 0, 1)[None]
    saida = s.run(None, {s.get_inputs()[0].name: x})[0][0, 0]
    lo, hi = float(saida.min()), float(saida.max())
    m = (saida - lo) / (hi - lo + 1e-8)
    return Image.fromarray((m * 255).clip(0, 255).astype(np.uint8), "L").resize(rgb.size, Image.LANCZOS)


def aplicar(img, masc, fundo="transparente", cor="#ffffff", recortar=False, suave=1):
    """Monta o resultado: fundo transparente, de cor ou desfocado; opcionalmente recortado no objeto."""
    img = ImageOps.exif_transpose(img).convert("RGBA") if hasattr(img, "getexif") else img.convert("RGBA")
    if masc.size != img.size:
        masc = masc.resize(img.size, Image.LANCZOS)
    if suave:
        masc = masc.filter(ImageFilter.GaussianBlur(suave))
    # tira o "halo" fraco: o que é quase fundo vira fundo, o que é quase objeto vira objeto
    a = np.asarray(masc, dtype=np.float32) / 255.0
    a = np.clip((a - 0.08) / 0.84, 0, 1)
    alfa = Image.fromarray((a * 255).astype(np.uint8), "L")
    if fundo == "transparente":
        out = img.copy()
        out.putalpha(alfa)
    else:
        if fundo == "desfocado":
            base = img.convert("RGB").filter(ImageFilter.GaussianBlur(max(6, min(img.size) // 40))).convert("RGBA")
        else:
            c = cor.lstrip("#")
            base = Image.new("RGBA", img.size, (int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16), 255))
        out = Image.composite(img, base, alfa)
    if recortar:
        caixa = alfa.point(lambda v: 255 if v > 24 else 0).getbbox()
        if caixa:
            m = max(4, round(min(img.size) * 0.02))
            caixa = (max(0, caixa[0] - m), max(0, caixa[1] - m), min(img.width, caixa[2] + m), min(img.height, caixa[3] + m))
            out = out.crop(caixa)
    return out


def xadrez(tam, lado=16):
    """Fundo quadriculado (para ver a transparência na prévia)."""
    w, h = tam
    xs = (np.arange(w) // lado) % 2
    ys = (np.arange(h) // lado) % 2
    t = (xs[None, :] ^ ys[:, None]).astype(np.uint8)
    arr = np.where(t[..., None] == 1, np.uint8(205), np.uint8(240)).repeat(3, axis=2)
    return Image.fromarray(arr, "RGB")


def tirar_fundo(arquivos, op, destino, progresso, cancelado):
    from conversor import tipo_de
    lista = [a for a in arquivos if tipo_de(a) == "imagem"]
    if not lista:
        raise ErroFundo("Escolha uma ou mais imagens.")
    fundo = op.get("fundo") or "transparente"
    formato = "png" if fundo == "transparente" else (op.get("formato_cor") or "jpg")
    criados = []
    for n, a in enumerate(lista, 1):
        if cancelado():
            raise ErroFundo("Cancelado.")
        rot = f"[{n}/{len(lista)}] " if len(lista) > 1 else ""
        progresso(f"{rot}Tirando o fundo de {os.path.basename(a)}…", (n - 1) * 100 / len(lista))
        with Image.open(a) as im:
            im = ImageOps.exif_transpose(im)
            im.load()
        m = mascara(im, lambda t, p=None: progresso(rot + t, p), cancelado)
        out = aplicar(im, m, fundo, op.get("cor") or "#ffffff", bool(op.get("recortar")))
        saida = nome_livre(_pasta(destino, a), f"{_base(a)} (sem fundo)", "." + formato)
        if formato == "png":
            out.save(saida, "PNG", optimize=True)
        else:
            out.convert("RGB").save(saida, "JPEG", quality=92)
        criados.append(saida)
    return criados
