"""Ferramentas de PDF do Baixador. Tudo roda no próprio computador (nada é enviado à internet).

Cada ferramenta recebe (arquivos, opcoes, destino, progresso) e devolve a lista de arquivos criados.
progresso(texto, pct) informa o andamento (pct de 0 a 100 ou None).
"""
import os
import re
import shutil

import pymupdf

EXT_IMAGENS = (".jpg", ".jpeg", ".png", ".bmp", ".gif", ".tif", ".tiff", ".webp")


class ErroPDF(Exception):
    """Erro com mensagem simples para mostrar na tela."""


# ------------------------------------------------------------------ utilidades
def nome_livre(pasta, base, ext):
    """Devolve um caminho que ainda não existe: 'base.ext', 'base (2).ext', ..."""
    base = re.sub(r'[<>:"/\\|?*]', "_", base).strip() or "arquivo"
    caminho = os.path.join(pasta, f"{base}{ext}")
    n = 2
    while os.path.exists(caminho):
        caminho = os.path.join(pasta, f"{base} ({n}){ext}")
        n += 1
    return caminho


def _base(caminho):
    return os.path.splitext(os.path.basename(caminho))[0]


def _pasta(destino, arquivo):
    p = os.path.abspath(destino) if destino else os.path.dirname(os.path.abspath(arquivo))
    os.makedirs(p, exist_ok=True)
    return p


def abrir(caminho, senha=""):
    try:
        doc = pymupdf.open(caminho)
    except Exception as e:  # noqa: BLE001
        raise ErroPDF(f"Não consegui abrir “{os.path.basename(caminho)}”. O arquivo pode estar danificado.") from e
    if doc.needs_pass:
        if not senha or not doc.authenticate(senha):
            doc.close()
            if senha:
                raise ErroPDF(f"Senha incorreta para “{os.path.basename(caminho)}”.")
            raise ErroPDF(f"“{os.path.basename(caminho)}” tem senha. Use “Remover senha” primeiro "
                          "ou digite a senha correta.")
    return doc


def salvar(doc, caminho, **extra):
    doc.save(caminho, garbage=4, deflate=True, **extra)
    doc.close()
    return caminho


def ler_intervalos(txt, total):
    """'1-3, 5, 8-' -> [[0,1,2],[4],[7..total-1]] (índices começam em 0)."""
    grupos = []
    for parte in re.split(r"[,;]", txt or ""):
        parte = parte.strip().replace(" ", "")
        if not parte:
            continue
        m = re.fullmatch(r"(\d*)-(\d*)", parte)
        if m:
            a = int(m.group(1)) if m.group(1) else 1
            b = int(m.group(2)) if m.group(2) else total
        elif parte.isdigit():
            a = b = int(parte)
        else:
            raise ErroPDF(f"Não entendi “{parte}”. Use números de página, como 1-3, 5, 8-10.")
        if a < 1 or b < 1 or a > total or b > total:
            raise ErroPDF(f"O arquivo tem {total} páginas: “{parte}” está fora disso.")
        passo = 1 if b >= a else -1
        grupos.append(list(range(a - 1, b - 1 + passo, passo)))
    if not grupos:
        raise ErroPDF("Diga quais páginas, por exemplo: 1-3, 5")
    return grupos


def info(caminho):
    """Informações rápidas para a lista de arquivos da tela."""
    d = {"caminho": caminho, "nome": os.path.basename(caminho), "tamanho": 0, "paginas": None,
         "senha": False}
    try:
        d["tamanho"] = os.path.getsize(caminho)
    except OSError:
        pass
    if caminho.lower().endswith(".pdf"):
        try:
            with pymupdf.open(caminho) as doc:
                d["senha"] = bool(doc.needs_pass)
                if not doc.needs_pass:
                    d["paginas"] = doc.page_count
        except Exception:  # noqa: BLE001
            d["erro"] = True
    return d


# ------------------------------------------------------------------ ferramentas
def juntar(arquivos, op, destino, progresso):
    if len(arquivos) < 2:
        raise ErroPDF("Escolha pelo menos 2 PDFs para juntar.")
    saida = pymupdf.open()
    for i, a in enumerate(arquivos):
        progresso(f"Juntando {os.path.basename(a)}…", i * 100 / len(arquivos))
        with abrir(a) as doc:
            saida.insert_pdf(doc)
    pasta = _pasta(destino, arquivos[0])
    return [salvar(saida, nome_livre(pasta, f"{_base(arquivos[0])} (juntado)", ".pdf"))]


def dividir(arquivos, op, destino, progresso):
    criados = []
    for a in arquivos:
        doc = abrir(a)
        total = doc.page_count
        modo = op.get("modo", "cada")
        if modo == "intervalos":
            grupos = ler_intervalos(op.get("paginas"), total)
        elif modo == "a_cada":
            n = max(1, int(op.get("n") or 1))
            grupos = [list(range(i, min(i + n, total))) for i in range(0, total, n)]
        else:  # uma por página
            grupos = [[i] for i in range(total)]
        pasta = os.path.join(_pasta(destino, a), f"{_base(a)} (dividido)")
        os.makedirs(pasta, exist_ok=True)
        for gi, g in enumerate(grupos):
            progresso(f"Criando parte {gi + 1} de {len(grupos)}…", gi * 100 / len(grupos))
            novo = pymupdf.open()
            for p in g:
                novo.insert_pdf(doc, from_page=p, to_page=p)
            nome = f"páginas {g[0] + 1}-{g[-1] + 1}" if len(g) > 1 else f"página {g[0] + 1}"
            criados.append(salvar(novo, nome_livre(pasta, f"{_base(a)} - {nome}", ".pdf")))
        doc.close()
    return criados


def extrair(arquivos, op, destino, progresso):
    criados = []
    for a in arquivos:
        doc = abrir(a)
        paginas = [p for g in ler_intervalos(op.get("paginas"), doc.page_count) for p in g]
        progresso(f"Separando {len(paginas)} página(s)…", None)
        doc.select(paginas)
        criados.append(salvar(doc, nome_livre(_pasta(destino, a), f"{_base(a)} (páginas escolhidas)", ".pdf")))
    return criados


def remover(arquivos, op, destino, progresso):
    criados = []
    for a in arquivos:
        doc = abrir(a)
        tirar = {p for g in ler_intervalos(op.get("paginas"), doc.page_count) for p in g}
        ficar = [p for p in range(doc.page_count) if p not in tirar]
        if not ficar:
            doc.close()
            raise ErroPDF("Assim não sobraria nenhuma página.")
        doc.select(ficar)
        criados.append(salvar(doc, nome_livre(_pasta(destino, a), f"{_base(a)} (sem algumas páginas)", ".pdf")))
    return criados


def girar(arquivos, op, destino, progresso):
    graus = int(op.get("graus") or 90)
    criados = []
    for a in arquivos:
        doc = abrir(a)
        alvo = range(doc.page_count)
        if (op.get("paginas") or "").strip():
            alvo = [p for g in ler_intervalos(op["paginas"], doc.page_count) for p in g]
        for p in alvo:
            pg = doc[p]
            pg.set_rotation((pg.rotation + graus) % 360)
        criados.append(salvar(doc, nome_livre(_pasta(destino, a), f"{_base(a)} (girado)", ".pdf")))
    return criados


NIVEIS = {  # (dpi a partir do qual reduz, dpi final, qualidade JPEG)
    "leve": (200, 150, 80),
    "medio": (150, 110, 65),
    "forte": (100, 72, 45),
}


def comprimir(arquivos, op, destino, progresso):
    lim, alvo, qual = NIVEIS.get(op.get("nivel"), NIVEIS["medio"])
    criados = []
    for a in arquivos:
        progresso(f"Comprimindo {os.path.basename(a)}… (pode demorar)", None)
        doc = abrir(a)
        try:
            doc.rewrite_images(dpi_threshold=lim, dpi_target=alvo, quality=qual)
        except Exception:  # noqa: BLE001  (PDF sem imagens ou imagens incomuns)
            pass
        saida = nome_livre(_pasta(destino, a), f"{_base(a)} (comprimido)", ".pdf")
        doc.save(saida, garbage=4, deflate=True, deflate_images=True, deflate_fonts=True,
                 clean=True, use_objstms=1)
        doc.close()
        if os.path.getsize(saida) >= os.path.getsize(a):
            # não ficou menor: mantém uma cópia igual ao original para não piorar
            shutil.copyfile(a, saida)
        criados.append(saida)
    return criados


def pdf_para_imagens(arquivos, op, destino, progresso):
    fmt = "png" if op.get("formato") == "png" else "jpg"
    dpi = int(op.get("dpi") or 150)
    criados = []
    for a in arquivos:
        doc = abrir(a)
        pasta = os.path.join(_pasta(destino, a), f"{_base(a)} (imagens)")
        os.makedirs(pasta, exist_ok=True)
        for i, pg in enumerate(doc):
            progresso(f"Página {i + 1} de {doc.page_count}…", i * 100 / doc.page_count)
            pix = pg.get_pixmap(dpi=dpi)
            caminho = nome_livre(pasta, f"{_base(a)} - página {i + 1}", "." + fmt)
            if fmt == "jpg":
                pix.save(caminho, jpg_quality=90)
            else:
                pix.save(caminho)
            criados.append(caminho)
        doc.close()
    return criados


def imagens_para_pdf(arquivos, op, destino, progresso):
    if not arquivos:
        raise ErroPDF("Escolha pelo menos uma imagem.")
    a4 = op.get("pagina") == "a4"
    margem = 28 if a4 else 0
    saida = pymupdf.open()
    for i, a in enumerate(arquivos):
        progresso(f"Adicionando {os.path.basename(a)}…", i * 100 / len(arquivos))
        try:
            img = pymupdf.open(a)
            pdfimg = pymupdf.open("pdf", img.convert_to_pdf())
            img.close()
        except Exception as e:  # noqa: BLE001
            raise ErroPDF(f"Não consegui ler a imagem “{os.path.basename(a)}”.") from e
        r = pdfimg[0].rect
        if a4:
            w, h = pymupdf.paper_size("a4")
            if r.width > r.height:
                w, h = h, w
            pg = saida.new_page(width=w, height=h)
            area = pymupdf.Rect(margem, margem, w - margem, h - margem)
            pg.show_pdf_page(area, pdfimg, 0, keep_proportion=True)
        else:
            pg = saida.new_page(width=r.width, height=r.height)
            pg.show_pdf_page(pg.rect, pdfimg, 0)
        pdfimg.close()
    pasta = _pasta(destino, arquivos[0])
    nome = _base(arquivos[0]) if len(arquivos) == 1 else f"{_base(arquivos[0])} e mais {len(arquivos) - 1}"
    return [salvar(saida, nome_livre(pasta, nome, ".pdf"))]


FONTES = {"arial": "Arial", "helvetica": "Arial", "times": "Times New Roman", "timesnewroman": "Times New Roman",
          "calibri": "Calibri", "cambria": "Cambria", "courier": "Courier New", "couriernew": "Courier New",
          "verdana": "Verdana", "georgia": "Georgia", "tahoma": "Tahoma", "segoeui": "Segoe UI",
          "garamond": "Garamond", "trebuchetms": "Trebuchet MS", "bookantiqua": "Book Antiqua"}


def _fonte(nome):
    base = re.sub(r"^[A-Z]{6}\+", "", nome or "")          # tira prefixo de subconjunto (ABCDEF+Arial)
    base = re.split(r"[-,]", base)[0]
    base = re.sub(r"(PSMT|MT|PS)$", "", base).lower().replace(" ", "")
    return FONTES.get(base)


BALA = re.compile(r"^([•●▪■◦\-–—*]|\d{1,3}[.)]|[a-zA-Z][.)])\s")
SEM_LIGADURAS = pymupdf.TEXTFLAGS_DICT & ~pymupdf.TEXT_PRESERVE_LIGATURES


def _imagem_png(dados):
    pix = pymupdf.Pixmap(dados)
    if pix.colorspace and pix.colorspace.n > 3:      # CMYK -> RGB
        pix = pymupdf.Pixmap(pymupdf.csRGB, pix)
    return pix.tobytes("png"), pix.width, pix.height


def _pdf_para_word_leve(arquivos, op, destino, progresso):
    """Converte para .docx mantendo textos (tamanho, negrito, itálico, cor), imagens e páginas.
    Feito sem bibliotecas pesadas: tabelas e colunas complexas viram texto corrido."""
    import io
    from docx import Document
    from docx.enum.section import WD_ORIENT
    from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_BREAK
    from docx.shared import Pt, RGBColor

    criados = []
    for a in arquivos:
        doc = abrir(a)
        w = Document()
        sec = w.sections[0]
        r0 = doc[0].rect
        if r0.width > r0.height:
            sec.orientation = WD_ORIENT.LANDSCAPE
        sec.page_width, sec.page_height = Pt(r0.width), Pt(r0.height)
        margem = 42
        for lado in ("left_margin", "right_margin", "top_margin", "bottom_margin"):
            setattr(sec, lado, Pt(margem))
        larg_util = r0.width - 2 * margem
        sem_texto = 0

        for np_, pg in enumerate(doc):
            progresso(f"Convertendo página {np_ + 1} de {doc.page_count}…", np_ * 100 / doc.page_count)
            blocos = pg.get_text("dict", sort=True, flags=SEM_LIGADURAS)["blocks"]
            if not any(b["type"] == 0 for b in blocos):
                sem_texto += 1
            esquerda = min((b["bbox"][0] for b in blocos), default=margem)
            centro_pg = pg.rect.width / 2
            primeiro = True
            y_ant = None
            for b in blocos:
                x0, y0, x1, y1 = b["bbox"]
                vao = 0 if y_ant is None else max(0, min(24, y0 - y_ant - 4))
                y_ant = y1
                if b["type"] == 1:  # imagem
                    try:
                        png, _, _ = _imagem_png(b["image"])
                    except Exception:  # noqa: BLE001
                        continue
                    par = w.add_paragraph()
                    if abs((x0 + x1) / 2 - centro_pg) < 20:
                        par.alignment = WD_ALIGN_PARAGRAPH.CENTER
                    par.add_run().add_picture(io.BytesIO(png), width=Pt(max(8, min(x1 - x0, larg_util))))
                    if primeiro and np_ > 0:
                        par.paragraph_format.page_break_before = True
                    primeiro = False
                else:  # texto
                    par = None
                    ultimo = None
                    fim_anterior = None
                    for linha in b["lines"]:
                        spans = [s for s in linha["spans"] if s["text"]]
                        if not spans:
                            continue
                        txt = "".join(s["text"] for s in spans).strip()
                        lx0, _, lx1, _ = linha["bbox"]
                        novo_par = (par is None or BALA.match(txt)
                                    or (fim_anterior is not None and fim_anterior[0] < x1 - (x1 - x0) * 0.2
                                        and fim_anterior[1][-1:] in ".:!?;"))
                        if novo_par:
                            inicio_bloco = par is None
                            par = w.add_paragraph()
                            pf = par.paragraph_format
                            pf.space_after = Pt(2)
                            pf.space_before = Pt(vao if inicio_bloco else 0)
                            if (abs((x0 + x1) / 2 - centro_pg) < 12 and (x1 - x0) < pg.rect.width * 0.7
                                    and x0 - esquerda > 20):
                                par.alignment = WD_ALIGN_PARAGRAPH.CENTER
                            elif lx0 - esquerda > 15:
                                pf.left_indent = Pt(min(lx0 - esquerda, larg_util * 0.6))
                            if primeiro and np_ > 0:
                                pf.page_break_before = True
                            primeiro = False
                            ultimo = None
                        elif ultimo is not None:
                            if ultimo.text.endswith("-"):
                                ultimo.text = ultimo.text[:-1]
                            elif not ultimo.text.endswith(" "):
                                ultimo.text += " "
                        fim_anterior = (lx1, txt)
                        for sp in spans:
                            estilo = (round(sp["size"], 1), sp["font"], sp["color"], sp["flags"])
                            if ultimo is not None and getattr(ultimo, "_estilo", None) == estilo:
                                ultimo.text += sp["text"]
                                continue
                            run = par.add_run(sp["text"])
                            run._estilo = estilo
                            f = run.font
                            f.size = Pt(max(4, round(sp["size"] * 2) / 2))
                            nome = sp["font"].lower()
                            f.bold = bool(sp["flags"] & 16) or "bold" in nome or "black" in nome
                            f.italic = bool(sp["flags"] & 2) or "italic" in nome or "oblique" in nome
                            cor = sp["color"]
                            if cor:
                                f.color.rgb = RGBColor((cor >> 16) & 255, (cor >> 8) & 255, cor & 255)
                            fonte = _fonte(sp["font"])
                            if fonte:
                                f.name = fonte
                            ultimo = run
                    continue
            if primeiro and np_ > 0:  # página vazia
                w.add_paragraph().add_run().add_break(WD_BREAK.PAGE)
        total = doc.page_count
        doc.close()
        saida = nome_livre(_pasta(destino, a), _base(a), ".docx")
        w.save(saida)
        criados.append(saida)
        if sem_texto == total:
            progresso("Aviso: este PDF parece escaneado (só imagens). No Word ele fica como imagem.", 100)
    return criados


def pdf_para_word(arquivos, op, destino, progresso):
    """Usa o Microsoft Word, se instalado (mantém a formatação quase igual ao PDF).
    Sem o Word, usa a conversão própria (leve)."""
    import office
    if not office.disponiveis()["word"]:
        return _pdf_para_word_leve(arquivos, op, destino, progresso)
    criados = []
    for i, a in enumerate(arquivos):
        abrir(a).close()  # confere senha/dano com mensagem simples
        progresso(f"Convertendo {os.path.basename(a)} com o Microsoft Word… (pode demorar)", None)
        saida = nome_livre(_pasta(destino, a), _base(a), ".docx")
        try:
            office.com_word(a, saida, "docx")
        except Exception:  # noqa: BLE001  (Word falhou: tenta a conversão própria)
            progresso("O Word não conseguiu; usando a conversão própria…", None)
            criados += _pdf_para_word_leve([a], op, destino, progresso)
            continue
        criados.append(saida)
    return criados


def pdf_para_texto(arquivos, op, destino, progresso):
    criados = []
    for a in arquivos:
        doc = abrir(a)
        partes = []
        for i, pg in enumerate(doc):
            progresso(f"Lendo página {i + 1} de {doc.page_count}…", i * 100 / doc.page_count)
            partes.append(pg.get_text())
        doc.close()
        saida = nome_livre(_pasta(destino, a), _base(a), ".txt")
        with open(saida, "w", encoding="utf-8") as f:
            f.write("\n\n".join(partes))
        criados.append(saida)
    return criados


POSICOES = {"baixo_centro", "baixo_direita", "baixo_esquerda", "topo_centro", "topo_direita"}


def numerar(arquivos, op, destino, progresso):
    pos = op.get("posicao") if op.get("posicao") in POSICOES else "baixo_centro"
    modelo = op.get("modelo") or "{n}"
    inicio = int(op.get("inicio") or 1)
    tam = 11
    criados = []
    for a in arquivos:
        doc = abrir(a)
        total = doc.page_count
        for i, pg in enumerate(doc):
            texto = modelo.replace("{n}", str(i + inicio)).replace("{total}", str(total + inicio - 1))
            r = pg.rect
            larg = pymupdf.get_text_length(texto, fontname="helv", fontsize=tam)
            x = {"centro": (r.width - larg) / 2, "direita": r.width - larg - 36,
                 "esquerda": 36}[pos.split("_")[1]]
            y = r.height - 24 if pos.startswith("baixo") else 30
            # set_rotation mexe nas coordenadas: converte o ponto da página "em pé" para o PDF
            ponto = pymupdf.Point(x, y) * pg.derotation_matrix
            pg.insert_text(ponto, texto, fontsize=tam, fontname="helv", color=(0.2, 0.2, 0.2),
                           rotate=pg.rotation)
        criados.append(salvar(doc, nome_livre(_pasta(destino, a), f"{_base(a)} (numerado)", ".pdf")))
    return criados


def marca_dagua(arquivos, op, destino, progresso):
    texto = (op.get("texto") or "").strip()
    if not texto:
        raise ErroPDF("Digite o texto da marca d'água.")
    opac = min(1.0, max(0.05, float(op.get("opacidade") or 30) / 100))
    diagonal = op.get("diagonal", True)
    criados = []
    for a in arquivos:
        doc = abrir(a)
        for i, pg in enumerate(doc):
            progresso(f"Página {i + 1} de {doc.page_count}…", i * 100 / doc.page_count)
            r = pg.rect
            tam = max(20, min(r.width, r.height) / max(4, len(texto) * 0.55))
            larg = pymupdf.get_text_length(texto, fontname="hebo", fontsize=tam)
            centro = pymupdf.Point(r.width / 2, r.height / 2)
            ponto = pymupdf.Point(centro.x - larg / 2, centro.y + tam / 3)
            morph = (centro * pg.derotation_matrix, pymupdf.Matrix(45)) if diagonal else None
            pg.insert_text(ponto * pg.derotation_matrix, texto, fontsize=tam, fontname="hebo",
                           color=(0.5, 0.5, 0.5), fill_opacity=opac, stroke_opacity=opac,
                           rotate=pg.rotation, morph=morph)
        criados.append(salvar(doc, nome_livre(_pasta(destino, a), f"{_base(a)} (marca d'água)", ".pdf")))
    return criados


def proteger(arquivos, op, destino, progresso):
    senha = op.get("senha") or ""
    if len(senha) < 4:
        raise ErroPDF("Use uma senha com pelo menos 4 caracteres.")
    if senha != (op.get("confirmar") or ""):
        raise ErroPDF("As duas senhas não são iguais.")
    criados = []
    for a in arquivos:
        doc = abrir(a)
        perm = int(pymupdf.PDF_PERM_PRINT | pymupdf.PDF_PERM_COPY | pymupdf.PDF_PERM_ACCESSIBILITY)
        criados.append(salvar(doc, nome_livre(_pasta(destino, a), f"{_base(a)} (protegido)", ".pdf"),
                              encryption=pymupdf.PDF_ENCRYPT_AES_256, owner_pw=senha, user_pw=senha,
                              permissions=perm))
    return criados


def remover_senha(arquivos, op, destino, progresso):
    criados = []
    for a in arquivos:
        doc = abrir(a, op.get("senha") or "")
        criados.append(salvar(doc, nome_livre(_pasta(destino, a), f"{_base(a)} (sem senha)", ".pdf"),
                              encryption=pymupdf.PDF_ENCRYPT_NONE))
    return criados


_cache_docs = {}


def miniatura(caminho, pagina, largura=170):
    """Imagem pequena de uma página (para a tela de Reorganizar). Devolve 'data:image/png;base64,…'."""
    import base64
    doc = _cache_docs.get(caminho)
    if doc is None:
        if len(_cache_docs) > 8:
            for d in _cache_docs.values():
                d.close()
            _cache_docs.clear()
        doc = _cache_docs[caminho] = abrir(caminho)
    pg = doc[pagina]
    zoom = largura / max(1, pg.rect.width)
    pix = pg.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False)
    return "data:image/png;base64," + base64.b64encode(pix.tobytes("png")).decode()


def reorganizar(arquivos, op, destino, progresso):
    """op["paginas"] = [[nº do arquivo, nº da página, graus a girar], …] na ordem nova.
    Páginas que não estão na lista ficam de fora. Dá para misturar páginas de vários PDFs."""
    ordem = op.get("paginas") or []
    if not ordem:
        raise ErroPDF("Nenhuma página ficou na lista.")
    docs = [abrir(a) for a in arquivos]
    novo = pymupdf.open()
    for n, (ai, pi, graus) in enumerate(ordem):
        if n % 20 == 0:
            progresso(f"Montando a página {n + 1} de {len(ordem)}…", n * 100 / len(ordem))
        origem = docs[int(ai)]
        novo.insert_pdf(origem, from_page=int(pi), to_page=int(pi))
        if graus:
            pg = novo[-1]
            pg.set_rotation((pg.rotation + int(graus)) % 360)
    for d in docs:
        d.close()
    saida = nome_livre(_pasta(destino, arquivos[0]), f"{_base(arquivos[0])} (reorganizado)", ".pdf")
    return [salvar(novo, saida)]


def assinar(arquivos, op, destino, progresso):
    """Põe a assinatura (imagem PNG com fundo transparente) no lugar escolhido na prévia."""
    import base64
    import datetime
    dado = op.get("assinatura") or ""
    if not dado.startswith("data:image"):
        raise ErroPDF("Desenhe ou escolha a sua assinatura primeiro.")
    png = base64.b64decode(dado.split(",", 1)[1])
    x, y, w = float(op.get("x", 0.6)), float(op.get("y", 0.8)), float(op.get("w", 0.3))
    prop = float(op.get("proporcao") or 0.35)           # altura / largura da assinatura
    onde = op.get("onde") or "esta"
    criados = []
    for a in arquivos:
        doc = abrir(a)
        n = doc.page_count
        alvo = range(n) if onde == "todas" else [n - 1] if onde == "ultima" else [min(max(0, int(op.get("pagina") or 0)), n - 1)]
        for i in alvo:
            pg = doc[i]
            r = pg.rect                                   # como a página aparece (já girada)
            larg = w * r.width
            vis = pymupdf.Rect(x * r.width, y * r.height, x * r.width + larg, y * r.height + larg * prop)
            caixa = vis * pg.derotation_matrix            # volta para as coordenadas do PDF
            caixa.normalize()
            pg.insert_image(caixa, stream=png, keep_proportion=True, rotate=pg.rotation, overlay=True)
            if op.get("data"):
                texto = datetime.date.today().strftime("%d/%m/%Y")
                tam = max(7.0, min(11.0, larg / 12))
                ponto = pymupdf.Point(vis.x0 + 2, vis.y1 + tam + 2) * pg.derotation_matrix
                pg.insert_text(ponto, texto, fontsize=tam, fontname="helv", color=(0.15, 0.15, 0.15), rotate=pg.rotation)
        criados.append(salvar(doc, nome_livre(_pasta(destino, a), f"{_base(a)} (assinado)", ".pdf")))
    return criados


def assinatura_de_imagem(caminho):
    """Foto ou scan de uma assinatura no papel -> PNG transparente só com a tinta, recortado."""
    import base64
    import io

    import numpy as np
    from PIL import Image, ImageOps
    with Image.open(caminho) as im:
        im = ImageOps.exif_transpose(im).convert("RGBA")
    if im.getextrema()[3][0] < 250:                      # já tem transparência: usa como está
        out = im
    else:
        rgb = np.asarray(im.convert("RGB"), dtype=np.float32)
        cinza = rgb.mean(axis=2)
        fundo = np.percentile(cinza, 90)                  # o papel
        tinta = np.clip((fundo - cinza) / max(30.0, fundo * 0.55), 0, 1)
        tinta[tinta < 0.12] = 0
        alfa = (tinta * 255).astype(np.uint8)
        cor = np.clip(rgb * 0.6, 0, 255).astype(np.uint8)  # escurece a tinta (sai mais firme no PDF)
        out = Image.fromarray(np.dstack([cor, alfa]), "RGBA")
    caixa = out.getchannel("A").point(lambda v: 255 if v > 20 else 0).getbbox()
    if not caixa:
        raise ErroPDF("Não achei a assinatura nessa imagem (use uma foto da assinatura em papel claro).")
    out = out.crop(caixa)
    out.thumbnail((1400, 700), Image.LANCZOS)
    buf = io.BytesIO()
    out.save(buf, "PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()


FERRAMENTAS = {
    "reorganizar": reorganizar, "assinar": assinar,
    "juntar": juntar, "dividir": dividir, "extrair": extrair, "remover": remover,
    "girar": girar, "comprimir": comprimir, "pdf_imagens": pdf_para_imagens,
    "imagens_pdf": imagens_para_pdf, "pdf_word": pdf_para_word, "pdf_texto": pdf_para_texto,
    "numerar": numerar, "marca": marca_dagua, "proteger": proteger, "desproteger": remover_senha,
}


def executar(ferramenta, arquivos, opcoes, destino="", progresso=None):
    f = FERRAMENTAS.get(ferramenta)
    if not f:
        raise ErroPDF("Ferramenta desconhecida.")
    arquivos = [a for a in arquivos if a]
    if not arquivos:
        raise ErroPDF("Escolha pelo menos um arquivo.")
    for a in arquivos:
        if not os.path.isfile(a):
            raise ErroPDF(f"Arquivo não encontrado: {a}")
    return f(arquivos, opcoes or {}, destino or "", progresso or (lambda *_: None))
