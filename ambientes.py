"""Ambientes (arquitetura e interiores): pisos com tamanho real, foto vira material, céus (HDRI),
prancha de materiais e ajustes de render. Tudo feito no PC; só os céus vêm do Poly Haven (CC0)."""
import io
import json
import math
import os
import re
import urllib.request

UA = "Baixador/1.0"


class ErroAmbiente(Exception):
    pass


def _np():
    import numpy as np
    return np


def _hex(c, padrao=(200, 190, 170)):
    c = (c or "").strip().lstrip("#")
    if re.fullmatch(r"[0-9a-fA-F]{6}", c):
        return tuple(int(c[i:i + 2], 16) for i in (0, 2, 4))
    return padrao


def _hash(np, *a):
    """Número "aleatório" fixo (0..1) para cada peça, a partir dos seus índices."""
    v = np.zeros_like(a[0], dtype=np.float64)
    for i, x in enumerate(a):
        v = v + np.asarray(x, np.float64) * (12.9898 + i * 78.233)
    v = np.sin(v) * 43758.5453
    return (v - np.floor(v)).astype(np.float32)


# ======================================================================= pisos e revestimentos
PADROES = {
    "regua": {"nome": "Régua corrida", "larg": 20, "comp": 120, "mat": "madeira"},
    "espinha": {"nome": "Espinha de peixe", "larg": 10, "comp": 60, "mat": "madeira"},
    "chevron": {"nome": "Chevron", "larg": 12, "comp": 60, "mat": "madeira"},
    "porcelanato": {"nome": "Porcelanato / cerâmica", "larg": 60, "comp": 60, "mat": "marmore"},
    "pastilha": {"nome": "Pastilha", "larg": 2.5, "comp": 2.5, "mat": "cor"},
    "hexagonal": {"nome": "Hexagonal", "larg": 20, "comp": 20, "mat": "cimento"},
}
MATERIAIS = {"madeira": "Madeira", "marmore": "Mármore", "cimento": "Cimento / concreto",
             "terracota": "Terracota", "cor": "Cor lisa"}
MADEIRAS = [("Carvalho claro", "#c9a77c"), ("Freijó", "#b98d5c"), ("Carvalho natural", "#a87b4f"),
            ("Cumaru", "#8a5a34"), ("Nogueira", "#6b4a33"), ("Ipê", "#5a3a26"), ("Ebanizado", "#2e2620"),
            ("Carvalho branco", "#d8cbb8"), ("Carvalho cinza", "#a59a8e")]


def _textura_base(np, mat, cor, lado, rng):
    """Textura quadrada que repete, usada para "pintar" cada peça (cada uma pega um pedaço)."""
    import grafico
    base = np.array(_hex(cor), np.float32)
    if mat == "madeira":
        veio = grafico.ruido(lado, lado, 1.6, rng, aniso=1 / 14.0)                 # fibras compridas
        anel = np.sin(grafico.ruido(lado, lado, 3.2, rng, aniso=1 / 6.0) * 6.0)    # desenho dos anéis
        poro = (grafico.faixa(lado, lado, rng, 1, 3) > 2.4).astype(np.float32)
        tom = veio * 0.07 + anel * 0.05 - poro * 0.06
    elif mat == "marmore":
        r = grafico.ruido(lado, lado, 2.6, rng)
        veias = np.exp(-np.abs(np.sin(r * 2.2 + grafico.ruido(lado, lado, 2.0, rng) * 1.5)) * 18)
        tom = -veias * 0.35 + grafico.ruido(lado, lado, 3.0, rng) * 0.03
    elif mat == "cimento":
        tom = grafico.ruido(lado, lado, 2.5, rng) * 0.07 + rng.standard_normal((lado, lado)).astype(np.float32) * 0.015
        tom -= np.clip(grafico.faixa(lado, lado, rng, 1, 3) - 3.0, 0, 1) * 0.2
    elif mat == "terracota":
        tom = grafico.ruido(lado, lado, 2.2, rng) * 0.09 + rng.standard_normal((lado, lado)).astype(np.float32) * 0.02
    else:
        tom = grafico.ruido(lado, lado, 3.0, rng) * 0.015 + rng.standard_normal((lado, lado)).astype(np.float32) * 0.004
    t = tom[..., None]
    return np.where(t >= 0, base + (255 - base) * t, base * (1 + t)).astype(np.float32)


def piso(padrao="regua", material="madeira", cor="#a87b4f", larg_cm=20, comp_cm=120, junta_mm=2,
         cor_junta="#3a3530", variacao=50, amarracao=0.0, px_max=2048, semente=5):
    """Desenha o revestimento já "sem emenda". Devolve (imagem, largura_cm, altura_cm) do pedaço
    que repete, para o material do SketchUp ficar na medida certa."""
    np = _np()
    from PIL import Image
    if padrao not in PADROES:
        raise ErroAmbiente("Padrão desconhecido.")
    w = max(0.5, float(larg_cm))
    L = max(w, float(comp_cm))
    j = max(0.0, float(junta_mm)) / 10.0
    var = max(0, min(100, variacao)) / 100.0
    rng = np.random.default_rng(int(semente))
    s2 = math.sqrt(2)

    # 1) tamanho do pedaço que repete (em cm)
    if padrao == "regua":
        tw, th = L * 3, w * max(4, round(120 / w))
    elif padrao == "espinha":
        n = max(2, round(L / w))
        L = n * w
        tw = th = n * s2 * w
    elif padrao == "chevron":
        C = L / s2
        tw, th = 2 * C, w * s2 * max(2, round(60 / (w * s2)))
    elif padrao == "hexagonal":
        lado_h = w / math.sqrt(3) * 1.0                     # "w" = distância entre lados paralelos
        tw, th = 3 * lado_h * max(1, round(60 / (3 * lado_h))), math.sqrt(3) * lado_h * max(1, round(60 / (math.sqrt(3) * lado_h)))
    else:                                                    # porcelanato e pastilha: grade
        nx = max(1, round(120 / L)) if padrao == "porcelanato" else max(4, round(30 / L))
        ny = max(1, round(120 / w)) if padrao == "porcelanato" else max(4, round(30 / w))
        if amarracao:
            per = round(1 / amarracao)
            ny = max(ny, per) // per * per or per
        tw, th = nx * L, ny * w
    escala = px_max / max(tw, th)                            # px por cm
    W, H = max(64, int(round(tw * escala))), max(64, int(round(th * escala)))
    ex, ey = W / tw, H / th
    X = (np.arange(W, dtype=np.float32) + 0.5)[None, :] / ex * np.ones((H, 1), np.float32)
    Y = (np.arange(H, dtype=np.float32) + 0.5)[:, None] / ey * np.ones((1, W), np.float32)

    # 2) para cada pixel: qual peça, posição dentro dela (ao longo / atravessado) e distância à borda
    if padrao == "regua":
        linha = np.floor(Y / w)
        across = Y - linha * w
        # cada linha tem 3 réguas de tamanhos variados e um deslocamento, somando a largura do pedaço
        nl = int(round(th / w))
        cortes = []
        for _ in range(nl):
            t = rng.uniform(0.6, 1.4, 3)
            t = t / t.sum() * tw
            cortes.append((np.concatenate([[0], np.cumsum(t)]), rng.uniform(0, tw)))
        along = np.zeros_like(X)
        comp_peca = np.ones_like(X)
        peca = np.zeros_like(X)
        for li, (c, desl) in enumerate(cortes):
            m = linha == li
            xx = (X[m] + desl) % tw
            k = np.clip(np.searchsorted(c, xx, side="right") - 1, 0, 2)
            along[m] = xx - c[k]
            comp_peca[m] = (c[k + 1] - c[k])
            peca[m] = li * 7 + k
        dist = np.minimum(np.minimum(along, comp_peca - along), np.minimum(across, w - across))
        direc = np.zeros_like(X)
        id1, id2 = peca, linha
    elif padrao == "espinha":
        x = (X - Y) / s2 / w                                 # volta para a espinha "reta" (90°)
        y = (X + Y) / s2 / w
        fx = np.floor(x)
        mv = np.mod(y - fx - 1, 2 * n)
        vert = mv < n
        along = np.where(vert, mv, 0) * w
        across = np.where(vert, x - fx, 0) * w
        id1 = np.where(vert, np.mod(fx, n), 0)
        id2 = np.zeros_like(x)
        hz = ~vert
        achou = np.zeros_like(hz)
        for k in range(n):
            i = fx - k
            mh = np.mod(y - i, 2 * n)
            ok = hz & ~achou & (mh < 1)
            along = np.where(ok, (x - i) * w, along)
            across = np.where(ok, mh * w, across)
            id1 = np.where(ok, np.mod(i, n) + 1000, id1)
            achou |= ok
        comp_peca = np.full_like(X, L)
        dist = np.minimum(np.minimum(along, L - along), np.minimum(across, w - across))
        direc = vert.astype(np.float32)
    elif padrao == "chevron":
        C = L / s2
        col = np.floor(X / C)
        u = X - col * C
        par = np.mod(col, 2) == 0
        sline = Y + np.where(par, u, C - u)
        alt = w * s2
        k = np.floor(sline / alt)
        across = (sline - k * alt) / s2                       # largura perpendicular = w
        along = u * s2
        comp_peca = np.full_like(X, L)
        dist = np.minimum(np.minimum(u, C - u) * s2 / 2 * 1.0, np.minimum(across, w - across))
        id1, id2 = np.mod(col, 2), np.mod(k, max(1, round(th / alt)))
        direc = par.astype(np.float32)
    elif padrao == "hexagonal":
        a = w / math.sqrt(3)                                 # lado do hexágono (topo reto)
        q = (2 / 3 * X) / a
        r = (-1 / 3 * X + math.sqrt(3) / 3 * Y) / a
        cx, cz = q, -q - r
        rx, ry, rz = np.round(cx), np.round(r), np.round(cz)
        dx, dy, dz = np.abs(rx - cx), np.abs(ry - r), np.abs(rz - cz)
        trocar_x = (dx > dy) & (dx > dz)
        trocar_y = ~trocar_x & (dy > dz)
        rx = np.where(trocar_x, -ry - rz, rx)
        ry = np.where(trocar_y, -rx - rz, ry)
        centro_x = a * 1.5 * rx
        centro_y = a * math.sqrt(3) * (ry + rx / 2)
        px_, py_ = X - centro_x, Y - centro_y
        apot = a * math.sqrt(3) / 2
        d1 = apot - np.abs(py_)
        d2 = apot - np.abs(px_ * math.sqrt(3) / 2 + py_ / 2)
        d3 = apot - np.abs(px_ * math.sqrt(3) / 2 - py_ / 2)
        dist = np.minimum(np.minimum(d1, d2), d3)
        along, across = px_ + a, py_ + apot
        comp_peca = np.full_like(X, 2 * a)
        id1, id2 = np.round(np.mod(centro_x, tw) * 10), np.round(np.mod(centro_y, th) * 10)
        direc = np.zeros_like(X)
    else:
        linha = np.floor(Y / w)
        desl = np.mod(linha * (amarracao or 0), 1.0) * L
        xx = X + desl
        colu = np.floor(xx / L)
        along = xx - colu * L
        across = Y - linha * w
        comp_peca = np.full_like(X, L)
        dist = np.minimum(np.minimum(along, L - along), np.minimum(across, w - across))
        id1, id2 = np.mod(colu, max(1, round(tw / L))), linha
        direc = np.zeros_like(X)

    # 3) cor de cada peça: um pedaço diferente da textura base + leve variação de tom
    T = 512
    base = _textura_base(np, material, cor, T, rng)
    h1, h2 = _hash(np, id1, id2), _hash(np, id2 + 3.1, id1 + 7.7)
    escala_tex = T / max(L, w) * (0.9 if material == "madeira" else 0.6)
    if material in ("madeira",):
        tu = (along * escala_tex + h1 * T).astype(np.int32) % T
        tv = (across * escala_tex * 0.6 + h2 * T).astype(np.int32) % T
    else:
        rep_x = max(1, round(tw / 60))                       # a textura repete a cada ~60 cm
        rep_y = max(1, round(th / 60))
        tu = (X * T * rep_x / tw + h1 * T).astype(np.int32) % T
        tv = (Y * T * rep_y / th + h2 * T).astype(np.int32) % T
    img = base[tv, tu]
    tom = (h1 - 0.5) * (0.30 if material == "madeira" else 0.12) * var
    img = np.clip(img * (1 + tom[..., None]), 0, 255)
    # 4) junta (rejunte) e cantinho chanfrado
    jc = np.array(_hex(cor_junta, (60, 55, 50)), np.float32)
    meia = j / 2
    if j > 0:
        borda = np.clip((dist - meia) / max(0.15, w * 0.02), 0, 1)
        img = img * (0.86 + 0.14 * borda[..., None])
        mj = (dist < meia).astype(np.float32)[..., None]
        img = img * (1 - mj) + jc * mj
    else:
        linha_fina = np.clip(dist / max(0.05, 0.6 / escala), 0, 1)
        img = img * (0.82 + 0.18 * linha_fina[..., None])
    _ = direc
    return Image.fromarray(img.astype(np.uint8)), round(tw, 2), round(th, 2)


# ======================================================================= foto vira material
def _desfoque(np, arr, raio):
    from PIL import Image, ImageFilter
    im = Image.fromarray(np.clip(arr * 255, 0, 255).astype(np.uint8))
    return np.asarray(im.filter(ImageFilter.GaussianBlur(raio)), np.float32) / 255


def foto_material(caminho, lado=2048, tirar_luz=60, emenda=35, relevo=50):
    """Foto de um piso/tecido/parede -> textura sem emenda + mapas (relevo, rugosidade, altura)."""
    np = _np()
    from PIL import Image, ImageOps
    try:
        im = ImageOps.exif_transpose(Image.open(caminho)).convert("RGB")
    except Exception as e:  # noqa: BLE001
        raise ErroAmbiente("Não consegui abrir a foto.") from e
    lado = int(max(256, min(4096, lado)))
    im = ImageOps.fit(im, (lado, lado), Image.LANCZOS)
    a = np.asarray(im, np.float32) / 255
    # luz por igual: divide pela luz "geral" (manchas de sombra, vinheta)
    if tirar_luz > 0:
        lum = a.mean(axis=2)
        geral = _desfoque(np, lum, lado / 7)
        fator = np.clip(geral.mean() / np.maximum(geral, 1e-3), 0.4, 2.5)
        fator = 1 + (fator - 1) * (tirar_luz / 100)
        a = np.clip(a * fator[..., None], 0, 1)
    # sem emenda: mistura com a própria imagem deslocada (primeiro na horizontal, depois na vertical)
    b = max(0.05, emenda / 100)

    def mistura(arr, eixo):
        n = arr.shape[1 - eixo] if eixo == 0 else arr.shape[0]
        t = 1 - np.abs(2 * (np.arange(n, dtype=np.float32) + 0.5) / n - 1)
        m = np.clip(t / b, 0, 1)
        m = m * m * (3 - 2 * m)
        if eixo == 0:
            m = m[None, :, None]
            rol = np.roll(arr, n // 2, axis=1)
        else:
            m = m[:, None, None]
            rol = np.roll(arr, n // 2, axis=0)
        return arr * m + rol * (1 - m)
    a = mistura(mistura(a, 0), 1)
    cor = Image.fromarray((np.clip(a, 0, 1) * 255).astype(np.uint8))
    # mapas para render
    lum = a.mean(axis=2)
    alt = lum - _desfoque(np, lum, lado / 40) * 0.9
    alt = (alt - alt.min()) / (np.ptp(alt) + 1e-6)
    alt_s = _desfoque(np, alt, 1.2)
    k = 2 + relevo / 12
    gx = (np.roll(alt_s, -1, 1) - np.roll(alt_s, 1, 1)) * k
    gy = (np.roll(alt_s, -1, 0) - np.roll(alt_s, 1, 0)) * k
    nz = 1 / np.sqrt(gx * gx + gy * gy + 1)
    normal = np.dstack([(-gx * nz + 1) / 2, (gy * nz + 1) / 2, (nz + 1) / 2])
    rug = np.clip(0.55 + (0.5 - lum) * 0.5 + (alt - 0.5) * 0.2, 0.05, 1)
    return {
        "cor": cor,
        "normal": Image.fromarray((normal * 255).astype(np.uint8)),
        "rugosidade": Image.fromarray((rug * 255).astype(np.uint8)),
        "altura": Image.fromarray((alt * 255).astype(np.uint8)),
    }


# ======================================================================= céus (HDRI do Poly Haven)
CAT_HDRI = {"": None, "limpo": "clear", "nublado": "overcast", "parcial": "partly cloudy",
            "por_do_sol": "sunrise-sunset", "noite": "night", "interno": "indoor", "estudio": "studio",
            "cidade": "urban", "natureza": "nature", "so_ceu": "pure skies"}


def _get(url, tempo=40):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=tempo) as r:  # noqa: S310 (endereços fixos)
        return r.read()


def hdris(categoria="", busca="", pagina=1, ordem="pop"):
    import design

    def buscar():
        d = json.loads(_get("https://api.polyhaven.com/assets?t=hdris", 60))
        return [{"id": k, "nome": a.get("name") or k, "cats": [c.lower() for c in a.get("categories") or []],
                 "tags": [t.lower() for t in a.get("tags") or []], "pop": a.get("download_count", 0),
                 "data": a.get("date_published", 0), "max": (a.get("max_resolution") or [0])[0]} for k, a in d.items()]
    try:
        itens = design._json_site("hdri_polyhaven", buscar, dias=2)
    except design.ErroDesign as e:
        raise ErroAmbiente(str(e)) from e
    cat = CAT_HDRI.get(categoria)
    termos = design._en(busca).split()
    achados = [i for i in itens if (not cat or cat in i["cats"])
               and all(t in " ".join([i["nome"].lower(), i["id"]] + i["cats"] + i["tags"]) for t in termos)]
    achados.sort(key=(lambda i: -i["data"]) if ordem == "nova" else (lambda i: i["nome"].lower()) if ordem == "az"
                 else (lambda i: -i["pop"]))
    por = 30
    fatia = achados[(pagina - 1) * por: pagina * por]
    return {"total": len(achados), "itens": [{
        "id": i["id"], "nome": i["nome"], "max": f"{round(i['max'] / 1024)}K" if i["max"] else "",
        "miniatura": f"https://cdn.polyhaven.com/asset_img/thumbs/{i['id']}.png?width=480&height=240",
        "pagina": f"https://polyhaven.com/a/{i['id']}"} for i in fatia]}


def _vista(np, pano, yaw_graus, fov=75, inclinar=6, w=2400, h=1350):
    """Recorta uma "foto" normal (perspectiva) de dentro do panorama 360°."""
    import cv2
    H, W = pano.shape[:2]
    f = math.tan(math.radians(fov) / 2)
    xs = np.linspace(-f, f, w, dtype=np.float32)[None, :]
    ys = np.linspace(f * h / w, -f * h / w, h, dtype=np.float32)[:, None]
    x = np.broadcast_to(xs, (h, w))
    y = np.broadcast_to(ys, (h, w))
    z = np.ones((h, w), np.float32)
    p = math.radians(inclinar)
    y2 = y * math.cos(p) + z * math.sin(p)
    z2 = -y * math.sin(p) + z * math.cos(p)
    lon = np.arctan2(x, z2) + math.radians(yaw_graus)
    lat = np.arctan2(y2, np.sqrt(x * x + z2 * z2))
    mx = ((lon / (2 * math.pi) + 0.5) % 1.0) * W
    my = (0.5 - lat / math.pi) * H
    return cv2.remap(pano, mx.astype(np.float32), my.astype(np.float32), cv2.INTER_CUBIC, borderMode=cv2.BORDER_WRAP)


def baixar_hdri(ident, resolucao, pasta, fundos=True, progresso=None):
    """Baixa o .hdr (ilumina o render) e, se pedido, 3 fotos de fundo para janelas (frente, lados)."""
    import design
    np = _np()
    from PIL import Image
    if not re.fullmatch(r"[A-Za-z0-9_\-]+", ident or ""):
        raise ErroAmbiente("Céu inválido.")
    res = (resolucao or "2k").lower()
    try:
        arqs = json.loads(_get(f"https://api.polyhaven.com/files/{ident}"))
    except Exception as e:  # noqa: BLE001
        raise ErroAmbiente("Não consegui falar com o Poly Haven. Veja a internet.") from e
    os.makedirs(pasta, exist_ok=True)
    hd = arqs.get("hdri") or {}
    k = res if res in hd else sorted(hd, key=lambda x: int(x[:-1]))[0]
    info = hd[k].get("hdr") or hd[k].get("exr")
    feitos = [design._gravar(info["url"], os.path.join(pasta, f"{ident}_{k}{os.path.splitext(info['url'])[1]}"), progresso)]
    tm = (arqs.get("tonemapped") or {}).get("url")
    if fundos and tm:
        dados = _get(tm, 120)
        pano = np.asarray(Image.open(io.BytesIO(dados)).convert("RGB"))
        for nome, yaw in (("frente", 0), ("esquerda", -110), ("direita", 110)):
            v = _vista(np, pano, yaw)
            c = os.path.join(pasta, f"{ident} - fundo de janela ({nome}).jpg")
            Image.fromarray(v).save(c, "JPEG", quality=92)
            feitos.append(c)
        c = os.path.join(pasta, f"{ident} - panorama 360.jpg")
        with open(c, "wb") as f:
            f.write(dados)
        feitos.append(c)
    return feitos


# ======================================================================= prancha de materiais (moodboard)
def _fonte(tam, negrito=False):
    from PIL import ImageFont
    win = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts")
    nomes = (["segoeuib.ttf", "arialbd.ttf", "DejaVuSans-Bold.ttf"] if negrito else ["segoeui.ttf", "arial.ttf", "DejaVuSans.ttf"])
    for n in nomes:
        for pasta in (win, "/usr/share/fonts/truetype/dejavu", "/usr/share/fonts/TTF", "/Library/Fonts"):
            c = os.path.join(pasta, n)
            if os.path.exists(c):
                return ImageFont.truetype(c, tam)
    try:
        return ImageFont.load_default(tam)
    except TypeError:
        return ImageFont.load_default()


FORMATOS_PRANCHA = {"a3": (4961, 3508), "a4": (3508, 2480), "quadrado": (3000, 3000), "tela": (3840, 2160)}


def prancha(itens, titulo="", subtitulo="", tema="claro", formato="a3"):
    """itens: [{"tipo": "img", "caminho", "nome"} ou {"tipo": "cor", "cor", "nome"}]."""
    from PIL import Image, ImageDraw, ImageOps
    if not itens:
        raise ErroAmbiente("Adicione materiais ou cores.")
    W, H = FORMATOS_PRANCHA.get(formato, FORMATOS_PRANCHA["a3"])
    fundo, texto, suave = ((246, 244, 239), (28, 27, 25), (120, 116, 108)) if tema == "claro" else \
        ((24, 24, 26), (240, 238, 232), (150, 148, 142))
    img = Image.new("RGB", (W, H), fundo)
    d = ImageDraw.Draw(img)
    m = int(W * 0.05)
    y = m
    if titulo:
        f = _fonte(int(W * 0.032), True)
        d.text((m, y), titulo, font=f, fill=texto)
        y += int(W * 0.032 * 1.35)
    if subtitulo:
        f = _fonte(int(W * 0.014))
        d.text((m, y), subtitulo, font=f, fill=suave)
        y += int(W * 0.014 * 1.8)
    y += int(W * 0.02)
    n = len(itens)
    area_w, area_h = W - 2 * m, H - y - m
    melhor = None
    for cols in range(1, n + 1):
        linhas = math.ceil(n / cols)
        gap = int(W * 0.018)
        cel = min((area_w - gap * (cols - 1)) / cols, (area_h - gap * (linhas - 1)) / linhas / 1.18)
        if not melhor or cel > melhor[0]:
            melhor = (cel, cols, linhas, gap)
    cel, cols, linhas, gap = melhor
    cel = int(cel)
    fn = _fonte(max(18, int(cel * 0.075)))
    fh = _fonte(max(14, int(cel * 0.058)))
    total_w = cols * cel + (cols - 1) * gap
    x0 = m + (area_w - total_w) // 2
    raio = int(cel * 0.04)
    for i, it in enumerate(itens):
        cx = x0 + (i % cols) * (cel + gap)
        cy = y + (i // cols) * (int(cel * 1.18) + gap)
        mascara = Image.new("L", (cel, cel), 0)
        ImageDraw.Draw(mascara).rounded_rectangle([0, 0, cel - 1, cel - 1], raio, fill=255)
        if it.get("tipo") == "cor":
            amostra = Image.new("RGB", (cel, cel), _hex(it.get("cor"), (128, 128, 128)))
            legenda2 = (it.get("cor") or "").upper()
        else:
            try:
                amostra = ImageOps.fit(ImageOps.exif_transpose(Image.open(it["caminho"])).convert("RGB"), (cel, cel), Image.LANCZOS)
            except Exception:  # noqa: BLE001
                amostra = Image.new("RGB", (cel, cel), (200, 200, 200))
            legenda2 = it.get("info", "")
        img.paste(amostra, (cx, cy), mascara)
        d.rounded_rectangle([cx, cy, cx + cel - 1, cy + cel - 1], raio, outline=(0, 0, 0) if tema == "claro" else (255, 255, 255), width=1)
        nome = (it.get("nome") or "").strip()
        ty = cy + cel + int(cel * 0.035)
        if nome:
            while d.textlength(nome, font=fn) > cel and len(nome) > 3:
                nome = nome[:-2].rstrip() + "…" if not nome.endswith("…") else nome[:-2] + "…"
            d.text((cx, ty), nome, font=fn, fill=texto)
        if legenda2:
            d.text((cx, ty + int(cel * 0.09)), legenda2[:40], font=fh, fill=suave)
    return img


# ======================================================================= melhorar o render
PREDEFINIDOS = {
    "natural": {"exposicao": 5, "contraste": 10, "saturacao": 5, "temperatura": 0, "nitidez": 30, "vinheta": 10, "granulado": 5, "brilho": 10, "sombras": 10, "realces": 15},
    "aconchegante": {"exposicao": 5, "contraste": 12, "saturacao": 8, "temperatura": 25, "nitidez": 25, "vinheta": 20, "granulado": 8, "brilho": 25, "sombras": 15, "realces": 20},
    "clean": {"exposicao": 18, "contraste": -5, "saturacao": -10, "temperatura": -8, "nitidez": 25, "vinheta": 0, "granulado": 0, "brilho": 15, "sombras": 25, "realces": 30},
    "dramatico": {"exposicao": -5, "contraste": 35, "saturacao": 10, "temperatura": 5, "nitidez": 45, "vinheta": 40, "granulado": 10, "brilho": 15, "sombras": -10, "realces": 25},
    "fim_de_tarde": {"exposicao": 0, "contraste": 15, "saturacao": 15, "temperatura": 45, "nitidez": 25, "vinheta": 30, "granulado": 6, "brilho": 35, "sombras": 5, "realces": 20},
}


def ajustar_render(im, op):
    """Ajustes de foto no render: luz, contraste, cor, nitidez, vinheta, granulado e brilho suave."""
    np = _np()
    from PIL import Image, ImageFilter
    g = {k: float(op.get(k, 0)) for k in PREDEFINIDOS["natural"]}
    im = im.convert("RGB")
    a = np.asarray(im, np.float32) / 255
    a = np.power(np.clip(a, 0, 1), 2.2)                      # trabalha em luz "linear"
    a *= 2 ** (g["exposicao"] / 50)
    t = g["temperatura"] / 100
    a *= np.array([1 + 0.10 * t, 1 + 0.02 * t, 1 - 0.12 * t], np.float32)
    if g["brilho"] > 0:                                      # brilho suave em volta das luzes
        luz = np.clip(a - 0.75, 0, None)
        lim = Image.fromarray((np.clip(luz, 0, 1) * 255).astype(np.uint8))
        bl = np.asarray(lim.filter(ImageFilter.GaussianBlur(max(im.size) / 60)), np.float32) / 255
        a += bl * (g["brilho"] / 100) * 1.2
    if g["realces"] > 0:                                     # segura as áreas estouradas
        k = 1 + g["realces"] / 50
        a = a * (1 + a / (k * k)) / (1 + a)
        a *= (1 + 1 / k)
    a = np.power(np.clip(a, 0, None), 1 / 2.2)
    if g["sombras"]:
        a = a + (g["sombras"] / 100) * 0.25 * (1 - a) * np.clip(1 - a * 2.2, 0, 1)
    if g["contraste"]:
        c = 1 + g["contraste"] / 100
        a = (a - 0.5) * c + 0.5
    if g["saturacao"]:
        cinza = a.mean(axis=2, keepdims=True)
        a = cinza + (a - cinza) * (1 + g["saturacao"] / 100)
    a = np.clip(a, 0, 1)
    if g["vinheta"]:
        h, w = a.shape[:2]
        yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
        r = np.sqrt(((xx - w / 2) / (w / 2)) ** 2 + ((yy - h / 2) / (h / 2)) ** 2) / math.sqrt(2)
        a *= (1 - (g["vinheta"] / 100) * 0.55 * np.clip(r, 0, 1) ** 2.2)[..., None]
    out = Image.fromarray((np.clip(a, 0, 1) * 255).astype(np.uint8))
    if g["nitidez"] > 0:
        out = out.filter(ImageFilter.UnsharpMask(radius=max(1.0, max(im.size) / 1600), percent=int(g["nitidez"] * 2.2), threshold=2))
    if g["granulado"] > 0:
        b = np.asarray(out, np.float32)
        rng = np.random.default_rng(3)
        b += rng.standard_normal(b.shape[:2]).astype(np.float32)[..., None] * g["granulado"] * 0.12
        out = Image.fromarray(np.clip(b, 0, 255).astype(np.uint8))
    return out
