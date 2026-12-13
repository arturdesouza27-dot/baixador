"""Ferramentas de design gráfico: vetorizar, kit da marca, tamanhos para redes,
conferir para a gráfica, RGB para CMYK, fundos e manual de marca.

Tudo roda no PC, sem internet. Cada função recebe (arquivos, op, destino, progresso, cancelado)
como as outras ferramentas e devolve a lista de arquivos criados (ou um dict com
"criados", "aviso" e "relatorio")."""
import io
import math
import os
import re
import zipfile

import conversor
from conversor import tipo_de
from ferramentas_pdf import ErroPDF, _base, _pasta, nome_livre


class ErroMarca(ErroPDF):
    pass


def _nada():
    return False


def _imgs(arquivos, aceita_pdf=False):
    tipos = {"imagem", "pdf"} if aceita_pdf else {"imagem"}
    bons = [a for a in arquivos if tipo_de(a) in tipos or (a.lower().endswith(".svg") and aceita_pdf)]
    if not bons:
        raise ErroMarca("Nenhum arquivo serve para esta ferramenta (precisa ser imagem" + (" ou PDF" if aceita_pdf else "") + ").")
    return bons


def _abrir(caminho, lado_max=None):
    """Abre imagem (ou a 1ª página de um PDF/SVG) como RGBA."""
    from PIL import Image, ImageOps
    ext = os.path.splitext(caminho)[1].lower()
    if ext in (".pdf", ".svg"):
        import fitz
        doc = fitz.open(caminho)
        pg = doc[0]
        zoom = 2000 / max(pg.rect.width, pg.rect.height)
        pix = pg.get_pixmap(matrix=fitz.Matrix(zoom, zoom), alpha=True)
        im = Image.frombytes("RGBA", (pix.width, pix.height), pix.samples)
        doc.close()
    else:
        im = conversor._abrir_imagem(caminho)
        im = ImageOps.exif_transpose(im)
    im = im.convert("RGBA")
    if lado_max and max(im.size) > lado_max:
        im.thumbnail((lado_max, lado_max), Image.LANCZOS)
    return im


def _destino_sem_arquivo(destino):
    pasta = os.path.abspath(destino) if destino else os.path.join(os.path.expanduser("~"), "Downloads")
    os.makedirs(pasta, exist_ok=True)
    return pasta


def _hex(c):
    return "#%02x%02x%02x" % tuple(int(v) for v in c[:3])


def _rgb(h, padrao=(255, 255, 255)):
    h = (h or "").strip().lstrip("#")
    if len(h) == 3:
        h = "".join(x * 2 for x in h)
    try:
        return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))
    except ValueError:
        return padrao


# ======================================================================= fundo liso -> transparente
def tirar_fundo_liso(im, tolerancia=28):
    """Se a borda da imagem é de uma cor só (ex.: logo em fundo branco), deixa essa cor transparente
    (só a parte ligada à borda, para não furar o miolo do logo)."""
    import numpy as np
    import cv2
    a = np.array(im.convert("RGBA"))
    h, w = a.shape[:2]
    if (a[..., 3] < 250).mean() > 0.02:          # já tem transparência
        return im
    borda = np.concatenate([a[0, :, :3], a[-1, :, :3], a[:, 0, :3], a[:, -1, :3]]).astype(int)
    cor = np.median(borda, axis=0)
    if np.abs(borda - cor).max(axis=1).mean() > tolerancia:   # borda variada: é foto, não mexe
        return im
    dif = np.abs(a[..., :3].astype(int) - cor).max(axis=2)
    perto = (dif <= tolerancia).astype(np.uint8)
    mask = np.zeros((h + 2, w + 2), np.uint8)
    cheio = perto.copy()
    for (x, y) in ((0, 0), (w - 1, 0), (0, h - 1), (w - 1, h - 1)):
        if cheio[y, x] == 1:
            cv2.floodFill(cheio, mask, (x, y), 2)
    fundo = cheio == 2
    # borda suave: alfa proporcional à distância da cor do fundo
    alfa = np.clip((dif - tolerancia * 0.5) / (tolerancia * 0.8) * 255, 0, 255)
    perto_fundo = cv2.dilate(fundo.astype(np.uint8), np.ones((3, 3), np.uint8)) > 0
    novo = a[..., 3].astype(float)
    novo[fundo] = 0
    so_borda = perto_fundo & ~fundo
    novo[so_borda] = np.minimum(novo[so_borda], alfa[so_borda])
    a[..., 3] = novo.astype(np.uint8)
    from PIL import Image
    return Image.fromarray(a, "RGBA")


def _aparar(im, margem=0):
    bb = im.getchannel("A").point(lambda v: 255 if v > 8 else 0).getbbox()
    if not bb:
        return im
    x0, y0, x1, y1 = bb
    return im.crop((max(0, x0 - margem), max(0, y0 - margem), min(im.width, x1 + margem), min(im.height, y1 + margem)))


def _cor_solida(im, cor, vazar_branco=True):
    """Logo inteiro numa cor só. As partes quase brancas (furos, letras vazadas) ficam transparentes."""
    import numpy as np
    from PIL import Image
    a = np.asarray(im.convert("RGBA")).astype(np.float32)
    alfa = a[..., 3]
    if vazar_branco and (alfa > 0).any():
        lum = a[..., :3].min(axis=2)
        alfa = alfa * np.clip((246 - lum) / 22, 0, 1)
    s = Image.new("RGBA", im.size, tuple(cor) + (255,))
    s.putalpha(Image.fromarray(alfa.astype(np.uint8), "L"))
    return s


def _centralizar(im, lado, margem=0.12, fundo=None, circulo=False):
    from PIL import Image, ImageDraw
    tela = Image.new("RGBA", (lado, lado), (0, 0, 0, 0) if fundo is None else tuple(fundo) + (255,))
    util = lado * (1 - 2 * margem)
    if circulo:
        util = lado * 0.62
    esc = min(util / im.width, util / im.height)
    p = im.resize((max(1, round(im.width * esc)), max(1, round(im.height * esc))), Image.LANCZOS)
    tela.alpha_composite(p, ((lado - p.width) // 2, (lado - p.height) // 2))
    if circulo and fundo is not None:
        m = Image.new("L", (lado, lado), 0)
        ImageDraw.Draw(m).ellipse((0, 0, lado - 1, lado - 1), fill=255)
        tela.putalpha(m)
    return tela


def _cores_principais(im, n=7):
    """Cores mais presentes da parte visível (para a paleta do manual)."""
    import numpy as np
    a = np.array(im.convert("RGBA").resize((160, int(160 * im.height / max(1, im.width))) or (160, 160)))
    px = a[a[..., 3] > 200][:, :3].astype(np.float32)
    if len(px) < 10:
        return []
    import cv2
    k = min(n, len(np.unique(px.astype(np.uint8), axis=0)))
    if k < 1:
        return []
    _, rot, cen = cv2.kmeans(px, k, None, (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 20, 1.0), 3, cv2.KMEANS_PP_CENTERS)
    cont = np.bincount(rot.flatten(), minlength=k)
    ordem = np.argsort(-cont)
    saida = []
    for i in ordem:
        c = tuple(int(v) for v in cen[i])
        if cont[i] < 0.05 * len(px) or min(c) > 238:
            continue
        if all(sum(abs(c[j] - d[j]) for j in range(3)) > 40 for d in saida):
            saida.append(c)
    return saida


# ======================================================================= vetorizar
def _caminho_suave(pts):
    """Contorno -> caminho SVG com curvas suaves (quadráticas pelos pontos médios)."""
    n = len(pts)
    if n < 3:
        return ""
    if n < 5:
        return "M" + " L".join(f"{x:.1f} {y:.1f}" for x, y in pts) + "Z"
    meio = [((pts[i][0] + pts[(i + 1) % n][0]) / 2, (pts[i][1] + pts[(i + 1) % n][1]) / 2) for i in range(n)]
    d = [f"M{meio[-1][0]:.1f} {meio[-1][1]:.1f}"]
    for i in range(n):
        x, y = pts[i]
        mx, my = meio[i]
        d.append(f"Q{x:.1f} {y:.1f} {mx:.1f} {my:.1f}")
    return "".join(d) + "Z"


def vetor_svg(im, cores=4, detalhe=3, tirar_fundo=True, curvas=True):
    """Imagem RGBA -> (texto SVG, número de formas). cores=1: preto e branco."""
    import numpy as np
    import cv2
    from PIL import Image
    if max(im.size) > 1800:
        im = im.copy()
        im.thumbnail((1800, 1800), Image.LANCZOS)
    if tirar_fundo:
        im = tirar_fundo_liso(im)
    a = np.array(im.convert("RGBA"))
    h, w = a.shape[:2]
    vis = a[..., 3] > 127
    rgb = a[..., :3].copy()
    detalhe = max(1, min(5, int(detalhe)))
    suav = {1: 9, 2: 7, 3: 5, 4: 3, 5: 0}[detalhe]
    if suav:
        rgb = cv2.bilateralFilter(rgb, suav, 40, 40)
    camadas = []    # (cor, máscara)
    if cores <= 1:
        cinza = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
        cinza[~vis] = 255
        _, bw = cv2.threshold(cinza, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
        camadas.append(((0, 0, 0), bw > 0))
    else:
        px = rgb[vis].reshape(-1, 3).astype(np.float32)
        if len(px) == 0:
            raise ErroMarca("A imagem está vazia (toda transparente).")
        amostra = px if len(px) < 60000 else px[np.random.default_rng(1).choice(len(px), 60000, replace=False)]
        k = max(2, min(int(cores), 12))
        _, _, cen = cv2.kmeans(amostra, k, None, (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 30, 0.5), 3, cv2.KMEANS_PP_CENTERS)
        dist = ((rgb.reshape(-1, 1, 3).astype(np.float32) - cen.reshape(1, -1, 3)) ** 2).sum(axis=2)
        rot = dist.argmin(axis=1).reshape(h, w)
        rot[~vis] = -1
        # cor do fundo: a que mais aparece na borda (se for clara e "tirar fundo" estiver ligado, some)
        borda = np.concatenate([rot[0], rot[-1], rot[:, 0], rot[:, -1]])
        borda = borda[borda >= 0]
        fundo = np.bincount(borda).argmax() if len(borda) and np.bincount(borda).max() > 0.6 * len(borda) else -2
        for i in range(k):
            if tirar_fundo and i == fundo and cen[i].mean() > 200:
                continue
            m = rot == i
            if m.sum() < 4:
                continue
            camadas.append((tuple(int(v) for v in cen[i]), m))
        camadas.sort(key=lambda c: -c[1].sum())   # maiores primeiro, detalhes por cima
    area_min = {1: 120, 2: 60, 3: 25, 4: 10, 5: 4}[detalhe] * (max(h, w) / 1000) ** 2
    eps = {1: 2.2, 2: 1.6, 3: 1.1, 4: 0.7, 5: 0.4}[detalhe]
    nucleo = np.ones((3, 3), np.uint8)
    partes, formas = [], 0
    for cor, m in camadas:
        m8 = m.astype(np.uint8) * 255
        if detalhe <= 3:
            m8 = cv2.morphologyEx(m8, cv2.MORPH_OPEN, nucleo)
            m8 = cv2.morphologyEx(m8, cv2.MORPH_CLOSE, nucleo)
        cont, hier = cv2.findContours(m8, cv2.RETR_CCOMP, cv2.CHAIN_APPROX_NONE)
        if hier is None:
            continue
        d = []
        for i, c in enumerate(cont):
            if abs(cv2.contourArea(c)) < area_min:
                continue
            ap = cv2.approxPolyDP(c, eps, True).reshape(-1, 2)
            pts = [(float(x), float(y)) for x, y in ap]
            d.append(_caminho_suave(pts) if curvas else "M" + " L".join(f"{x:.1f} {y:.1f}" for x, y in pts) + "Z")
            if hier[0][i][3] < 0:
                formas += 1
        if d:
            c = _hex(cor)
            partes.append(f'<path fill="{c}" stroke="{c}" stroke-width="0.6" stroke-linejoin="round" fill-rule="evenodd" d="{"".join(d)}"/>')
    if not partes:
        raise ErroMarca("Não achei formas para vetorizar. Tente com mais detalhe ou mais cores.")
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" width="{w}" height="{h}">\n'
           + "\n".join(partes) + "\n</svg>\n")
    return svg, formas


def _svg_para_pdf(svg, saida):
    import fitz
    doc = fitz.open(stream=svg.encode(), filetype="svg")
    pdf = fitz.open("pdf", doc.convert_to_pdf())
    pdf.save(saida, deflate=True)
    pdf.close()
    doc.close()


def vetorizar(arquivos, op, destino, progresso, cancelado=_nada):
    lista = _imgs(arquivos)
    cores = int(op.get("cores") or 4)
    detalhe = int(op.get("detalhe") or 3)
    criados = []
    for n, a in enumerate(lista, 1):
        if cancelado():
            raise ErroMarca("Cancelado.")
        progresso(f"[{n}/{len(lista)}] Vetorizando {os.path.basename(a)}…", (n - 1) * 100 / len(lista))
        svg, _ = vetor_svg(_abrir(a), cores, detalhe, bool(op.get("fundo", True)))
        pasta = _pasta(destino, a)
        s = nome_livre(pasta, f"{_base(a)} (vetor)", ".svg")
        with open(s, "w", encoding="utf-8") as f:
            f.write(svg)
        criados.append(s)
        if op.get("pdf"):
            p = nome_livre(pasta, f"{_base(a)} (vetor)", ".pdf")
            _svg_para_pdf(svg, p)
            criados.append(p)
    return {"criados": criados, "aviso": "Abra o SVG no Illustrator, Inkscape, Figma ou Canva para editar os pontos"}


# ======================================================================= kit da marca
def kit_marca(arquivos, op, destino, progresso, cancelado=_nada):
    lista = _imgs(arquivos, aceita_pdf=True)
    a = lista[0]
    progresso("Preparando o logo…", 5)
    logo = _abrir(a, 3000)
    if op.get("fundo", True):
        logo = tirar_fundo_liso(logo)
    logo = _aparar(logo)
    if logo.width < 8 or logo.height < 8:
        raise ErroMarca("O logo ficou vazio depois de tirar o fundo. Desligue “Tirar o fundo liso”.")
    nome = (op.get("nome") or "").strip() or _base(a)
    cor_fundo = _rgb(op.get("cor"), (255, 255, 255))
    pasta = _pasta(destino, a)
    kit = nome_livre(pasta, f"{nome} - kit da marca", "")
    os.makedirs(kit)
    versoes = {"colorido": logo, "preto": _cor_solida(logo, (0, 0, 0)), "branco": _cor_solida(logo, (255, 255, 255))}
    feitos = []

    def salvar(im, rel, **kw):
        caminho = os.path.join(kit, rel)
        os.makedirs(os.path.dirname(caminho), exist_ok=True)
        im.save(caminho, **kw)
        feitos.append(caminho)
        return caminho

    passo = 0
    for v, im in versoes.items():
        if cancelado():
            raise ErroMarca("Cancelado.")
        passo += 1
        progresso(f"Versão {v}…", 10 + passo * 18)
        big = im.copy()
        if max(big.size) > 2000:
            big.thumbnail((2000, 2000))
        salvar(big, f"{v}/{nome} {v}.png", optimize=True)
        try:
            svg, _ = vetor_svg(versoes["preto"] if v == "branco" else im, 1 if v != "colorido" else 6, 4, tirar_fundo=False)
            if v == "branco":
                svg = svg.replace('fill="#000000"', 'fill="#ffffff"').replace('stroke="#000000"', 'stroke="#ffffff"')
            s = os.path.join(kit, v, f"{nome} {v}.svg")
            with open(s, "w", encoding="utf-8") as f:
                f.write(svg)
            feitos.append(s)
            p = os.path.join(kit, v, f"{nome} {v}.pdf")
            _svg_para_pdf(svg, p)
            feitos.append(p)
        except Exception:  # noqa: BLE001  (vetor é bônus; o PNG já está salvo)
            pass
    progresso("Ícones e foto de perfil…", 75)
    salvar(_centralizar(logo, 1024), f"icones/{nome} ícone 1024.png", optimize=True)
    salvar(_centralizar(logo, 512), f"icones/{nome} ícone 512.png", optimize=True)
    salvar(_centralizar(logo, 180, 0.1, cor_fundo), "icones/apple-touch-icon.png", optimize=True)
    salvar(_centralizar(logo, 256, 0.06), "icones/favicon.ico", sizes=[(16, 16), (32, 32), (48, 48), (64, 64), (256, 256)])
    salvar(_centralizar(logo, 1080, fundo=cor_fundo, circulo=True), f"redes/{nome} foto de perfil.png", optimize=True)
    claro = sum(cor_fundo) > 382
    salvar(_centralizar(versoes["preto" if claro else "branco"], 1080, fundo=cor_fundo, circulo=True),
           f"redes/{nome} foto de perfil (uma cor).png", optimize=True)
    progresso("Juntando no .zip…", 92)
    z = nome_livre(pasta, f"{nome} - kit da marca", ".zip")
    with zipfile.ZipFile(z, "w", zipfile.ZIP_DEFLATED) as zf:
        for f in feitos:
            zf.write(f, os.path.relpath(f, kit))
    return {"criados": [z, os.path.join(kit, "colorido", f"{nome} colorido.png")],
            "aviso": f"{len(feitos)} arquivos na pasta “{os.path.basename(kit)}” e no .zip"}


# ======================================================================= tamanhos para redes
REDES = {
    "instagram": [("Instagram feed", 1080, 1350), ("Instagram quadrado", 1080, 1080), ("Instagram stories", 1080, 1920)],
    "facebook": [("Facebook post", 1200, 630), ("Facebook capa", 1640, 624)],
    "youtube": [("YouTube miniatura", 1280, 720), ("YouTube banner", 2560, 1440)],
    "linkedin": [("LinkedIn post", 1200, 627), ("LinkedIn capa", 1584, 396)],
    "whatsapp": [("WhatsApp status", 1080, 1920)],
    "x": [("X post", 1600, 900), ("X capa", 1500, 500)],
    "pinterest": [("Pinterest pin", 1000, 1500)],
}


def _encaixar(im, W, H, modo, cor, fx=0.5, fy=0.5):
    from PIL import Image, ImageFilter
    base = im.convert("RGBA")
    if modo == "cortar":
        esc = max(W / base.width, H / base.height)
        r = base.resize((max(W, round(base.width * esc)), max(H, round(base.height * esc))), Image.LANCZOS)
        x = int((r.width - W) * fx)
        y = int((r.height - H) * fy)
        return r.crop((x, y, x + W, y + H))
    esc = min(W / base.width, H / base.height)
    p = base.resize((max(1, round(base.width * esc)), max(1, round(base.height * esc))), Image.LANCZOS)
    if modo == "desfocado":
        e2 = max(W / base.width, H / base.height)
        f = base.resize((max(W, round(base.width * e2)), max(H, round(base.height * e2))), Image.BILINEAR)
        f = f.crop(((f.width - W) // 2, (f.height - H) // 2, (f.width - W) // 2 + W, (f.height - H) // 2 + H))
        tela = f.filter(ImageFilter.GaussianBlur(max(W, H) / 40)).convert("RGBA")
        tela = Image.blend(tela, Image.new("RGBA", (W, H), (0, 0, 0, 255)), 0.18)
    else:
        tela = Image.new("RGBA", (W, H), tuple(cor) + (255,))
    tela.alpha_composite(p, ((W - p.width) // 2, (H - p.height) // 2))
    return tela


def tamanhos_redes(arquivos, op, destino, progresso, cancelado=_nada):
    lista = _imgs(arquivos)
    alvos = [t for rede, ts in REDES.items() if op.get(rede, rede in ("instagram", "whatsapp")) for t in ts]
    if not alvos:
        raise ErroMarca("Escolha pelo menos uma rede.")
    modo = op.get("encaixe") or "cortar"
    cor = _rgb(op.get("cor"), (255, 255, 255))
    vert = {"centro": 0.5, "cima": 0.15, "baixo": 0.85}.get(op.get("foco") or "centro", 0.5)
    criados = []
    total = len(lista) * len(alvos)
    k = 0
    for a in lista:
        im = _abrir(a)
        pasta = nome_livre(_pasta(destino, a), f"{_base(a)} - redes", "")
        os.makedirs(pasta)
        for nome, W, H in alvos:
            if cancelado():
                raise ErroMarca("Cancelado.")
            k += 1
            progresso(f"[{k}/{total}] {nome} ({W}×{H})", (k - 1) * 100 / total)
            r = _encaixar(im, W, H, modo, cor, 0.5, vert)
            tem_alfa = r.getchannel("A").getextrema()[0] < 255
            if tem_alfa:
                s = os.path.join(pasta, f"{nome} {W}x{H}.png")
                r.save(s, optimize=True)
            else:
                s = os.path.join(pasta, f"{nome} {W}x{H}.jpg")
                r.convert("RGB").save(s, quality=92, optimize=True, progressive=True)
            criados.append(s)
    return {"criados": criados, "aviso": f"{len(alvos)} tamanhos por imagem, numa pasta “… - redes”"}


# ======================================================================= RGB -> CMYK
def _perfil_cmyk():
    """Perfil CMYK que vem com o Windows (RSWOP.icm). Sem ele, usa uma conta simples."""
    pastas = [os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "spool", "drivers", "color")]
    for p in pastas:
        for nome in ("RSWOP.icm", "USWebCoatedSWOP.icc", "CoatedFOGRA39.icc", "ISOcoated_v2_eci.icc"):
            c = os.path.join(p, nome)
            if os.path.isfile(c):
                return c
    return None


def para_cmyk(im):
    """RGB -> CMYK. Usa perfil de cor quando existe; senão GCR simples (gera preto nas sombras)."""
    import numpy as np
    from PIL import Image, ImageCms
    rgb = conversor._sem_transparencia(im.convert("RGBA")) if im.mode in ("RGBA", "LA", "P") else im.convert("RGB")
    perfil = _perfil_cmyk()
    if perfil:
        try:
            t = ImageCms.buildTransform(ImageCms.createProfile("sRGB"), perfil, "RGB", "CMYK",
                                        renderingIntent=ImageCms.Intent.PERCEPTUAL)
            return ImageCms.applyTransform(rgb, t), True
        except Exception:  # noqa: BLE001
            pass
    a = np.asarray(rgb).astype(np.float32) / 255
    k = 1 - a.max(axis=2)
    d = np.maximum(1 - k, 1e-6)
    c = (1 - a[..., 0] - k) / d
    m = (1 - a[..., 1] - k) / d
    y = (1 - a[..., 2] - k) / d
    tac = c + m + y + k                    # limite de tinta ~300%
    f = np.where(tac > 3.0, 3.0 / np.maximum(tac, 1e-6), 1)
    out = np.stack([c * f, m * f, y * f, k * f], axis=2)
    return Image.fromarray((np.clip(out, 0, 1) * 255).astype(np.uint8), "CMYK"), False


def cores_vivas(im):
    """Fração da imagem com cores vivas demais para a tinta (tendem a sair apagadas)."""
    import numpy as np
    import cv2
    rgb = np.asarray(im.convert("RGB").resize((300, max(1, int(300 * im.height / max(1, im.width))))))
    lab = cv2.cvtColor(rgb, cv2.COLOR_RGB2LAB).astype(np.float32)
    a, b = lab[..., 1] - 128, lab[..., 2] - 128
    croma = np.sqrt(a * a + b * b)
    l = lab[..., 0] * 100 / 255
    # azuis/verdes/laranjas muito saturados e claros ficam fora do que a gráfica imprime
    fora = (croma > 70) | ((croma > 55) & (l > 70))
    return float(fora.mean())


def rgb_cmyk(arquivos, op, destino, progresso, cancelado=_nada):
    from PIL import Image
    lista = _imgs(arquivos)
    formato = op.get("formato") or "tif"
    criados, avisos, usou_perfil = [], [], False
    for n, a in enumerate(lista, 1):
        if cancelado():
            raise ErroMarca("Cancelado.")
        progresso(f"[{n}/{len(lista)}] {os.path.basename(a)}", (n - 1) * 100 / len(lista))
        im = _abrir(a)
        cmyk, usou_perfil = para_cmyk(im)
        pasta = _pasta(destino, a)
        dpi = (300, 300)
        if formato == "pdf":
            s = nome_livre(pasta, f"{_base(a)} (CMYK)", ".pdf")
            cmyk.save(s, "PDF", resolution=300)
        elif formato == "jpg":
            s = nome_livre(pasta, f"{_base(a)} (CMYK)", ".jpg")
            cmyk.save(s, "JPEG", quality=95, dpi=dpi)
        else:
            s = nome_livre(pasta, f"{_base(a)} (CMYK)", ".tif")
            cmyk.save(s, "TIFF", compression="tiff_lzw", dpi=dpi)
        criados.append(s)
        fv = cores_vivas(im)
        if fv > 0.03:
            avisos.append(f"{os.path.basename(a)}: {round(fv * 100)}% com cores vivas que tendem a sair mais apagadas")
        if op.get("previa"):
            vista = cmyk.convert("RGB")
            p = nome_livre(pasta, f"{_base(a)} (como deve sair impresso)", ".jpg")
            vista.save(p, quality=90)
            criados.append(p)
    aviso = "Conversão " + ("com o perfil de cor do Windows" if usou_perfil else "aproximada") + \
        ". Para trabalho importante, peça a prova de cor da gráfica"
    if avisos:
        aviso += ". " + "; ".join(avisos[:3])
    return {"criados": criados, "aviso": aviso}


# ======================================================================= conferir para a gráfica
FORMATOS_MM = {(210, 297): "A4", (148, 210): "A5", (297, 420): "A3", (105, 148): "A6", (90, 50): "cartão de visita",
               (85, 55): "cartão de visita", (100, 150): "flyer 10×15", (150, 210): "flyer 15×21", (216, 279): "carta"}


def _nome_formato(w, h):
    a, b = sorted((round(w), round(h)))
    for (x, y), nome in FORMATOS_MM.items():
        x, y = sorted((x, y))
        if abs(a - x) <= 1.5 and abs(b - y) <= 1.5:
            return nome
        if abs(a - x - 6) <= 1.5 and abs(b - y - 6) <= 1.5:
            return nome + " com 3 mm de sangria"
    return ""


def _item(estado, texto):
    return {"estado": estado, "texto": texto}


def _conferir_pdf(caminho, sangria, dpi_min):
    import fitz
    rel = []
    doc = fitz.open(caminho)
    mm = 25.4 / 72
    pg = doc[0]
    w, h = pg.rect.width * mm, pg.rect.height * mm
    fmt = _nome_formato(w, h)
    rel.append(_item("info", f"{len(doc)} página(s), {w:.0f} × {h:.0f} mm" + (f" ({fmt})" if fmt else "")))
    trim, bleed = pg.trimbox, pg.bleedbox
    tem_sangria = (trim != pg.mediabox and (pg.mediabox.width - trim.width) * mm >= sangria * 1.8) or "sangria" in fmt
    rel.append(_item("ok", f"Tem sangria ({sangria:g} mm)") if tem_sangria else
               _item("erro", f"Sem sangria: a arte precisa passar {sangria:g} mm de cada lado do corte"))
    baixas, rgb, cmyk, imgs = [], 0, 0, 0
    for i, p in enumerate(doc):
        for info in p.get_image_info(xrefs=True):
            imgs += 1
            bw = (info["bbox"][2] - info["bbox"][0]) / 72
            if bw <= 0.2:
                continue
            dpi = info["width"] / bw
            if dpi < dpi_min:
                baixas.append(f"pág. {i + 1}: {dpi:.0f} dpi")
            x = info.get("xref") or 0
            cs = info.get("cs-name") or ""
            if x:
                try:
                    n = doc.extract_image(x).get("colorspace", 3)
                    cs = {1: "gray", 3: "rgb", 4: "cmyk"}.get(n, cs)
                except Exception:  # noqa: BLE001
                    pass
            if "cmyk" in cs.lower():
                cmyk += 1
            elif "rgb" in cs.lower():
                rgb += 1
    if imgs:
        rel.append(_item("erro", f"{len(baixas)} imagem(ns) com resolução baixa: " + ", ".join(baixas[:4])) if baixas
                   else _item("ok", f"Imagens com {dpi_min} dpi ou mais"))
        rel.append(_item("aviso", f"{rgb} imagem(ns) em RGB: a gráfica converte para CMYK e as cores podem mudar")
                   if rgb else _item("ok", "Imagens em CMYK ou tons de cinza"))
    fontes, sem = set(), set()
    for p in doc:
        for f in p.get_fonts():
            nome = (f[3] or "").split("+")[-1]
            fontes.add(nome)
            if f[1] in ("n/a", "") and f[2] not in ("Type3",):
                sem.add(nome)
    if fontes:
        rel.append(_item("erro", "Fontes não incorporadas: " + ", ".join(sorted(sem)[:5]) + ". Exporte o PDF com as fontes ou converta em curvas")
                   if sem else _item("ok", f"Todas as {len(fontes)} fontes estão incorporadas"))
    # texto colado no corte
    seg = 3 / mm + (trim.x0 - pg.mediabox.x0 if tem_sangria else 0)
    perto = 0
    for b in pg.get_text("blocks"):
        x0, y0, x1, y1 = b[:4]
        if b[4].strip() and (x0 < seg or y0 < seg or pg.rect.width - x1 < seg or pg.rect.height - y1 < seg):
            perto += 1
    rel.append(_item("aviso", f"{perto} texto(s) a menos de 3 mm do corte: podem ser cortados") if perto
               else _item("ok", "Textos longe do corte (margem de segurança)"))
    doc.close()
    return rel


def _conferir_imagem(caminho, sangria, dpi_min, tamanho_mm):
    from PIL import Image
    rel = []
    im = Image.open(caminho)
    w, h = im.size
    dpi = im.info.get("dpi", (0, 0))[0] or 0
    modo = im.mode
    rel.append(_item("info", f"{w} × {h} px" + (f", salva com {dpi:.0f} dpi" if dpi else "")))
    if tamanho_mm:
        lw, lh = tamanho_mm
        real = max(min(w / (lw / 25.4), h / (lh / 25.4)), min(w / (lh / 25.4), h / (lw / 25.4)))
        rel.append(_item("ok" if real >= dpi_min else "erro",
                         f"No tamanho {lw:g} × {lh:g} mm fica com {real:.0f} dpi" + ("" if real >= dpi_min else f" (o ideal é {dpi_min})")))
    else:
        rel.append(_item("info", f"Em {dpi_min} dpi imprime com até {w / dpi_min * 25.4:.0f} × {h / dpi_min * 25.4:.0f} mm"))
    rel.append(_item("ok", "Já está em CMYK") if modo == "CMYK" else
               _item("aviso", f"Está em {modo}: a gráfica vai converter para CMYK. Use “Corrigir o que der” para converter aqui"))
    if modo in ("RGB", "RGBA"):
        fv = cores_vivas(im)
        if fv > 0.03:
            rel.append(_item("aviso", f"{round(fv * 100)}% da imagem tem cores vivas que tendem a sair mais apagadas no papel"))
    if "A" in modo and im.getchannel("A").getextrema()[0] < 255:
        rel.append(_item("aviso", "Tem partes transparentes: na impressão ficam brancas"))
    rel.append(_item("aviso", f"Numa imagem não dá para saber se tem sangria: confira se a arte passa {sangria:g} mm do corte"))
    return rel


def _com_sangria(im, px):
    """Aumenta a imagem espelhando as bordas (sangria)."""
    import numpy as np
    from PIL import Image
    a = np.asarray(im)
    pad = ((px, px), (px, px)) + (((0, 0),) if a.ndim == 3 else ())
    return Image.fromarray(np.pad(a, pad, mode="reflect"), im.mode)


def conferir_grafica(arquivos, op, destino, progresso, cancelado=_nada):
    lista = _imgs(arquivos, aceita_pdf=True)
    sangria = float(op.get("sangria") or 3)
    dpi_min = int(op.get("dpi") or 300)
    tam = None
    m = re.match(r"\s*(\d+(?:[.,]\d+)?)\s*[x×]\s*(\d+(?:[.,]\d+)?)", op.get("tamanho") or "")
    if m:
        tam = (float(m.group(1).replace(",", ".")), float(m.group(2).replace(",", ".")))
    relatorio, criados = [], []
    for n, a in enumerate(lista, 1):
        progresso(f"[{n}/{len(lista)}] Conferindo {os.path.basename(a)}…", (n - 1) * 100 / len(lista))
        if len(lista) > 1:
            relatorio.append(_item("titulo", os.path.basename(a)))
        if tipo_de(a) == "pdf":
            relatorio += _conferir_pdf(a, sangria, dpi_min)
        else:
            relatorio += _conferir_imagem(a, sangria, dpi_min, tam)
            if op.get("corrigir"):
                from PIL import Image
                im = _abrir(a)
                dpi = dpi_min
                if tam:
                    alvo = (round(tam[0] / 25.4 * dpi), round(tam[1] / 25.4 * dpi))
                    if alvo[0] < im.width * 1.5:      # não inventa pixels demais
                        im = _encaixar(im, alvo[0], alvo[1], "cortar", (255, 255, 255))
                cmyk, _ = para_cmyk(im)
                cmyk = _com_sangria(cmyk, round(sangria / 25.4 * dpi))
                s = nome_livre(_pasta(destino, a), f"{_base(a)} (para gráfica)", ".pdf")
                cmyk.save(s, "PDF", resolution=dpi)
                criados.append(s)
                relatorio.append(_item("ok", f"Criei uma versão em CMYK com {sangria:g} mm de sangria (bordas espelhadas)"))
    erros = sum(1 for r in relatorio if r["estado"] == "erro")
    avisos = sum(1 for r in relatorio if r["estado"] == "aviso")
    resumo = "Tudo certo para imprimir" if not erros and not avisos else \
        f"{erros} problema(s) e {avisos} ponto(s) de atenção" if erros else f"{avisos} ponto(s) de atenção"
    return {"criados": criados, "aviso": resumo, "relatorio": relatorio}


# ======================================================================= fundos (granulado, degradê, padrões)
TAMANHOS_FUNDO = {"post": (1080, 1350), "quadrado": (1080, 1080), "stories": (1080, 1920), "tela": (1920, 1080),
                  "4k": (3840, 2160), "a4": (2480, 3508)}


def _fundo(estilo, W, H, cores, grao, semente):
    import numpy as np
    from PIL import Image
    rng = np.random.default_rng(semente)
    cs = [np.array(c, np.float32) for c in cores]
    yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
    xx /= max(W, H)
    yy /= max(W, H)
    if estilo == "linear":
        ang = rng.uniform(0, math.pi)
        t = (xx * math.cos(ang) + yy * math.sin(ang))
        t = (t - t.min()) / max(1e-6, t.max() - t.min())
        img = np.zeros((H, W, 3), np.float32)
        pos = np.linspace(0, 1, len(cs))
        for ch in range(3):
            img[..., ch] = np.interp(t, pos, [c[ch] for c in cs])
    elif estilo in ("pontos", "linhas", "xadrez"):
        img = np.empty((H, W, 3), np.float32)
        img[:] = cs[0]
        passo = max(W, H) / 28
        if estilo == "pontos":
            gx = (xx * max(W, H)) % passo - passo / 2
            gy = (yy * max(W, H)) % passo - passo / 2
            m = (gx * gx + gy * gy) < (passo * 0.18) ** 2
        elif estilo == "linhas":
            m = ((xx + yy) * max(W, H)) % passo < passo * 0.28
        else:
            m = (((xx * max(W, H)) // passo + (yy * max(W, H)) // passo) % 2) == 1
        img[m] = cs[1 if len(cs) > 1 else 0]
    else:   # malha (degradê com manchas suaves)
        img = np.zeros((H, W, 3), np.float32)
        soma = np.zeros((H, W, 1), np.float32)
        pontos = []
        for i in range(max(4, len(cs) * 2)):
            pontos.append((rng.uniform(0, W / max(W, H)), rng.uniform(0, H / max(W, H)), cs[i % len(cs)]))
        for px, py, c in pontos:
            d2 = (xx - px) ** 2 + (yy - py) ** 2
            p = np.exp(-d2 / (2 * 0.12 ** 2))[..., None] + 1e-4
            img += p * c
            soma += p
        img /= soma
    if grao:
        ruido = rng.normal(0, 1, (H, W, 1)).astype(np.float32) * (grao / 100) * 38
        img = img + ruido
    return Image.fromarray(np.clip(img, 0, 255).astype(np.uint8), "RGB")


def fundos(arquivos, op, destino, progresso, cancelado=_nada):
    W, H = TAMANHOS_FUNDO.get(op.get("tamanho") or "post", (1080, 1350))
    cores = [_rgb(op.get(k)) for k in ("cor1", "cor2", "cor3") if op.get(k)]
    if not cores:
        cores = [(255, 120, 80), (120, 60, 200), (20, 20, 40)]
    estilo = op.get("estilo") or "malha"
    grao = int(op.get("grao") if op.get("grao") is not None else 35)
    n = max(1, min(8, int(op.get("variacoes") or 4)))
    pasta = _destino_sem_arquivo(destino)
    criados = []
    import time
    base = int(time.time())
    for i in range(n):
        if cancelado():
            raise ErroMarca("Cancelado.")
        progresso(f"Fundo {i + 1} de {n}…", i * 100 / n)
        im = _fundo(estilo, W, H, cores, grao, base + i * 7919)
        s = nome_livre(pasta, f"Fundo {estilo} {W}x{H}", ".png")
        im.save(s, optimize=False, compress_level=6, dpi=(300, 300) if op.get("tamanho") == "a4" else (72, 72))
        criados.append(s)
    return criados


# ======================================================================= manual de marca (PDF)
def _cmyk_de(c):
    r, g, b = (v / 255 for v in c)
    k = 1 - max(r, g, b)
    if k >= 1:
        return (0, 0, 0, 100)
    return tuple(round(v * 100) for v in ((1 - r - k) / (1 - k), (1 - g - k) / (1 - k), (1 - b - k) / (1 - k), k))


def _png(im):
    buf = io.BytesIO()
    im.save(buf, "PNG")
    return buf.getvalue()


def _arquivo_fonte(nome):
    if not nome:
        return None
    try:
        import design
        alvo = re.sub(r"[\s_-]", "", nome.lower())
        melhor = None
        for c in design.arquivos_fontes_pc():
            b = re.sub(r"[\s_-]", "", os.path.splitext(os.path.basename(c))[0].lower())
            for sufixo, nota in (("", 0), ("regular", 1), ("book", 2), ("roman", 2)):
                if b == alvo + sufixo and (melhor is None or nota < melhor[0]):
                    melhor = (nota, c)
        return melhor[1] if melhor else None
    except Exception:  # noqa: BLE001
        return None


def manual_marca(arquivos, op, destino, progresso, cancelado=_nada):
    import fitz
    from PIL import Image, ImageFilter
    lista = _imgs(arquivos, aceita_pdf=True)
    a = lista[0]
    progresso("Preparando o logo…", 5)
    logo = _aparar(tirar_fundo_liso(_abrir(a, 2400)))
    nome = (op.get("nome") or "").strip() or _base(a)
    cores = [_rgb(c) for c in re.findall(r"#?[0-9a-fA-F]{6}\b", op.get("cores") or "")]
    if not cores:
        cores = _cores_principais(logo, 5)
    cores = cores[:6] or [(20, 20, 20)]
    f_tit = (op.get("fonte_titulo") or "").strip()
    f_txt = (op.get("fonte_texto") or "").strip()
    W, H = 842, 595            # A4 deitado (pontos)
    doc = fitz.open()
    preto, cinza = (0.08, 0.08, 0.08), (0.45, 0.45, 0.45)
    arq_tit, arq_txt = _arquivo_fonte(f_tit), _arquivo_fonte(f_txt)

    def pagina(titulo, numero):
        p = doc.new_page(width=W, height=H)
        p.insert_text((48, 64), titulo, fontsize=26, fontname="helv", color=preto)
        p.insert_text((48, H - 28), f"{nome} · manual de marca", fontsize=8, fontname="helv", color=cinza)
        p.insert_text((W - 60, H - 28), f"{numero:02d}", fontsize=8, fontname="helv", color=cinza)
        return p

    def img(p, im, rect, fundo=None):
        if fundo:
            p.draw_rect(rect, color=None, fill=tuple(v / 255 for v in fundo))
        r = fitz.Rect(rect)
        esc = min((r.width - 40) / im.width, (r.height - 40) / im.height)
        w, h = im.width * esc, im.height * esc
        alvo = fitz.Rect(r.x0 + (r.width - w) / 2, r.y0 + (r.height - h) / 2, 0, 0)
        alvo.x1, alvo.y1 = alvo.x0 + w, alvo.y0 + h
        im2 = im.copy()
        if max(im2.size) > 1400:
            im2.thumbnail((1400, 1400))
        p.insert_image(alvo, stream=_png(im2))
        return alvo

    # 1. capa
    progresso("Capa…", 15)
    p = doc.new_page(width=W, height=H)
    c0 = cores[0]
    escura = sum(c0) < 382
    p.draw_rect(p.rect, color=None, fill=tuple(v / 255 for v in c0) if escura else (0.97, 0.97, 0.96))
    img(p, _cor_solida(logo, (255, 255, 255)) if escura else logo, fitz.Rect(W * 0.25, H * 0.18, W * 0.75, H * 0.62))
    cor_txt = (1, 1, 1) if escura else preto
    p.insert_text((48, H - 70), "Manual de marca", fontsize=30, fontname="helv", color=cor_txt)
    p.insert_text((48, H - 44), nome, fontsize=13, fontname="helv", color=cor_txt)
    # 2. logo e área de proteção
    progresso("Logo e área de proteção…", 30)
    p = pagina("O logo e o espaço em volta", 2)
    r = img(p, logo, fitz.Rect(150, 110, W - 150, H - 120))
    m = min(r.width, r.height) * 0.15
    p.draw_rect(fitz.Rect(r.x0 - m, r.y0 - m, r.x1 + m, r.y1 + m), color=(0.85, 0.2, 0.2), width=0.8, dashes="[4 3] 0")
    p.insert_text((48, H - 60), "Deixe livre pelo menos o espaço tracejado em volta do logo. Nada de texto ou imagem dentro dele.",
                  fontsize=10, fontname="helv", color=cinza)
    p.insert_text((48, H - 46), f"Tamanho mínimo sugerido: {max(15, round(25 * logo.width / max(logo.height, 1)))} mm de largura no impresso, "
                  f"{max(48, round(80 * logo.width / max(logo.height, 1)))} px na tela.", fontsize=10, fontname="helv", color=cinza)
    # 3. versões
    progresso("Versões…", 45)
    p = pagina("Versões", 3)
    lw = (W - 96 - 3 * 16) / 4
    caixas = [("Colorido", logo, (247, 247, 245)), ("Preto", _cor_solida(logo, (0, 0, 0)), (247, 247, 245)),
              ("Branco", _cor_solida(logo, (255, 255, 255)), (24, 24, 24)), ("Sobre a cor", _cor_solida(logo, (255, 255, 255)), c0)]
    for i, (t, im, fd) in enumerate(caixas):
        x = 48 + i * (lw + 16)
        img(p, im, fitz.Rect(x, 110, x + lw, 330), fd)
        p.insert_text((x, 350), t, fontsize=11, fontname="helv", color=preto)
    p.insert_text((48, 400), "Use a versão colorida sempre que der. Em fundos escuros ou fotos, use a branca; em uma cor só (carimbo, gravação), a preta.",
                  fontsize=10, fontname="helv", color=cinza)
    # 4. cores
    progresso("Cores…", 60)
    p = pagina("Cores", 4)
    n = len(cores)
    cw = (W - 96 - (n - 1) * 14) / n
    for i, c in enumerate(cores):
        x = 48 + i * (cw + 14)
        p.draw_rect(fitz.Rect(x, 100, x + cw, 330), color=(0.85, 0.85, 0.85) if sum(c) > 700 else None,
                    fill=tuple(v / 255 for v in c), width=0.5)
        cm = _cmyk_de(c)
        linhas = [("HEX", _hex(c).upper()), ("RGB", f"{c[0]} {c[1]} {c[2]}"), ("CMYK", f"{cm[0]} {cm[1]} {cm[2]} {cm[3]}")]
        for j, (k, v) in enumerate(linhas):
            p.insert_text((x, 356 + j * 16), k, fontsize=7.5, fontname="helv", color=cinza)
            p.insert_text((x + 34, 356 + j * 16), v, fontsize=9.5, fontname="helv", color=preto)
    p.insert_text((48, 440), "CMYK aproximado. Para impressão importante, peça a prova de cor à gráfica.",
                  fontsize=9, fontname="helv", color=cinza)
    # 5. tipografia
    progresso("Tipografia…", 72)
    p = pagina("Tipografia", 5)
    y = 120
    for papel, fonte, arq, tam in (("Títulos", f_tit, arq_tit, 40), ("Textos", f_txt, arq_txt, 16)):
        p.insert_text((48, y), papel.upper(), fontsize=8, fontname="helv", color=cinza)
        p.insert_text((48, y + 18), fonte or "(não informada)", fontsize=12, fontname="helv", color=preto)
        amostra = "Aa Bb Cc 123" if tam > 20 else "A rápida raposa marrom pula sobre o cão preguiçoso. 0123456789"
        kw = {"fontfile": arq, "fontname": "F" + papel[:3]} if arq else {"fontname": "helv"}
        try:
            p.insert_text((48, y + 30 + tam), amostra, fontsize=tam, color=preto, **kw)
        except Exception:  # noqa: BLE001
            p.insert_text((48, y + 30 + tam), amostra, fontsize=tam, fontname="helv", color=preto)
        if fonte and not arq:
            p.insert_text((48, y + 46 + tam), "(fonte não encontrada neste PC: a amostra usa uma fonte parecida)",
                          fontsize=8, fontname="helv", color=cinza)
        y += 140 + tam
    # 6. usos errados
    progresso("Usos errados…", 85)
    p = pagina("Não faça", 6)
    base = logo.copy()
    base.thumbnail((700, 700))
    errados = [("Esticar", base.resize((int(base.width * 1.5), int(base.height * 0.7)))),
               ("Girar", base.rotate(18, expand=True, resample=Image.BICUBIC)),
               ("Trocar as cores", _cor_solida(base, (230, 40, 200))),
               ("Sombra ou efeitos", None),
               ("Fundo que atrapalha", None)]
    sombra = Image.new("RGBA", (base.width + 60, base.height + 60), (0, 0, 0, 0))
    sm = _cor_solida(base, (0, 0, 0))
    sm.putalpha(sm.getchannel("A").point(lambda v: v * 0.6))
    sombra.alpha_composite(sm.filter(ImageFilter.GaussianBlur(8)), (30, 40))
    sombra.alpha_composite(base, (20, 20))
    errados[3] = ("Sombra ou efeitos", sombra)
    errados[4] = ("Fundo que atrapalha", base)
    bw = (W - 96 - 4 * 14) / 5
    for i, (t, im) in enumerate(errados):
        x = 48 + i * (bw + 14)
        fundo = (247, 247, 245)
        rect = fitz.Rect(x, 120, x + bw, 300)
        if t == "Fundo que atrapalha":
            for k in range(10):
                p.draw_rect(fitz.Rect(x, 120 + k * 18, x + bw, 138 + k * 18), color=None,
                            fill=tuple(v / 255 for v in cores[k % len(cores)]) if k % 2 else (0.2, 0.2, 0.2))
            img(p, im, rect)
        else:
            img(p, im, rect, fundo)
        p.draw_line((x + bw - 26, 128), (x + bw - 10, 144), color=(0.85, 0.15, 0.15), width=2.2)
        p.draw_line((x + bw - 10, 128), (x + bw - 26, 144), color=(0.85, 0.15, 0.15), width=2.2)
        p.insert_text((x, 320), t, fontsize=10, fontname="helv", color=preto)
    progresso("Salvando…", 95)
    s = nome_livre(_pasta(destino, a), f"{nome} - manual de marca", ".pdf")
    doc.save(s, deflate=True, garbage=3)
    doc.close()
    return {"criados": [s], "aviso": "6 páginas: capa, logo, versões, cores, tipografia e usos errados"}


FERRAMENTAS = {
    "f_vetorizar": vetorizar, "f_kit": kit_marca, "f_redes": tamanhos_redes, "f_cmyk": rgb_cmyk,
    "f_grafica": conferir_grafica, "f_fundos": fundos, "f_manual": manual_marca,
}
