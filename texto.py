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



def ler_arquivo(caminho, maximo=2_000_000):
    ext = os.path.splitext(caminho)[1].lower()
    if ext in (".txt", ".md", ".csv", ".srt", ".vtt", ".html", ".htm"):
        dados = open(caminho, "rb").read(maximo * 2)
        for cod in ("utf-8-sig", "cp1252", "latin-1"):
            try:
                t = dados.decode(cod)
                break
            except UnicodeDecodeError:
                continue
        if ext in (".html", ".htm"):
            t = re.sub(r"(?s)<(script|style).*?</\1>", "", t)
            t = re.sub(r"<br\s*/?>|</p>|</h\d>|</li>", "\n", t, flags=re.I)
            t = re.sub(r"<[^>]+>", "", t)
        return t[:maximo]
    if ext == ".docx":
        from docx import Document
        doc = Document(caminho)
        linhas = []
        for p in doc.paragraphs:
            t = p.text.strip()
            nome = (p.style.name or "") if p.style is not None else ""
            m = re.match(r"(Heading|Título)\s*(\d)", nome)
            if t and m and int(m.group(2)) <= 3:
                t = "#" * int(m.group(2)) + " " + t
            linhas.append(t)
        return re.sub(r"\n{3,}", "\n\n", "\n".join(linhas)).strip()[:maximo]
    if ext == ".pdf":
        import fitz
        with fitz.open(caminho) as d:
            t = "\n".join(p.get_text() for p in d)
        if not t.strip():
            raise ErroTexto("Esse PDF é só imagem (escaneado): não tem texto para ler.")
        return t[:maximo]
    if ext in (".odt", ".rtf", ".doc"):
        import tempfile
        import office
        pasta = tempfile.mkdtemp(prefix="bx_txt_")
        saida = os.path.join(pasta, "t.docx")
        office.converter(caminho, saida, "docx")
        return ler_arquivo(saida, maximo)
    raise ErroTexto("Esse tipo de arquivo não tem texto que eu consiga ler. Use .docx, .txt ou .pdf.")

# ================================================================= parafrasear (sem internet)
# Sinônimos do dicionário do LibreOffice (modelos/sinonimos.json.gz). Troca só onde é seguro:
# conectivos ("porém" → "contudo"), substantivos depois de artigo, adjetivos com final típico e
# verbos no infinitivo. O resto fica marcado para você escolher clicando.
_SIN = None

CONECTIVOS = [
    ["porém", "contudo", "entretanto", "no entanto", "todavia"],
    ["além disso", "ademais", "além do mais"],
    ["portanto", "por isso", "dessa forma", "desse modo", "sendo assim"],
    ["porque", "pois", "já que", "uma vez que"],
    ["atualmente", "hoje em dia", "nos dias de hoje"],
    ["primeiramente", "em primeiro lugar", "antes de tudo"],
    ["finalmente", "por fim", "por último"],
    ["ou seja", "isto é", "quer dizer"],
    ["embora", "ainda que", "mesmo que"],
    ["apesar de", "mesmo com", "a despeito de"],
    ["de acordo com", "segundo", "conforme"],
    ["em resumo", "em suma", "resumindo"],
    ["por causa do", "devido ao", "em razão do"],
    ["por causa da", "devido à", "em razão da"],
    ["com o objetivo de", "a fim de", "com a finalidade de"],
    ["muito importante", "fundamental", "essencial"],
    ["por exemplo", "a exemplo disso"],
    ["cada vez mais", "progressivamente"],
    ["é necessário", "é preciso", "é fundamental"],
    ["de forma", "de modo", "de maneira"],
]
_SO_DESTINO = {"segundo", "conforme", "pois", "fundamental", "essencial", "resumindo"}  # ambíguos: não troca a partir deles
_DETERM = set("o a os as um uma uns umas do da dos das no na nos nas ao à aos às pelo pela pelos pelas este esta estes estas "
              "esse essa esses essas aquele aquela aqueles aquelas seu sua seus suas meu minha meus minhas nosso nossa nossos "
              "nossas cada outro outra outros outras muitos muitas poucos poucas vários várias algum alguma alguns algumas "
              "nenhum nenhuma todos todas certos certas tais diversos diversas".split())
_PARADAS = _DETERM | set("e é de em que se por para com sem como mas ou mais menos muito muita muitos muitas ele ela eles elas "
                         "eu você nós isso isto há ser ter foi era são está estão também já não sim quando onde porque pois "
                         "entre sobre até depois antes todo toda todos todas me te lhe nos vos ainda bem mal só".split())
# trocas escolhidas à mão para as palavras mais comuns em trabalhos e redações. Só estas (e os
# conectivos) são trocadas sozinhas; o dicionário do LibreOffice vira sugestão ao clicar, porque ele não
# sabe o sentido da frase ("educação" pode virar "cortesia").
PREFERIDOS = {
    # substantivos
    "problema": ["desafio", "obstáculo"], "aluno": ["estudante"], "pessoa": ["indivíduo", "cidadão"],
    "escola": ["instituição de ensino", "colégio"], "sociedade": ["coletividade", "população"],
    "governo": ["poder público", "Estado"], "trabalho": ["emprego", "ocupação"], "estudo": ["levantamento", "trabalho"],
    "pesquisa": ["investigação", "análise"], "ideia": ["concepção", "noção", "proposta"], "causa": ["motivo", "razão", "origem"],
    "efeito": ["impacto", "resultado"], "impacto": ["efeito", "reflexo"], "resultado": ["efeito", "desfecho"],
    "objetivo": ["propósito", "intuito"], "forma": ["maneira"], "jeito": ["modo"], "modo": ["jeito"], "maneira": ["forma"],
    "mudança": ["transformação", "alteração", "modificação"], "aumento": ["crescimento", "elevação"],
    "crescimento": ["aumento", "avanço", "expansão"], "avanço": ["progresso", "desenvolvimento"],
    "dificuldade": ["barreira", "adversidade"], "falta": ["ausência", "carência", "escassez"],
    "situação": ["cenário", "contexto", "conjuntura"], "contexto": ["cenário", "panorama"], "cenário": ["panorama", "contexto"],
    "solução": ["saída", "alternativa", "resposta"], "aspecto": ["ponto", "elemento", "fator"], "fator": ["elemento", "aspecto"],
    "questão": ["temática", "problemática"], "tema": ["assunto", "tópico"], "assunto": ["tema", "tópico"],
    "exemplo": ["caso"], "lugar": ["local", "espaço"], "país": ["território nacional"], "mundo": ["planeta"],
    "cidadão": ["indivíduo"], "população": ["sociedade", "coletividade"], "direito": ["garantia", "prerrogativa"],
    "dever": ["obrigação", "compromisso"], "papel": ["função"], "função": ["papel", "atribuição"],
    "meio": ["instrumento", "recurso"], "ferramenta": ["instrumento", "recurso"], "recurso": ["meio", "instrumento"],
    "importância": ["relevância", "valor"], "necessidade": ["urgência", "demanda"],
    "busca": ["procura"], "uso": ["utilização", "emprego"], "acesso": ["ingresso", "entrada"], "ajuda": ["auxílio", "apoio", "suporte"],
    "apoio": ["suporte", "auxílio", "amparo"], "conhecimento": ["saber", "entendimento"], "opinião": ["ponto de vista", "visão"],
    "conclusão": ["desfecho", "fechamento"], "começo": ["início", "princípio"], "início": ["começo", "princípio"],
    "fim": ["final", "término"], "final": ["término", "desfecho"], "parte": ["parcela", "porção"], "grupo": ["conjunto", "coletivo"],
    "violência": ["agressividade", "brutalidade"], "saúde": ["bem-estar"], "educação": ["ensino", "formação"],
    "ensino": ["educação", "formação"], "empresa": ["companhia", "organização"], "cidade": ["município"],
    "criança": ["menor"], "jovem": ["adolescente"], "família": ["núcleo familiar"], "trabalhador": ["profissional", "funcionário"],
    "qualidade": ["excelência", "padrão"], "quantidade": ["volume", "número"], "valor": ["importância", "relevância"],
    "risco": ["perigo", "ameaça"], "perigo": ["risco", "ameaça"], "desenvolvimento": ["progresso", "crescimento", "evolução"],
    "tecnologia": ["inovação tecnológica"], "internet": ["rede"], "futuro": ["porvir", "amanhã"], "passado": ["outrora", "antigamente"],
    "desafio": ["obstáculo", "dificuldade"], "oportunidade": ["chance", "possibilidade"], "possibilidade": ["chance", "oportunidade"],
    "vantagem": ["benefício", "ponto positivo"], "desvantagem": ["ponto negativo", "prejuízo"], "benefício": ["vantagem", "ganho"],
    "prejuízo": ["dano", "perda"], "dano": ["prejuízo", "estrago"], "motivo": ["razão", "causa"], "razão": ["motivo", "causa"],
    "autor": ["escritor"], "texto": ["escrito"], "livro": ["obra"], "obra": ["trabalho", "produção"],
    # adjetivos
    "importante": ["relevante", "essencial", "significativo"], "grande": ["amplo", "expressivo", "considerável"],
    "pequeno": ["reduzido", "modesto"], "rápido": ["ágil", "veloz"], "lento": ["vagaroso", "demorado"],
    "difícil": ["complexo", "árduo", "desafiador"], "fácil": ["simples", "acessível"], "bom": ["positivo", "adequado", "benéfico"],
    "ruim": ["negativo", "prejudicial"], "necessário": ["imprescindível", "indispensável"], "possível": ["viável", "plausível"],
    "principal": ["central", "primordial"], "atual": ["contemporâneo", "vigente"], "novo": ["recente", "inovador"],
    "antigo": ["remoto", "tradicional"], "claro": ["evidente", "nítido"], "certo": ["correto", "adequado"],
    "errado": ["incorreto", "equivocado"], "grave": ["sério", "preocupante"], "bonito": ["belo", "lindo"], "feio": ["desagradável"],
    "diferente": ["distinto", "diverso"], "igual": ["idêntico", "semelhante"], "parecido": ["semelhante", "similar"],
    "forte": ["intenso", "potente"], "fraco": ["frágil", "débil"], "simples": ["fácil", "descomplicado"], "complexo": ["complicado", "intrincado"],
    "comum": ["frequente", "habitual"], "raro": ["incomum", "escasso"], "social": ["coletivo", "comunitário"],
    "humano": ["pessoal"], "essencial": ["fundamental", "indispensável"], "fundamental": ["essencial", "primordial"],
    "relevante": ["importante", "significativo"], "eficiente": ["eficaz", "produtivo"], "eficaz": ["eficiente", "efetivo"],
    "negativo": ["prejudicial", "nocivo"], "positivo": ["benéfico", "favorável"], "enorme": ["imenso", "gigantesco"],
    "pobre": ["carente", "humilde"], "rico": ["abastado", "próspero"], "feliz": ["contente", "alegre"], "triste": ["infeliz", "abatido"],
    "seguro": ["protegido", "confiável"], "perigoso": ["arriscado", "nocivo"], "útil": ["proveitoso", "vantajoso"],
    "grandes": ["amplos", "expressivos", "consideráveis"],
    # verbos no infinitivo
    "mostrar": ["evidenciar", "demonstrar", "apresentar"], "usar": ["utilizar", "empregar"], "utilizar": ["usar", "empregar"],
    "ajudar": ["auxiliar", "contribuir com", "apoiar"], "desenvolver": ["aprimorar", "elaborar", "promover"],
    "analisar": ["examinar", "avaliar"], "mudar": ["transformar", "alterar", "modificar"], "aumentar": ["ampliar", "elevar", "intensificar"],
    "diminuir": ["reduzir", "atenuar"], "reduzir": ["diminuir", "atenuar"], "garantir": ["assegurar"], "fazer": ["realizar", "executar"],
    "realizar": ["fazer", "executar"], "falar": ["abordar", "tratar"], "dizer": ["afirmar", "declarar"], "pensar": ["refletir", "considerar"],
    "ver": ["observar", "notar", "perceber"], "começar": ["iniciar"], "iniciar": ["começar"], "terminar": ["concluir", "finalizar"],
    "melhorar": ["aprimorar", "aperfeiçoar"], "criar": ["elaborar", "conceber", "desenvolver"], "precisar": ["necessitar"],
    "conseguir": ["obter", "alcançar"], "acontecer": ["ocorrer", "suceder"], "afetar": ["impactar", "atingir", "prejudicar"],
    "resolver": ["solucionar", "sanar"], "participar": ["tomar parte", "envolver-se"],
    "combater": ["enfrentar", "conter"], "evitar": ["prevenir", "impedir"], "permitir": ["possibilitar", "viabilizar"],
    "causar": ["provocar", "gerar", "ocasionar"], "gerar": ["produzir", "provocar"], "explicar": ["esclarecer", "elucidar"],
    "entender": ["compreender", "perceber"], "compreender": ["entender"], "aprender": ["assimilar"], "ensinar": ["instruir", "educar"],
    "receber": ["obter", "ganhar"], "dar": ["oferecer", "conceder"], "oferecer": ["proporcionar", "disponibilizar"],
    "buscar": ["procurar", "almejar"], "procurar": ["buscar"], "encontrar": ["achar", "localizar"], "colocar": ["pôr", "inserir"],
    "tirar": ["retirar", "remover"], "manter": ["preservar", "conservar"], "proteger": ["resguardar", "preservar"],
    "destruir": ["arruinar", "devastar"], "construir": ["edificar", "erguer"], "acreditar": ["crer", "confiar"],
    "precisa": None, "existir": ["haver"], "possuir": ["ter", "dispor de"], "ter": None, "deixar": ["permitir"],
    "apresentar": ["mostrar", "expor"], "abordar": ["tratar", "discutir"], "discutir": ["debater", "abordar"],
    "defender": ["sustentar", "advogar"], "afirmar": ["declarar", "sustentar"], "destacar": ["ressaltar", "salientar", "enfatizar"],
    "considerar": ["levar em conta", "ponderar"], "promover": ["fomentar", "estimular"], "incentivar": ["estimular", "fomentar"],
    "contribuir": ["colaborar", "cooperar"],
    # advérbios
    "muito": ["bastante"], "hoje": ["atualmente"], "sempre": ["constantemente", "continuamente"], "nunca": ["jamais"],
    "rapidamente": ["velozmente", "prontamente"], "principalmente": ["sobretudo", "especialmente"],
    "basicamente": ["essencialmente", "fundamentalmente"], "realmente": ["de fato", "efetivamente"],
    "geralmente": ["normalmente", "em geral"], "também": ["igualmente"], "somente": ["apenas", "unicamente"], "apenas": ["somente", "só"],
    "logo": ["em seguida"], "depois": ["posteriormente", "em seguida"], "antes": ["anteriormente", "previamente"],
    "infelizmente": ["lamentavelmente"], "claramente": ["evidentemente", "nitidamente"], "totalmente": ["completamente", "inteiramente"],
}
PREFERIDOS = {k: v for k, v in PREFERIDOS.items() if v}
# verbos conjugados (3ª pessoa): só trocam quando não vêm depois de artigo ("a ajuda" é substantivo)
VERBOS = {
    "mostra": ["evidencia", "demonstra"], "mostram": ["evidenciam", "demonstram"], "ajuda": ["auxilia"],
    "ajudam": ["auxiliam"], "precisa": ["necessita"], "precisam": ["necessitam"], "permite": ["possibilita", "viabiliza"],
    "permitem": ["possibilitam", "viabilizam"], "causa": ["provoca", "gera", "ocasiona"], "causam": ["provocam", "geram"],
    "afeta": ["impacta", "atinge"], "afetam": ["impactam", "atingem"], "usa": ["utiliza", "emprega"], "usam": ["utilizam", "empregam"],
    "faz": ["realiza"], "fazem": ["realizam"], "acontece": ["ocorre"], "acontecem": ["ocorrem"], "diz": ["afirma", "declara"],
    "dizem": ["afirmam", "declaram"], "aumenta": ["amplia", "eleva"], "aumentam": ["ampliam", "elevam"],
    "diminui": ["reduz"], "diminuem": ["reduzem"], "garante": ["assegura"], "garantem": ["asseguram"], "gera": ["produz", "provoca"],
    "geram": ["produzem", "provocam"], "deve": ["precisa"], "devem": ["precisam"], "pode": ["consegue"], "podem": ["conseguem"],
    "existe": ["há"], "existem": ["há"], "possui": ["tem", "dispõe de"], "possuem": ["têm", "dispõem de"],
    "apresenta": ["expõe", "mostra"], "apresentam": ["expõem", "mostram"], "busca": ["procura", "almeja"], "buscam": ["procuram", "almejam"],
    "contribui": ["colabora"], "contribuem": ["colaboram"], "destaca": ["ressalta", "salienta"], "destacam": ["ressaltam", "salientam"],
    "afirma": ["declara", "sustenta"], "afirmam": ["declaram", "sustentam"],
    "oferecemos": ["proporcionamos"], "oferece": ["proporciona", "disponibiliza"], "oferecem": ["proporcionam", "disponibilizam"],
    "participa": ["toma parte"], "resolve": ["soluciona"], "resolvem": ["solucionam"], "sofrem": ["padecem", "enfrentam dificuldades"],
    "sofre": ["padece"], "recebem": ["ganham"], "recebe": ["ganha"], "trabalham": ["atuam"], "trabalha": ["atua"],
}

_ADJ = re.compile(r"(oso|osa|osos|osas|vel|veis|ivo|iva|ivos|ivas|ente|entes|ante|antes|ico|ica|icos|icas|al|ais|ário|ária)$")
_FEM_DET = set("a as uma umas da das na nas à às pela pelas esta estas essa essas aquela aquelas sua suas minha minhas nossa nossas outra outras "
                "muitas poucas várias alguma algumas nenhuma todas certas diversas".split())


def _genero_det(d):
    return "f" if d in _FEM_DET else ("-" if d in ("cada", "tais") else "m")


def _genero(x):
    x = x.split()[0]
    x = re.sub(r"(?<=[aeiouão])s$", "", x)
    if re.search(r"(a|ade|ção|são|gem|ice|ência|ância)$", x) and not re.search(r"(ema|ama|eta|ista)$", x):
        return "f"
    if re.search(r"((?<!ã)o|or|ema|ama|ismo|mento|ço)$", x):
        return "m"
    return "?"


def _sinonimos():
    global _SIN
    if _SIN is None:
        import gzip
        import sys
        bases = [getattr(sys, "_MEIPASS", ""), os.path.dirname(sys.executable), os.path.dirname(os.path.abspath(__file__))]
        for b in bases:
            c = os.path.join(b, "modelos", "sinonimos.json.gz")
            if b and os.path.exists(c):
                with gzip.open(c, "rt", encoding="utf-8") as f:
                    _SIN = json.load(f)
                break
        else:
            raise ErroTexto("A lista de sinônimos não veio junto com o app. Reinstale o Baixador.")
    return _SIN


def _fem(x):
    w, _, resto = x.partition(" ")
    if w.endswith("o"):
        w = w[:-1] + "a"
    elif w.endswith("or"):
        w = w + "a"
    elif not (w[-1] in "elz" or w.endswith("ente") or w.endswith("ante") or w.endswith("ista")):
        return None
    return (w + " " + resto).strip()


def _plural(x):
    w, _, resto = x.partition(" ")
    if w.endswith("ão"):
        return None
    if w.endswith("al"):
        w = w[:-2] + "ais"
    elif w.endswith("vel"):
        w = w[:-3] + "veis"
    elif w[-1] in "aeiouéêó":
        w = w + "s"
    elif w[-1] in "rz":
        w = w + "es"
    elif w.endswith("m"):
        w = w[:-1] + "ns"
    else:
        return None
    return (w + " " + resto).strip()


def _flexionar(p, D):
    """Sinônimos de p no dicionário D, já no mesmo gênero e número (casas → residências; bonita → bela)."""
    if p in D:
        return list(D[p])
    tentativas = []
    if p.endswith("a"):
        tentativas.append((p[:-1] + "o", _fem))
    if p.endswith("s"):
        tentativas.append((p[:-1], _plural))
    if p.endswith("es"):
        tentativas.append((p[:-2], _plural))
    if p.endswith("ais"):
        tentativas.append((p[:-3] + "al", _plural))
    if p.endswith("veis"):
        tentativas.append((p[:-4] + "vel", _plural))
    if p.endswith("as"):
        tentativas.append((p[:-2] + "o", lambda x: _plural(_fem(x)) if _fem(x) else None))
    for base, f in tentativas:
        if base in D:
            return [y for y in (f(x) for x in D[base]) if y]
    return []


def _caixa(modelo, x):
    if modelo.isupper() and len(modelo) > 1:
        return x.upper()
    return x[0].upper() + x[1:] if modelo[0].isupper() else x


def parafrasear(texto, forca="media"):
    """Devolve pedaços [{t, o?, alt?}]: t é o texto final; o é o original quando foi trocado;
    alt são outras opções para o usuário escolher clicando."""
    import random
    if not texto.strip():
        raise ErroTexto("Escreva ou cole um texto primeiro.")
    SIN = _sinonimos()
    S, rank = SIN["s"], SIN["f"]
    chance = {"leve": 0.4, "media": 0.7, "forte": 1.0}.get(forca, 0.7)
    rnd = random.Random(len(texto))
    fontes = sorted({c for g in CONECTIVOS for c in g if c not in _SO_DESTINO}, key=len, reverse=True)
    rx = re.compile(r"(?<![\wÀ-ÿ])(" + "|".join(re.escape(c) for c in fontes) + r")(?![\wÀ-ÿ])", re.I)
    out = []
    usadas = {}

    def real(x):
        return " " in x or rank.get(x, 99999) <= 40000 or x in S

    def junta(t):
        if out and "o" not in out[-1] and "alt" not in out[-1]:
            out[-1]["t"] += t
        else:
            out.append({"t": t})

    def palavras(trecho):
        toks = re.findall(r"[A-Za-zÀ-ÿ]+(?:-[A-Za-zÀ-ÿ]+)*|[^A-Za-zÀ-ÿ]+", trecho)
        ant, gctx = "", "?"
        ini = not out or bool(re.search(r"[.!?:\n]\s*$", "".join(x["t"] for x in out[-2:])))
        for tk in toks:
            if not tk[0].isalpha():
                junta(tk)
                if re.search(r"[.!?:\n]", tk):
                    ini, gctx = True, "?"
                continue
            lw = tk.lower()
            proprio = tk[0].isupper() and not ini
            ini = False
            if lw in _DETERM:
                gctx = _genero_det(lw)
            if len(lw) < 3 or proprio or lw in _PARADAS:
                junta(tk); ant = lw; continue
            det = ant in _DETERM
            auto = [] if det else list(VERBOS.get(lw, []))
            if not auto:
                auto = PREFERIDOS.get(lw) or [x for x in _flexionar(lw, PREFERIDOS) if real(x)]
            curada = lw in VERBOS or bool(_flexionar(lw, PREFERIDOS))
            sugest = [] if curada else [x for x in _flexionar(lw, S) if real(x) and rank.get(x.split()[0], 99999) <= 25000]
            if det:                     # depois de artigo é substantivo: mantém o gênero
                g = _genero_det(ant)
                if g != "-":
                    auto = [x for x in auto if _genero(x) in (g, "?")]
                    sugest = [x for x in sugest if _genero(x) == g]
            if not det and lw not in VERBOS and lw[-1] not in "oa" and not lw.endswith(("os", "as")):
                # adjetivo que não muda (grave, difícil): o sinônimo concorda com o artigo mais próximo
                auto = [x if not re.search(r"o$", x.split()[0]) else (_fem(x) if gctx == "f" else x if gctx == "m" else None) for x in auto]
                auto = [x for x in auto if x]
            auto = [x for x in auto if x != lw]
            todas = list(dict.fromkeys(auto + [x for x in sugest if x != lw]))[:7]
            if auto and rnd.random() < chance:
                k = usadas.get(lw, 0); usadas[lw] = k + 1          # palavra repetida: varia a troca
                novo = auto[k % len(auto)]
                out.append({"t": _caixa(tk, novo), "o": tk, "alt": [_caixa(tk, x) for x in todas if x != novo]})
            elif todas:
                out.append({"t": tk, "alt": [_caixa(tk, x) for x in todas]})
            else:
                junta(tk)
            ant = lw

    pos = 0
    for m in rx.finditer(texto):
        palavras(texto[pos:m.start()])
        orig = m.group(0)
        grupo = next(g for g in CONECTIVOS if orig.lower() in g)
        outras = [x for x in grupo if x != orig.lower()]
        if rnd.random() < max(chance, 0.6):
            esc = outras[rnd.randrange(len(outras))]
            out.append({"t": _caixa(orig, esc), "o": orig, "alt": [_caixa(orig, x) for x in grupo if x != esc]})
        else:
            out.append({"t": orig, "alt": [_caixa(orig, x) for x in outras]})
        pos = m.end()
    palavras(texto[pos:])
    return out


# ================================================================= trabalho ABNT pronto (Word)
# Regras da NBR 14724 (trabalhos acadêmicos), 6024 (títulos numerados), 6027 (sumário) e 10520 (citações).
_SEM_NUMERO = ("RESUMO", "ABSTRACT", "RESUMEN", "AGRADECIMENTOS", "AGRADECIMENTO", "DEDICATÓRIA", "EPÍGRAFE",
               "REFERÊNCIAS", "REFERÊNCIAS BIBLIOGRÁFICAS", "BIBLIOGRAFIA", "GLOSSÁRIO", "SUMÁRIO")
_PRE = ("RESUMO", "ABSTRACT", "RESUMEN", "AGRADECIMENTOS", "AGRADECIMENTO", "DEDICATÓRIA", "EPÍGRAFE")
_SECOES = {"introdução", "desenvolvimento", "conclusão", "conclusões", "considerações finais", "metodologia", "objetivos",
           "objetivo", "objetivo geral", "objetivos específicos", "justificativa", "referencial teórico", "fundamentação teórica",
           "revisão de literatura", "resultados", "discussão", "resultados e discussão", "referências", "referências bibliográficas",
           "bibliografia", "resumo", "abstract", "agradecimentos", "dedicatória", "epígrafe", "glossário", "hipótese", "hipóteses",
           "problema de pesquisa", "materiais e métodos", "análise dos dados", "estudo de caso", "apêndice", "anexo"}
_RX_NUM = re.compile(r"^(\d+(?:\.\d+){0,3})\.?\s+(\S.{0,118})$")


def _maiusc(s):
    letras = [c for c in s if c.isalpha()]
    return len(letras) >= 3 and all(c.isupper() for c in letras)


def estrutura(texto):
    """Lê o texto e separa títulos, parágrafos, citações longas e referências.
    Títulos: linhas que começam com #, ##, ### ; ou com número (1 Introdução, 2.1 Métodos);
    ou escritas TODAS EM MAIÚSCULAS. Citação longa: parágrafo que começa com >."""
    blocos, em_ref = [], False
    for linha in (texto or "").replace("\r\n", "\n").split("\n"):
        t = linha.strip()
        if not t:
            continue
        nivel, titulo = 0, None
        m = re.match(r"^(#{1,3})\s+(.+)$", t)
        if m:
            nivel, titulo = len(m.group(1)), m.group(2).strip()
        elif _RX_NUM.match(t) and not re.search(r"[.;:,]$", t) and len(t) <= 120:
            m = _RX_NUM.match(t)
            nivel, titulo = m.group(1).count(".") + 1, m.group(2).strip()
        elif _maiusc(t) and len(t) <= 100 and not t.endswith("."):
            nivel, titulo = 1, t
        elif re.sub(r"[:\s]+$", "", t).lower() in _SECOES:
            nivel, titulo = 1, re.sub(r"[:\s]+$", "", t)
        if titulo:
            titulo = re.sub(r"^\d+(?:\.\d+)*\.?\s+", "", titulo).strip()
            chave = titulo.upper().rstrip(":")
            if chave == "SUMÁRIO":
                continue
            especial = chave in _SEM_NUMERO or chave.startswith(("APÊNDICE", "ANEXO"))
            em_ref = chave in ("REFERÊNCIAS", "REFERÊNCIAS BIBLIOGRÁFICAS", "BIBLIOGRAFIA")
            blocos.append({"tipo": "titulo", "nivel": 1 if especial else min(nivel, 3), "texto": titulo,
                           "especial": especial, "pre": chave in _PRE})
        elif em_ref:
            blocos.append({"tipo": "ref", "texto": t})
        elif t.startswith(">"):
            blocos.append({"tipo": "citacao", "texto": t.lstrip("> ").strip()})
        else:
            blocos.append({"tipo": "par", "texto": t})
    return blocos


def _campo(par, instrucao, texto_previo=""):
    """Campo do Word (PAGE, TOC…) dentro de um parágrafo."""
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    def fld(tipo):
        r = par.add_run()
        f = OxmlElement("w:fldChar")
        f.set(qn("w:fldCharType"), tipo)
        if tipo == "begin":
            f.set(qn("w:dirty"), "true")
        r._r.append(f)
        return r
    fld("begin")
    r = par.add_run()
    it = OxmlElement("w:instrText")
    it.set(qn("xml:space"), "preserve")
    it.text = f" {instrucao} "
    r._r.append(it)
    fld("separate")
    par.add_run(texto_previo)
    fld("end")


def _fonte_estilo(estilo, nome, tam, negrito=None, caixa_alta=None):
    from docx.oxml.ns import qn
    from docx.shared import Pt, RGBColor
    estilo.font.name = nome
    estilo.font.size = Pt(tam)
    estilo.font.color.rgb = RGBColor(0, 0, 0)
    if negrito is not None:
        estilo.font.bold = negrito
    if caixa_alta is not None:
        estilo.font.all_caps = caixa_alta
    estilo.font.italic = False
    rpr = estilo.element.get_or_add_rPr()
    rf = rpr.find(qn("w:rFonts"))
    if rf is None:
        from docx.oxml import OxmlElement
        rf = OxmlElement("w:rFonts")
        rpr.append(rf)
    for a in ("w:ascii", "w:hAnsi", "w:eastAsia", "w:cs"):
        rf.set(qn(a), nome)
    for a in ("w:asciiTheme", "w:hAnsiTheme", "w:eastAsiaTheme", "w:cstheme"):
        if rf.get(qn(a)) is not None:
            del rf.attrib[qn(a)]


def _linhas_estimadas(s, por_linha=40):
    return max(1, -(-len(s) // por_linha))


def trabalho_abnt(texto, dados, pasta):
    """Cria o trabalho em Word, já nas normas: capa, folha de rosto, resumo, sumário, texto com títulos
    numerados, citações longas e referências em ordem alfabética. Devolve o caminho do .docx."""
    try:
        from docx import Document
        from docx.enum.section import WD_SECTION
        from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_BREAK, WD_TAB_ALIGNMENT, WD_TAB_LEADER
        from docx.oxml import OxmlElement
        from docx.oxml.ns import qn
        from docx.shared import Cm, Pt
    except ImportError:
        raise ErroTexto("Falta o python-docx para criar o arquivo do Word.")
    d = {k: (str(v).strip() if isinstance(v, str) else v) for k, v in (dados or {}).items()}
    blocos = estrutura(texto)
    if not any(b["tipo"] in ("par", "citacao") for b in blocos):
        raise ErroTexto("Escreva ou cole o texto do trabalho primeiro (com os títulos em linhas separadas).")
    titulo = d.get("titulo") or titulo_do_texto(texto)
    fonte = "Arial" if d.get("fonte") == "Arial" else "Times New Roman"
    autores = [a.strip() for a in re.split(r"[\n;]", d.get("autores") or "") if a.strip()]
    cidade, ano = d.get("cidade") or "", d.get("ano") or ""

    doc = Document()
    _fonte_estilo(doc.styles["Normal"], fonte, 12)
    pf = doc.styles["Normal"].paragraph_format
    pf.line_spacing, pf.space_before, pf.space_after = 1.5, Pt(0), Pt(0)
    for n in (1, 2, 3):
        st = doc.styles[f"Heading {n}"]
        _fonte_estilo(st, fonte, 12, negrito=(n != 2), caixa_alta=(n <= 2))
        st.paragraph_format.space_before = Pt(0 if n == 1 else 18)
        st.paragraph_format.space_after = Pt(18)
        st.paragraph_format.line_spacing = 1.5
        st.paragraph_format.keep_with_next = True
    for n in (1, 2, 3):
        try:
            _fonte_estilo(doc.styles[f"TOC {n}"], fonte, 12, negrito=(n == 1))
        except KeyError:
            pass

    def margens(sec):
        sec.page_height, sec.page_width = Cm(29.7), Cm(21)
        sec.top_margin, sec.left_margin, sec.bottom_margin, sec.right_margin = Cm(3), Cm(3), Cm(2), Cm(2)
        sec.header_distance = Cm(2)

    def num_pagina(sec, inicio=None, mostrar=True):
        sec.header.is_linked_to_previous = False
        p = sec.header.paragraphs[0] if sec.header.paragraphs else sec.header.add_paragraph()
        for r in list(p.runs):
            r._r.getparent().remove(r._r)
        if mostrar:
            p.alignment = WD_ALIGN_PARAGRAPH.RIGHT
            _campo(p, "PAGE", "1")
            for r in p.runs:
                r.font.size, r.font.name = Pt(10), fonte
        pg = sec._sectPr.find(qn("w:pgNumType"))
        if inicio is None and pg is not None:          # seção nova copia a anterior: continua a contagem
            sec._sectPr.remove(pg)
        if inicio is not None:
            if pg is None:
                pg = OxmlElement("w:pgNumType")
                sec._sectPr.append(pg)
            pg.set(qn("w:start"), str(inicio))

    def par(txt="", centro=True, negrito=False, caixa=False, tam=12, antes=0, simples=True, recuo=None, just=False):
        p = doc.add_paragraph()
        p.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY if just else (WD_ALIGN_PARAGRAPH.CENTER if centro else WD_ALIGN_PARAGRAPH.LEFT)
        f = p.paragraph_format
        f.space_before = Pt(antes)
        f.line_spacing = 1.0 if simples else 1.5
        if recuo is not None:
            f.left_indent = recuo
        if txt:
            r = p.add_run(txt.upper() if caixa else txt)
            r.bold, r.font.size = negrito, Pt(tam)
        return p

    lh = 13.8                       # altura de uma linha simples em 12 pt
    util = 700                      # altura útil da página A4 com margens 3/2 (em pontos)
    primeira_secao = True

    def nova_secao(inicio=None, mostrar=False):
        nonlocal primeira_secao
        if primeira_secao:
            sec = doc.sections[0]
            primeira_secao = False
        else:
            sec = doc.add_section(WD_SECTION.NEW_PAGE)
        margens(sec)
        num_pagina(sec, inicio, mostrar)
        return sec

    # ---- capa (não conta páginas)
    if d.get("capa", True):
        nova_secao(mostrar=False)
        usado = 0
        for t in [d.get("instituicao"), d.get("curso")]:
            if t:
                par(t, negrito=True, caixa=True); usado += lh * _linhas_estimadas(t, 50)
        p_aut = 3 * lh
        for i, a in enumerate(autores):
            par(a, caixa=True, antes=p_aut if i == 0 else 0); usado += (p_aut if i == 0 else 0) + lh
        alvo_titulo = 300
        antes = max(lh, alvo_titulo - usado)
        par(titulo, negrito=True, caixa=True, antes=antes); usado += antes + lh * _linhas_estimadas(titulo)
        if d.get("subtitulo"):
            par(d["subtitulo"], antes=4); usado += 4 + lh * _linhas_estimadas(d["subtitulo"], 50)
        antes = max(lh, util - usado - 3 * lh)
        par(cidade, antes=antes)
        par(ano)

    # ---- folha de rosto (página 1, número escondido)
    nova_secao(inicio=1, mostrar=False)          # folha de rosto = página 1 (o número só aparece no texto)
    if d.get("rosto", True):
        usado = 0
        for a in autores:
            par(a, caixa=True); usado += lh
        antes = max(lh, 240 - usado)
        par(titulo, negrito=True, caixa=True, antes=antes); usado += antes + lh * _linhas_estimadas(titulo)
        if d.get("subtitulo"):
            par(d["subtitulo"], antes=4); usado += 4 + lh * _linhas_estimadas(d["subtitulo"], 50)
        natureza = d.get("natureza") or ""
        if natureza:
            par(natureza, tam=10, antes=3 * lh, recuo=Cm(8), just=True)
            usado += 3 * lh + 12 * _linhas_estimadas(natureza, 42)
        if d.get("orientador"):
            par(d["orientador"], centro=False, tam=10, antes=12, recuo=Cm(8)); usado += 24
        antes = max(lh, util - usado - 3 * lh)
        par(cidade, antes=antes)
        par(ano)

    # elementos pré-textuais (resumo, abstract…) que vêm antes do primeiro título comum
    k = 0
    if blocos and blocos[0]["tipo"] == "titulo" and blocos[0].get("pre"):
        while k < len(blocos) and not (blocos[k]["tipo"] == "titulo" and not blocos[k].get("pre")):
            k += 1
    pre_txt, blocos_corpo = blocos[:k], blocos[k:]

    pagina_nova = d.get("rosto", True)

    def quebra():
        doc.add_paragraph().add_run().add_break(WD_BREAK.PAGE)

    for b in pre_txt:
        if b["tipo"] == "titulo":
            if pagina_nova:
                quebra()
            pagina_nova = True
            par(b["texto"], negrito=True, caixa=True, simples=False).paragraph_format.space_after = Pt(18)
        else:
            t = b["texto"]
            p = par("", centro=False, just=True)
            m = re.match(r"^(palavras-chave|keywords|palabras clave)\s*:\s*(.*)$", t, re.I)
            if m:
                p.paragraph_format.space_before = Pt(12)
                p.add_run(m.group(1).capitalize() + ": ").bold = True
                p.add_run(m.group(2))
            else:
                p.add_run(t)

    titulos = [b for b in blocos_corpo if b["tipo"] == "titulo"]
    if d.get("sumario", True) and titulos:
        if pagina_nova:
            quebra()
        par("SUMÁRIO", negrito=True, simples=False).paragraph_format.space_after = Pt(18)
        # o campo vem preenchido com os títulos; o Word põe os números de página ao abrir (ou o app, se tiver Word)
        cont2, linhas = [0, 0, 0], []
        for b in titulos:
            n = b["nivel"]
            if b["especial"] or not d.get("numerar", True):
                linhas.append((n, b["texto"].upper() if n <= 2 or b["especial"] else b["texto"]))
                continue
            cont2[n - 1] += 1
            for k2 in range(n, 3):
                cont2[k2] = 0
            num = ".".join(str(c) for c in cont2[:n])
            linhas.append((n, num + " " + (b["texto"].upper() if n <= 2 else b["texto"])))
        p = doc.add_paragraph()
        _campo(p, 'TOC \\o "1-3" \\h \\z \\u', "")
        fim = p.runs[-1]._r                                  # move o fim do campo para depois da lista
        p._p.remove(fim)
        p.paragraph_format.space_after = Pt(0)
        for i, (n, t) in enumerate(linhas):
            pp = p if i == 0 else doc.add_paragraph()
            pp.paragraph_format.tab_stops.add_tab_stop(Cm(16), WD_TAB_ALIGNMENT.RIGHT, WD_TAB_LEADER.DOTS)
            if n > 1:
                pp.paragraph_format.left_indent = Cm(0.6 * (n - 1))
            r = pp.add_run(t + "\t")
            r.bold = n == 1
        (doc.paragraphs[-1] if linhas else p)._p.append(fim)

    # ---- texto (número no canto de cima à direita, contando desde a folha de rosto)
    nova_secao(mostrar=True)
    cont = [0, 0, 0]
    numerar = d.get("numerar", True)
    refs, primeiro = [], True
    for b in blocos_corpo:
        if b["tipo"] == "titulo":
            n = b["nivel"]
            if b["especial"]:
                txt = b["texto"].upper()
            elif numerar:
                cont[n - 1] += 1
                for k in range(n, 3):
                    cont[k] = 0
                txt = ".".join(str(c) for c in cont[:n]) + " " + b["texto"]
            else:
                txt = b["texto"]
            h = doc.add_heading(level=n)
            h.add_run(txt.upper() if n <= 2 or b["especial"] else txt)
            if b["especial"]:
                h.alignment = WD_ALIGN_PARAGRAPH.CENTER
            if n == 1 and not primeiro:
                h.paragraph_format.page_break_before = True
            primeiro = False
        elif b["tipo"] == "par":
            p = doc.add_paragraph(b["texto"])
            p.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
            p.paragraph_format.first_line_indent = Cm(1.25)
        elif b["tipo"] == "citacao":
            p = doc.add_paragraph()
            r = p.add_run(b["texto"])
            r.font.size = Pt(10)
            p.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
            f = p.paragraph_format
            f.left_indent, f.line_spacing, f.space_before, f.space_after = Cm(4), 1.0, Pt(18), Pt(18)
        elif b["tipo"] == "ref":
            refs.append(b["texto"])
    if refs:
        import unicodedata

        def chave(s):
            return unicodedata.normalize("NFD", s).encode("ascii", "ignore").decode().lower()
        for r in sorted(refs, key=chave):
            p = doc.add_paragraph()
            p.alignment = WD_ALIGN_PARAGRAPH.LEFT
            f = p.paragraph_format
            f.line_spacing, f.space_after = 1.0, Pt(12)
            m = re.match(r"^(.*?)\*\*(.+?)\*\*(.*)$", r)          # **Título** fica em negrito
            if m:
                p.add_run(m.group(1)); p.add_run(m.group(2)).bold = True; p.add_run(m.group(3))
            else:
                p.add_run(r)

    # o Word atualiza o sumário ao abrir
    st = doc.settings.element
    uf = OxmlElement("w:updateFields")
    uf.set(qn("w:val"), "true")
    st.append(uf)
    doc.core_properties.title = titulo
    if autores:
        doc.core_properties.author = "; ".join(autores)
    os.makedirs(pasta, exist_ok=True)
    caminho = nome_livre(pasta, titulo or "Trabalho", ".docx")
    doc.save(caminho)
    return caminho
