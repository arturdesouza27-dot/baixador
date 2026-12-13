"""Ferramentas para design de ambientes: painel conceitual, pintar parede na foto,
cálculo luminotécnico (método dos lúmens) com memorial, caderno de especificações
e apresentação para o cliente. Tudo no PC, sem internet."""
import datetime
import math
import os

from ferramentas_pdf import ErroPDF, _base, _pasta, nome_livre
from marca import _abrir, _cores_principais, _destino_sem_arquivo, _hex, _imgs, _png, _rgb


class ErroAmb(ErroPDF):
    pass


def _nada():
    return False


def _hoje():
    return datetime.date.today().strftime("%d/%m/%Y")


# ======================================================================= painel conceitual
def painel_conceitual(arquivos, op, destino, progresso, cancelado=_nada):
    """Junta fotos de referência num painel (moodboard) com título, palavras e paleta tirada das fotos."""
    from PIL import Image, ImageDraw, ImageFont
    lista = _imgs(arquivos)[:16]
    if len(lista) < 2:
        raise ErroAmb("Adicione pelo menos 2 imagens.")
    W, H = {"a3": (4961, 3508), "quadrado": (3000, 3000), "tela": (3840, 2160)}.get(op.get("formato") or "a3", (4961, 3508))
    fundo = _rgb(op.get("fundo"), (246, 244, 239))
    tela = Image.new("RGB", (W, H), fundo)
    d = ImageDraw.Draw(tela)
    m = round(W * 0.035)
    topo = round(H * 0.12)
    rodape = round(H * 0.12)
    imgs = []
    for n, a in enumerate(lista, 1):
        if cancelado():
            raise ErroAmb("Cancelado.")
        progresso(f"Lendo {os.path.basename(a)}…", n * 50 / len(lista))
        imgs.append(_abrir(a, 2400).convert("RGB"))
    # grade em colunas (alvenaria): cada coluna recebe a próxima imagem na coluna mais curta
    gap = round(W * 0.012)
    altura_util = H - topo - rodape - m

    def montar(ncol):
        cw = (W - 2 * m - (ncol - 1) * gap) / ncol
        alturas, lugares = [0.0] * ncol, []
        for im in imgs:
            c = alturas.index(min(alturas))
            h = cw * im.height / im.width
            lugares.append((c, alturas[c], h, im))
            alturas[c] += h + gap
        return cw, alturas, lugares
    # escolhe o número de colunas que melhor enche a folha (passar um pouco é melhor: corta)
    def nota(nc):
        alt = max(montar(nc)[1]) - gap
        return abs(alt - altura_util) * (0.5 if alt > altura_util else 1)
    ncol = min(range(2, min(6, len(imgs)) + 1), key=nota)
    cw, alturas, lugares = montar(ncol)
    # cada coluna é ajustada para ocupar a altura toda (as fotos são cortadas um pouco, sem distorcer)
    for c in range(ncol):
        col = [l for l in lugares if l[0] == c]
        if not col:
            continue
        soma = sum(h for _, _, h, _ in col)
        fator = (altura_util - gap * (len(col) - 1)) / max(1.0, soma)
        y = 0.0
        for _, _, h, im in col:
            alvo = (max(1, round(cw)), max(1, round(h * fator)))
            r = im.copy()
            prop = alvo[0] / alvo[1]
            if r.width / r.height > prop:
                nw = max(1, round(r.height * prop))
                r = r.crop(((r.width - nw) // 2, 0, (r.width - nw) // 2 + nw, r.height))
            else:
                nh = max(1, round(r.width / prop))
                r = r.crop((0, (r.height - nh) // 2, r.width, (r.height - nh) // 2 + nh))
            tela.paste(r.resize(alvo, Image.LANCZOS), (round(m + c * (cw + gap)), round(topo + y)))
            y += h * fator + gap
    progresso("Paleta e textos…", 80)
    # paleta das fotos
    juntas = Image.new("RGBA", (300, 300))
    for i, im in enumerate(imgs[:9]):
        juntas.paste(im.resize((100, 100)).convert("RGBA"), ((i % 3) * 100, (i // 3) * 100))
    cores = _cores_principais(juntas, 8)[:6]
    def fonte(t, negrito=False):
        nomes = (["georgiab.ttf", "DejaVuSerif-Bold.ttf"] if negrito else ["georgia.ttf", "DejaVuSerif.ttf"]) + ["arial.ttf", "DejaVuSans.ttf"]
        for nome in nomes:
            for pasta in (os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts"), "/usr/share/fonts/truetype/dejavu"):
                c = os.path.join(pasta, nome)
                if os.path.isfile(c):
                    return ImageFont.truetype(c, t)
        return ImageFont.load_default()
    escuro = sum(fundo) < 382
    cor_txt = (245, 245, 245) if escuro else (25, 25, 25)
    titulo = (op.get("titulo") or "Painel conceitual").strip()
    d.text((m, round(topo * 0.32)), titulo, font=fonte(round(H * 0.045), True), fill=cor_txt)
    palavras = (op.get("palavras") or "").strip()
    if palavras:
        d.text((m, round(topo * 0.72)), palavras, font=fonte(round(H * 0.018)), fill=tuple(int(v * 0.7 + (128 if escuro else 0) * 0.3) for v in cor_txt))
    y0 = H - rodape + round(rodape * 0.25)
    lado = round(rodape * 0.42)
    for i, c in enumerate(cores):
        x = m + i * (lado * 2.6)
        d.rectangle((x, y0, x + lado * 2.3, y0 + lado), fill=c)
        d.text((x, y0 + lado + round(lado * 0.15)), _hex(c).upper(), font=fonte(round(lado * 0.28)), fill=cor_txt)
    pasta = _pasta(destino, lista[0])
    s = nome_livre(pasta, titulo, ".png")
    tela.save(s, optimize=True, dpi=(300, 300))
    p = nome_livre(pasta, titulo, ".pdf")
    tela.save(p, "PDF", resolution=300)
    return {"criados": [s, p], "aviso": f"{len(imgs)} fotos e {len(cores)} cores tiradas delas"}


# ======================================================================= pintar parede na foto
def pintar_parede(arquivos, op, destino, progresso, cancelado=_nada):
    """Clica num ponto da parede e troca a cor dela, mantendo luz, sombra e textura."""
    import numpy as np
    import cv2
    from PIL import Image
    a = _imgs(arquivos)[0]
    try:
        fx, fy = float(op.get("px")), float(op.get("py"))
    except (TypeError, ValueError):
        raise ErroAmb("Clique na parede, na foto, para marcar onde pintar.") from None
    cor = _rgb(op.get("cor"), (180, 120, 90))
    tol = int(op.get("tolerancia") or 12)
    progresso("Achando a parede…", 20)
    im = _abrir(a, 3000).convert("RGB")
    rgb = np.array(im)
    h, w = rgb.shape[:2]
    x, y = min(w - 1, max(0, round(fx * w))), min(h - 1, max(0, round(fy * h)))
    lab = cv2.cvtColor(cv2.bilateralFilter(rgb, 9, 30, 9), cv2.COLOR_RGB2LAB)
    # bordas viram barreira (rodapé, quinas, móveis)
    bordas = cv2.Canny(cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY), 40, 110)
    bordas = cv2.dilate(bordas, np.ones((3, 3), np.uint8))
    mask = np.zeros((h + 2, w + 2), np.uint8)
    mask[1:-1, 1:-1][bordas > 0] = 1
    if mask[y + 1, x + 1]:
        mask[y + 1, x + 1] = 0
    # vizinho a vizinho (segue a luz que muda pela parede), mas sem fugir muito da cor clicada
    flags = 4 | cv2.FLOODFILL_MASK_ONLY | (255 << 8)
    passo = (max(1.5, tol / 4), max(1.0, tol / 6), max(1.0, tol / 6))
    cv2.floodFill(lab.copy(), mask, (x, y), (0, 0, 0), passo, passo, flags)
    sem = lab[y, x].astype(np.int16)
    longe = np.abs(lab.astype(np.int16) - sem)
    fora = (longe[..., 0] > tol * 4.5) | (longe[..., 1] > tol * 1.2) | (longe[..., 2] > tol * 1.2)
    m2 = mask[1:-1, 1:-1]
    m2[(m2 == 255) & fora] = 0
    area = (mask[1:-1, 1:-1] == 255).astype(np.uint8)
    if area.sum() < 0.002 * w * h:
        raise ErroAmb("A área marcada ficou muito pequena. Aumente “Quanto espalhar” ou clique em outro ponto da parede.")
    area = cv2.morphologyEx(area, cv2.MORPH_CLOSE, np.ones((7, 7), np.uint8))
    suave = cv2.GaussianBlur(area.astype(np.float32), (0, 0), 1.6)[..., None]
    progresso("Pintando…", 60)
    lab0 = cv2.cvtColor(rgb, cv2.COLOR_RGB2LAB).astype(np.float32)
    alvo = cv2.cvtColor(np.uint8([[cor]]), cv2.COLOR_RGB2LAB)[0, 0].astype(np.float32)
    L = lab0[..., 0]
    media = float(L[area > 0].mean())
    novo = lab0.copy()
    # mantém luz e sombra: desloca a claridade para a da cor nova, guardando as variações
    novo[..., 0] = np.clip(L - media + alvo[0], 0, 255)
    novo[..., 1] = alvo[1]
    novo[..., 2] = alvo[2]
    pint = cv2.cvtColor(novo.astype(np.uint8), cv2.COLOR_LAB2RGB).astype(np.float32)
    saida = (rgb * (1 - suave) + pint * suave).astype(np.uint8)
    pasta = _pasta(destino, a)
    s = nome_livre(pasta, f"{_base(a)} (parede {_hex(cor)[1:]})", ".jpg")
    Image.fromarray(saida).save(s, quality=93)
    criados = [s]
    if op.get("lado"):
        lado = Image.new("RGB", (w * 2 + 20, h), (255, 255, 255))
        lado.paste(im, (0, 0))
        lado.paste(Image.fromarray(saida), (w + 20, 0))
        s2 = nome_livre(pasta, f"{_base(a)} (antes e depois)", ".jpg")
        lado.save(s2, quality=90)
        criados.append(s2)
    return {"criados": criados, "aviso": f"Pintei {round(area.mean() * 100)}% da foto. Se pegou demais ou de menos, mude “Quanto espalhar”"}


# ======================================================================= cálculo luminotécnico
LUX = {"estar": ("Sala de estar", 150), "jantar": ("Sala de jantar", 200), "quarto": ("Quarto", 150), "cozinha": ("Cozinha", 300),
       "banheiro": ("Banheiro", 200), "servico": ("Área de serviço", 200), "escritorio": ("Escritório / home office", 500),
       "leitura": ("Leitura / estudo", 500), "circulacao": ("Corredor / circulação", 100), "garagem": ("Garagem", 100),
       "loja": ("Loja", 500), "recepcao": ("Recepção", 300), "aula": ("Sala de aula", 300)}
K_TAB = [0.6, 0.8, 1.0, 1.25, 1.5, 2.0, 2.5, 3.0, 4.0, 5.0]
CU_TAB = {"claro": [.36, .44, .50, .56, .60, .66, .70, .73, .77, .79],
          "medio": [.31, .39, .45, .51, .55, .61, .65, .68, .72, .75],
          "escuro": [.27, .34, .40, .46, .50, .56, .60, .63, .68, .71]}
REFL = {"claro": "teto 70%, paredes 50%, piso 10% (cores claras)", "medio": "teto 50%, paredes 30%, piso 10%",
        "escuro": "teto 30%, paredes 10%, piso 10% (cores escuras)"}
FM = {"limpo": 0.8, "normal": 0.7, "sujo": 0.6}


def _num(v, padrao=0.0):
    try:
        return float(str(v).replace(",", "."))
    except (TypeError, ValueError):
        return padrao


def calculo_lumens(op):
    C, L = _num(op.get("comprimento"), 4), _num(op.get("largura"), 3)
    pd, pt = _num(op.get("pe_direito"), 2.7), _num(op.get("plano"), 0.75)
    if C <= 0 or L <= 0 or pd <= 0:
        raise ErroAmb("Preencha comprimento, largura e pé-direito.")
    amb = op.get("ambiente") or "estar"
    nome_amb, E = LUX.get(amb, ("Ambiente", 200))
    if _num(op.get("lux")) > 0:
        E = _num(op.get("lux"))
    h = max(0.3, pd - pt)
    A = C * L
    K = A / (h * (C + L))
    tab = CU_TAB.get(op.get("refletancia") or "claro", CU_TAB["claro"])
    k = min(max(K, K_TAB[0]), K_TAB[-1])
    for i in range(len(K_TAB) - 1):
        if K_TAB[i] <= k <= K_TAB[i + 1]:
            t = (k - K_TAB[i]) / (K_TAB[i + 1] - K_TAB[i])
            cu = tab[i] + t * (tab[i + 1] - tab[i])
            break
    else:
        cu = tab[-1]
    fm = FM.get(op.get("manutencao") or "limpo", 0.8)
    fluxo = _num(op.get("lumens"), 800) * max(1, int(_num(op.get("por_luminaria"), 1)))
    pot = _num(op.get("watts"), 9) * max(1, int(_num(op.get("por_luminaria"), 1)))
    phi_total = E * A / (cu * fm)
    n_exato = phi_total / max(1, fluxo)
    n = max(1, math.ceil(n_exato - 1e-9))
    nx = max(1, round(math.sqrt(n * C / L)))
    ny = max(1, math.ceil(n / nx))
    n_grade = nx * ny
    e_final = n_grade * fluxo * cu * fm / A
    return {"C": C, "L": L, "pd": pd, "pt": pt, "h": h, "A": A, "K": K, "cu": cu, "fm": fm, "E": E, "ambiente": nome_amb,
            "fluxo": fluxo, "phi_total": phi_total, "n_exato": n_exato, "n": n, "nx": nx, "ny": ny, "n_grade": n_grade,
            "e_final": e_final, "pot": pot, "pot_total": n_grade * pot, "densidade": n_grade * pot / A,
            "refl": REFL.get(op.get("refletancia") or "claro"), "dx": C / nx, "dy": L / ny}


def _f(v, casas=2):
    return f"{v:.{casas}f}".replace(".", ",")


def memorial_lumens(arquivos, op, destino, progresso, cancelado=_nada):
    import fitz
    r = calculo_lumens(op)
    projeto = (op.get("projeto") or "").strip() or f"{r['ambiente']}"
    doc = fitz.open()
    p = doc.new_page(width=595, height=842)
    preto, cinza = (0.1, 0.1, 0.1), (0.42, 0.42, 0.42)
    y = 60

    def linha(t, tam=10, cor=preto, dy=16, x=50, fonte="helv"):
        nonlocal y
        p.insert_text((x, y), t, fontsize=tam, fontname=fonte, color=cor)
        y += dy

    linha("Memorial de cálculo luminotécnico", 18, dy=22, fonte="hebo")
    linha(f"{projeto} · {_hoje()}", 10, cinza, 26)
    linha("Método dos lúmens · iluminância de referência: ABNT NBR ISO/CIE 8995-1", 9, cinza, 26)
    linha("1. Dados do ambiente", 12, dy=18, fonte="hebo")
    for t in (f"Ambiente: {r['ambiente']}", f"Dimensões: {_f(r['C'])} m × {_f(r['L'])} m  ·  área A = {_f(r['A'])} m²",
              f"Pé-direito: {_f(r['pd'])} m  ·  plano de trabalho: {_f(r['pt'])} m  ·  altura útil h = {_f(r['h'])} m",
              f"Refletâncias: {r['refl']}", f"Fator de manutenção (Fm): {_f(r['fm'])}",
              f"Luminária: {_f(r['fluxo'], 0)} lm e {_f(r['pot'], 1)} W por luminária"):
        linha(t)
    y += 8
    linha("2. Cálculo", 12, dy=18, fonte="hebo")
    for t in (f"Iluminância desejada: E = {_f(r['E'], 0)} lux",
              f"Índice do local: K = (C × L) / [h × (C + L)] = ({_f(r['C'])} × {_f(r['L'])}) / [{_f(r['h'])} × ({_f(r['C'])} + {_f(r['L'])})] = {_f(r['K'])}",
              f"Fator de utilização (tabela, por K e refletâncias): Fu = {_f(r['cu'])}",
              f"Fluxo total = (E × A) / (Fu × Fm) = ({_f(r['E'], 0)} × {_f(r['A'])}) / ({_f(r['cu'])} × {_f(r['fm'])}) = {_f(r['phi_total'], 0)} lm",
              f"Número de luminárias: N = fluxo total / fluxo da luminária = {_f(r['phi_total'], 0)} / {_f(r['fluxo'], 0)} = {_f(r['n_exato'])}, arredondado para {r['n']}"):
        linha(t)
    y += 8
    linha("3. Resultado", 12, dy=18, fonte="hebo")
    for t in (f"Distribuição: {r['nx']} × {r['ny']} = {r['n_grade']} luminárias, espaçamento {_f(r['dx'])} m × {_f(r['dy'])} m "
              f"(da parede: metade do espaçamento)",
              f"Iluminância média resultante: {_f(r['e_final'], 0)} lux",
              f"Potência instalada: {_f(r['pot_total'], 1)} W  ·  densidade: {_f(r['densidade'], 1)} W/m²"):
        linha(t)
    # planta esquemática
    y += 14
    linha("4. Planta esquemática (sem escala)", 12, dy=14, fonte="hebo")
    larg = 495
    esc = min(larg / r["C"], 250 / r["L"])
    x0, y0 = 50, y + 6
    p.draw_rect(fitz.Rect(x0, y0, x0 + r["C"] * esc, y0 + r["L"] * esc), color=preto, width=1.2)
    for i in range(r["nx"]):
        for j in range(r["ny"]):
            cx = x0 + (i + 0.5) * r["dx"] * esc
            cy = y0 + (j + 0.5) * r["dy"] * esc
            p.draw_circle((cx, cy), 5, color=preto, fill=(1, 0.85, 0.3), width=0.8)
    p.insert_text((x0, y0 + r["L"] * esc + 16), f"{_f(r['C'])} m", fontsize=8, color=cinza)
    p.insert_text((x0 + r["C"] * esc + 6, y0 + 10), f"{_f(r['L'])} m", fontsize=8, color=cinza)
    p.insert_text((50, 800), "Cálculo simplificado para estudo; confirme com a curva fotométrica do fabricante da luminária.",
                  fontsize=8, color=cinza)
    pasta = _destino_sem_arquivo(destino)
    s = nome_livre(pasta, f"Memorial luminotécnico - {projeto}", ".pdf")
    doc.save(s, deflate=True)
    doc.close()
    return {"criados": [s], "aviso": f"{r['n_grade']} luminárias ({r['nx']} × {r['ny']}), {round(r['e_final'])} lux"}


# ======================================================================= caderno de especificações
def caderno(arquivos, op, destino, progresso, cancelado=_nada):
    import fitz
    linhas = [x for x in (op.get("linhas") or []) if any(str(v).strip() for v in x.values())]
    if not linhas:
        raise ErroAmb("Preencha pelo menos um item na tabela.")
    projeto = (op.get("projeto") or "Projeto").strip()
    cliente = (op.get("cliente") or "").strip()
    doc = fitz.open()
    W, H = 842, 595
    cols = [("item", "Item", 150), ("material", "Material / acabamento", 220), ("marca", "Marca / código", 150),
            ("qtd", "Qtd.", 60), ("obs", "Observação", 162)]
    preto, cinza = (0.1, 0.1, 0.1), (0.45, 0.45, 0.45)
    p, y = None, 0

    def nova():
        nonlocal p, y
        p = doc.new_page(width=W, height=H)
        p.insert_text((50, 50), "Caderno de especificações", fontsize=16, fontname="hebo", color=preto)
        p.insert_text((50, 68), f"{projeto}" + (f" · {cliente}" if cliente else "") + f" · {_hoje()}", fontsize=9, color=cinza)
        p.insert_text((W - 80, H - 24), f"pág. {len(doc)}", fontsize=8, color=cinza)
        y = 96

    def cabecalho():
        nonlocal y
        x = 50
        for _, t, w in cols:
            p.insert_text((x, y), t.upper(), fontsize=7, color=cinza)
            x += w
        y += 6
        p.draw_line((50, y), (W - 50, y), color=(0.8, 0.8, 0.8), width=0.6)
        y += 12

    def quebrar(t, w, tam=9):
        palavras, linhas_t, atual = str(t or "").split(), [], ""
        for pal in palavras:
            teste = (atual + " " + pal).strip()
            if fitz.get_text_length(teste, fontsize=tam) > w - 8 and atual:
                linhas_t.append(atual)
                atual = pal
            else:
                atual = teste
        if atual:
            linhas_t.append(atual)
        return linhas_t or [""]

    nova()
    amb_atual = None
    for ln in linhas:
        amb = (ln.get("ambiente") or "Geral").strip() or "Geral"
        partes = [quebrar(ln.get(k), w) for k, _, w in cols]
        alt = max(len(x) for x in partes) * 12 + 6
        if y + alt + (30 if amb != amb_atual else 0) > H - 40:
            nova()
            amb_atual = None
        if amb != amb_atual:
            y += 6
            p.insert_text((50, y), amb, fontsize=11, fontname="hebo", color=preto)
            y += 14
            cabecalho()
            amb_atual = amb
        x = 50
        for (k, _, w), txt in zip(cols, partes):
            for i, t in enumerate(txt):
                p.insert_text((x, y + i * 12), t, fontsize=9, color=preto)
            x += w
        y += alt
        p.draw_line((50, y - 8), (W - 50, y - 8), color=(0.92, 0.92, 0.92), width=0.4)
    pasta = _destino_sem_arquivo(destino)
    s = nome_livre(pasta, f"Caderno de especificações - {projeto}", ".pdf")
    doc.save(s, deflate=True)
    doc.close()
    criados = [s]
    try:
        import docx
        from docx.shared import Pt
        d = docx.Document()
        d.add_heading(f"Caderno de especificações — {projeto}", 1)
        if cliente:
            d.add_paragraph(f"Cliente: {cliente}")
        d.add_paragraph(_hoje())
        por_amb = {}
        for ln in linhas:
            por_amb.setdefault((ln.get("ambiente") or "Geral").strip() or "Geral", []).append(ln)
        for amb, itens in por_amb.items():
            d.add_heading(amb, 2)
            t = d.add_table(rows=1, cols=len(cols))
            t.style = "Light Grid Accent 1" if "Light Grid Accent 1" in [s.name for s in d.styles] else t.style
            for i, (_, nome, _) in enumerate(cols):
                t.rows[0].cells[i].text = nome
            for ln in itens:
                row = t.add_row().cells
                for i, (k, _, _) in enumerate(cols):
                    row[i].text = str(ln.get(k) or "")
            for row in t.rows:
                for c in row.cells:
                    for par in c.paragraphs:
                        for run in par.runs:
                            run.font.size = Pt(9)
        w = nome_livre(pasta, f"Caderno de especificações - {projeto}", ".docx")
        d.save(w)
        criados.append(w)
    except Exception:  # noqa: BLE001  (o PDF já está pronto)
        pass
    return {"criados": criados, "aviso": f"{len(linhas)} {'item' if len(linhas) == 1 else 'itens'}, em PDF e Word"}


# ======================================================================= apresentar ao cliente
def apresentacao(arquivos, op, destino, progresso, cancelado=_nada):
    import fitz
    from PIL import Image
    lista = _imgs(arquivos)
    projeto = (op.get("projeto") or "Projeto").strip()
    cliente = (op.get("cliente") or "").strip()
    contato = (op.get("contato") or "").strip()
    W, H = 960, 540
    escuro = (op.get("tema") or "claro") == "escuro"
    fundo = (0.07, 0.07, 0.08) if escuro else (0.97, 0.965, 0.95)
    txt = (0.95, 0.95, 0.95) if escuro else (0.1, 0.1, 0.1)
    cinza = (0.6, 0.6, 0.6) if escuro else (0.45, 0.45, 0.45)
    doc = fitz.open()

    def pag():
        p = doc.new_page(width=W, height=H)
        p.draw_rect(p.rect, color=None, fill=fundo)
        return p

    p = pag()
    capa = _abrir(lista[0], 2400).convert("RGB")
    esc = max(W / capa.width, H / capa.height)
    cw, ch = capa.width * esc, capa.height * esc
    p.insert_image(fitz.Rect((W - cw) / 2, (H - ch) / 2, (W + cw) / 2, (H + ch) / 2), stream=_png(capa))
    p.draw_rect(fitz.Rect(0, H - 150, W, H), color=None, fill=(0, 0, 0), fill_opacity=0.55)
    p.insert_text((48, H - 88), projeto, fontsize=34, fontname="hebo", color=(1, 1, 1))
    p.insert_text((48, H - 56), (f"{cliente} · " if cliente else "") + _hoje(), fontsize=13, color=(0.9, 0.9, 0.9))
    for n, a in enumerate(lista, 1):
        if cancelado():
            raise ErroAmb("Cancelado.")
        progresso(f"[{n}/{len(lista)}] {os.path.basename(a)}", n * 90 / len(lista))
        im = _abrir(a, 2400).convert("RGB")
        p = pag()
        area = fitz.Rect(40, 36, W - 40, H - 70)
        e = min(area.width / im.width, area.height / im.height)
        w, h = im.width * e, im.height * e
        p.insert_image(fitz.Rect(area.x0 + (area.width - w) / 2, area.y0 + (area.height - h) / 2,
                                 area.x0 + (area.width + w) / 2, area.y0 + (area.height + h) / 2), stream=_png(im))
        legenda = _base(a).replace("_", " ").replace("-", " ").strip()
        p.insert_text((40, H - 38), legenda[:90], fontsize=13, color=txt)
        p.insert_text((W - 90, H - 38), f"{n:02d} / {len(lista):02d}", fontsize=10, color=cinza)
    p = pag()
    p.insert_text((48, H / 2 - 10), "Obrigado!", fontsize=40, fontname="hebo", color=txt)
    if contato:
        p.insert_text((48, H / 2 + 30), contato, fontsize=14, color=cinza)
    s = nome_livre(_pasta(destino, lista[0]), f"{projeto} - apresentação", ".pdf")
    doc.save(s, deflate=True, garbage=3)
    doc.close()
    return {"criados": [s], "aviso": f"{len(lista) + 2} páginas (capa, {len(lista)} imagens e encerramento)"}


FERRAMENTAS = {"f_painel": painel_conceitual, "f_pintar": pintar_parede, "f_lumi": memorial_lumens,
               "f_caderno": caderno, "f_apresentar": apresentacao}
