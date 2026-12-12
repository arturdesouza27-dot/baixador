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


def _sofa_m(larg, prof):
    lug = max(1, round((larg - 40) / 65))
    d = D()
    a = (larg - 40) / lug
    d.ret(0, 0, larg, prof, 4)
    d.ret(0, 0, 20, prof - 2, 4).ret(larg - 20, 0, 20, prof - 2, 4)
    d.ret(20, prof - 22, larg - 40, 20, 3)
    for k in range(lug):
        d.ret(20 + k * a + 1, 2, a - 2, prof - 26, 4)
    return d


def _guarda_roupa(larg=180, prof=60):
    d = D().ret(0, 0, larg, prof)
    n = max(2, round(larg / 45))
    for k in range(1, n):
        d.linha((larg * k / n, 0), (larg * k / n, 4))
    d.linha((0, 4), (larg, 4))
    d.linha((4, prof - 6), (larg - 4, prof - 6))               # cabideiro
    for k in range(6):
        x = larg * (k + 1) / 7
        d.linha((x - 6, prof - 14), (x + 6, prof + 2 - 14))
    return d


def _criado(larg=45, prof=40):
    return D().ret(0, 0, larg, prof).ret(3, 3, larg - 6, prof - 6, 2).circ(larg / 2, 8, 1.5)


def _comoda(larg=100, prof=50):
    d = D().ret(0, 0, larg, prof)
    for k in range(1, 3):
        d.linha((larg * k / 3, 0), (larg * k / 3, 3))
    return d.linha((0, 3), (larg, 3))


def _berco(larg=70, comp=130):
    d = D().ret(0, 0, larg, comp).ret(4, 4, larg - 8, comp - 8)
    for k in range(1, int((comp - 8) / 10)):
        d.linha((0, 4 + k * 10), (4, 4 + k * 10)).linha((larg - 4, 4 + k * 10), (larg, 4 + k * 10))
    return d


def _rack(larg=180, prof=40):
    d = D().ret(0, 0, larg, prof)
    d.ret(larg * 0.15, prof * 0.45, larg * 0.7, 4, 1).ret(larg * 0.42, prof * 0.25, larg * 0.16, prof * 0.2)   # TV e pé
    return d


def _mesa_centro(larg=100, prof=60):
    return D().ret(0, 0, larg, prof, 4).ret(5, 5, larg - 10, prof - 10, 2)


def _mesa_redonda_n(lugares, diam):
    return _mesa_redonda(lugares, diam)


def _puff(diam=50):
    return D().circ(0, 0, diam / 2).circ(0, 0, diam / 2 - 5)


def _tapete(larg=200, comp=300):
    d = D().ret(0, 0, larg, comp).ret(10, 10, larg - 20, comp - 20)
    for k in range(0, int(larg) + 1, 8):
        d.linha((k, 0), (k, -6)).linha((k, comp), (k, comp + 6))
    return d


def _estante(larg=120, prof=35):
    d = D().ret(0, 0, larg, prof)
    for k in range(1, max(2, round(larg / 40))):
        x = larg * k / max(2, round(larg / 40))
        d.linha((x, 0), (x, prof))
    return d


def _bide():
    return D().ret(0, 52, 36, 6, 2).elipse(18, 27, 17, 25).elipse(18, 26, 11, 16).circ(18, 46, 1.5)


def _mictorio():
    return D().ret(0, 25, 40, 8, 2).elipse(20, 14, 18, 14).elipse(20, 13, 12, 9)


def _bancada_cuba(larg=120, prof=55):
    d = D().ret(0, 0, larg, prof)
    d.elipse(larg / 2, prof * 0.45, min(22, larg * 0.2), prof * 0.3).circ(larg / 2, prof * 0.85, 1.8)
    return d


def _box_ret(larg=120, prof=90):
    d = D().ret(0, 0, larg, prof).circ(larg / 2, prof / 2, 4)
    d.linha((0, 0), (larg, prof)).linha((larg, 0), (0, prof))
    d.ret(0, prof - 2, larg * 0.55, 2).ret(larg * 0.45, prof - 4, larg * 0.55, 2)   # porta de correr
    return d


def _cooktop5():
    d = D().ret(0, 0, 75, 52, 2)
    for x, y, r in ((14, 13, 7), (14, 39, 7), (37.5, 26, 10), (61, 13, 7), (61, 39, 7)):
        d.circ(x, y, r).circ(x, y, r * 0.45)
    return d


def _maquina(larg=60, prof=60):
    m = min(larg, prof)
    return D().ret(0, 0, larg, prof).circ(larg / 2, prof / 2, m * 0.33).circ(larg / 2, prof / 2, m * 0.25).linha((0, prof - 8), (larg, prof - 8))


def _tanque(larg=60, prof=50):
    return D().ret(0, 0, larg, prof).ret(5, 5, larg - 10, prof * 0.62, 3).circ(larg / 2, prof - 7, 1.8).circ(larg / 2, prof * 0.35, 2)


def _ilha(larg=180, prof=90):
    d = D().ret(0, 0, larg, prof)
    for k in range(max(1, round(larg / 60))):
        x = larg * (k + 0.5) / max(1, round(larg / 60))
        d.circ(x, -22, 18)                                      # banquetas
    return d


def _banqueta(diam=38):
    return D().circ(0, 0, diam / 2).circ(0, 0, diam / 2 - 4)


def _cadeira_escritorio():
    d = D()
    for k in range(5):
        a = math.radians(90 + 72 * k)
        d.linha((0, 0), (32 * math.cos(a), 32 * math.sin(a))).circ(32 * math.cos(a), 32 * math.sin(a), 3)
    return d.ret(-23, -10, 46, 42, 8).ret(-22, 30, 44, 8, 4)


def _mesa_l(larg=160, prof=150):
    return D().poli([(0, 0), (larg, 0), (larg, 60), (60, 60), (60, prof), (0, prof)])


def _arquivo(larg=50, prof=60):
    d = D().ret(0, 0, larg, prof)
    return d.linha((0, 3), (larg, 3)).ret(larg / 2 - 8, 0.5, 16, 2)


def _piscina(larg=400, comp=800):
    d = D().ret(0, 0, larg, comp, 30).ret(15, 15, larg - 30, comp - 30, 22)
    for k in range(4):                                         # escada
        d.linha((larg - 75, comp - 30 - k * 25), (larg - 25, comp - 30 - k * 25))
    return d


def _espreguicadeira():
    return D().ret(0, 0, 65, 195, 6).ret(5, 135, 55, 55, 5).linha((0, 135), (65, 135))


def _moto():
    d = D().ret(-15, 0, 30, 210, 12)
    d.ret(-40, 150, 80, 6, 3).elipse(0, 100, 18, 35).circ(0, 18, 4)
    return d


def _bicicleta():
    d = D().ret(-3, 0, 6, 175, 3).ret(-28, 140, 56, 4, 2).elipse(0, 85, 8, 14)
    return d


def _churrasqueira(larg=100, prof=60):
    d = D().ret(0, 0, larg, prof).ret(8, 8, larg - 16, prof - 16)
    for k in range(1, int((larg - 16) / 6)):
        d.linha((8 + k * 6, 8), (8 + k * 6, prof - 8))
    return d


def _palmeira(diam=300):
    d = D().circ(0, 0, diam * 0.05)
    r = diam / 2
    for k in range(9):
        a = 2 * math.pi * k / 9
        c, s_ = math.cos(a), math.sin(a)
        d.poli([(0, 0), (r * 0.5 * c - r * 0.12 * s_, r * 0.5 * s_ + r * 0.12 * c), (r * c, r * s_),
                (r * 0.5 * c + r * 0.12 * s_, r * 0.5 * s_ - r * 0.12 * c)])
    return d


def _cadeira_rodas():
    d = D().ret(0, 0, 65, 105, 6).ret(5, 40, 55, 45, 4)
    d.ret(-4, 25, 6, 60, 3).ret(63, 25, 6, 60, 3)             # rodas
    d.linha((15, 0), (15, -15)).linha((50, 0), (50, -15))      # apoio de pés
    d.circ(32.5, 50, 75)                                        # giro de 150 cm (NBR 9050)
    return d


def _pessoa_sentada():
    d = D().circ(10, 122, 11)
    d.poli([(0, 108), (18, 108), (22, 70), (55, 66), (58, 45), (55, 0), (45, 0), (45, 52), (5, 55), (-5, 100)])
    return d


def _escada_l(larg=100, deg1=8, deg2=8, piso=28):
    d = D().ret(0, 0, larg, deg1 * piso).ret(0, deg1 * piso, larg, larg)
    d.ret(larg, deg1 * piso, deg2 * piso, larg)
    for k in range(1, deg1):
        d.linha((0, k * piso), (larg, k * piso))
    for k in range(1, deg2):
        d.linha((larg + k * piso, deg1 * piso), (larg + k * piso, deg1 * piso + larg))
    d.linha((larg / 2, piso / 2), (larg / 2, deg1 * piso + larg / 2), (larg + (deg2 - 0.5) * piso, deg1 * piso + larg / 2))
    return d


def _rampa(larg=120, comp=600):
    d = D().ret(0, 0, larg, comp)
    d.linha((larg / 2, 20), (larg / 2, comp - 20)).linha((larg / 2 - 12, comp - 45), (larg / 2, comp - 20), (larg / 2 + 12, comp - 45))
    return d


def _pilar(larg=20, prof=30):
    return D().ret(0, 0, larg, prof).linha((0, 0), (larg, prof)).linha((larg, 0), (0, prof))


def _pilar_redondo(diam=30):
    return D().circ(0, 0, diam / 2).linha((-diam / 2, 0), (diam / 2, 0)).linha((0, -diam / 2), (0, diam / 2))


def _elevador(larg=160, prof=170):
    d = D().ret(0, 0, larg, prof).ret(10, 10, larg - 20, prof - 30)
    return d.linha((10, 10), (larg - 10, prof - 20)).linha((larg - 10, 10), (10, prof - 20)).ret(larg / 2 - 40, prof - 10, 80, 10)


def _split(larg=80, prof=22):
    d = D().ret(0, 0, larg, prof, 3)
    for k in range(1, 6):
        d.linha((larg * 0.1, k * prof / 6), (larg * 0.9, k * prof / 6))
    return d


def _vaso_pne():
    d = _vaso()
    d.linha((-35, 0), (-35, 75)).linha((55, -30), (55, 45))   # barras de apoio
    return d


def _porta_pivo(larg=120):
    d = D().ret(0, -2, 4, larg)
    d.arco(0, larg * 0.2, larg * 0.8, 0, 90).linha((0, 0), (larg, 0))
    return d


def _janela_basc(larg=60, parede=15):
    d = _janela(larg, parede)
    return d.linha((0, parede * 0.2), (larg / 2, parede * 0.8), (larg, parede * 0.2))


M = lambda *ps: list(ps)                                       # noqa: E731
LARG = ("larg", "Largura")
PROF = ("prof", "Profundidade")
COMP = ("comp", "Comprimento")
PAR = ("parede", "Espessura da parede")
DIAM = ("diam", "Diâmetro")

BLOCOS = [
    # id, nome, categoria, função, medidas [(chave, rótulo, padrão em cm)] — sem medidas: largura × profundidade
    ("porta_80", "Porta de abrir", "Portas e janelas", _porta, M((*LARG, 80))),
    ("porta_dupla_140", "Porta dupla", "Portas e janelas", lambda larg: _porta(larg, True), M((*LARG, 140))),
    ("porta_correr_160", "Porta de correr", "Portas e janelas", _porta_correr, M((*LARG, 160))),
    ("porta_pivo", "Porta pivotante", "Portas e janelas", _porta_pivo, M((*LARG, 120))),
    ("janela_150", "Janela de correr", "Portas e janelas", _janela, M((*LARG, 150), (*PAR, 15))),
    ("janela_basc", "Janela basculante", "Portas e janelas", _janela_basc, M((*LARG, 60), (*PAR, 15))),
    ("cama_solteiro", "Cama de solteiro", "Quarto", _cama, M((*LARG, 88), (*COMP, 188))),
    ("cama_casal", "Cama de casal", "Quarto", _cama, M((*LARG, 138), (*COMP, 188))),
    ("cama_queen", "Cama queen", "Quarto", _cama, M((*LARG, 158), (*COMP, 198))),
    ("cama_king", "Cama king", "Quarto", _cama, M((*LARG, 193), (*COMP, 203))),
    ("berco", "Berço", "Quarto", _berco, M((*LARG, 70), (*COMP, 130))),
    ("guarda_roupa", "Guarda-roupa", "Quarto", _guarda_roupa, M((*LARG, 180), (*PROF, 60))),
    ("criado_mudo", "Criado-mudo", "Quarto", _criado, M((*LARG, 45), (*PROF, 40))),
    ("comoda", "Cômoda", "Quarto", _comoda, M((*LARG, 100), (*PROF, 50))),
    ("sofa_2", "Sofá 2 lugares", "Sala", _sofa_m, M((*LARG, 170), (*PROF, 90))),
    ("sofa_3", "Sofá 3 lugares", "Sala", _sofa_m, M((*LARG, 235), (*PROF, 90))),
    ("sofa_l", "Sofá de canto (L)", "Sala", _sofa_l, None),
    ("poltrona", "Poltrona", "Sala", _poltrona, None),
    ("puff", "Puff redondo", "Sala", _puff, M((*DIAM, 50))),
    ("mesa_centro", "Mesa de centro", "Sala", _mesa_centro, M((*LARG, 100), (*PROF, 60))),
    ("rack_tv", "Rack com TV", "Sala", _rack, M((*LARG, 180), (*PROF, 40))),
    ("estante", "Estante", "Sala", _estante, M((*LARG, 120), (*PROF, 35))),
    ("tapete", "Tapete", "Sala", _tapete, M((*LARG, 200), (*COMP, 300))),
    ("mesa_4", "Mesa 4 lugares", "Sala", lambda: _mesa_ret(4), None),
    ("mesa_6", "Mesa 6 lugares", "Sala", lambda: _mesa_ret(6), None),
    ("mesa_8", "Mesa 8 lugares", "Sala", lambda: _mesa_ret(8), None),
    ("mesa_redonda_4", "Mesa redonda 4 lugares", "Sala", lambda diam: _mesa_redonda(4, diam), M((*DIAM, 110))),
    ("mesa_redonda_6", "Mesa redonda 6 lugares", "Sala", lambda diam: _mesa_redonda(6, diam), M((*DIAM, 140))),
    ("vaso_sanitario", "Vaso sanitário", "Banheiro", _vaso, None),
    ("vaso_pne", "Vaso acessível (barras)", "Banheiro", _vaso_pne, None),
    ("bide", "Bidê", "Banheiro", _bide, None),
    ("mictorio", "Mictório", "Banheiro", _mictorio, None),
    ("lavatorio", "Lavatório (pia)", "Banheiro", _lavatorio, None),
    ("bancada_cuba", "Bancada com cuba", "Banheiro", _bancada_cuba, M((*LARG, 120), (*PROF, 55))),
    ("box_90", "Box quadrado", "Banheiro", lambda larg: _box(larg), M((*LARG, 90))),
    ("box_ret", "Box com porta de correr", "Banheiro", _box_ret, M((*LARG, 120), (*PROF, 90))),
    ("banheira", "Banheira", "Banheiro", _banheira, None),
    ("fogao", "Fogão 4 bocas", "Cozinha", _fogao, None),
    ("cooktop5", "Cooktop 5 bocas", "Cozinha", _cooktop5, None),
    ("geladeira", "Geladeira", "Cozinha", _geladeira, None),
    ("pia_cozinha", "Pia de cozinha (2 cubas)", "Cozinha", _pia_cozinha, None),
    ("ilha", "Ilha com banquetas", "Cozinha", _ilha, M((*LARG, 180), (*PROF, 90))),
    ("banqueta", "Banqueta", "Cozinha", _banqueta, M((*DIAM, 38))),
    ("maquina_lavar", "Máquina de lavar", "Área de serviço", _maquina, M((*LARG, 60), (*PROF, 60))),
    ("tanque", "Tanque", "Área de serviço", _tanque, M((*LARG, 60), (*PROF, 50))),
    ("mesa_trabalho", "Mesa de trabalho", "Escritório", _mesa_trabalho, None),
    ("mesa_l", "Mesa em L", "Escritório", _mesa_l, M((*LARG, 160), (*PROF, 150))),
    ("cadeira_escritorio", "Cadeira de escritório", "Escritório", _cadeira_escritorio, None),
    ("arquivo", "Arquivo / gaveteiro", "Escritório", _arquivo, M((*LARG, 50), (*PROF, 60))),
    ("carro", "Carro (planta)", "Área externa", _carro, None),
    ("moto", "Moto (planta)", "Área externa", _moto, None),
    ("bicicleta", "Bicicleta (planta)", "Área externa", _bicicleta, None),
    ("piscina", "Piscina", "Área externa", _piscina, M((*LARG, 400), (*COMP, 800))),
    ("espreguicadeira", "Espreguiçadeira", "Área externa", _espreguicadeira, None),
    ("churrasqueira", "Churrasqueira", "Área externa", _churrasqueira, M((*LARG, 100), (*PROF, 60))),
    ("arvore_4m", "Árvore", "Área externa", lambda diam: _arvore(diam), M((*DIAM, 400))),
    ("arvore_2m", "Arbusto", "Área externa", lambda diam: _arvore(diam, 8), M((*DIAM, 200))),
    ("palmeira", "Palmeira", "Área externa", _palmeira, M((*DIAM, 300))),
    ("vaso_planta", "Vaso com planta", "Área externa", _vaso_planta, None),
    ("pessoa_planta", "Pessoa (planta)", "Pessoas", _pessoa_planta, None),
    ("pessoa_vista", "Pessoa de pé (vista)", "Pessoas", _pessoa_vista, None),
    ("pessoa_sentada", "Pessoa sentada (vista)", "Pessoas", _pessoa_sentada, None),
    ("cadeira_rodas", "Cadeira de rodas + giro 150", "Pessoas", _cadeira_rodas, None),
    ("escada", "Escada reta", "Outros", _escada, M(("degraus", "Degraus", 16), (*LARG, 100), ("piso", "Piso do degrau", 28))),
    ("escada_l", "Escada em L", "Outros", _escada_l, M((*LARG, 100), ("deg1", "Degraus no 1º lance", 8), ("deg2", "Degraus no 2º lance", 8), ("piso", "Piso do degrau", 28))),
    ("rampa", "Rampa", "Outros", _rampa, M((*LARG, 120), (*COMP, 600))),
    ("pilar", "Pilar retangular", "Outros", _pilar, M((*LARG, 20), (*PROF, 30))),
    ("pilar_redondo", "Pilar redondo", "Outros", _pilar_redondo, M((*DIAM, 30))),
    ("elevador", "Elevador", "Outros", _elevador, M((*LARG, 160), (*PROF, 170))),
    ("split", "Ar-condicionado (split)", "Outros", _split, M((*LARG, 80), (*PROF, 22))),
    ("norte", "Seta do norte", "Outros", _norte, None),
]

_POR_ID = {b[0]: b for b in BLOCOS}


def _caixa_padrao(ident):
    x0, y0, x1, y1 = _POR_ID[ident][3]().caixa()
    return x1 - x0, y1 - y0


def medidas(ident):
    """As medidas que dá para mudar (em cm), com o valor padrão de cada uma."""
    b = _POR_ID.get(ident)
    if not b:
        raise ErroCAD("Bloco não encontrado.")
    if b[4]:
        return [{"chave": k, "rotulo": r, "padrao": v} for k, r, v in b[4]]
    w, h = _caixa_padrao(ident)
    vista = "(vista)" in b[1]
    return [{"chave": "larg", "rotulo": "Largura", "padrao": round(w)},
            {"chave": "prof", "rotulo": "Altura" if vista else "Profundidade", "padrao": round(h)}]


def _valores(ident, med):
    out = {}
    for m in medidas(ident):
        v = (med or {}).get(m["chave"], m["padrao"])
        try:
            v = float(str(v).replace(",", "."))
        except ValueError:
            v = m["padrao"]
        if m["chave"] in ("degraus", "deg1", "deg2"):
            v = int(min(max(round(v), 1), 60))
        else:
            v = min(max(v, 1.0), 10000.0)
        out[m["chave"]] = v
    return out


def _escalar(d, sx, sy):
    """Estica o desenho para a largura e a profundidade pedidas (círculos viram elipses se preciso)."""
    n = D()
    igual = abs(sx - sy) < 1e-6
    for it in d.itens:
        if it[0] == "poli":
            n.itens.append(("poli", [(x * sx, y * sy) for x, y in it[1]], it[2]))
        elif it[0] == "circ":
            (cx, cy), r = it[1], it[2]
            if igual:
                n.circ(cx * sx, cy * sy, r * sx)
            else:
                n.elipse(cx * sx, cy * sy, r * sx, r * sy)
        else:
            (cx, cy), r, a0, a1 = it[1], it[2], it[3], it[4]
            if igual:
                n.arco(cx * sx, cy * sy, r * sx, a0, a1)
            else:
                n.linha(*[(x * sx, y * sy) for x, y in _arco_pts(cx, cy, r, a0, a1)])
    return n


def desenho(ident, med=None):
    b = _POR_ID.get(ident)
    if not b:
        raise ErroCAD("Bloco não encontrado.")
    v = _valores(ident, med)
    if b[4]:
        return b[3](**v)
    d = b[3]()
    w, h = _caixa_padrao(ident)
    sx, sy = v["larg"] / w if w else 1, v["prof"] / h if h else 1
    return d if abs(sx - 1) < 1e-6 and abs(sy - 1) < 1e-6 else _escalar(d, sx, sy)


def _fmt(v):
    return (f"{v:.1f}".rstrip("0").rstrip(".")).replace(".", ",")


def nome_com_medidas(ident, med=None):
    """Ex.: "Porta de abrir 85 cm", "Guarda-roupa 200×60 cm", "Escada reta 16 degraus 100×28 cm"."""
    b = _POR_ID[ident]
    v = _valores(ident, med)
    deg = [str(v[k]) for k in ("degraus", "deg1", "deg2") if k in v]
    cm = [_fmt(v[k]) for k in v if k not in ("degraus", "deg1", "deg2", "parede")]
    extra = (" " + "+".join(deg) + " degraus") if deg else ""
    return f"{b[1]}{extra} {'×'.join(cm)} cm"


def lista():
    return [{"id": i, "nome": n, "categoria": c, "svg": svg(i), "medidas": medidas(i)} for i, n, c, _, _ in BLOCOS]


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


URL_ODA = "https://www.opendesign.com/guestfiles/get?filename=ODAFileConverter_QT6_vc16_amd64dll.msi"


def _versao(caminho):
    return tuple(int(x) for x in re.findall(r"\d+", os.path.basename(os.path.dirname(caminho)))) or (0,)


def achar_oda():
    """O ODA File Converter instala numa pasta com a versão no nome (ODAFileConverter 27.11.0)."""
    if os.name != "nt":
        import shutil
        return shutil.which("ODAFileConverter") or ""
    import glob
    achados = []
    for base in {os.environ.get("ProgramFiles", r"C:\Program Files"), os.environ.get("ProgramW6432", r"C:\Program Files"),
                 os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"),
                 os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs")}:
        if base:
            achados += glob.glob(os.path.join(base, "ODA", "ODAFileConverter*", "ODAFileConverter.exe"))
    return max(achados, key=_versao) if achados else ""


def odafc_instalado():
    try:
        import ezdxf
        from ezdxf.addons import odafc
        exe = achar_oda()
        if exe and os.name == "nt":
            ezdxf.options.set("odafc-addon", "win_exec_path", exe)
        return bool(exe) and bool(odafc.is_installed())
    except Exception:  # noqa: BLE001
        return False


def instalar_oda(pasta_temp, progresso=None):
    """Baixa o ODA File Converter (grátis, da Open Design Alliance) e abre o instalador dele."""
    if os.name != "nt":
        raise ErroCAD("A instalação automática do conversor DWG é só no Windows.")
    import subprocess
    import urllib.request
    os.makedirs(pasta_temp, exist_ok=True)
    destino = os.path.join(pasta_temp, "ODAFileConverter.msi")
    req = urllib.request.Request(URL_ODA, headers={"User-Agent": "Mozilla/5.0 Baixador"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r, open(destino, "wb") as f:  # noqa: S310 (endereço fixo)
            total, feito = int(r.headers.get("Content-Length") or 0), 0
            while True:
                bloco = r.read(1 << 16)
                if not bloco:
                    break
                f.write(bloco)
                feito += len(bloco)
                if progresso and total:
                    progresso(feito * 100 // total)
    except Exception as e:  # noqa: BLE001
        raise ErroCAD(f"Não consegui baixar o conversor DWG: {str(e)[:120]}") from e
    # /passive: só a barrinha do Windows; ele pede permissão de administrador (é instalado em Arquivos de Programas)
    r = subprocess.run(["msiexec", "/i", destino, "/passive", "/norestart"], check=False)
    try:
        os.remove(destino)
    except OSError:
        pass
    if r.returncode not in (0, 3010) or not odafc_instalado():
        raise ErroCAD("A instalação do conversor DWG não terminou (talvez a permissão tenha sido negada).")
    return True


def converter_cad(caminho, formato, pasta=""):
    """DXF -> DWG ou DWG -> DXF, com o ODA File Converter. Salva ao lado do original (ou em pasta)."""
    if not odafc_instalado():
        raise ErroCAD("Para converter DWG precisa do conversor DWG (grátis). Instale em Design → CAD.")
    from ezdxf.addons import odafc
    base = os.path.splitext(caminho)[0]
    if pasta:
        base = os.path.join(pasta, os.path.basename(base))
    destino = _livre(base + "." + formato)
    odafc.convert(caminho, destino, version="R2018", replace=True)
    if not os.path.exists(destino):
        raise ErroCAD("O conversor não gerou o arquivo.")
    return destino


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
            raise ErroCAD("Para salvar em DWG precisa do conversor DWG (grátis). Clique em “Instalar conversor DWG”.")
        from ezdxf.addons import odafc
        destino = _livre(os.path.join(pasta, nome + ".dwg"))
        odafc.export_dwg(doc, destino, version="R2013", replace=True)
        return destino
    destino = _livre(os.path.join(pasta, nome + ".dxf"))
    doc.saveas(destino)
    return destino


def salvar_blocos(ids, pasta, unidade="cm", formato="dxf", juntos=False, med=None):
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
            nome = nome_com_medidas(i, (med or {}).get(i))
            d = desenho(i, (med or {}).get(i))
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
        criados.append(_salvar(doc, pasta, "Biblioteca de blocos" + ("" if unidade == "cm" else f" (desenho em {unidade})"), formato))
        return criados
    for i in ids:
        nome = nome_com_medidas(i, (med or {}).get(i))
        doc, fator = _novo_doc(unidade)
        blk = doc.blocks.new(name=_nome_bloco(nome), base_point=(0, 0))
        _no_bloco(blk, desenho(i, (med or {}).get(i)), fator)
        doc.modelspace().add_blockref(blk.name, (0, 0))
        criados.append(_salvar(doc, pasta, nome + ("" if unidade == "cm" else f" (desenho em {unidade})"), formato))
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
