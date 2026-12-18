"""Design gráfico e ambientes: texturas geradas no PC (papel, ruído, granulado…), cores com
acabamento para o SketchUp (sempre "sem emenda": repetem sem aparecer a junta), mockups feitos
com a sua arte e galerias de mockups/texturas grátis da internet (Unblast e Mockups Design)."""
import base64
import io
import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Baixador/1.0"


class ErroGrafico(Exception):
    pass


def _np():
    import numpy as np
    return np


def _hex(c, padrao=(240, 236, 226)):
    c = (c or "").strip().lstrip("#")
    if re.fullmatch(r"[0-9a-fA-F]{6}", c):
        return tuple(int(c[i:i + 2], 16) for i in (0, 2, 4))
    if re.fullmatch(r"[0-9a-fA-F]{3}", c):
        return tuple(int(x * 2, 16) for x in c)
    return padrao


# ======================================================================= ruídos (repetem sem emenda)
def ruido(h, w, beta, rng, aniso=1.0):
    """Ruído "colorido" feito por FFT: por ser periódico, a imagem repete sem emenda.
    beta alto = manchas grandes e suaves; beta 0 = chiado fino. aniso > 1 estica na horizontal."""
    np = _np()
    fy = np.fft.fftfreq(h).astype(np.float32)[:, None]
    fx = np.fft.rfftfreq(w).astype(np.float32)[None, :]
    f = np.sqrt((fx / aniso) ** 2 + (fy * aniso) ** 2 if aniso != 1 else fx ** 2 + fy ** 2)
    f[0, 0] = 1.0
    amp = f ** (-beta / 2.0)
    amp[0, 0] = 0
    fase = rng.standard_normal((h, w // 2 + 1)).astype(np.float32) + 1j * rng.standard_normal((h, w // 2 + 1)).astype(np.float32)
    r = np.fft.irfft2(fase * amp, s=(h, w)).astype(np.float32)
    r -= r.mean()
    return r / (r.std() + 1e-6)


def faixa(h, w, rng, de, ate):
    """Ruído só com detalhes entre 'de' e 'ate' pixels (passa-faixa), repetível."""
    np = _np()
    fy = np.fft.fftfreq(h).astype(np.float32)[:, None]
    fx = np.fft.rfftfreq(w).astype(np.float32)[None, :]
    f = np.sqrt(fx ** 2 + fy ** 2)
    m = ((f >= 1.0 / max(ate, 2)) & (f <= 1.0 / max(de, 1))).astype(np.float32)
    fase = rng.standard_normal((h, w // 2 + 1)).astype(np.float32) + 1j * rng.standard_normal((h, w // 2 + 1)).astype(np.float32)
    r = np.fft.irfft2(fase * m, s=(h, w)).astype(np.float32)
    r -= r.mean()
    return r / (r.std() + 1e-6)


def _voronoi(h, w, n, rng):
    """Células de Voronoi que repetem sem emenda. Devolve (célula, 1ª e 2ª menor distância)."""
    np = _np()
    pts = rng.random((n, 2)).astype(np.float32)
    ys = (np.arange(h, dtype=np.float32) + 0.5) / h
    xs = (np.arange(w, dtype=np.float32) + 0.5) / w
    d1 = np.full((h, w), 9, np.float32)
    d2 = np.full((h, w), 9, np.float32)
    ident = np.zeros((h, w), np.int32)
    for i, (px, py) in enumerate(pts):
        dy = np.abs(ys - py)
        dy = np.minimum(dy, 1 - dy)[:, None]
        dx = np.abs(xs - px)
        dx = np.minimum(dx, 1 - dx)[None, :]
        d = np.sqrt(dx * dx + dy * dy)
        menor = d < d1
        d2 = np.where(menor, d1, np.minimum(d2, d))
        ident = np.where(menor, i, ident)
        d1 = np.where(menor, d, d1)
    return ident, d1, d2


def relevo(alt, forca=1.0, luz=(-1.0, -1.0)):
    """Sombreado de relevo (luz vindo de cima/esquerda), repetível (usa np.roll)."""
    np = _np()
    gx = np.roll(alt, -1, 1) - np.roll(alt, 1, 1)
    gy = np.roll(alt, -1, 0) - np.roll(alt, 1, 0)
    lx, ly = luz
    n = (gx * lx + gy * ly) * forca
    return n


def _norm01(a):
    np = _np()
    lo, hi = np.percentile(a, 1), np.percentile(a, 99)
    return np.clip((a - lo) / (hi - lo + 1e-6), 0, 1)


def _rgb(base, tom):
    """base (r,g,b) modulada por 'tom' (array, 0 = cor pura; + clareia; - escurece)."""
    np = _np()
    b = np.array(base, np.float32)[None, None, :]
    t = tom[..., None]
    out = np.where(t >= 0, b + (255 - b) * t, b * (1 + t))
    return np.clip(out, 0, 255).astype(np.uint8)


def _img(arr, alfa=None):
    from PIL import Image
    if alfa is not None:
        np = _np()
        a = (np.clip(alfa, 0, 1) * 255).astype(np.uint8)
        if arr.ndim == 2:
            arr = np.stack([arr] * 3, -1)
        return Image.fromarray(np.dstack([arr, a]), "RGBA")
    return Image.fromarray(arr, "RGB" if arr.ndim == 3 else "L")


# ======================================================================= texturas para design gráfico
TEXTURAS_GRAFICAS = {
    "papel": {"nome": "Papel", "cor": "#f1ece1", "desc": "Papel de desenho com fibras"},
    "amassado": {"nome": "Papel amassado", "cor": "#eeeae2", "desc": "Dobras e vincos"},
    "kraft": {"nome": "Papel kraft", "cor": "#b48a5e", "desc": "Papel pardo com fibras e pintas"},
    "aquarela": {"nome": "Papel aquarela", "cor": "#f4f1ea", "desc": "Papel grosso com relevo"},
    "papelao": {"nome": "Papelão", "cor": "#a98059", "desc": "Papelão reciclado"},
    "granulado": {"nome": "Granulado (filme)", "cor": "#808080", "desc": "Grão para pôr por cima", "transp": True},
    "ruido": {"nome": "Ruído", "cor": "#1f1f24", "desc": "Cor com ruído fino"},
    "gradiente": {"nome": "Gradiente granulado", "cor": "#ff6b4a", "cor2": "#5b4bff", "desc": "Manchas de cor com grão"},
    "reticula": {"nome": "Retícula", "cor": "#111111", "desc": "Pontinhos de impressão", "transp": True},
    "poeira": {"nome": "Poeira e riscos", "cor": "#ffffff", "desc": "Para envelhecer a arte", "transp": True},
    "grunge": {"nome": "Grunge", "cor": "#1a1a1a", "desc": "Manchas e desgaste", "transp": True},
    "concreto_claro": {"nome": "Gesso / concreto", "cor": "#d9d6d0", "desc": "Fundo de parede liso"},
}


def textura_grafica(tipo, lado=2000, cor="", cor2="", forca=50, escala=50, transparente=False, semente=1):
    """Gera a textura. forca e escala de 0 a 100. Devolve uma imagem PIL."""
    np = _np()
    if tipo not in TEXTURAS_GRAFICAS:
        raise ErroGrafico("Tipo de textura desconhecido.")
    info = TEXTURAS_GRAFICAS[tipo]
    lado = int(max(256, min(8000, lado)))
    h = w = lado
    rng = np.random.default_rng(int(semente) & 0xFFFFFFFF)
    base = _hex(cor, _hex(info["cor"]))
    k = 0.25 + (forca / 100.0) * 1.5            # intensidade
    s = 0.4 + (escala / 100.0) * 1.6            # tamanho dos detalhes
    px = lado / 2000.0                          # detalhes acompanham o tamanho da imagem

    if tipo in ("papel", "aquarela", "kraft", "papelao", "concreto_claro"):
        mancha = ruido(h, w, 3.0, rng) * 0.035
        fibra = ruido(h, w, 1.2, rng, aniso=4.0) * 0.025
        grao = rng.standard_normal((h, w)).astype(np.float32) * 0.018
        tom = mancha + fibra + grao
        if tipo == "aquarela":
            alt = faixa(h, w, rng, 3 * s * px, 14 * s * px)
            tom += relevo(alt, 0.05)
        if tipo == "kraft":
            tom += ruido(h, w, 1.0, rng, aniso=6.0) * 0.05
            pintas = (faixa(h, w, rng, 1, 3 * px) > 3.2).astype(np.float32)
            tom -= pintas * 0.35
        if tipo == "papelao":
            tom += ruido(h, w, 1.4, rng, aniso=2.5) * 0.06
            pintas = faixa(h, w, rng, 1, 4 * px)
            tom -= (pintas > 2.8) * 0.3
            tom += (pintas < -3.0) * 0.15
        if tipo == "concreto_claro":
            tom = ruido(h, w, 2.4, rng) * 0.05 + grao * 1.4
            buracos = faixa(h, w, rng, 1, 3 * px)
            tom -= (buracos > 3.4) * 0.25
        tom *= k
        return _img(_rgb(base, tom))

    if tipo == "amassado":
        # facetas (Voronoi sem emenda): cada pedaço do papel inclinado para um lado, vincos nas bordas
        tom = np.zeros((h, w), np.float32)
        for n, peso in ((int(18 / s) + 6, 1.0), (int(70 / s) + 20, 0.45)):
            ident, d1, d2 = _voronoi(h, w, n, rng)
            inc = rng.normal(0, 1, (n, 2)).astype(np.float32)
            face = inc[ident, 0] * -0.7 + inc[ident, 1] * -0.7
            vinco = np.clip(1 - (d2 - d1) * np.sqrt(n) * 9, 0, 1)
            tom += (face * 0.06 + vinco * 0.05 * np.sign(face + 1e-3)) * peso
        tom = tom * k + ruido(h, w, 2.5, rng) * 0.015 + rng.standard_normal((h, w)).astype(np.float32) * 0.01
        return _img(_rgb(base, tom))

    if tipo == "granulado":
        g = rng.standard_normal((h, w)).astype(np.float32)
        if s > 1.0:                                           # grão maior
            from PIL import Image
            p = max(2, int(lado / s))
            g = np.asarray(Image.fromarray(((_norm01(rng.standard_normal((p, p))) * 255).astype(np.uint8))).resize((w, h), Image.BICUBIC), np.float32)
            g = (g - g.mean()) / (g.std() + 1e-6)
        if transparente:
            claro = (g > 0)
            alfa = np.abs(g) * 0.22 * k
            cor_px = np.where(claro[..., None], np.uint8(255), np.uint8(0)) * np.ones((1, 1, 3), np.uint8)
            return _img(cor_px, alfa)
        return _img(_rgb(base, g * 0.12 * k))

    if tipo == "ruido":
        g = rng.standard_normal((h, w)).astype(np.float32) * 0.10 * k + ruido(h, w, 2.0, rng) * 0.03 * k
        return _img(_rgb(base, g))

    if tipo == "gradiente":
        c1 = np.array(base, np.float32)
        c2 = np.array(_hex(cor2, _hex(info["cor2"])), np.float32)
        c3 = (c1 * 0.5 + c2 * 0.5) * 0.4 + np.array([255, 230, 200], np.float32) * 0.6 * (forca / 100.0)
        m1 = _norm01(ruido(h, w, 4.5 + s, rng))[..., None]
        m2 = _norm01(ruido(h, w, 4.5 + s, rng))[..., None]
        cor_img = c1 * (1 - m1) + c2 * m1
        cor_img = cor_img * (1 - m2 * 0.45) + c3 * (m2 * 0.45)
        grao = rng.standard_normal((h, w, 1)).astype(np.float32) * (8 + forca * 0.3)
        return _img(np.clip(cor_img + grao, 0, 255).astype(np.uint8))

    if tipo == "reticula":
        passo = max(4, int(14 * s * px))
        yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
        ang = np.deg2rad(45)
        u = (xx * np.cos(ang) + yy * np.sin(ang)) / passo
        v = (-xx * np.sin(ang) + yy * np.cos(ang)) / passo
        d = np.sqrt((u - np.round(u)) ** 2 + (v - np.round(v)) ** 2)
        raio = 0.18 + 0.32 * _norm01(ruido(h, w, 4.0, rng)) * (forca / 100.0 + 0.3)
        alfa = np.clip((raio - d) * passo * 0.8 + 0.5, 0, 1)
        cor_px = np.ones((h, w, 3), np.uint8) * np.array(base, np.uint8)
        if transparente:
            return _img(cor_px, alfa)
        fundo = np.array((255, 255, 255) if sum(base) < 380 else (20, 20, 20), np.float32)
        out = fundo * (1 - alfa[..., None]) + np.array(base, np.float32) * alfa[..., None]
        return _img(out.astype(np.uint8))

    if tipo == "poeira":
        alfa = np.zeros((h, w), np.float32)
        p = faixa(h, w, rng, 1, 2.5 * px)
        alfa += np.clip((p - 2.6) * 1.5, 0, 1)                              # pintinhas
        p2 = faixa(h, w, rng, 2 * px, 7 * px)
        alfa += np.clip((p2 - 3.3) * 0.8, 0, 1) * 0.7                       # cisquinhos
        from PIL import Image, ImageDraw
        riscos = Image.new("L", (w, h), 0)
        d = ImageDraw.Draw(riscos)
        for _ in range(int(25 + forca * 0.8)):
            x, y = rng.uniform(0, w), rng.uniform(0, h)
            ang = rng.uniform(-0.5, 0.5) + (np.pi / 2 if rng.random() < 0.6 else 0)
            comp = rng.uniform(0.01, 0.10) * lado
            curva = rng.normal(0, 0.15)
            pts = [(x + np.cos(ang + curva * t) * t * comp, y + np.sin(ang + curva * t) * t * comp) for t in np.linspace(0, 1, 12)]
            d.line(pts, fill=int(rng.uniform(70, 200)), width=max(1, int(px * rng.uniform(0.6, 1.6))))
        alfa += np.asarray(riscos, np.float32) / 255
        alfa = np.clip(alfa * k * 0.8, 0, 1)
        cor_px = np.ones((h, w, 3), np.uint8) * np.array(base, np.uint8)
        if transparente:
            return _img(cor_px, alfa)
        fundo = np.array((24, 24, 24) if sum(base) > 380 else (245, 245, 245), np.float32)
        out = fundo * (1 - alfa[..., None]) + np.array(base, np.float32) * alfa[..., None]
        return _img(out.astype(np.uint8))

    if tipo == "grunge":
        a = _norm01(ruido(h, w, 2.2 + s * 0.6, rng))
        borda = faixa(h, w, rng, 1, 6 * px) * 0.08
        alfa = np.clip((a + borda - (0.62 - forca / 400.0)) * 4, 0, 1) * 0.9
        alfa += np.clip(faixa(h, w, rng, 1, 3 * px) - 2.6, 0, 1) * 0.6
        alfa = np.clip(alfa, 0, 1)
        cor_px = np.ones((h, w, 3), np.uint8) * np.array(base, np.uint8)
        if transparente:
            return _img(cor_px, alfa)
        fundo = np.array((242, 240, 235), np.float32)
        out = fundo * (1 - alfa[..., None]) + np.array(base, np.float32) * alfa[..., None]
        return _img(out.astype(np.uint8))
    raise ErroGrafico("Tipo de textura desconhecido.")


# ======================================================================= cores para o SketchUp
TONS_SKP = [
    ("Branco neve", "#f6f5f1"), ("Branco gelo", "#ecebe6"), ("Off-white", "#e9e3d6"), ("Palha", "#e2d6bc"),
    ("Areia", "#d4c3a3"), ("Bege", "#c8b596"), ("Fendi", "#b7a58f"), ("Camurça", "#a68a6d"),
    ("Cinza claro", "#cfcfcc"), ("Cinza concreto", "#a3a19c"), ("Cinza urbano", "#7d7c79"), ("Grafite", "#4a4a4c"),
    ("Preto fosco", "#262626"), ("Terracota", "#b5643f"), ("Telha", "#9c4b32"), ("Caramelo", "#b07a45"),
    ("Mostarda", "#c9a23c"), ("Amarelo manteiga", "#efd99a"), ("Verde sálvia", "#9fae95"), ("Verde oliva", "#6f7350"),
    ("Verde floresta", "#3f5545"), ("Verde água", "#9ccbc2"), ("Azul céu", "#a9c6dc"), ("Azul serenity", "#8fa6cd"),
    ("Azul petróleo", "#2f5662"), ("Azul marinho", "#26324a"), ("Rosa antigo", "#d3a9a2"), ("Rosa chá", "#e3c4b8"),
    ("Lavanda", "#b6aac9"), ("Vinho", "#6b2c35"), ("Marrom café", "#5a4033"), ("Nude", "#d9b9a1"),
]

ACABAMENTOS_SKP = {
    "fosca": {"nome": "Tinta fosca", "cm": 100},
    "acetinada": {"nome": "Tinta acetinada", "cm": 100},
    "grafiato": {"nome": "Grafiato (riscado)", "cm": 60},
    "massa": {"nome": "Textura de massa", "cm": 80},
    "cimento": {"nome": "Cimento queimado", "cm": 200},
    "linho": {"nome": "Tecido linho", "cm": 20},
    "veludo": {"nome": "Veludo", "cm": 40},
    "couro": {"nome": "Couro", "cm": 40},
    "azulejo": {"nome": "Azulejo 20×20", "cm": 80},
    "metro": {"nome": "Azulejo metrô 7,5×15", "cm": 60},
    "tijolinho": {"nome": "Tijolinho pintado", "cm": 92},
    "ripado": {"nome": "Ripado", "cm": 60},
}


def cor_skp(cor, acabamento="fosca", lado=1024, semente=7):
    """Textura de uma cor com acabamento, sem emenda. Devolve (imagem, tamanho real em cm)."""
    np = _np()
    if acabamento not in ACABAMENTOS_SKP:
        raise ErroGrafico("Acabamento desconhecido.")
    lado = int(max(256, min(4096, lado)))
    h = w = lado
    rng = np.random.default_rng(int(semente))
    base = _hex(cor, (230, 228, 222))
    px = lado / 1024.0
    grao = rng.standard_normal((h, w)).astype(np.float32)
    a = acabamento
    if a == "fosca":
        tom = ruido(h, w, 3.0, rng) * 0.012 + grao * 0.006
    elif a == "acetinada":
        tom = ruido(h, w, 3.5, rng) * 0.018 + relevo(faixa(h, w, rng, 2 * px, 6 * px), 0.012) + grao * 0.004
    elif a == "grafiato":
        alt = ruido(h, w, 1.6, rng, aniso=0.08)            # riscos verticais
        rl = relevo(alt, 1.0, luz=(-1.0, -0.2))
        tom = rl / (np.percentile(np.abs(rl), 98) + 1e-6) * 0.07 + ruido(h, w, 3, rng) * 0.015
    elif a == "massa":
        alt = faixa(h, w, rng, 3 * px, 30 * px)
        tom = relevo(alt, 0.06) + ruido(h, w, 3, rng) * 0.02 + grao * 0.006
    elif a == "cimento":
        tom = ruido(h, w, 2.6, rng) * 0.07 + ruido(h, w, 1.5, rng) * 0.02 + grao * 0.012
        manchas = faixa(h, w, rng, 1, 3 * px)
        tom -= np.clip(manchas - 3.0, 0, 1) * 0.15
    elif a in ("linho", "veludo"):
        yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
        fios = max(4, int(lado / (5 * px) / 4) * 4)      # nº de fios inteiro = sem emenda
        if a == "linho":
            tram = np.sin(xx / w * 2 * np.pi * fios) * np.sin(yy / h * 2 * np.pi * fios)
            irreg = ruido(h, w, 1.0, rng, aniso=8) * 0.04 + ruido(h, w, 1.0, rng, aniso=0.12) * 0.04
            tom = tram * 0.05 + irreg + ruido(h, w, 3, rng) * 0.02
        else:
            fibra = ruido(h, w, 1.0, rng, aniso=0.3)
            tom = ruido(h, w, 3.2, rng) * 0.08 + fibra * 0.025 + grao * 0.015
    elif a == "couro":
        alt = faixa(h, w, rng, 4 * px, 14 * px)
        vincos = np.abs(alt)
        rl = relevo(vincos, 1.0)
        tom = rl / (np.percentile(np.abs(rl), 98) + 1e-6) * 0.13 + ruido(h, w, 3, rng) * 0.03 - (vincos < 0.25) * 0.06
    elif a in ("azulejo", "metro", "tijolinho", "ripado"):
        if a == "azulejo":
            nx = ny = 4
        elif a == "metro":
            nx, ny = 4, 8
        elif a == "tijolinho":
            nx, ny = 4, 12
        else:
            nx, ny = 6, 1
        yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
        lin = np.floor(yy / h * ny)
        desl = (lin % 2) * 0.5 if a in ("metro", "tijolinho") else 0
        u = (xx / w * nx + desl) % 1.0
        v = (yy / h * ny) % 1.0
        jpx = lado * (0.006 if a in ("azulejo", "metro") else 0.010 if a == "tijolinho" else 0.012)
        ju, jv = jpx / (w / nx), jpx / (h / ny)
        du = np.minimum(u, 1 - u) / ju
        dist = du if a == "ripado" else np.minimum(du, np.minimum(v, 1 - v) / jv)
        rejunte = (dist < 1).astype(np.float32)
        borda = np.clip(1.0 - (dist - 1) / 3.0, 0, 1) * (1 - rejunte)
        celula = (np.floor(xx / w * nx + desl) % nx) + lin * 31
        var = np.sin(celula * 12.9898) * 43758.5453
        var = (var - np.floor(var) - 0.5) * (0.05 if a != "tijolinho" else 0.10)
        tom = var + ruido(h, w, 3, rng) * (0.015 if a != "tijolinho" else 0.05) - borda * 0.05
        if a == "tijolinho":
            tom += relevo(faixa(h, w, rng, 2 * px, 8 * px), 0.04)
        if a == "ripado":
            tom += ruido(h, w, 1.2, rng, aniso=0.1) * 0.03
            rej = np.full(3, 0.35, np.float32)
        else:
            rej = np.full(3, 0.82 if sum(base) > 300 else 0.55, np.float32)
        img = _rgb(base, tom).astype(np.float32)
        rcor = np.array(base, np.float32) * (1 - rej) + 255 * rej * (0.92 if a != "ripado" else 0.0) \
            if a != "ripado" else np.array(base, np.float32) * 0.35
        img = img * (1 - rejunte[..., None]) + rcor[None, None, :] * rejunte[..., None]
        return _img(np.clip(img, 0, 255).astype(np.uint8)), ACABAMENTOS_SKP[a]["cm"]
    else:
        raise ErroGrafico("Acabamento desconhecido.")
    return _img(_rgb(base, tom)), ACABAMENTOS_SKP[a]["cm"]


# ======================================================================= mockups com a sua arte
MOCKUPS = {
    "poster": "Pôster na parede",
    "quadro": "Quadro com moldura",
    "cartoes": "Cartões de visita",
    "celular": "Tela de celular",
    "livro": "Capa de livro",
    "insta": "Post no feed",
}


def _sombra(mascara, raio, opac=0.45, desl=(0, 0)):
    from PIL import ImageChops, ImageFilter
    s = mascara.filter(ImageFilter.GaussianBlur(raio))
    if desl != (0, 0):
        s = ImageChops.offset(s, int(desl[0]), int(desl[1]))
    return s.point(lambda v: int(v * opac))


def _coeficientes(dst, src):
    """Coeficientes para Image.transform(PERSPECTIVE): leva os 4 cantos 'src' para 'dst'."""
    np = _np()
    m = []
    for (x, y), (u, v) in zip(dst, src):
        m.append([x, y, 1, 0, 0, 0, -u * x, -u * y])
        m.append([0, 0, 0, x, y, 1, -v * x, -v * y])
    a = np.array(m, np.float64)
    b = np.array([c for p in src for c in p], np.float64)
    return np.linalg.solve(a, b).tolist()


def _colar_quad(fundo, arte, quad):
    """Cola 'arte' em 'fundo' deformada para o quadrilátero 'quad' (4 cantos, sentido horário)."""
    from PIL import Image
    W, H = fundo.size
    w, h = arte.size
    coef = _coeficientes(quad, [(0, 0), (w, 0), (w, h), (0, h)])
    a = arte.convert("RGBA").transform((W, H), Image.PERSPECTIVE, coef, Image.BICUBIC)
    fundo.alpha_composite(a)
    from PIL import ImageDraw
    m = Image.new("L", (W, H), 0)
    ImageDraw.Draw(m).polygon(quad, fill=255)
    return m


def _encaixar(arte, w, h):
    """Corta a arte para preencher w×h (centralizada)."""
    from PIL import ImageOps
    return ImageOps.fit(arte.convert("RGBA"), (int(w), int(h)), centering=(0.5, 0.5))


def _parede(W, H, cor, rng):
    np = _np()
    tom = ruido(H, W, 3.0, rng) * 0.03 + rng.standard_normal((H, W)).astype(np.float32) * 0.012
    yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
    luz = 0.10 - (((xx - W * 0.35) / W) ** 2 + ((yy - H * 0.2) / H) ** 2) * 0.35  # luz de janela
    from PIL import Image
    return Image.fromarray(_rgb(cor, tom + luz)).convert("RGBA")


def _luz(img, quad_mask, forte=0.18):
    """Reflexo suave na diagonal, só dentro da área (deixa com cara de foto)."""
    from PIL import Image
    np = _np()
    W, H = img.size
    yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
    g = np.clip(1 - ((xx / W) + (yy / H)) * 0.9, 0, 1) * forte
    m = np.asarray(quad_mask, np.float32) / 255 * g
    camada = Image.fromarray(np.dstack([np.full((H, W, 3), 255, np.uint8), (m * 255).astype(np.uint8)]), "RGBA")
    img.alpha_composite(camada)


def mockup(tipo, arte_caminho, cor_fundo="", lado=2400, semente=3):
    from PIL import Image, ImageDraw, ImageFilter, ImageOps
    np = _np()
    if tipo not in MOCKUPS:
        raise ErroGrafico("Mockup desconhecido.")
    try:
        arte = ImageOps.exif_transpose(Image.open(arte_caminho)).convert("RGBA")
    except Exception as e:  # noqa: BLE001
        raise ErroGrafico("Não consegui abrir a sua imagem.") from e
    rng = np.random.default_rng(int(semente))
    W = int(max(800, min(5000, lado)))
    H = int(W * 0.75)
    ar = arte.width / max(1, arte.height)

    if tipo in ("poster", "quadro"):
        fundo = _parede(W, H, _hex(cor_fundo, (232, 228, 220)), rng)
        alt = H * 0.68
        larg = alt * min(max(ar, 0.5), 1.5)
        cx, cy = W / 2, H * 0.47
        x0, y0 = cx - larg / 2, cy - alt / 2
        caixa = [(x0, y0), (x0 + larg, y0), (x0 + larg, y0 + alt), (x0, y0 + alt)]
        m = Image.new("L", (W, H), 0)
        borda = W * 0.022 if tipo == "quadro" else 0
        ImageDraw.Draw(m).rectangle([x0 - borda, y0 - borda, x0 + larg + borda, y0 + alt + borda], fill=255)
        s = _sombra(m, W * 0.012, 0.55, (W * 0.006, W * 0.012))
        fundo.alpha_composite(Image.merge("RGBA", [Image.new("L", (W, H), 25)] * 3 + [s]))
        if tipo == "quadro":
            moldura = Image.new("RGBA", (W, H), (0, 0, 0, 0))
            d = ImageDraw.Draw(moldura)
            d.rectangle([x0 - borda, y0 - borda, x0 + larg + borda, y0 + alt + borda], fill=(28, 26, 24, 255))
            d.rectangle([x0 - borda * 0.15, y0 - borda * 0.15, x0 + larg + borda * 0.15, y0 + alt + borda * 0.15], fill=(246, 244, 240, 255))
            fundo.alpha_composite(moldura)
            pp = larg * 0.09
            interno = [(x0 + pp, y0 + pp), (x0 + larg - pp, y0 + pp), (x0 + larg - pp, y0 + alt - pp), (x0 + pp, y0 + alt - pp)]
            a = _encaixar(arte, larg - 2 * pp, alt - 2 * pp)
            qm = _colar_quad(fundo, a, interno)
            ins = Image.new("L", (W, H), 0)
            ImageDraw.Draw(ins).rectangle([interno[0], interno[2]], outline=255, width=max(2, int(W * 0.002)))
            fundo.alpha_composite(Image.merge("RGBA", [Image.new("L", (W, H), 0)] * 3 + [ins.filter(ImageFilter.GaussianBlur(W * 0.002)).point(lambda v: v // 3)]))
            _luz(fundo, qm, 0.10)
        else:
            a = _encaixar(arte, larg, alt)
            qm = _colar_quad(fundo, a, caixa)
            _luz(fundo, qm, 0.14)
        return fundo.convert("RGB")

    if tipo == "cartoes":
        fundo = _parede(W, H, _hex(cor_fundo, (60, 62, 66)), rng)
        cw = W * 0.40
        ch = cw / 1.75
        if ar < 1:
            cw, ch = ch * 1.15, cw * 1.15
        arte_c = _encaixar(arte, cw * 3, ch * 3)

        def cartao(cx, cy, ang, img):
            c, s = np.cos(np.deg2rad(ang)), np.sin(np.deg2rad(ang))
            pts = [(-cw / 2, -ch / 2), (cw / 2, -ch / 2), (cw / 2, ch / 2), (-cw / 2, ch / 2)]
            quad = [(cx + x * c - y * s, cy + x * s + y * c * 0.92) for x, y in pts]
            m = Image.new("L", (W, H), 0)
            ImageDraw.Draw(m).polygon(quad, fill=255)
            sh = _sombra(m, W * 0.008, 0.6, (W * 0.004, W * 0.010))
            fundo.alpha_composite(Image.merge("RGBA", [Image.new("L", (W, H), 5)] * 3 + [sh]))
            qm = _colar_quad(fundo, img, quad)
            _luz(fundo, qm, 0.12)
        verso = Image.new("RGBA", arte_c.size, (247, 245, 240, 255))
        if ar < 1:
            cartao(W * 0.40, H * 0.50, -12, verso)
            cartao(W * 0.58, H * 0.50, 7, arte_c)
        else:
            cartao(W * 0.40, H * 0.40, -12, verso)
            cartao(W * 0.57, H * 0.60, 7, arte_c)
        return fundo.convert("RGB")

    if tipo == "celular":
        fundo = _parede(W, H, _hex(cor_fundo, (226, 222, 236)), rng)
        ph = H * 0.86
        pw = ph / 2.06
        x0, y0 = W / 2 - pw / 2, H / 2 - ph / 2
        r = pw * 0.14
        m = Image.new("L", (W, H), 0)
        ImageDraw.Draw(m).rounded_rectangle([x0, y0, x0 + pw, y0 + ph], r, fill=255)
        fundo.alpha_composite(Image.merge("RGBA", [Image.new("L", (W, H), 10)] * 3 + [_sombra(m, W * 0.02, 0.45, (W * 0.01, W * 0.02))]))
        corpo = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        d = ImageDraw.Draw(corpo)
        d.rounded_rectangle([x0, y0, x0 + pw, y0 + ph], r, fill=(22, 22, 24, 255))
        d.rounded_rectangle([x0 + 2, y0 + 2, x0 + pw - 2, y0 + ph - 2], r, outline=(90, 90, 96, 255), width=max(2, int(W * 0.002)))
        fundo.alpha_composite(corpo)
        b = pw * 0.045
        tela = (x0 + b, y0 + b, x0 + pw - b, y0 + ph - b)
        a = _encaixar(arte, tela[2] - tela[0], tela[3] - tela[1])
        mt = Image.new("L", a.size, 0)
        ImageDraw.Draw(mt).rounded_rectangle([0, 0, a.width - 1, a.height - 1], r - b, fill=255)
        a.putalpha(Image.fromarray(np.minimum(np.asarray(a.getchannel("A")), np.asarray(mt))))
        fundo.alpha_composite(a, (int(tela[0]), int(tela[1])))
        ilha = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        iw, ih = pw * 0.30, pw * 0.085
        ImageDraw.Draw(ilha).rounded_rectangle([W / 2 - iw / 2, tela[1] + b * 0.9, W / 2 + iw / 2, tela[1] + b * 0.9 + ih], ih / 2, fill=(8, 8, 8, 255))
        fundo.alpha_composite(ilha)
        mq = Image.new("L", (W, H), 0)
        ImageDraw.Draw(mq).rounded_rectangle(tela, r - b, fill=255)
        _luz(fundo, mq, 0.10)
        return fundo.convert("RGB")

    if tipo == "livro":
        fundo = _parede(W, H, _hex(cor_fundo, (214, 206, 196)), rng)
        bh = H * 0.78
        bw = bh * 0.68
        cx, cy = W * 0.53, H * 0.5
        esp = bw * 0.10
        p = bw * 0.05                                       # perspectiva
        capa = [(cx - bw / 2, cy - bh / 2), (cx + bw / 2, cy - bh / 2 + p), (cx + bw / 2, cy + bh / 2 - p * 0.4), (cx - bw / 2, cy + bh / 2)]
        lombada = [(cx - bw / 2 - esp, cy - bh / 2 + p * 0.6), capa[0], capa[3], (cx - bw / 2 - esp, cy + bh / 2 - p * 0.2)]
        m = Image.new("L", (W, H), 0)
        ImageDraw.Draw(m).polygon(lombada + capa[1:3], fill=255)
        fundo.alpha_composite(Image.merge("RGBA", [Image.new("L", (W, H), 10)] * 3 + [_sombra(m, W * 0.015, 0.55, (W * 0.015, W * 0.015))]))
        a = _encaixar(arte, bw * 2, bh * 2)
        qm = _colar_quad(fundo, a, capa)
        tira = a.crop((0, 0, max(2, int(a.width * 0.06)), a.height)).resize((int(esp * 2), a.height))
        tira = Image.blend(tira.convert("RGB"), Image.new("RGB", tira.size, (0, 0, 0)), 0.35).convert("RGBA")
        _colar_quad(fundo, tira, lombada)
        dobra = Image.new("L", (W, H), 0)
        x = capa[0][0] + bw * 0.035
        ImageDraw.Draw(dobra).line([(x, capa[0][1] + 4), (x, capa[3][1] - 4)], fill=110, width=max(2, int(W * 0.003)))
        fundo.alpha_composite(Image.merge("RGBA", [Image.new("L", (W, H), 0)] * 3 + [dobra.filter(ImageFilter.GaussianBlur(W * 0.002))]))
        _luz(fundo, qm, 0.16)
        return fundo.convert("RGB")

    if tipo == "insta":
        fundo = Image.new("RGBA", (W, H), _hex(cor_fundo, (238, 236, 241)) + (255,))
        cw = H * 0.88 / 1.42
        topo, pe = cw * 0.15, cw * 0.27
        ch = topo + cw + pe
        x0, y0 = W / 2 - cw / 2, (H - ch) / 2
        m = Image.new("L", (W, H), 0)
        ImageDraw.Draw(m).rounded_rectangle([x0, y0, x0 + cw, y0 + ch], cw * 0.03, fill=255)
        fundo.alpha_composite(Image.merge("RGBA", [Image.new("L", (W, H), 30)] * 3 + [_sombra(m, W * 0.015, 0.25, (0, W * 0.01))]))
        c = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        d = ImageDraw.Draw(c)
        d.rounded_rectangle([x0, y0, x0 + cw, y0 + ch], cw * 0.03, fill=(255, 255, 255, 255))
        rr = topo * 0.28
        d.ellipse([x0 + topo * 0.35, y0 + topo / 2 - rr, x0 + topo * 0.35 + 2 * rr, y0 + topo / 2 + rr], fill=(210, 210, 215, 255))
        d.rounded_rectangle([x0 + topo * 0.35 + 2.6 * rr, y0 + topo / 2 - rr * 0.35, x0 + cw * 0.5, y0 + topo / 2 + rr * 0.35], rr * 0.3, fill=(225, 225, 230, 255))
        yb = y0 + topo + cw + pe * 0.2
        for i in range(3):
            xi = x0 + topo * 0.35 + i * rr * 2.8
            d.ellipse([xi, yb, xi + rr * 1.6, yb + rr * 1.6], outline=(40, 40, 45, 255), width=max(2, int(W * 0.002)))
        d.rounded_rectangle([x0 + topo * 0.35, yb + rr * 2.4, x0 + cw * 0.75, yb + rr * 2.9], rr * 0.2, fill=(225, 225, 230, 255))
        d.rounded_rectangle([x0 + topo * 0.35, yb + rr * 3.3, x0 + cw * 0.55, yb + rr * 3.8], rr * 0.2, fill=(235, 235, 238, 255))
        fundo.alpha_composite(c)
        fundo.alpha_composite(_encaixar(arte, cw, cw), (int(x0), int(y0 + topo)))
        return fundo.convert("RGB")
    raise ErroGrafico("Mockup desconhecido.")


# ======================================================================= utilidades de saída
def previa(img, lado=640):
    from PIL import Image
    im = img.copy()
    im.thumbnail((lado, lado), Image.LANCZOS)
    b = io.BytesIO()
    if im.mode == "RGBA":
        im.save(b, "PNG")
        return "data:image/png;base64," + base64.b64encode(b.getvalue()).decode()
    im.convert("RGB").save(b, "JPEG", quality=88)
    return "data:image/jpeg;base64," + base64.b64encode(b.getvalue()).decode()


def salvar(img, pasta, nome, formato="png"):
    os.makedirs(pasta, exist_ok=True)
    nome = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", nome).strip(". ") or "imagem"
    ext = "png" if (formato == "png" or img.mode == "RGBA") else "jpg"
    base = os.path.join(pasta, f"{nome}.{ext}")
    i = 2
    while os.path.exists(base):
        base = os.path.join(pasta, f"{nome} ({i}).{ext}")
        i += 1
    if ext == "png":
        img.save(base, "PNG", optimize=False, compress_level=6)
    else:
        img.convert("RGB").save(base, "JPEG", quality=94, subsampling=0)
    return base


# ======================================================================= galerias grátis (abrem no site)
GALERIAS = {
    "unblast": {"nome": "Unblast", "api": "https://unblast.com/wp-json/wp/v2/posts"},
    "mockupsdesign": {"nome": "Mockups Design", "api": "https://mockups-design.com/wp-json/wp/v2/posts"},
    # os outros não têm categorias iguais: a categoria vira busca (em inglês). "so_mockup": o site tem
    # outras coisas além de mockups, então a busca sempre leva "mockup".
    "mockupden": {"nome": "Mockup Den", "api": "https://mockupden.com/wp-json/wp/v2/posts"},
    "psfiles": {"nome": "PSFiles", "api": "https://psfiles.com/wp-json/wp/v2/posts", "so_mockup": True},
    "freemockupzone": {"nome": "Free Mockup Zone", "api": "https://freemockupzone.com/wp-json/wp/v2/posts"},
    "graphicburger": {"nome": "GraphicBurger", "api": "https://graphicburger.com/wp-json/wp/v2/posts", "so_mockup": True},
    "freebiesbug": {"nome": "Freebiesbug", "api": "https://freebiesbug.com/wp-json/wp/v2/posts", "so_mockup": True},
}
BUSCA_CAT = {"cartao": "business card", "poster": "poster", "livro": "book", "celular": "iphone", "roupa": "t-shirt",
             "embalagem": "packaging", "placa": "billboard", "caneca": "mug", "sacola": "bag", "papelaria": "stationery",
             "flyer": "flyer", "notebook": "laptop"}
CAT_MOCKUP = {   # categoria do app -> (id no Unblast, id no Mockups Design)
    "": (24, None), "cartao": (31, 3), "poster": (26, 532), "livro": (95, 235), "celular": (117, 550),
    "roupa": (27, 588), "embalagem": (35, 212), "placa": (75, 7), "caneca": (52, 541), "sacola": (76, 545),
    "papelaria": (29, 4), "flyer": (132, 5), "notebook": (126, None),
}
CAT_TEX_ONLINE = {"": 33, "abstratas": 169, "madeira": 765, "vintage": 221}


def galeria(site, tipo="mockup", categoria="", busca="", pagina=1):
    """Lista do Unblast / Mockups Design (WordPress). O download é feito no site (botão do site)."""
    if site not in GALERIAS:
        raise ErroGrafico("Site desconhecido.")
    q = {"per_page": 24, "page": max(1, int(pagina)), "_embed": "wp:featuredmedia"}
    if tipo == "textura":
        if site != "unblast":
            raise ErroGrafico("Texturas só no Unblast.")
        q["categories"] = CAT_TEX_ONLINE.get(categoria, 33)
    elif site in ("unblast", "mockupsdesign"):
        ids = CAT_MOCKUP.get(categoria, CAT_MOCKUP[""])
        cid = ids[0] if site == "unblast" else ids[1]
        if cid:
            q["categories"] = cid
        elif site == "mockupsdesign" and categoria:
            q["search"] = {"notebook": "laptop"}.get(categoria, categoria)
    else:
        termos = [BUSCA_CAT.get(categoria, "")]
        if GALERIAS[site].get("so_mockup"):
            termos.append("mockup")
        if any(termos):
            q["search"] = " ".join(t for t in termos if t)
    if busca:
        q["search"] = (q.get("search", "") + " " + busca).strip()
    url = GALERIAS[site]["api"] + "?" + urllib.parse.urlencode(q)
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:  # noqa: S310 (endereços fixos)
            total = int(r.headers.get("X-WP-Total") or 0)
            dados = json.loads(r.read())
    except urllib.error.HTTPError as e:
        if e.code == 400:                                  # página além do fim
            return {"total": 0, "itens": []}
        raise ErroGrafico(f"O {GALERIAS[site]['nome']} não respondeu ({e.code}).") from e
    except Exception as e:  # noqa: BLE001
        raise ErroGrafico(f"Sem internet para falar com o {GALERIAS[site]['nome']}.") from e
    itens = []
    import html
    for p in dados:
        fm = ((p.get("_embedded") or {}).get("wp:featuredmedia") or [{}])[0] or {}
        tam = (fm.get("media_details") or {}).get("sizes") or {}
        mini = next((tam[k]["source_url"] for k in ("uncode_woocommerce_nav_thumbnail_crop", "medium_large", "medium", "large", "full")
                     if k in tam), fm.get("source_url", ""))
        titulo = html.unescape(re.sub(r"<[^>]+>", "", (p.get("title") or {}).get("rendered", ""))).strip()
        itens.append({"id": p.get("id"), "nome": titulo, "miniatura": mini, "pagina": p.get("link", "")})
    return {"total": total, "itens": itens}



# ======================================================================= Textureholic (baixa aqui mesmo)
# Licença do site: grátis para uso pessoal e comercial, sem crédito. Proibido revender ou redistribuir os
# arquivos originais. O app só baixa do próprio site, a pedido da pessoa, para o PC dela.
_TH = {"quando": 0, "itens": []}
TH_CORES = {"neutral": "Neutras", "amber": "Amarelas e terrosas", "red": "Vermelhas", "blue": "Azuis", "green": "Verdes"}


def textureholic():
    """Lista de texturas do Textureholic (miniatura, cor, claridade, tamanho e o link do arquivo original)."""
    import time
    if _TH["itens"] and time.time() - _TH["quando"] < 6 * 3600:
        return _TH["itens"]
    req = urllib.request.Request("https://textureholic.com/", headers={"User-Agent": UA})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:  # noqa: S310 (endereço fixo)
            h = r.read(5 * 1024 * 1024).decode("utf-8", "replace")
    except Exception as e:  # noqa: BLE001
        raise ErroGrafico("Sem internet para falar com o Textureholic.") from e
    itens = []
    for m in re.finditer(r'<a class="tile"([^>]*)>\s*<img[^>]*src="([^"]+)"', h):
        at = dict(re.findall(r'data-([a-z]+)="([^"]*)"', m.group(1)))
        orig = at.get("original", "")
        if not re.fullmatch(r"originals/[0-9a-f]{64}\.(png|jpe?g|webp)", orig):
            continue
        mini = urllib.parse.urljoin("https://textureholic.com/", m.group(2))
        try:
            luz = float(at.get("light") or 0.5)
        except ValueError:
            luz = 0.5
        itens.append({"id": orig.split("/")[1].split(".")[0][:16], "original": "https://files.textureholic.com/" + orig,
                      "mini": mini, "grande": mini.replace("-480.webp", "-960.webp"),
                      "largura": int(at.get("width") or 0), "altura": int(at.get("height") or 0),
                      "bytes": int(at.get("bytes") or 0), "formato": at.get("format") or "",
                      "cor": at.get("family") or "neutral", "luz": luz, "pos": int(at.get("position") or 0)})
    if not itens:
        raise ErroGrafico("O Textureholic mudou o site: não consegui ler a lista. Abra o site pelo botão.")
    _TH.update(quando=time.time(), itens=itens)
    return itens


def textureholic_baixar(url, pasta, nome=""):
    """Baixa o arquivo original (só de files.textureholic.com) para a pasta."""
    if not re.fullmatch(r"https://files\.textureholic\.com/originals/[0-9a-f]{64}\.(png|jpe?g|webp)", str(url or "")):
        raise ErroGrafico("Endereço inválido.")
    ext = url.rsplit(".", 1)[1].replace("jpeg", "jpg")
    os.makedirs(pasta, exist_ok=True)
    base = re.sub(r'[<>:"/\\|?*]', "_", nome or "textureholic " + url.rsplit("/", 1)[1][:8]).strip() or "textureholic"
    destino, i = os.path.join(pasta, f"{base}.{ext}"), 2
    while os.path.exists(destino):
        destino, i = os.path.join(pasta, f"{base} ({i}).{ext}"), i + 1
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    temp = destino + ".parcial"
    try:
        with urllib.request.urlopen(req, timeout=60) as r, open(temp, "wb") as f:  # noqa: S310
            total = 0
            while True:
                b = r.read(1 << 18)
                if not b:
                    break
                total += len(b)
                if total > 300 * 1024 * 1024:
                    raise ErroGrafico("Arquivo grande demais.")
                f.write(b)
        with open(temp, "rb") as f:
            cab = f.read(8)
        if not (cab.startswith(b"\x89PNG") or cab.startswith(b"\xff\xd8") or cab[:4] == b"RIFF"):
            raise ErroGrafico("O site não mandou uma imagem.")
        os.replace(temp, destino)
    except ErroGrafico:
        raise
    except Exception as e:  # noqa: BLE001
        raise ErroGrafico(f"Não consegui baixar: {str(e)[:120]}") from e
    finally:
        if os.path.exists(temp):
            os.remove(temp)
    return destino


# ======================================================================= buscar texturas em vários sites
# Só sites que deixam usar de graça e baixar assim: Texture Ninja (CC0), ambientCG (CC0) e Poly Haven (CC0).
# Lost and Taken e rawpixel bloqueiam o acesso automático: ficam só com o botão que abre o site.
TN_CAT = {"blood": 11, "brick": 1, "concrete": 3, "cracks": 6, "decorative": 21, "dirt": 5, "doors": 7, "fabric": 8,
          "fingerprints": 12, "graffiti": 14, "grates": 32, "ground": 10, "leaves": 4, "metal": 41, "paint": 22,
          "plaster": 45, "rock": 13, "rust": 35, "signs": 15, "stone": 17, "wood": 2, "bark": 23, "grass": 39,
          "glass": 60, "roof": 51, "planks": 38}
TN_IMG = "https://d1wumrtbuo797i.cloudfront.net/"


def _json_url(url, tempo=30):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=tempo) as r:  # noqa: S310 (endereços fixos)
        return json.loads(r.read(20 * 1024 * 1024))


def _texture_ninja(termo_en, pagina, por):
    base = "https://texture.ninja/api/textures"
    if not termo_en:
        lista = _json_url(base + "/latest")
    else:
        lista = []
        palavras = [termo_en] + (termo_en.split() if " " in termo_en else [])
        for w in palavras:
            q = {"category_id": TN_CAT[w]} if w in TN_CAT else {"tag": w}
            try:
                lista = _json_url(base + "?" + urllib.parse.urlencode(q))
            except Exception:  # noqa: BLE001
                lista = []
            if lista:
                break
    total = len(lista)
    fatia = lista[(pagina - 1) * por: pagina * por]
    itens = []
    for t in fatia:
        k = str(t.get("key") or "")
        if not re.fullmatch(r"[A-Za-z0-9_\-.]+\.(jpe?g|png)", k):
            continue
        tags = ", ".join(x.get("tag", "") for x in (t.get("tags") or [])[:3])
        itens.append({"site": "textureninja", "id": k, "nome": re.sub(r"\.\w+$", "", k).replace("_", " ").replace("-", " "),
                      "info": tags, "miniatura": TN_IMG + "thumb-" + k, "grande": TN_IMG + "thumb-large-" + k,
                      "pagina": "https://texture.ninja/?texture=" + urllib.parse.quote(k), "baixa": True})
    return total, itens


SITES_NET = {"textureninja": "Texture Ninja", "ambientcg": "ambientCG", "polyhaven": "Poly Haven"}


def texturas_net(busca="", site="todos", pagina=1):
    """Uma busca em vários sites. Devolve {total, itens, avisos} (cada item diz o site)."""
    import design
    from concurrent.futures import ThreadPoolExecutor
    pagina = max(1, int(pagina or 1))
    sites = list(SITES_NET) if site == "todos" else [site]
    if any(x not in SITES_NET for x in sites):
        raise ErroGrafico("Site desconhecido.")
    por = 24 if len(sites) == 1 else 12
    en = design._en(busca)

    def um(x):
        try:
            if x == "textureninja":
                return _texture_ninja(en, pagina, por)
            r = design.texturas(x, busca, "", pagina)
            itens = r["itens"][:por]
            for it in itens:
                it.update({"info": it.get("max") and f"até {it['max']}", "baixa": True})
            return r["total"], itens
        except Exception as e:  # noqa: BLE001
            return e, []
    with ThreadPoolExecutor(max_workers=len(sites)) as ex:
        res = dict(zip(sites, ex.map(um, sites)))
    total, partes, avisos = 0, [], []
    for x in sites:
        t, itens = res[x]
        if isinstance(t, Exception):
            avisos.append(f"O {SITES_NET[x]} não respondeu agora.")
            continue
        total += t
        partes.append(itens)
    itens, i = [], 0
    while any(i < len(p) for p in partes):          # um de cada site, alternando
        itens += [p[i] for p in partes if i < len(p)]
        i += 1
    return {"total": total, "itens": itens, "avisos": avisos}


def tn_baixar(chave, pasta):
    if not re.fullmatch(r"[A-Za-z0-9_\-.]+\.(jpe?g|png)", str(chave or "")):
        raise ErroGrafico("Textura inválida.")
    os.makedirs(pasta, exist_ok=True)
    base, ext = os.path.splitext(chave)
    destino, i = os.path.join(pasta, chave), 2
    while os.path.exists(destino):
        destino, i = os.path.join(pasta, f"{base} ({i}){ext}"), i + 1
    req = urllib.request.Request(TN_IMG + urllib.parse.quote(chave), headers={"User-Agent": UA})
    temp = destino + ".parcial"
    try:
        with urllib.request.urlopen(req, timeout=90) as r, open(temp, "wb") as f:  # noqa: S310
            while True:
                b = r.read(1 << 18)
                if not b:
                    break
                f.write(b)
        with open(temp, "rb") as f:
            cab = f.read(4)
        if not (cab.startswith(b"\xff\xd8") or cab.startswith(b"\x89PNG")):
            raise ErroGrafico("O site não mandou uma imagem.")
        os.replace(temp, destino)
    finally:
        if os.path.exists(temp):
            os.remove(temp)
    return destino


# ======================================================================= material do SketchUp (.skm)
def _xml(t):
    return (str(t).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            .replace('"', "&quot;").replace("'", "&apos;"))


def salvar_skm(imagem, destino, nome, largura_cm, altura_cm=None):
    """Grava um material do SketchUp (.skm): um .zip com document.xml (cor, textura e tamanho real
    em polegadas), documentProperties.xml, references.xml, miniatura e a imagem em ref/.
    'imagem' pode ser uma imagem PIL ou o caminho de um arquivo. Devolve o caminho do .skm."""
    import zipfile
    from datetime import datetime, timezone
    from PIL import Image
    if isinstance(imagem, str):
        with open(imagem, "rb") as f:
            dados = f.read()
        ext = os.path.splitext(imagem)[1].lower().lstrip(".") or "jpg"
        img = Image.open(io.BytesIO(dados))
        img.load()
    else:
        img = imagem
        b = io.BytesIO()
        img.convert("RGB").save(b, "JPEG", quality=93)
        dados, ext = b.getvalue(), "jpg"
    if ext == "jpeg":
        ext = "jpg"
    r, g, bl = img.convert("RGB").resize((1, 1), Image.LANCZOS).getpixel((0, 0))
    media = (bl << 16) | (g << 8) | r                 # o SketchUp guarda a cor média como BGR
    slug = re.sub(r"[^a-z0-9]+", "_", nome.lower()).strip("_") or "material"
    arq = f"{slug}.{ext}"
    interno = f"{slug}_1.{ext}"
    xs = max(0.5, float(largura_cm) / 2.54)          # polegadas
    ys = max(0.5, float(altura_cm or largura_cm) / 2.54)
    agora = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    doc = (
        '<?xml version="1.0" encoding="UTF-8" standalone="no" ?>\n'
        '<materialDocument xmlns="http://sketchup.google.com/schemas/sketchup/1.0/material"'
        ' xmlns:mat="http://sketchup.google.com/schemas/sketchup/1.0/material"'
        ' xmlns:r="http://sketchup.google.com/schemas/1.0/references"'
        ' xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"'
        ' xsi:schemaLocation="http://sketchup.google.com/schemas/sketchup/1.0/material'
        ' http://sketchup.google.com/schemas/sketchup/1.0/material.xsd">\n'
        f'  <mat:material name="{_xml(nome)}" type="1" workflow="0" colorRed="{r}" colorGreen="{g}"'
        f' colorBlue="{bl}" colorizeType="0" trans="0" useTrans="0" hasTexture="1">\n'
        f'    <mat:texture textureFilename="{_xml(arq)}" xScale="{xs:.6f}" yScale="{ys:.6f}" avgColor="{media}">\n'
        '      <mat:images>\n'
        f'        <mat:image id="1" path="{_xml(interno)}" file_name="{_xml(arq)}" />\n'
        '      </mat:images>\n'
        '    </mat:texture>\n'
        '  </mat:material>\n'
        '</materialDocument>\n')
    props = (
        '<?xml version="1.0" encoding="UTF-8" standalone="no" ?>\n'
        '<documentProperties xmlns="http://sketchup.google.com/schemas/1.0/documentproperties"'
        ' xmlns:dp="http://sketchup.google.com/schemas/1.0/documentproperties"'
        ' xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"'
        ' xsi:schemaLocation="http://sketchup.google.com/schemas/1.0/documentproperties'
        ' http://sketchup.google.com/schemas/1.0/documentproperties.xsd">\n'
        f'  <dp:title>{_xml(nome)}</dp:title>\n'
        '  <dp:description></dp:description>\n  <dp:creator></dp:creator>\n  <dp:keywords></dp:keywords>\n'
        '  <dp:lastModifiedBy></dp:lastModifiedBy>\n  <dp:revision>0</dp:revision>\n'
        f'  <dp:created>{agora}</dp:created>\n  <dp:modified>{agora}</dp:modified>\n'
        '  <dp:thumbnail>doc_thumbnail.png</dp:thumbnail>\n'
        '  <dp:generator dp:name="Material" dp:version="1" />\n'
        '</documentProperties>\n')
    refs = (
        '<?xml version="1.0" encoding="UTF-8" standalone="no" ?>\n'
        '<references xmlns="http://sketchup.google.com/schemas/1.0/references"'
        ' xmlns:r="http://sketchup.google.com/schemas/1.0/references"'
        ' xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"'
        ' xsi:schemaLocation="http://sketchup.google.com/schemas/1.0/references'
        ' http://sketchup.google.com/schemas/1.0/references.xsd" />\n')
    mini = img.convert("RGB").copy()
    mini.thumbnail((128, 128), Image.LANCZOS)
    tela = Image.new("RGBA", (128, 128), (0, 0, 0, 0))
    tela.paste(mini.convert("RGBA"), ((128 - mini.width) // 2, (128 - mini.height) // 2))
    bm = io.BytesIO()
    tela.save(bm, "PNG")
    os.makedirs(os.path.dirname(destino) or ".", exist_ok=True)
    tmp = destino + ".part"
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("document.xml", doc)
        z.writestr("documentProperties.xml", props)
        z.writestr("references.xml", refs)
        z.writestr("doc_thumbnail.png", bm.getvalue())
        z.writestr(f"ref/{interno}", dados, compress_type=zipfile.ZIP_STORED)
    os.replace(tmp, destino)
    return destino
