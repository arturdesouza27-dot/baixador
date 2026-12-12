"""Ferramentas de texto: corretor (LanguageTool), salvar como Word/PDF/TXT e transcrever áudio em texto.

As outras (contar palavras, maiúsculas, limpar, comparar, referência ABNT) rodam na própria tela.
"""
import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request

LT_URL = "https://api.languagetool.org/v2/check"
LT_MAX = 18000            # o serviço grátis aceita até ~20 mil caracteres por pedido


class ErroTexto(Exception):
    pass


def _pedacos(texto, maximo=LT_MAX):
    """Corta em pedaços que terminam em fim de parágrafo (ou de frase), guardando onde cada um começa."""
    i, n = 0, len(texto)
    while i < n:
        fim = min(n, i + maximo)
        if fim < n:
            corte = max(texto.rfind("\n", i, fim), texto.rfind(". ", i, fim))
            if corte > i + maximo // 3:
                fim = corte + 1
        yield i, texto[i:fim]
        i = fim


def corrigir(texto, idioma="pt-BR"):
    """Ortografia, gramática e estilo pelo LanguageTool. Devolve a lista de problemas com sugestões."""
    texto = texto or ""
    if not texto.strip():
        raise ErroTexto("Escreva ou cole um texto primeiro.")
    if len(texto) > LT_MAX * 6:
        raise ErroTexto("Texto muito grande para corrigir de uma vez (máx. ~100 mil caracteres). Corrija por partes.")
    achados = []
    for ini, parte in _pedacos(texto):
        dados = urllib.parse.urlencode({"text": parte, "language": idioma or "pt-BR",
                                        "enabledOnly": "false"}).encode()
        req = urllib.request.Request(LT_URL, data=dados, headers={"User-Agent": "Baixador",
                                                                   "Accept": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=40) as r:  # noqa: S310 (endereço fixo)
                resp = json.load(r)
        except urllib.error.HTTPError as e:
            if e.code == 429:
                raise ErroTexto("O corretor pediu uma pausa (muitos pedidos). Tente de novo em 1 minuto.") from e
            if e.code == 413:
                raise ErroTexto("Texto grande demais para o corretor grátis. Corrija por partes.") from e
            raise ErroTexto(f"O corretor respondeu com erro {e.code}. Tente mais tarde.") from e
        except Exception as e:  # noqa: BLE001
            raise ErroTexto("Sem internet, ou o corretor não respondeu. Tente mais tarde.") from e
        for m in resp.get("matches") or []:
            regra = m.get("rule") or {}
            cat = ((regra.get("category") or {}).get("id") or "").upper()
            tipo = ("ortografia" if regra.get("issueType") == "misspelling" or cat == "TYPOS"
                    else "estilo" if cat in ("STYLE", "REDUNDANCY", "REPETITIONS_STYLE", "COLLOQUIALISMS")
                    else "pontuação" if cat in ("PUNCTUATION", "TYPOGRAPHY") else "gramática")
            achados.append({"ini": ini + int(m.get("offset") or 0), "tam": int(m.get("length") or 0),
                            "msg": m.get("message") or "", "curta": m.get("shortMessage") or "",
                            "sugestoes": [x.get("value", "") for x in (m.get("replacements") or [])[:6]],
                            "tipo": tipo})
    achados.sort(key=lambda a: a["ini"])
    return achados


def nome_livre(pasta, base, ext):
    base = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", base or "").strip(" .") or "texto"
    caminho = os.path.join(pasta, base + ext)
    n = 2
    while os.path.exists(caminho):
        caminho = os.path.join(pasta, f"{base} ({n}){ext}")
        n += 1
    return caminho


def titulo_do_texto(texto):
    for linha in (texto or "").splitlines():
        linha = linha.strip()
        if linha:
            return re.sub(r"\s+", " ", linha)[:60].rstrip(" .,;:")
    return "texto"


def salvar(texto, formato, pasta, nome=""):
    """Salva o texto como .docx, .pdf ou .txt. Parágrafos = linhas separadas."""
    texto = (texto or "").replace("\r\n", "\n")
    if not texto.strip():
        raise ErroTexto("Não tem texto para salvar.")
    os.makedirs(pasta, exist_ok=True)
    base = nome or titulo_do_texto(texto)
    if formato == "txt":
        destino = nome_livre(pasta, base, ".txt")
        with open(destino, "w", encoding="utf-8-sig", newline="\r\n") as f:
            f.write(texto)
        return destino
    if formato == "docx":
        import docx
        from docx.shared import Pt
        doc = docx.Document()
        estilo = doc.styles["Normal"]
        estilo.font.name = "Calibri"
        estilo.font.size = Pt(12)
        for par in texto.split("\n"):
            doc.add_paragraph(par)
        destino = nome_livre(pasta, base, ".docx")
        doc.save(destino)
        return destino
    if formato == "pdf":
        import html as h

        import pymupdf
        corpo = "".join(f"<p style='margin:0 0 6pt 0'>{h.escape(p) or '&nbsp;'}</p>" for p in texto.split("\n"))
        story = pymupdf.Story(f"<div style='font-family: sans-serif; font-size: 12pt; line-height: 1.5'>{corpo}</div>")
        destino = nome_livre(pasta, base, ".pdf")
        escritor = pymupdf.DocumentWriter(destino)
        pagina = pymupdf.paper_rect("a4")
        area = pagina + (85, 85, -57, -57)           # margens ABNT: 3 cm em cima/esquerda, 2 cm embaixo/direita
        mais = 1
        while mais:
            dev = escritor.begin_page(pagina)
            mais, _ = story.place(area)
            story.draw(dev)
            escritor.end_page()
        escritor.close()
        return destino
    raise ErroTexto("Formato desconhecido.")


# ------------------------------------------------------------------ transcrever (áudio/vídeo -> texto)
def _paragrafos(falas, pausa=1.6, max_car=700):
    """Junta as falas em parágrafos: começa outro numa pausa longa ou quando o parágrafo fica grande."""
    pars, atual, fim_ant = [], "", None
    for f in falas:
        t = (f.get("texto") or "").strip()
        if not t:
            continue
        if atual and ((fim_ant is not None and f["ini"] - fim_ant >= pausa) or len(atual) > max_car):
            pars.append(atual)
            atual = ""
        atual = (atual + " " + t).strip()
        fim_ant = f["fim"]
    if atual:
        pars.append(atual)
    return pars


def _hora(t):
    t = int(t)
    return f"{t // 3600}:{t // 60 % 60:02d}:{t % 60:02d}" if t >= 3600 else f"{t // 60}:{t % 60:02d}"


def transcrever_arquivos(arquivos, op, destino, progresso, cancelado):
    """Ferramenta "Transcrever áudio": vídeo ou áudio -> texto (Word e/ou .txt), com a mesma IA da legenda."""
    import legendas
    from conversor import tipo_de
    lista = [a for a in arquivos if tipo_de(a) in ("video", "audio")]
    if not lista:
        raise ErroTexto("Escolha um áudio ou vídeo (reunião, aula, entrevista, mensagem de voz…).")
    criados = []
    for n, a in enumerate(lista, 1):
        rot = f"[{n}/{len(lista)}] " if len(lista) > 1 else ""

        def prog(t, p=None, rot=rot):
            progresso(rot + t.replace("Ouvindo o vídeo", "Ouvindo"), p)
        try:
            falas, _ = legendas.transcrever(a, op.get("qualidade") or "bom", op.get("idioma") or "auto", False, prog, cancelado)
        except legendas.ErroLegenda as e:
            raise ErroTexto(str(e)) from e
        if not falas:
            raise ErroTexto(f"Não ouvi fala em “{os.path.basename(a)}”.")
        if op.get("tempos"):
            pars = [f"[{_hora(f['ini'])}] {f['texto'].strip()}" for f in falas if f.get("texto", "").strip()]
        else:
            pars = _paragrafos(falas)
        texto = "\n".join(pars)
        pasta = destino or os.path.dirname(os.path.abspath(a))
        base = os.path.splitext(os.path.basename(a))[0] + " (transcrição)"
        saida = op.get("saida") or "docx"
        for fmt in (("docx", "txt") if saida == "os_dois" else (saida,)):
            criados.append(salvar(texto, fmt, pasta, base))
    return criados
