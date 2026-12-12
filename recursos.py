"""Ícones e fotos grátis para o Design gráfico.

Ícones: Iconify (mais de 200 mil ícones de coleções abertas: Material, Phosphor, Tabler…).
Fotos: Openverse (fotos liberadas até para uso comercial) e, se ele estiver ocupado,
Wikimedia Commons. Sempre mostramos a licença e o crédito de cada coisa.
"""
import html
import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request

UA = "Baixador/1.0 (app de desktop)"
ICONIFY = "https://api.iconify.design"


class ErroRecurso(Exception):
    pass


def _get(url, tempo=25, json_=True):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json, */*"})
    try:
        with urllib.request.urlopen(req, timeout=tempo) as r:  # noqa: S310 (só https fixos)
            dado = r.read()
    except urllib.error.HTTPError as e:
        if e.code == 429:
            raise ErroRecurso("O site recebeu muitas buscas agora. Espere alguns minutos e tente de novo.") from e
        raise ErroRecurso(f"O site respondeu com erro ({e.code}).") from e
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise ErroRecurso("Sem conexão com a internet (ou o site está fora do ar).") from e
    return json.loads(dado) if json_ else dado


# palavras comuns em português -> inglês (os sites buscam em inglês); sem acento
_PT = dict(x.split("=") for x in """
casa=house lar=home inicio=home telefone=phone celular=smartphone seta=arrow flecha=arrow cozinha=kitchen praia=beach
cafe=coffee coracao=heart estrela=star usuario=user pessoa=person pessoas=people gente=people carro=car moto=motorcycle
bicicleta=bicycle onibus=bus aviao=airplane navio=ship barco=boat trem=train cama=bed sofa=sofa mesa=table cadeira=chair
arvore=tree arvores=trees flor=flower flores=flowers folha=leaf gato=cat cachorro=dog cao=dog passaro=bird peixe=fish
cavalo=horse dinheiro=money moeda=coin email=email carta=mail envelope=envelope lixo=trash lixeira=trash busca=search
buscar=search lupa=search configuracao=settings configuracoes=settings engrenagem=gear relogio=clock hora=clock
calendario=calendar data=calendar mapa=map local=location localizacao=location pin=pin musica=music foto=photo
fotos=photos camera=camera video=video livro=book livros=books escola=school trabalho=work comida=food bebida=drink
cidade=city montanha=mountain montanhas=mountains mar=sea oceano=ocean ceu=sky sol=sun lua=moon chuva=rain nuvem=cloud
neve=snow escritorio=office banheiro=bathroom quarto=bedroom sala=living-room janela=window porta=door planta=plant
plantas=plants parede=wall jardim=garden piscina=pool rua=street predio=building edificio=building ponte=bridge
loja=shop compra=shopping carrinho=cart sacola=bag saco=bag presente=gift festa=party bolo=cake pizza=pizza fruta=fruit
frutas=fruits maca=apple banana=banana uva=grape vinho=wine cerveja=beer agua=water fogo=fire luz=light lampada=lightbulb
ideia=idea cadeado=lock senha=password chave=key seguranca=security escudo=shield aviso=warning alerta=alert erro=error
certo=check ok=check mais=plus menos=minus fechar=close adicionar=add editar=edit lapis=pencil caneta=pen apagar=delete
salvar=save baixar=download enviar=send upload=upload compartilhar=share link=link nuvens=clouds pasta=folder
arquivo=file documento=document papel=paper imprimir=print impressora=printer computador=computer notebook=laptop
tela=screen monitor=monitor teclado=keyboard mouse=mouse fone=headphones microfone=microphone som=sound volume=volume
mudo=mute play=play pausa=pause parar=stop grafico=chart graficos=chart estatistica=statistics saude=health medico=doctor
hospital=hospital remedio=medicine bebe=baby crianca=child criancas=children familia=family mulher=woman homem=man
mao=hand olho=eye boca=mouth sorriso=smile feliz=happy triste=sad amor=love estudante=student professor=teacher
reuniao=meeting equipe=team negocio=business empresa=company dinheiro=money banco=bank cartao=card pagamento=payment
viagem=travel mala=luggage hotel=hotel restaurante=restaurant academia=gym esporte=sport futebol=soccer bola=ball
cozinhar=cooking chef=chef panela=pot prato=plate garfo=fork faca=knife copo=glass xicara=cup taca=wine-glass
ferramenta=tool ferramentas=tools martelo=hammer chave-inglesa=wrench obra=construction construcao=construction
arquitetura=architecture interior=interior decoracao=decor moveis=furniture movel=furniture tapete=rug luminaria=lamp
espelho=mirror pia=sink chuveiro=shower banheira=bathtub vaso=toilet geladeira=fridge fogao=stove forno=oven
natureza=nature floresta=forest rio=river lago=lake deserto=desert campo=field fazenda=farm por-do-sol=sunset
noite=night dia=day verao=summer inverno=winter outono=autumn primavera=spring textura=texture fundo=background
abstrato=abstract padrao=pattern minimalista=minimal escuro=dark claro=light branco=white preto=black vermelho=red
azul=blue verde=green amarelo=yellow rosa=pink roxo=purple laranja=orange marrom=brown cinza=gray dourado=gold
""".split())


def _en(busca):
    import unicodedata
    saida = []
    for w in (busca or "").lower().split():
        sem = "".join(c for c in unicodedata.normalize("NFD", w) if unicodedata.category(c) != "Mn")
        saida.append(_PT.get(sem, _PT.get(w, w)).replace("-", " "))
    return " ".join(saida)


def _nome_arquivo(t):
    t = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", t or "").strip(". ")
    return t[:90] or "arquivo"


def _livre(caminho):
    if not os.path.exists(caminho):
        return caminho
    base, ext = os.path.splitext(caminho)
    n = 2
    while os.path.exists(f"{base} ({n}){ext}"):
        n += 1
    return f"{base} ({n}){ext}"


# =========================================================================== ícones
# estilos: o nome do ícone diz se é contorno, cheio…
ESTILOS = {
    "contorno": re.compile(r"(outline|line|linear|stroke|-thin|-light|regular)"),
    "cheio": re.compile(r"(fill|solid|bold|-filled|sharp)"),
}
# coleções com licença que pede crédito ou que não são livres para uso comercial
_EVITAR = {"CC BY-NC", "CC BY-NC-SA", "CC BY-NC 4.0", "CC BY-NC-SA 4.0"}


def icones(busca, estilo="", pagina=0, por_pagina=96):
    busca = (busca or "").strip()
    if not busca:
        raise ErroRecurso("Digite o que você procura (ex.: casa, telefone, seta).")
    q = _en(busca)
    url = f"{ICONIFY}/search?" + urllib.parse.urlencode({"query": q, "limit": 999})
    d = _get(url)
    cols = d.get("collections") or {}
    lista = []
    for nome in d.get("icons") or []:
        prefixo, _, ic = nome.partition(":")
        c = cols.get(prefixo) or {}
        lic = (c.get("license") or {})
        if lic.get("title") in _EVITAR or "NC" in (lic.get("spdx") or ""):
            continue
        if estilo and estilo in ESTILOS and not ESTILOS[estilo].search(ic):
            continue
        lista.append({"id": nome, "nome": ic.replace("-", " "), "colecao": c.get("name") or prefixo,
                      "licenca": lic.get("title") or "?", "licenca_url": lic.get("url") or "",
                      "autor": (c.get("author") or {}).get("name") or "",
                      "colorido": bool(c.get("palette")),
                      "credito": "BY" in (lic.get("spdx") or "").upper() and "CC" in (lic.get("spdx") or "").upper()})
    ini = int(pagina) * por_pagina
    return {"total": len(lista), "itens": lista[ini:ini + por_pagina], "mais": len(lista) > ini + por_pagina,
            "busca_en": q if q != busca.lower() else ""}


def svg_icone(ident, cor="#000000", tamanho=None):
    prefixo, _, nome = ident.partition(":")
    if not re.fullmatch(r"[a-z0-9-]+", prefixo or "") or not re.fullmatch(r"[a-z0-9-]+", nome or ""):
        raise ErroRecurso("Ícone inválido.")
    q = {}
    if cor:
        q["color"] = cor
    if tamanho:
        q["height"] = str(int(tamanho))
    url = f"{ICONIFY}/{prefixo}/{nome}.svg" + ("?" + urllib.parse.urlencode(q) if q else "")
    return _get(url, json_=False)


def baixar_icone(ident, formato, cor, tamanho, pasta):
    """formato: svg | png. Devolve o caminho salvo."""
    os.makedirs(pasta, exist_ok=True)
    nome = _nome_arquivo(ident.replace(":", " - "))
    if formato == "svg":
        dado = svg_icone(ident, cor, None)
        destino = _livre(os.path.join(pasta, nome + ".svg"))
        with open(destino, "wb") as f:
            f.write(dado)
        return destino
    import pymupdf
    dado = svg_icone(ident, cor, 24)
    tam = max(16, min(4096, int(tamanho or 512)))
    with pymupdf.open(stream=dado, filetype="svg") as doc:
        pg = doc[0]
        escala = tam / max(pg.rect.width, pg.rect.height, 1)
        px = pg.get_pixmap(matrix=pymupdf.Matrix(escala, escala), alpha=True)
        destino = _livre(os.path.join(pasta, f"{nome} ({tam}px).png"))
        px.save(destino)
    return destino


# =========================================================================== fotos
OPENVERSE = "https://api.openverse.org/v1/images/"
COMMONS = "https://commons.wikimedia.org/w/api.php"
NOME_LIC = {"cc0": "CC0 (domínio público)", "pdm": "Domínio público", "by": "CC BY",
            "by-sa": "CC BY-SA"}


def _texto(h):
    return html.unescape(re.sub(r"<[^>]+>", "", h or "")).strip()


def fotos(busca, orientacao="", pagina=1):
    busca = (busca or "").strip()
    if not busca:
        raise ErroRecurso("Digite o que você procura (ex.: cozinha, praia, café).")
    q = _en(busca)
    try:
        return _openverse(q, orientacao, int(pagina))
    except ErroRecurso as e:
        try:
            r = _commons(q, orientacao, int(pagina))
            r["aviso"] = "O Openverse está ocupado; mostrando fotos do Wikimedia Commons."
            return r
        except ErroRecurso:
            raise e from None


def _openverse(q, orientacao, pagina):
    p = {"q": q, "license_type": "commercial", "page": pagina, "page_size": 30, "mature": "false"}
    if orientacao in ("tall", "wide", "square"):
        p["aspect_ratio"] = orientacao
    d = _get(OPENVERSE + "?" + urllib.parse.urlencode(p))
    itens = []
    for r in d.get("results") or []:
        lic = (r.get("license") or "").lower()
        itens.append({"id": "ov:" + r["id"], "titulo": r.get("title") or "Foto", "miniatura": r.get("thumbnail") or r.get("url"),
                      "url": r.get("url"), "pagina": r.get("foreign_landing_url") or "",
                      "autor": r.get("creator") or "desconhecido", "fonte": (r.get("source") or "").title(),
                      "licenca": NOME_LIC.get(lic, "CC " + lic.upper()) + (f" {r['license_version']}" if r.get("license_version") and lic not in ("cc0", "pdm") else ""),
                      "licenca_url": r.get("license_url") or "", "credito": lic not in ("cc0", "pdm"),
                      "largura": r.get("width"), "altura": r.get("height")})
    return {"total": d.get("result_count") or len(itens), "itens": itens,
            "mais": pagina < (d.get("page_count") or 1), "site": "Openverse"}


def _commons(q, orientacao, pagina):
    p = {"action": "query", "format": "json", "generator": "search", "gsrsearch": f"{q} filetype:bitmap",
         "gsrnamespace": 6, "gsrlimit": 30, "gsroffset": (pagina - 1) * 30, "prop": "imageinfo",
         "iiprop": "url|extmetadata|size", "iiurlwidth": 400}
    d = _get(COMMONS + "?" + urllib.parse.urlencode(p))
    itens = []
    for pg in sorted((d.get("query") or {}).get("pages", {}).values(), key=lambda x: x.get("index", 0)):
        ii = (pg.get("imageinfo") or [{}])[0]
        m = ii.get("extmetadata") or {}
        lic = (m.get("LicenseShortName") or {}).get("value", "")
        if not re.search(r"CC0|Public domain|CC BY(-SA)? \d", lic, re.I) or "NC" in lic or "ND" in lic:
            continue
        w, h = ii.get("width") or 1, ii.get("height") or 1
        if orientacao == "tall" and h <= w or orientacao == "wide" and w <= h or orientacao == "square" and not 0.85 < w / h < 1.18:
            continue
        itens.append({"id": "wc:" + str(pg.get("pageid")), "titulo": _texto((m.get("ObjectName") or {}).get("value")) or pg.get("title", "")[5:],
                      "miniatura": ii.get("thumburl") or ii.get("url"), "url": ii.get("url"),
                      "pagina": ii.get("descriptionurl") or "", "autor": _texto((m.get("Artist") or {}).get("value")) or "desconhecido",
                      "fonte": "Wikimedia Commons", "licenca": lic, "licenca_url": (m.get("LicenseUrl") or {}).get("value", ""),
                      "credito": not re.search(r"CC0|Public domain", lic, re.I), "largura": w, "altura": h})
    return {"total": len(itens), "itens": itens, "mais": "continue" in d, "site": "Wikimedia Commons"}


def baixar_foto(item, pasta, progresso=None):
    """Baixa a foto no tamanho original e salva junto um .txt com o crédito."""
    url = item.get("url") or ""
    if not url.startswith("https://") and not url.startswith("http://"):
        raise ErroRecurso("Esta foto não tem um link para baixar.")
    os.makedirs(pasta, exist_ok=True)
    ext = os.path.splitext(urllib.parse.urlsplit(url).path)[1].lower()
    if ext not in (".jpg", ".jpeg", ".png", ".webp", ".gif", ".tif", ".tiff"):
        ext = ".jpg"
    destino = _livre(os.path.join(pasta, _nome_arquivo(item.get("titulo") or "foto") + ext))
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) " + UA})
    temp = destino + ".parcial"
    try:
        with urllib.request.urlopen(req, timeout=60) as r, open(temp, "wb") as f:  # noqa: S310
            total = int(r.headers.get("Content-Length") or 0)
            feito = 0
            while True:
                b = r.read(256 * 1024)
                if not b:
                    break
                f.write(b)
                feito += len(b)
                if progresso and total:
                    progresso(feito * 100 / total)
        with open(temp, "rb") as f:
            cab = f.read(16)
        if not (cab.startswith(b"\xff\xd8") or cab.startswith(b"\x89PNG") or cab[:4] in (b"RIFF", b"GIF8", b"II*\x00", b"MM\x00*")):
            raise ErroRecurso("O site mandou outra coisa no lugar da foto. Tente de novo daqui a pouco.")
        os.replace(temp, destino)
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise ErroRecurso(f"Não consegui baixar a foto: {e}") from e
    finally:
        if os.path.exists(temp):
            os.remove(temp)
    if item.get("credito") or item.get("licenca"):
        cred = (f"{item.get('titulo') or 'Foto'}\nAutor: {item.get('autor')}\nFonte: {item.get('fonte')} {item.get('pagina') or ''}\n"
                f"Licença: {item.get('licenca')} {item.get('licenca_url') or ''}\n")
        if item.get("credito"):
            cred += f"\nComo dar o crédito: \"{item.get('titulo') or 'Foto'}\" por {item.get('autor')}, {item.get('licenca')}.\n"
        with open(os.path.splitext(destino)[0] + " (crédito).txt", "w", encoding="utf-8") as f:
            f.write(cred)
    return destino
