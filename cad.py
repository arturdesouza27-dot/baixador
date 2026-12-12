"""CAD: blocos grátis (DXF/DWG) e imagem -> DXF.

Os blocos são desenhados aqui mesmo (planta baixa, medidas reais em centímetros) e salvos como
BLOCO dentro de um DXF, que o AutoCAD, o SketchUp, o LibreCAD e o Revit abrem. Se o ODA File
Converter (grátis) estiver instalado, também sai em DWG.
"""
import math
import os
import re

UNIDADES = {"cm": (1.0, 5), "m": (0.01, 6), "mm": (10.0, 4)}     # fator a partir de cm, código $INSUNITS


class ErroCAD(Exception):
    pass


# =========================================================================== desenho simples
class D:
    """Lista de traços em cm. Serve para o DXF e para a prévia em SVG."""

    def __init__(self):
        self.itens = []

    def linha(self, *pts):
        self.itens.append(("poli", [tuple(p) for p in pts], False))
        return self

    def poli(self, pts):
        self.itens.append(("poli", [tuple(p) for p in pts], True))
        return self

    def ret(self, x, y, w, h, r=0):
        if r <= 0:
            return self.poli([(x, y), (x + w, y), (x + w, y + h), (x, y + h)])
        r = min(r, w / 2, h / 2)
        pts = []
        for cx, cy, a0 in ((x + w - r, y + r, -90), (x + w - r, y + h - r, 0), (x + r, y + h - r, 90), (x + r, y + r, 180)):
            for k in range(7):
                a = math.radians(a0 + k * 15)
                pts.append((cx + r * math.cos(a), cy + r * math.sin(a)))
        return self.poli(pts)

    def circ(self, cx, cy, r):
        self.itens.append(("circ", (cx, cy), r))
        return self

    def arco(self, cx, cy, r, a0, a1):
        self.itens.append(("arco", (cx, cy), r, a0, a1))
        return self

    def elipse(self, cx, cy, rx, ry, n=36):
        return self.poli([(cx + rx * math.cos(2 * math.pi * k / n), cy + ry * math.sin(2 * math.pi * k / n)) for k in range(n)])

    def caixa(self):
        xs, ys = [], []
        for it in self.itens:
            if it[0] == "poli":
                xs += [p[0] for p in it[1]]
                ys += [p[1] for p in it[1]]
            else:
                (cx, cy), r = it[1], it[2]
                xs += [cx - r, cx + r]
                ys += [cy - r, cy + r]
        return (min(xs), min(ys), max(xs), max(ys)) if xs else (0, 0, 1, 1)


# =========================================================================== os blocos (cm, planta)
def _porta(larg, dupla=False):
    d, e = D(), 4                                              # e = espessura da folha
    if dupla:
        m = larg / 2
        d.ret(0, 0, e, m).ret(larg - e, 0, e, m)
        d.arco(0, 0, m, 0, 90).arco(larg, 0, m, 90, 180)
    else:
        d.ret(0, 0, e, larg)
        d.arco(0, 0, larg, 0, 90)
    d.linha((0, 0), (larg, 0))
    return d


def _porta_correr(larg):
    d = D()
    d.ret(0, -3, larg * 0.55, 3).ret(larg * 0.45, 0, larg * 0.55, 3)
    d.linha((0, -8), (0, 8)).linha((larg, -8), (larg, 8))
    return d


def _janela(larg, parede=15):
    d = D()
    d.linha((0, 0), (larg, 0)).linha((0, parede), (larg, parede))
    d.linha((0, 0), (0, parede)).linha((larg, 0), (larg, parede))
    d.linha((0, parede / 2 - 1), (larg, parede / 2 - 1)).linha((0, parede / 2 + 1), (larg, parede / 2 + 1))
    return d


def _cama(larg, comp=190):
    d = D()
    d.ret(0, 0, larg, comp)
    d.ret(2, comp - 8, larg - 4, 6, 2)                         # cabeceira
    n = 1 if larg < 110 else 2
    tp = (larg - 6 - 4 * (n - 1)) / n
    for i in range(n):
        d.ret(3 + i * (tp + 4), comp - 38, tp, 26, 6)          # travesseiros
    d.linha((0, comp * 0.62), (larg, comp * 0.66))             # dobra do lençol
    return d


def _sofa(lugares, prof=90):
    larg = 20 * 2 + 65 * lugares
    d = D()
    d.ret(0, 0, larg, prof, 4)
    d.ret(0, 0, 20, prof - 2, 4).ret(larg - 20, 0, 20, prof - 2, 4)   # braços
    d.ret(20, prof - 22, larg - 40, 20, 3)                    # encosto
    for i in range(lugares):
        d.ret(20 + i * 65 + 1, 2, 63, prof - 26, 4)           # assentos
    return d


def _sofa_l():
    d = _sofa(3)
    d.ret(-90, -110, 90, 200, 4).ret(-90, -110, 90, 20, 3)
    d.ret(-88, -88, 66, 170, 4)
    return d


def _poltrona():
    d = D()
    d.ret(0, 0, 80, 85, 6).ret(0, 0, 15, 83, 5).ret(65, 0, 15, 83, 5).ret(15, 63, 50, 20, 4).ret(16, 3, 48, 58, 5)
    return d


def _cadeira(d, x, y, ang):
    """Cadeira 45x45 cujo encosto fica para o lado de fora da mesa."""
    pts = [(-22, -20), (22, -20), (22, 22), (-22, 22)]
    enc = [(-22, 22), (22, 22), (22, 27), (-22, 27)]
    c, s = math.cos(math.radians(ang)), math.sin(math.radians(ang))

    def g(p):
        return (x + p[0] * c - p[1] * s, y + p[0] * s + p[1] * c)
    d.poli([g(p) for p in pts]).poli([g(p) for p in enc])


def _mesa_ret(lugares):
    lados = lugares // 2
    w, h = 70 * lados, 90
    d = D().ret(0, 0, w, h)
    for i in range(lados):
        cx = 35 + i * 70
        _cadeira(d, cx, -18, 180)
        _cadeira(d, cx, h + 18, 0)
    return d


def _mesa_redonda(lugares, diam=110):
    d = D().circ(0, 0, diam / 2)
    for i in range(lugares):
        a = 360 * i / lugares + 90
        r = diam / 2 + 18
        _cadeira(d, r * math.cos(math.radians(a)), r * math.sin(math.radians(a)), a - 90)
    return d


def _vaso():
    d = D()
    d.ret(0, 50, 40, 18, 3)                                    # caixa acoplada
    d.elipse(20, 26, 18, 25)
    d.elipse(20, 25, 12, 17)
    return d


def _lavatorio():
    d = D().ret(0, 0, 60, 45, 4).elipse(30, 20, 20, 14).circ(30, 38, 2)
    return d


def _box(lado=90):
    d = D().ret(0, 0, lado, lado)
    d.circ(lado / 2, lado / 2, 4).linha((0, 0), (lado, lado)).linha((lado, 0), (0, lado))
    return d


def _banheira():
    return D().ret(0, 0, 170, 75, 6).ret(8, 8, 154, 59, 25).circ(25, 37.5, 3)


def _fogao():
    d = D().ret(0, 0, 60, 60)
    for x, y, r in ((17, 17, 9), (43, 17, 7), (17, 43, 7), (43, 43, 9)):
        d.circ(x, y, r).circ(x, y, r * 0.45)
    return d


def _geladeira():
    return D().ret(0, 0, 70, 70).linha((0, 8), (70, 8)).ret(5, 2, 60, 3)


def _pia_cozinha():
    return D().ret(0, 0, 120, 60).ret(10, 8, 50, 42, 4).circ(35, 29, 2.5).ret(68, 8, 45, 42, 2).circ(35, 54, 2)


def _carro():
    d = D()
    d.ret(0, 0, 180, 450, 30)
    d.ret(15, 95, 150, 60, 14)                                 # para-brisa
    d.ret(18, 300, 144, 45, 12)                                # vidro de trás
    d.ret(12, 160, 156, 135, 8)                                # teto
    d.ret(-8, 120, 10, 18, 3).ret(178, 120, 10, 18, 3)         # retrovisores
    return d


def _arvore(diam=400, n=11):
    d = D()
    r = diam / 2
    pts = []
    for k in range(n * 6):
        a = 2 * math.pi * k / (n * 6)
        onda = 0.86 + 0.14 * abs(math.sin(n * a / 2))
        pts.append((r * onda * math.cos(a), r * onda * math.sin(a)))
    d.poli(pts).circ(0, 0, r * 0.08)
    for k in range(6):
        a = 2 * math.pi * k / 6 + 0.3
        d.linha((0, 0), (r * 0.55 * math.cos(a), r * 0.55 * math.sin(a)))
    return d


def _pessoa_planta():
    return D().elipse(0, 0, 25, 13).circ(0, 0, 10)


def _pessoa_vista():
    """Pessoa de pé, vista de frente (175 cm)."""
    d = D()
    d.circ(0, 162, 12)
    d.poli([(-6, 148), (6, 148), (22, 140), (25, 90), (18, 90), (15, 130), (14, 85), (12, 0), (2, 0), (0, 80),
            (-2, 0), (-12, 0), (-14, 85), (-15, 130), (-18, 90), (-25, 90), (-22, 140)])
    return d


def _mesa_trabalho():
    d = D().ret(0, 0, 140, 70)
    d.ret(40, 48, 60, 3).ret(55, 10, 40, 15, 1)               # monitor e teclado
    _cadeira(d, 70, -22, 180)
    return d


def _vaso_planta():
    d = D().circ(0, 0, 22).circ(0, 0, 18)
    for k in range(7):
        a = 2 * math.pi * k / 7
        d.elipse(14 * math.cos(a), 14 * math.sin(a), 9, 9, 16)
    return d


def _norte():
    d = D().circ(0, 0, 50)
    d.poli([(0, 60), (14, -30), (0, -15), (-14, -30)])
    d.linha((-6, 75), (-6, 95), (6, 75), (6, 95))             # letra N
    return d


def _escada(degraus=16, larg=100, piso=28):
    d = D().ret(0, 0, larg, degraus * piso)
    for i in range(1, degraus):
        d.linha((0, i * piso), (larg, i * piso))
    d.linha((larg / 2, piso / 2), (larg / 2, (degraus - 0.5) * piso))
    d.linha((larg / 2 - 10, (degraus - 1.2) * piso), (larg / 2, (degraus - 0.5) * piso), (larg / 2 + 10, (degraus - 1.2) * piso))
    return d


BLOCOS = [
    # id, nome, categoria, função
    ("porta_70", "Porta 70 cm", "Portas e janelas", lambda: _porta(70)),
    ("porta_80", "Porta 80 cm", "Portas e janelas", lambda: _porta(80)),
    ("porta_90", "Porta 90 cm", "Portas e janelas", lambda: _porta(90)),
    ("porta_dupla_140", "Porta dupla 140 cm", "Portas e janelas", lambda: _porta(140, True)),
    ("porta_correr_160", "Porta de correr 160 cm", "Portas e janelas", lambda: _porta_correr(160)),
    ("janela_100", "Janela 100 cm", "Portas e janelas", lambda: _janela(100)),
    ("janela_150", "Janela 150 cm", "Portas e janelas", lambda: _janela(150)),
    ("janela_200", "Janela 200 cm", "Portas e janelas", lambda: _janela(200)),
    ("cama_solteiro", "Cama de solteiro 88×188", "Quarto", lambda: _cama(88, 188)),
    ("cama_casal", "Cama de casal 138×188", "Quarto", lambda: _cama(138, 188)),
    ("cama_queen", "Cama queen 158×198", "Quarto", lambda: _cama(158, 198)),
    ("cama_king", "Cama king 193×203", "Quarto", lambda: _cama(193, 203)),
    ("sofa_2", "Sofá 2 lugares", "Sala", lambda: _sofa(2)),
    ("sofa_3", "Sofá 3 lugares", "Sala", lambda: _sofa(3)),
    ("sofa_l", "Sofá de canto (L)", "Sala", _sofa_l),
    ("poltrona", "Poltrona", "Sala", _poltrona),
    ("mesa_4", "Mesa 4 lugares", "Sala", lambda: _mesa_ret(4)),
    ("mesa_6", "Mesa 6 lugares", "Sala", lambda: _mesa_ret(6)),
    ("mesa_redonda_4", "Mesa redonda 4 lugares", "Sala", lambda: _mesa_redonda(4)),
    ("vaso_sanitario", "Vaso sanitário", "Banheiro", _vaso),
    ("lavatorio", "Lavatório (pia)", "Banheiro", _lavatorio),
    ("box_90", "Box 90×90", "Banheiro", lambda: _box(90)),
    ("banheira", "Banheira 170×75", "Banheiro", _banheira),
    ("fogao", "Fogão 4 bocas", "Cozinha", _fogao),
    ("geladeira", "Geladeira", "Cozinha", _geladeira),
    ("pia_cozinha", "Pia de cozinha (2 cubas)", "Cozinha", _pia_cozinha),
    ("mesa_trabalho", "Mesa de trabalho", "Escritório", _mesa_trabalho),
    ("carro", "Carro (planta)", "Área externa", _carro),
    ("arvore_4m", "Árvore 4 m", "Área externa", lambda: _arvore(400)),
    ("arvore_2m", "Arbusto 2 m", "Área externa", lambda: _arvore(200, 8)),
    ("vaso_planta", "Vaso com planta", "Área externa", _vaso_planta),
    ("pessoa_planta", "Pessoa (planta)", "Pessoas", _pessoa_planta),
    ("pessoa_vista", "Pessoa de pé (vista)", "Pessoas", _pessoa_vista),
    ("escada", "Escada reta 16 degraus", "Outros", _escada),
    ("norte", "Seta do norte", "Outros", _norte),
]
_POR_ID = {b[0]: b for b in BLOCOS}


def lista():
    return [{"id": i, "nome": n, "categoria": c, "svg": svg(i)} for i, n, c, _ in BLOCOS]


def desenho(ident):
    b = _POR_ID.get(ident)
    if not b:
        raise ErroCAD("Bloco não encontrado.")
    return b[3]()


def _arco_pts(cx, cy, r, a0, a1, passo=6):
    if a1 < a0:
        a1 += 360
    n = max(2, int((a1 - a0) / passo) + 1)
    return [(cx + r * math.cos(math.radians(a0 + (a1 - a0) * k / (n - 1))),
             cy + r * math.sin(math.radians(a0 + (a1 - a0) * k / (n - 1)))) for k in range(n)]


def svg(ident, d=None, cor="currentColor"):
    d = d or desenho(ident)
    x0, y0, x1, y1 = d.caixa()
    m = max(x1 - x0, y1 - y0) * 0.06 + 1
    w, h = x1 - x0 + 2 * m, y1 - y0 + 2 * m
    esp = max(w, h) / 160

    def P(p):
        return f"{p[0] - x0 + m:.1f},{y1 + m - p[1]:.1f}"    # y para cima, como no CAD
    partes = []
    for it in d.itens:
        if it[0] == "poli":
            partes.append(f'<{"polygon" if it[2] else "polyline"} points="{" ".join(P(p) for p in it[1])}"/>')
        elif it[0] == "circ":
            (cx, cy), r = it[1], it[2]
            partes.append(f'<circle cx="{cx - x0 + m:.1f}" cy="{y1 + m - cy:.1f}" r="{r:.1f}"/>')
        else:
            (cx, cy), r, a0, a1 = it[1], it[2], it[3], it[4]
            partes.append(f'<polyline points="{" ".join(P(p) for p in _arco_pts(cx, cy, r, a0, a1))}"/>')
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w:.1f} {h:.1f}" fill="none" stroke="{cor}" '
            f'stroke-width="{esp:.2f}" stroke-linejoin="round" stroke-linecap="round">{"".join(partes)}</svg>')


# =========================================================================== DXF / DWG
def _novo_doc(unidade):
    import ezdxf
    fator, cod = UNIDADES.get(unidade, UNIDADES["cm"])
    doc = ezdxf.new("R2010", setup=True)
    doc.units = cod
    doc.header["$INSUNITS"] = cod
    doc.header["$MEASUREMENT"] = 1
    return doc, fator


def _no_bloco(destino, d, fator, camada="0"):
    for it in d.itens:
        if it[0] == "poli":
            destino.add_lwpolyline([(x * fator, y * fator) for x, y in it[1]], close=it[2], dxfattribs={"layer": camada})
        elif it[0] == "circ":
            (cx, cy), r = it[1], it[2]
            destino.add_circle((cx * fator, cy * fator), r * fator, dxfattribs={"layer": camada})
        else:
            (cx, cy), r, a0, a1 = it[1], it[2], it[3], it[4]
            destino.add_arc((cx * fator, cy * fator), r * fator, a0, a1, dxfattribs={"layer": camada})


def _nome_bloco(nome):
    return re.sub(r"[^A-Za-z0-9_-]+", "_", nome.replace("×", "x")).strip("_")[:60] or "BLOCO"


def odafc_instalado():
    try:
        from ezdxf.addons import odafc
        return bool(odafc.is_installed())
    except Exception:  # noqa: BLE001
        return False


def _livre(caminho):
    if not os.path.exists(caminho):
        return caminho
    base, ext = os.path.splitext(caminho)
    n = 2
    while os.path.exists(f"{base} ({n}){ext}"):
        n += 1
    return f"{base} ({n}){ext}"


def _salvar(doc, pasta, nome, formato):
    os.makedirs(pasta, exist_ok=True)
    nome = re.sub(r'[<>:"/\\|?*]', "_", nome).strip(". ") or "desenho"
    if formato == "dwg":
        if not odafc_instalado():
            raise ErroCAD("Para salvar em DWG precisa do ODA File Converter (grátis). Sem ele, salve em DXF: o AutoCAD abre igual.")
        from ezdxf.addons import odafc
        destino = _livre(os.path.join(pasta, nome + ".dwg"))
        odafc.export_dwg(doc, destino, version="R2013", replace=True)
        return destino
    destino = _livre(os.path.join(pasta, nome + ".dxf"))
    doc.saveas(destino)
    return destino


def salvar_blocos(ids, pasta, unidade="cm", formato="dxf", juntos=False):
    """Um arquivo por bloco, ou todos num arquivo só (biblioteca), já inseridos lado a lado."""
    ids = [i for i in ids if i in _POR_ID]
    if not ids:
        raise ErroCAD("Escolha pelo menos um bloco.")
    criados = []
    if juntos:
        doc, fator = _novo_doc(unidade)
        msp = doc.modelspace()
        doc.layers.add("BLOCOS", color=7)
        doc.layers.add("NOMES", color=8)
        x, y, linha_h, larg_max = 0.0, 0.0, 0.0, 900.0
        for i in ids:
            _, nome, _, _ = _POR_ID[i]
            d = desenho(i)
            bx0, by0, bx1, by1 = d.caixa()
            blk = doc.blocks.new(name=_nome_bloco(nome), base_point=(0, 0))
            _no_bloco(blk, d, fator)
            w, h = bx1 - bx0, by1 - by0
            if x > 0 and x + w > larg_max:
                x, y, linha_h = 0.0, y - linha_h - 80, 0.0
            msp.add_blockref(blk.name, ((x - bx0) * fator, (y - by1) * fator), dxfattribs={"layer": "BLOCOS"})
            msp.add_text(nome, height=10 * fator, dxfattribs={"layer": "NOMES"}).set_placement((x * fator, (y - h - 22) * fator))
            x += w + 70
            linha_h = max(linha_h, h + 30)
        criados.append(_salvar(doc, pasta, f"Biblioteca de blocos ({unidade})", formato))
        return criados
    for i in ids:
        _, nome, _, _ = _POR_ID[i]
        doc, fator = _novo_doc(unidade)
        blk = doc.blocks.new(name=_nome_bloco(nome), base_point=(0, 0))
        _no_bloco(blk, desenho(i), fator)
        doc.modelspace().add_blockref(blk.name, (0, 0))
        criados.append(_salvar(doc, pasta, f"{nome} ({unidade})", formato))
    return criados


# =========================================================================== imagem -> DXF
def _afinar(np, b):
    """Afinamento Zhang-Suen: deixa as linhas com 1 pixel de largura."""
    img = (b > 0).astype(np.uint8)
    img = np.pad(img, 1)
    mudou = True
    while mudou:
        mudou = False
        for passo in (0, 1):
            p2, p3, p4 = img[:-2, 1:-1], img[:-2, 2:], img[1:-1, 2:]
            p5, p6, p7 = img[2:, 2:], img[2:, 1:-1], img[2:, :-2]
            p8, p9 = img[1:-1, :-2], img[:-2, :-2]
            viz = [p2, p3, p4, p5, p6, p7, p8, p9]
            B = sum(v.astype(np.int16) for v in viz)
            A = sum(((viz[k] == 0) & (viz[(k + 1) % 8] == 1)).astype(np.int16) for k in range(8))
            if passo == 0:
                c = (p2 * p4 * p6 == 0) & (p4 * p6 * p8 == 0)
            else:
                c = (p2 * p4 * p8 == 0) & (p2 * p6 * p8 == 0)
            tirar = (img[1:-1, 1:-1] == 1) & (B >= 2) & (B <= 6) & (A == 1) & c
            if tirar.any():
                img[1:-1, 1:-1][tirar] = 0
                mudou = True
    # tira os "degraus": pixel de canto cujos dois vizinhos já se tocam na diagonal
    for dn, de, ds, dw in (((-1, 0), (0, 1), (1, 0), (0, -1)), ((0, 1), (1, 0), (0, -1), (-1, 0)),
                           ((1, 0), (0, -1), (-1, 0), (0, 1)), ((0, -1), (-1, 0), (0, 1), (1, 0))):
        def v(d):
            return img[1 + d[0]:img.shape[0] - 1 + d[0], 1 + d[1]:img.shape[1] - 1 + d[1]]
        oposta = (ds[0] + dw[0], ds[1] + dw[1])
        canto = (img[1:-1, 1:-1] == 1) & (v(dn) == 1) & (v(de) == 1) & (v(ds) == 0) & (v(dw) == 0) & (v(oposta) == 0)
        img[1:-1, 1:-1][canto] = 0
    return img[1:-1, 1:-1]


def _caminhos(np, esq):
    """Transforma o esqueleto (1 px) em linhas: anda de ponta a ponta e de cruzamento a cruzamento."""
    ys, xs = np.nonzero(esq)
    pix = set(zip(ys.tolist(), xs.tolist()))
    viz8 = [(-1, -1), (-1, 0), (-1, 1), (0, -1), (0, 1), (1, -1), (1, 0), (1, 1)]

    def vizinhos(p):
        return [(p[0] + dy, p[1] + dx) for dy, dx in viz8 if (p[0] + dy, p[1] + dx) in pix]
    grau = {p: len(vizinhos(p)) for p in pix}
    usados = set()
    caminhos = []

    def andar(ini, prox):
        cam = [ini, prox]
        usados.add(frozenset((ini, prox)))
        atual = prox
        while grau.get(atual) == 2:
            seg = [v for v in vizinhos(atual) if frozenset((atual, v)) not in usados]
            if not seg:
                break
            usados.add(frozenset((atual, seg[0])))
            atual = seg[0]
            cam.append(atual)
        return cam
    for p in [q for q in pix if grau[q] != 2]:
        for v in vizinhos(p):
            if frozenset((p, v)) not in usados:
                caminhos.append(andar(p, v))
    for p in pix:                                               # laços fechados (sem pontas)
        for v in vizinhos(p):
            if frozenset((p, v)) not in usados:
                caminhos.append(andar(p, v))
    return caminhos


def imagem_para_dxf(caminho, pasta, largura=100.0, unidade="cm", modo="contorno", detalhe=50, inverter=False,
                    formato="dxf", progresso=None):
    import cv2
    import numpy as np
    dado = np.fromfile(caminho, dtype=np.uint8)
    im = cv2.imdecode(dado, cv2.IMREAD_UNCHANGED)
    if im is None:
        raise ErroCAD("Não consegui abrir esta imagem.")
    if im.ndim == 3 and im.shape[2] == 4:                       # PNG transparente: o que tem cor vira desenho
        alfa = im[:, :, 3]
        cinza = cv2.cvtColor(im[:, :, :3], cv2.COLOR_BGR2GRAY)
        cinza = np.where(alfa < 128, 255, cinza).astype(np.uint8)
    elif im.ndim == 3:
        cinza = cv2.cvtColor(im, cv2.COLOR_BGR2GRAY)
    else:
        cinza = im
    h0, w0 = cinza.shape
    lado = 1600 if modo == "linhas" else 2400
    esc = min(1.0, lado / max(h0, w0))
    if esc < 1:
        cinza = cv2.resize(cinza, (int(w0 * esc), int(h0 * esc)), interpolation=cv2.INTER_AREA)
    cinza = cv2.GaussianBlur(cinza, (3, 3), 0)
    _, b = cv2.threshold(cinza, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
    if inverter:
        b = 255 - b
    b = cv2.morphologyEx(b, cv2.MORPH_OPEN, np.ones((2, 2), np.uint8))
    if progresso:
        progresso(20)
    H, W = b.shape
    detalhe = max(0, min(100, int(detalhe)))
    eps = 0.4 + (100 - detalhe) / 100 * 3.0                     # quanto simplificar (pixels)
    minimo = 4 + (100 - detalhe) / 100 * 40                     # sujeira menor que isso some
    linhas = []
    if modo == "linhas":
        esq = _afinar(np, b)
        n, rot, est, _ = cv2.connectedComponentsWithStats(esq, connectivity=8)
        for i in range(1, n):                                    # tira pontinhos soltos (sujeira)
            if est[i, cv2.CC_STAT_AREA] < minimo / 2:
                esq[rot == i] = 0
        if progresso:
            progresso(60)
        for cam in _caminhos(np, esq):
            if len(cam) < 2:
                continue
            fechado = len(cam) > 3 and cam[0] == cam[-1]
            if fechado:
                cam = cam[:-1]
            pts = np.array([[x, y] for y, x in cam], dtype=np.int32).reshape(-1, 1, 2)
            ap = cv2.approxPolyDP(pts, eps, fechado).reshape(-1, 2)
            linhas.append((ap, fechado))
    else:
        cont, _ = cv2.findContours(b, cv2.RETR_LIST, cv2.CHAIN_APPROX_NONE)
        for c in cont:
            if cv2.arcLength(c, True) < minimo:
                continue
            ap = cv2.approxPolyDP(c, eps, True).reshape(-1, 2)
            if len(ap) >= 3:
                linhas.append((ap, True))
    if not linhas:
        raise ErroCAD("Não achei traços na imagem. Tente ligar “Inverter” ou usar uma imagem com mais contraste.")
    if progresso:
        progresso(80)
    fator_u = UNIDADES.get(unidade, UNIDADES["cm"])[0]
    larg_cm = float(largura) / fator_u                           # largura pedida, convertida para cm
    k = larg_cm / W * fator_u                                    # pixel -> unidade do desenho
    doc, _ = _novo_doc(unidade)
    msp = doc.modelspace()
    doc.layers.add("DESENHO", color=7)
    for ap, fechado in linhas:
        msp.add_lwpolyline([(float(x) * k, float(H - y) * k) for x, y in ap], close=fechado, dxfattribs={"layer": "DESENHO"})
    nome = os.path.splitext(os.path.basename(caminho))[0] + f" (CAD {modo})"
    destino = _salvar(doc, pasta, nome, formato)
    if progresso:
        progresso(100)
    return {"caminho": destino, "linhas": len(linhas), "altura": round(H * k, 2), "largura": round(W * k, 2),
            "svg": _svg_linhas(linhas, W, H)}


def _svg_linhas(linhas, W, H):
    partes = []
    for ap, fechado in linhas[:6000]:
        pts = " ".join(f"{int(x)},{int(y)}" for x, y in ap)
        partes.append(f'<{"polygon" if fechado else "polyline"} points="{pts}"/>')
    esp = max(W, H) / 700
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" fill="none" stroke="currentColor" '
            f'stroke-width="{esp:.2f}" stroke-linejoin="round">{"".join(partes)}</svg>')
