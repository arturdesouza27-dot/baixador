"""
Baixador — aba "Design" (em teste).

  • Fontes        catálogo do Google Fonts (todas grátis, licença aberta), DaFont, Fontshare,
                  Font Squirrel e as fontes do PC;
                  instala no Windows só para o usuário (sem pedir administrador) ou baixa os .ttf
  • Achar a fonte compara o texto de uma imagem com fontes do PC e as mais populares do
                  Google Fonts, desenhando o MESMO texto em cada uma e medindo a diferença de forma
  • Cores         tira a paleta de uma imagem (o resto do círculo cromático fica na interface)
"""
import base64
import io
import json
import os
import re
import struct
import sys
import threading
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

META_URL = "https://fonts.google.com/metadata/fonts"
CSS_URL = "https://fonts.googleapis.com/css?family="
CATEGORIA = {"Sans Serif": "sem", "Serif": "serifa", "Display": "display", "Handwriting": "manuscrita",
             "Monospace": "mono"}
UA = "Baixador/1.0"
GOOGLE_PARA_ACHAR = 300        # quantas famílias populares do Google entram na busca de "Achar a fonte"


class ErroDesign(Exception):
    pass


def _dir_dados(*sub):
    base = os.environ.get("APPDATA") or os.path.join(os.path.expanduser("~"), ".config")
    p = os.path.join(base, "Baixador", "design", *sub)
    os.makedirs(p, exist_ok=True)
    return p


def _baixar(url, tempo=30):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=tempo) as r:  # noqa: S310 (só https fixos)
        return r.read()


# ======================================================================= nome de dentro da fonte
def nomes_fonte(caminho):
    """Lê a tabela 'name' de um .ttf/.otf/.ttc (1ª fonte). Devolve (família, estilo, nome completo)."""
    try:
        with open(caminho, "rb") as f:
            dados = f.read(1 << 20)          # a tabela de nomes fica no começo; 1 MB sobra
            base = 0
            if dados[:4] == b"ttcf":
                base = struct.unpack(">I", dados[12:16])[0]
            n = struct.unpack(">H", dados[base + 4:base + 6])[0]
            for i in range(n):
                e = base + 12 + i * 16
                tag, _, ofs, tam = struct.unpack(">4sIII", dados[e:e + 16])
                if tag == b"name":
                    break
            else:
                return None
            if ofs + tam > len(dados):
                f.seek(ofs)
                tab = f.read(tam)
            else:
                tab = dados[ofs:ofs + tam]
    except (OSError, struct.error):
        return None
    try:
        _, cont, txt = struct.unpack(">HHH", tab[:6])
        achados = {}
        for i in range(cont):
            plat, enc, lang, nid, tam_n, ofs_n = struct.unpack(">HHHHHH", tab[6 + i * 12:18 + i * 12])
            if nid not in (1, 2, 4, 16, 17):
                continue
            bruto = tab[txt + ofs_n:txt + ofs_n + tam_n]
            if plat == 3 or plat == 0:
                s = bruto.decode("utf-16-be", "replace")
                prio = 0 if (plat == 3 and lang == 0x409) else 1
            elif plat == 1:
                s = bruto.decode("mac_roman", "replace")
                prio = 2
            else:
                continue
            if nid not in achados or prio < achados[nid][0]:
                achados[nid] = (prio, s.strip("\x00 "))
    except struct.error:
        return None
    fam = (achados.get(16) or achados.get(1) or (0, ""))[1]
    est = (achados.get(17) or achados.get(2) or (0, "Regular"))[1]
    completo = (achados.get(4) or (0, f"{fam} {est}"))[1]
    return (fam, est, completo) if fam else None


# ======================================================================= fontes do PC
def _pastas_fontes():
    if os.name == "nt":
        return [os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts"),
                os.path.join(os.environ.get("LOCALAPPDATA", ""), "Microsoft", "Windows", "Fonts")]
    return ["/usr/share/fonts", "/usr/local/share/fonts", os.path.expanduser("~/.local/share/fonts"),
            os.path.expanduser("~/.fonts"), "/Library/Fonts", os.path.expanduser("~/Library/Fonts")]


def arquivos_fontes_pc():
    vistos = []
    for p in _pastas_fontes():
        if not os.path.isdir(p):
            continue
        for raiz, _, arqs in os.walk(p):
            for a in arqs:
                if a.lower().endswith((".ttf", ".otf", ".ttc")):
                    vistos.append(os.path.join(raiz, a))
    return vistos


_cache_pc = {"quando": 0, "itens": None, "arquivos": None}


def fontes_pc(forcar=False):
    """[{f: família, e: [estilos], n: nº de arquivos}], em ordem alfabética."""
    if _cache_pc["itens"] is not None and not forcar and time.time() - _cache_pc["quando"] < 120:
        return _cache_pc["itens"]
    familias, arquivos = {}, []
    for c in arquivos_fontes_pc():
        nm = nomes_fonte(c)
        if not nm or nm[0].startswith("."):
            continue
        arquivos.append((c, nm))
        d = familias.setdefault(nm[0], {"f": nm[0], "e": set()})
        d["e"].add(nm[1])
    itens = sorted(({"f": d["f"], "e": sorted(d["e"]), "n": len(d["e"])} for d in familias.values()),
                   key=lambda x: x["f"].lower())
    _cache_pc.update(quando=time.time(), itens=itens, arquivos=arquivos)
    return itens


# ======================================================================= Google Fonts
def fontes_google(forcar=False):
    """Lista do Google Fonts (guardada por 7 dias). [{f, c, v, p, d, a}]"""
    arq = os.path.join(_dir_dados(), "google_fonts.json")
    if not forcar and os.path.exists(arq) and time.time() - os.path.getmtime(arq) < 7 * 86400:
        try:
            with open(arq, encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError):
            pass
    try:
        bruto = _baixar(META_URL, 40).decode("utf-8")
        bruto = bruto[bruto.index("{"):]
        meta = json.loads(bruto)
    except Exception as e:  # noqa: BLE001
        if os.path.exists(arq):
            with open(arq, encoding="utf-8") as f:
                return json.load(f)
        raise ErroDesign("Sem internet para buscar a lista do Google Fonts.") from e
    itens = []
    for m in meta.get("familyMetadataList") or []:
        subs = m.get("subsets") or []
        if "latin" not in subs:
            continue
        itens.append({
            "f": m["family"],
            "c": CATEGORIA.get(m.get("category"), "sem"),
            "v": sorted((m.get("fonts") or {}).keys(), key=lambda k: (k.endswith("i"), int(re.sub(r"\D", "", k) or 400))),
            "p": int(m.get("popularity") or 9999),
            "d": m.get("dateAdded") or "",
            "a": [x.get("tag") for x in m.get("axes") or []],
            "de": ", ".join((m.get("designers") or [])[:2]),
        })
    itens.sort(key=lambda x: x["p"])
    tmp = arq + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(itens, f, ensure_ascii=False)
    os.replace(tmp, arq)
    return itens


def _variante_css(v):
    return v[:-1] + "italic" if v.endswith("i") else v


def baixar_familia(familia, pasta, variantes=None):
    """Baixa os .ttf da família (todas as variantes, ou só as pedidas). Devolve os caminhos."""
    if not variantes:
        info = next((x for x in fontes_google() if x["f"].lower() == familia.lower()), None)
        if not info:
            raise ErroDesign(f"“{familia}” não está no Google Fonts.")
        familia, variantes = info["f"], info["v"]
    url = CSS_URL + urllib.parse.quote(familia) + ":" + ",".join(_variante_css(v) for v in variantes)
    try:
        css = _baixar(url).decode("utf-8")
    except Exception as e:  # noqa: BLE001
        raise ErroDesign("Não consegui falar com o Google Fonts. Veja a internet.") from e
    blocos = re.findall(r"@font-face\s*{(.*?)}", css, re.S)
    if not blocos:
        raise ErroDesign(f"O Google Fonts não devolveu arquivos para “{familia}”.")
    os.makedirs(pasta, exist_ok=True)
    feitos = []

    def um(bloco):
        u = re.search(r"url\((https://[^)]+)\)", bloco)
        if not u:
            return None
        peso = (re.search(r"font-weight:\s*(\d+)", bloco) or [None, "400"])[1]
        ital = "italic" in (re.search(r"font-style:\s*(\w+)", bloco) or [None, ""])[1]
        dados = _baixar(u.group(1), 60)
        nome = re.sub(r"[^\w-]", "", familia.replace(" ", "")) + f"-{peso}{'Italic' if ital else ''}.ttf"
        c = os.path.join(pasta, nome)
        with open(c, "wb") as f:
            f.write(dados)
        return c

    with ThreadPoolExecutor(6) as ex:
        for c in ex.map(um, blocos):
            if c:
                feitos.append(c)
    if not feitos:
        raise ErroDesign("Nenhum arquivo de fonte veio do Google Fonts.")
    return feitos


def instalar_arquivos(arquivos):
    """Instala só para o usuário atual (igual ao "Instalar" do Windows, sem pedir administrador)."""
    import shutil
    instalados = []
    if os.name == "nt":
        import ctypes
        import winreg
        pasta = os.path.join(os.environ["LOCALAPPDATA"], "Microsoft", "Windows", "Fonts")
        os.makedirs(pasta, exist_ok=True)
        chave = winreg.CreateKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows NT\CurrentVersion\Fonts")
        try:
            for a in arquivos:
                destino = os.path.join(pasta, os.path.basename(a))
                if os.path.abspath(a) != os.path.abspath(destino):
                    try:
                        shutil.copyfile(a, destino)
                    except PermissionError:
                        pass                  # já instalada e em uso: mantém a que está lá
                nm = nomes_fonte(destino) or (os.path.splitext(os.path.basename(a))[0],)
                tipo = "OpenType" if a.lower().endswith(".otf") else "TrueType"
                winreg.SetValueEx(chave, f"{nm[-1]} ({tipo})", 0, winreg.REG_SZ, destino)
                ctypes.windll.gdi32.AddFontResourceW(destino)
                instalados.append(destino)
        finally:
            winreg.CloseKey(chave)
        try:  # avisa os programas abertos que há fonte nova (sem travar se algum não responder)
            ctypes.windll.user32.SendMessageTimeoutW(0xFFFF, 0x001D, 0, 0, 0x0002, 1000, None)
        except Exception:  # noqa: BLE001
            pass
    else:
        pasta = os.path.expanduser("~/.local/share/fonts")
        os.makedirs(pasta, exist_ok=True)
        for a in arquivos:
            d = os.path.join(pasta, os.path.basename(a))
            shutil.copyfile(a, d)
            instalados.append(d)
    _cache_pc["itens"] = None
    return instalados


def instalar_google(familia):
    tmp = os.path.join(_dir_dados("baixadas"), re.sub(r"[^\w-]", "_", familia))
    arqs = baixar_familia(familia, tmp)
    return instalar_arquivos(arqs)


# ======================================================================= outros sites de fontes
SITES = {
    "dafont": "DaFont",
    "fontshare": "Fontshare",
    "fontsquirrel": "Font Squirrel",
}
CAT_FONTSHARE = {"Sans": "sem", "Serif": "serifa", "Slab": "serifa", "Display": "display",
                 "Handwritten": "manuscrita", "Script": "manuscrita"}
CAT_SQUIRREL = {"Sans Serif": "sem", "Serif": "serifa", "Slab Serif": "serifa", "Script": "manuscrita",
                "Calligraphic": "manuscrita", "Handdrawn": "manuscrita", "Comic": "manuscrita",
                "Monospaced": "mono", "Programming": "mono", "Typewriter": "mono"}
LIC_DAFONT = {
    "100% Free": ("Grátis para tudo (até trabalho comercial)", True),
    "Public domain / GPL / OFL": ("Domínio público / licença aberta", True),
    "Free for personal use": ("Grátis só para uso pessoal", False),
    "Donationware": ("Grátis, o autor aceita doação", False),
    "Shareware": ("Shareware (teste; pede pagamento)", False),
    "Demo": ("Versão de demonstração (incompleta)", False),
}


def _json_site(nome, buscar, dias=3):
    """Lista guardada em disco por alguns dias (usa a cópia antiga se estiver sem internet)."""
    arq = os.path.join(_dir_dados(), f"fontes_{nome}.json")
    if os.path.exists(arq) and time.time() - os.path.getmtime(arq) < dias * 86400:
        try:
            with open(arq, encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError):
            pass
    try:
        itens = buscar()
    except Exception as e:  # noqa: BLE001
        if os.path.exists(arq):
            with open(arq, encoding="utf-8") as f:
                return json.load(f)
        raise ErroDesign(f"Sem internet para buscar a lista do {SITES.get(nome) or SITES_TEX.get(nome[4:], nome)}.") from e
    tmp = arq + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(itens, f, ensure_ascii=False)
    os.replace(tmp, arq)
    return itens


def _lista_fontshare():
    itens, offset = [], 0
    while offset < 2000:
        d = json.loads(_baixar(f"https://api.fontshare.com/v2/fonts?limit=100&offset={offset}", 40).decode("utf-8"))
        for x in d.get("fonts") or []:
            estilos = x.get("styles") or []
            pesos = sorted({(s.get("weight") or {}).get("weight") or 400 for s in estilos})
            cat = (x.get("category") or "").split(",")[0].strip()
            itens.append({
                "f": x.get("name") or x.get("slug"), "id": x.get("slug"), "s": "fontshare",
                "c": CAT_FONTSHARE.get(cat, "display"), "tipo": x.get("category") or "",
                "de": ((x.get("publisher") or {}).get("name") or ""),
                "n": len(estilos), "w": 400 if 400 in pesos else (pesos[0] if pesos else 400),
                "lic": "Grátis para tudo (até trabalho comercial)", "livre": True,
                "p": -(x.get("views") or 0),
            })
        if not d.get("has_more") or not d.get("fonts"):
            break
        offset += 100
    itens.sort(key=lambda x: x["p"])
    return itens


def _lista_squirrel():
    d = json.loads(_baixar("https://www.fontsquirrel.com/api/fontlist/all", 40).decode("utf-8"))
    itens = []
    for x in d:
        itens.append({
            "f": x.get("family_name") or x.get("family_urlname"), "id": x.get("family_urlname"), "s": "fontsquirrel",
            "c": CAT_SQUIRREL.get(x.get("classification"), "display"), "tipo": x.get("classification") or "",
            "de": x.get("foundry_name") or "", "n": int(x.get("family_count") or 1),
            "lic": "Grátis para tudo (até trabalho comercial)", "livre": True,
        })
    return itens


def _html_texto(t):
    import html
    return html.unescape(re.sub(r"<[^>]+>", "", t)).strip()


def _dafont(busca, texto, pagina):
    texto = (texto or "").strip()[:60]
    q = {"text": texto} if texto else {}
    q["psize"] = "m"
    if pagina > 1:
        q["page"] = str(pagina)
    if busca:
        q["q"] = busca
        url = "https://www.dafont.com/search.php?" + urllib.parse.urlencode(q)
    else:
        url = "https://www.dafont.com/top.php?" + urllib.parse.urlencode(q)
    try:
        bruto = _baixar(url, 30)
        try:
            h = bruto.decode("utf-8")
        except UnicodeDecodeError:
            h = bruto.decode("cp1252", "replace")          # o DaFont usa ISO-8859-1
    except Exception as e:  # noqa: BLE001
        raise ErroDesign("Não consegui falar com o DaFont. Veja a internet.") from e
    itens = []
    for bloco in h.split('<div class="lv1left dfbg">')[1:]:
        nome_autor = bloco.split("</div>", 1)[0]
        acento = 'title="Accents"' in nome_autor
        nome_autor = re.sub(r"<b>\s*\d+\.\s*</b>|<span[^>]*class=\"contain\"[^>]*>.*?</span>", "", nome_autor)
        partes = re.split(r"\s+by\s+", nome_autor, 1)
        nome = _html_texto(partes[0]).replace("\xa0", " ").strip()
        autor = _html_texto(re.sub(r'<a class="tdn".*', "", partes[1], flags=re.S)) if len(partes) > 1 else ""
        dl = re.search(r'href="//dl\.dafont\.com/dl/\?f=([\w-]+)"', bloco)
        if not nome or not dl:
            continue
        cat = re.search(r'class="lv1right dfbg">(.*?)</div>', bloco, re.S)
        lic = re.search(r'faq\.php#copyright">([^<]+)<', bloco)
        lic = _html_texto(lic.group(1)) if lic else ""
        lic_pt, livre = LIC_DAFONT.get(lic, (lic or "Veja a licença no site", False))
        downloads = re.search(r'<span class="light">([\d,.]+) downloads', bloco)
        prev = re.search(r"background-image:url\(([^)]*(?:preview\.php|/img/preview/)[^)]*)\)", bloco)
        img = ""
        if prev:
            img = prev.group(1).replace("&amp;", "&")
            if img.startswith("//"):
                img = "https:" + img
            elif img.startswith("/"):
                img = "https://www.dafont.com" + img
            elif not img.startswith("http"):
                img = "https://www.dafont.com/" + img
        itens.append({
            "f": nome, "id": dl.group(1), "s": "dafont", "de": autor,
            "tipo": re.sub(r"^in\s+", "", _html_texto(cat.group(1))) if cat else "",
            "lic": lic_pt, "livre": livre, "img": img, "acento": acento,
            "dl": int(re.sub(r"\D", "", downloads.group(1)) or 0) if downloads else 0,
        })
    mais = f"page={pagina + 1}" in h
    return {"itens": itens, "mais": mais and bool(itens)}


def fontes_site(site, busca="", texto="", pagina=1):
    """{itens:[...], mais, tudo}. "tudo" = a lista veio inteira (a interface filtra sozinha)."""
    if site == "dafont":
        return {**_dafont((busca or "").strip()[:60], texto, max(1, int(pagina or 1))), "tudo": False}
    if site == "fontshare":
        return {"itens": _json_site("fontshare", _lista_fontshare), "mais": False, "tudo": True}
    if site == "fontsquirrel":
        return {"itens": _json_site("fontsquirrel", _lista_squirrel, 7), "mais": False, "tudo": True}
    raise ErroDesign("Site de fontes desconhecido.")


def _url_zip(site, ident):
    if site not in SITES:
        raise ErroDesign("Site de fontes desconhecido.")
    if not re.fullmatch(r"[\w.-]{1,120}", ident or ""):
        raise ErroDesign("Fonte inválida.")
    return {
        "dafont": f"https://dl.dafont.com/dl/?f={ident}",
        "fontshare": f"https://api.fontshare.com/v2/fonts/download/{ident}",
        "fontsquirrel": f"https://www.fontsquirrel.com/fonts/download/{ident}",
    }[site]


def baixar_fonte_site(site, ident, pasta, nome=""):
    """Baixa o .zip do site e tira só os arquivos de fonte (.ttf/.otf). Devolve os caminhos."""
    import zipfile
    url = _url_zip(site, ident)
    try:
        dados = _baixar(url, 90)
    except Exception as e:  # noqa: BLE001
        raise ErroDesign(f"Não consegui baixar do {SITES[site]}. Veja a internet.") from e
    if dados[:4] != b"PK\x03\x04":
        raise ErroDesign(f"O {SITES[site]} não mandou um arquivo .zip para “{nome or ident}”.")
    os.makedirs(pasta, exist_ok=True)
    feitos, vistos = [], set()
    with zipfile.ZipFile(io.BytesIO(dados)) as z:
        membros = [m for m in z.infolist() if not m.is_dir() and "__macosx" not in m.filename.lower()
                   and m.filename.lower().endswith((".ttf", ".otf")) and m.file_size < 40 << 20]
        # alguns sites mandam a mesma fonte em vários formatos: fica fora a pasta de "web"
        desk = [m for m in membros if "/web" not in "/" + m.filename.lower().replace("\\", "/")]
        membros = desk or membros
        estaticas = [m for m in membros if "variable" not in m.filename.lower()]
        membros = estaticas or membros            # com os estilos separados, a "variável" sobra
        com_otf = {os.path.splitext(os.path.basename(m.filename))[0].lower() for m in membros
                   if m.filename.lower().endswith(".otf")}
        for m in membros:
            base = os.path.basename(m.filename.replace("\\", "/"))
            raiz, ext = os.path.splitext(base)
            if ext.lower() == ".ttf" and raiz.lower() in com_otf:
                continue                          # o mesmo estilo em .otf e .ttf: um basta
            base = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", base).strip(". ") or "fonte.ttf"
            if base.lower() in vistos:
                continue
            vistos.add(base.lower())
            c = os.path.join(pasta, base)
            with z.open(m) as src, open(c, "wb") as f:
                f.write(src.read())
            feitos.append(c)
    if not feitos:
        raise ErroDesign(f"O .zip de “{nome or ident}” não tem arquivo .ttf nem .otf.")
    return feitos


def _pasta_site(site, ident):
    _url_zip(site, ident)                                     # confere site e nome
    return os.path.join(_dir_dados("fontes_sites"), site, ident)


def instalar_site(site, ident, nome=""):
    return instalar_arquivos(baixar_fonte_site(site, ident, _pasta_site(site, ident), nome))


def previa_site(site, ident):
    """Arquivo da fonte (o estilo mais "normal") guardado no PC, para a amostra da lista."""
    pasta = _pasta_site(site, ident)
    arqs = [os.path.join(pasta, a) for a in os.listdir(pasta)
            if a.lower().endswith((".ttf", ".otf"))] if os.path.isdir(pasta) else []
    if not arqs:
        arqs = baixar_fonte_site(site, ident, pasta)

    def nota(c):
        n = os.path.basename(c).lower()
        ruins = ("italic", "oblique", "bold", "black", "thin", "light", "heavy", "medium", "semi", "extra", "hair")
        return (sum(r in n for r in ruins), "regular" not in n, len(n))
    return sorted(arqs, key=nota)[0]


# ======================================================================= texturas grátis (CC0)
SITES_TEX = {"polyhaven": "Poly Haven", "ambientcg": "ambientCG"}
# categoria (como aparece no app) -> palavras em inglês que os sites usam
CAT_TEX = {
    "madeira": ["wood", "bark", "planks", "plywood"], "pedra": ["rock", "stone", "marble", "granite", "sandstone"],
    "tijolo": ["brick", "bricks"], "concreto": ["concrete", "plaster", "cement"], "metal": ["metal", "rust", "iron", "steel"],
    "tecido": ["fabric", "cloth", "denim", "cotton", "wool", "leather", "carpet"], "chao": ["floor", "ground", "dirt", "soil", "gravel", "asphalt", "road", "sand", "snow"],
    "azulejo": ["tiles", "tile"], "natureza": ["grass", "moss", "leaves", "terrain", "forest", "bark"],
    "papel": ["paper", "cardboard"], "parede": ["wall", "facade", "plaster", "paint"],
}
# o que o usuário digita em português -> inglês (as buscas dos sites são em inglês)
PT_EN = {
    "madeira": "wood", "pedra": "stone", "rocha": "rock", "tijolo": "brick", "concreto": "concrete", "cimento": "concrete",
    "metal": "metal", "ferrugem": "rust", "ferro": "iron", "aço": "steel", "tecido": "fabric", "pano": "fabric",
    "couro": "leather", "jeans": "denim", "lã": "wool", "tapete": "carpet", "chão": "floor", "piso": "floor",
    "terra": "dirt", "areia": "sand", "neve": "snow", "grama": "grass", "musgo": "moss", "folhas": "leaves",
    "folha": "leaves", "azulejo": "tiles", "ladrilho": "tiles", "mármore": "marble", "marmore": "marble",
    "granito": "granite", "papel": "paper", "papelão": "cardboard", "parede": "wall", "reboco": "plaster",
    "asfalto": "asphalt", "rua": "road", "cascalho": "gravel", "telhado": "roof", "telha": "roof", "casca": "bark",
    "tinta": "paint", "plástico": "plastic", "vidro": "glass", "gelo": "ice", "lava": "lava", "água": "water",
}


def _en(busca):
    return " ".join(PT_EN.get(w, w) for w in (busca or "").lower().split())


def _lista_polyhaven():
    def buscar():
        d = json.loads(_baixar("https://api.polyhaven.com/assets?t=textures", 60))
        itens = []
        for ident, a in d.items():
            itens.append({"id": ident, "nome": a.get("name") or ident,
                          "tags": [t.lower() for t in (a.get("tags") or []) + (a.get("categories") or [])],
                          "max": max(a.get("max_resolution") or [0]), "pop": a.get("download_count", 0),
                          "data": a.get("date_published", 0)})
        return itens
    return _json_site("tex_polyhaven", buscar, dias=2)


def _k(px):
    return f"{max(1, round(px / 1024))}K" if px else ""


def texturas(site, busca="", categoria="", pagina=1, ordem="pop"):
    """Lista de texturas grátis com miniatura. 40 por página."""
    por = 40
    termos = _en(busca).split()
    if site == "polyhaven":
        itens = _lista_polyhaven()
        cat = CAT_TEX.get(categoria, [])
        def ok(it):
            txt = " ".join([it["nome"].lower(), it["id"]] + it["tags"])
            if cat and not any(c in it["tags"] or c in it["id"] for c in cat):
                return False
            return all(t in txt for t in termos)
        achados = [it for it in itens if ok(it)]
        achados.sort(key=(lambda i: -i["data"]) if ordem == "nova" else
                     (lambda i: i["nome"].lower()) if ordem == "az" else (lambda i: -i["pop"]))
        total = len(achados)
        fatia = achados[(pagina - 1) * por: pagina * por]
        return {"total": total, "itens": [{
            "site": "polyhaven", "id": it["id"], "nome": it["nome"], "max": _k(it["max"]),
            "miniatura": f"https://cdn.polyhaven.com/asset_img/thumbs/{it['id']}.png?width=320&height=320",
            "pagina": f"https://polyhaven.com/a/{it['id']}"} for it in fatia]}
    if site == "ambientcg":
        q = " ".join(termos + ([CAT_TEX[categoria][0]] if categoria in CAT_TEX else []))
        ordena = {"nova": "Latest", "az": "Alphabet"}.get(ordem, "Popular")
        url = ("https://ambientcg.com/api/v2/full_json?type=Material&include=imageData,downloadData"
               f"&limit={por}&offset={(pagina - 1) * por}&sort={ordena}&q={urllib.parse.quote(q)}")
        try:
            d = json.loads(_baixar(url, 40))
        except Exception as e:  # noqa: BLE001
            raise ErroDesign("Sem internet para buscar as texturas do ambientCG.") from e
        itens = []
        for a in d.get("foundAssets") or []:
            pv = a.get("previewImage") or {}
            res = [x.get("attribute", "") for pasta in (a.get("downloadFolders") or {}).values()
                   for cat in (pasta.get("downloadFiletypeCategories") or {}).values()
                   for x in cat.get("downloads") or []]
            ks = sorted({int(m.group(1)) for r in res for m in [re.match(r"(\d+)K-JPG$", r)] if m})
            itens.append({"site": "ambientcg", "id": a["assetId"], "nome": a.get("displayName") or a["assetId"],
                          "max": f"{ks[-1]}K" if ks else "", "miniatura": pv.get("256-JPG-242424") or pv.get("256-PNG", ""),
                          "pagina": a.get("shortLink") or f"https://ambientcg.com/a/{a['assetId']}"})
        return {"total": d.get("numberOfResults", len(itens)), "itens": itens}
    raise ErroDesign("Site de texturas desconhecido.")


def _gravar(url, destino, progresso=None):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    tmp = destino + ".part"
    with urllib.request.urlopen(req, timeout=60) as r, open(tmp, "wb") as f:  # noqa: S310
        while True:
            b = r.read(1 << 20)
            if not b:
                break
            f.write(b)
            if progresso:
                progresso(len(b))
    os.replace(tmp, destino)
    return destino


def tamanho_real_cm(site, ident):
    """Quanto a textura cobre no mundo real (cm), quando o site informa."""
    try:
        if site == "polyhaven":
            d = json.loads(_baixar(f"https://api.polyhaven.com/info/{urllib.parse.quote(ident)}", 20))
            dim = d.get("dimensions") or []
            if dim and dim[0]:
                return round(dim[0] / 10)               # vem em milímetros
        elif site == "ambientcg":
            d = json.loads(_baixar("https://ambientcg.com/api/v2/full_json?id=" + urllib.parse.quote(ident), 20))
            a = (d.get("foundAssets") or [{}])[0]
            if a.get("dimensionX"):
                return round(float(a["dimensionX"]))   # em cm
    except Exception:  # noqa: BLE001
        pass
    return None


MAPAS_PH = [("Diffuse", "cor"), ("nor_gl", "normal"), ("Rough", "rugosidade"), ("AO", "oclusao"), ("Displacement", "altura")]


def baixar_textura(site, ident, resolucao, pasta, tudo=False, progresso=None):
    """Baixa a textura em JPG na resolução pedida (1K, 2K, 4K, 8K).
    tudo=False: só a imagem da cor (para usar como fundo/textura em design).
    tudo=True: todos os mapas (normal, rugosidade, altura… para 3D). Devolve os arquivos."""
    import zipfile
    res = (resolucao or "4K").upper()
    if not re.fullmatch(r"\d{1,2}K", res) or not re.fullmatch(r"[A-Za-z0-9_\-]+", ident or ""):
        raise ErroDesign("Textura inválida.")
    os.makedirs(pasta, exist_ok=True)
    feitos = []
    if site == "polyhaven":
        try:
            arqs = json.loads(_baixar(f"https://api.polyhaven.com/files/{ident}", 40))
        except Exception as e:  # noqa: BLE001
            raise ErroDesign("Não consegui falar com o Poly Haven. Veja a internet.") from e
        for chave, nome in (MAPAS_PH if tudo else MAPAS_PH[:1]):
            mapa = arqs.get(chave) or {}
            if not mapa:
                continue
            k = res.lower() if res.lower() in mapa else sorted(mapa, key=lambda x: -int(x[:-1]))[0]
            info = mapa[k].get("jpg") or mapa[k].get("png")
            if not info:
                continue
            ext = os.path.splitext(info["url"])[1]
            feitos.append(_gravar(info["url"], os.path.join(pasta, f"{ident}_{nome}_{k.upper()}{ext}"), progresso))
    elif site == "ambientcg":
        url = f"https://ambientcg.com/get?file={ident}_{res}-JPG.zip"
        tmp = os.path.join(pasta, f".{ident}_{res}.zip")
        try:
            _gravar(url, tmp, progresso)
        except Exception as e:  # noqa: BLE001
            raise ErroDesign(f"O ambientCG não tem “{ident}” em {res}. Tente outra resolução.") from e
        try:
            with zipfile.ZipFile(tmp) as z:
                for m in z.infolist():
                    base = os.path.basename(m.filename.replace("\\", "/"))
                    if m.is_dir() or not base.lower().endswith((".jpg", ".jpeg", ".png")):
                        continue
                    if (not tudo and "_color" not in base.lower()) or base.lower().startswith(ident.lower() + "."):
                        continue
                    c = os.path.join(pasta, re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", base))
                    with z.open(m) as src, open(c, "wb") as f:
                        while True:
                            b = src.read(1 << 20)
                            if not b:
                                break
                            f.write(b)
                    feitos.append(c)
        except zipfile.BadZipFile as e:
            raise ErroDesign(f"O ambientCG não mandou um .zip para “{ident}”.") from e
        finally:
            try:
                os.remove(tmp)
            except OSError:
                pass
    else:
        raise ErroDesign("Site de texturas desconhecido.")
    if not feitos:
        raise ErroDesign("Essa textura não tem arquivo nessa resolução.")
    return feitos


# ======================================================================= imagens
def abrir_imagem(origem):
    """origem: caminho de arquivo ou 'data:image/...;base64,...' (imagem colada)."""
    from PIL import Image, ImageOps
    if isinstance(origem, str) and origem.startswith("data:"):
        dados = base64.b64decode(origem.split(",", 1)[1])
        im = Image.open(io.BytesIO(dados))
    else:
        try:
            import pillow_heif
            pillow_heif.register_heif_opener()
        except ImportError:
            pass
        im = Image.open(origem)
    im.load()
    return ImageOps.exif_transpose(im)


def previa(im, lado=1400):
    im = im.copy()
    im.thumbnail((lado, lado))
    if im.mode not in ("RGB", "RGBA"):
        im = im.convert("RGBA")
    buf = io.BytesIO()
    im.save(buf, "PNG" if im.mode == "RGBA" else "JPEG", quality=88)
    tipo = "png" if im.mode == "RGBA" else "jpeg"
    return f"data:image/{tipo};base64," + base64.b64encode(buf.getvalue()).decode()


def cores_da_imagem(origem, n=6):
    """Cores principais da imagem (k-means), da que mais aparece para a que menos aparece."""
    from PIL import Image
    im = abrir_imagem(origem)
    vista = previa(im, 900)
    im = im.convert("RGBA")
    im.thumbnail((220, 220))
    fundo = Image.new("RGBA", im.size, (255, 255, 255, 255))
    rgb = Image.alpha_composite(fundo, im).convert("RGB")
    q = rgb.quantize(colors=max(2, min(12, int(n) + 2)), method=Image.Quantize.MEDIANCUT, kmeans=3)
    pal = q.getpalette()
    contagem = sorted(q.getcolors(), reverse=True)
    total = sum(c for c, _ in contagem)
    cores = []
    for c, i in contagem:
        r, g, b = pal[i * 3:i * 3 + 3]
        # junta cores quase iguais
        if any(abs(r - x[0]) + abs(g - x[1]) + abs(b - x[2]) < 40 for x in (cc["rgb"] for cc in cores)):
            continue
        cores.append({"hex": f"#{r:02x}{g:02x}{b:02x}", "rgb": (r, g, b), "pct": round(c * 100 / total, 1)})
        if len(cores) >= int(n):
            break
    return {"cores": [{"hex": c["hex"], "pct": c["pct"]} for c in cores], "previa": vista}


# ======================================================================= achar a fonte
def _mascara_tinta(np, cv2, cinza):
    """Separa as letras do fundo (Otsu). Funciona com letra escura no claro e clara no escuro."""
    _, b = cv2.threshold(cinza, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    borda = np.concatenate([b[0], b[-1], b[:, 0], b[:, -1]])
    tinta = b == 0 if (borda > 0).mean() > 0.5 else b > 0     # o fundo é o que domina a borda
    tinta = tinta.astype(np.uint8)
    n, rot, est, _ = cv2.connectedComponentsWithStats(tinta, 8)
    minimo = max(3, tinta.size * 0.00003)
    for i in range(1, n):
        if est[i, cv2.CC_STAT_AREA] < minimo:
            tinta[rot == i] = 0
    return tinta


def _recortar(np, m):
    ys, xs = np.nonzero(m)
    if not len(xs):
        return None
    return m[ys.min():ys.max() + 1, xs.min():xs.max() + 1]


ALTURA = 56


def _preparar_alvo(np, cv2, im, caixa):
    w, h = im.size
    if caixa:
        x0, y0, x1, y1 = (max(0.0, min(1.0, float(v))) for v in caixa)
        if x1 - x0 > 0.005 and y1 - y0 > 0.005:
            im = im.crop((int(x0 * w), int(y0 * h), max(int(x1 * w), int(x0 * w) + 2), max(int(y1 * h), int(y0 * h) + 2)))
    rgb = im.convert("RGBA")
    from PIL import Image
    fundo = Image.new("RGBA", rgb.size, (255, 255, 255, 255))
    cinza = np.array(Image.alpha_composite(fundo, rgb).convert("L"))
    if cinza.shape[0] < 60:                 # letra pequena: amplia antes de separar
        f = 60 / cinza.shape[0]
        cinza = cv2.resize(cinza, None, fx=f, fy=f, interpolation=cv2.INTER_CUBIC)
    m = _recortar(np, _mascara_tinta(np, cv2, cinza))
    if m is None or m.shape[0] < 4:
        raise ErroDesign("Não achei letras na parte escolhida. Marque só a linha de texto.")
    return m


def _normalizar(np, cv2, m, largura=None):
    h, w = m.shape
    lw = largura or max(4, int(round(ALTURA * w / h)))
    return (cv2.resize(m.astype(np.float32), (lw, ALTURA), interpolation=cv2.INTER_AREA) > 0.35).astype(np.uint8)


class _Alvo:
    def __init__(self, np, cv2, m):
        self.m = m
        self.asp = m.shape[1] / m.shape[0]
        self.n = _normalizar(np, cv2, m)
        self.dt = cv2.distanceTransform((1 - self.n).astype(np.uint8), cv2.DIST_L2, 3)
        self.dens = self.n.mean()
        self.perfil = self.n.mean(axis=0)


def _renderizar(np, ImageFont, Image, ImageDraw, caminho, texto, indice=0):
    try:
        fonte = ImageFont.truetype(caminho, 72, index=indice)
    except Exception:  # noqa: BLE001
        return None, None
    try:
        x0, y0, x1, y1 = fonte.getbbox(texto)
    except Exception:  # noqa: BLE001
        return None, None
    if x1 - x0 < 2 or y1 - y0 < 2:
        return None, None
    im = Image.new("L", (x1 - x0 + 8, y1 - y0 + 8), 0)
    ImageDraw.Draw(im).text((4 - x0, 4 - y0), texto, font=fonte, fill=255)
    return np.array(im) > 127, fonte


def _faltam_letras(np, fonte, Image, ImageDraw, texto):
    """True se a fonte não tem alguma letra do texto (sairia o quadradinho vazio)."""
    def desenho(c):
        try:
            return np.array(fonte.getmask(c)).tobytes()
        except Exception:  # noqa: BLE001
            return b""
    nada = desenho("\U000f0000")
    for c in set(texto.replace(" ", "")):
        if desenho(c) == nada and nada:
            return True
    return False


def _nota(np, cv2, alvo, m):
    c = _normalizar(np, cv2, m, alvo.n.shape[1])
    if not c.any():
        return 9.0
    dtc = cv2.distanceTransform((1 - c).astype(np.uint8), cv2.DIST_L2, 3)
    chamfer = (alvo.dt[c > 0].mean() + dtc[alvo.n > 0].mean()) / 2 / ALTURA
    asp = abs(np.log((m.shape[1] / m.shape[0]) / alvo.asp))
    dens = abs(c.mean() - alvo.dens) / max(alvo.dens, 0.05)
    perfil = np.abs(c.mean(axis=0) - alvo.perfil).mean()
    return chamfer * 10 + asp * 2.2 + dens * 1.3 + perfil * 2.0


def _google_populares(progresso, cancelado):
    """Baixa (só da 1ª vez) o normal e o negrito das famílias mais usadas do Google Fonts."""
    pasta = _dir_dados("achar")
    # sem as versões japonesa/chinesa/coreana (arquivos enormes e repetem o desenho latino)
    fams = [x for x in fontes_google() if x["c"] != "mono"
            and not re.search(r"\b(JP|SC|TC|HK|KR)$", x["f"])][:GOOGLE_PARA_ACHAR]
    faltam = []
    arquivos = []
    for x in fams:
        quer = [v for v in ("400", "700", "400i") if v in x["v"]][:2] or x["v"][:1]
        for v in quer:
            c = os.path.join(pasta, re.sub(r"[^\w-]", "", x["f"].replace(" ", "")) + f"-{v}.ttf")
            arquivos.append((c, x["f"], v))
            if not os.path.exists(c):
                faltam.append((c, x["f"], v))
    if faltam:
        feitos = [0]
        trava = threading.Lock()

        def um(item):
            c, fam, v = item
            if cancelado():
                return
            try:
                css = _baixar(CSS_URL + urllib.parse.quote(fam) + ":" + _variante_css(v), 20).decode()
                u = re.search(r"url\((https://[^)]+)\)", css)
                if u:
                    dados = _baixar(u.group(1), 30)
                    with open(c + ".tmp", "wb") as f:
                        f.write(dados)
                    os.replace(c + ".tmp", c)
            except Exception:  # noqa: BLE001
                pass
            with trava:
                feitos[0] += 1
                progresso(f"Preparando fontes do Google (só da primeira vez)… {feitos[0]}/{len(faltam)}",
                          feitos[0] * 40 / len(faltam))
        with ThreadPoolExecutor(8) as ex:
            list(ex.map(um, faltam))
    return [(c, fam, v) for c, fam, v in arquivos if os.path.exists(c)]


def achar_fonte(origem, caixa, texto, pc=True, google=True, progresso=None, cancelado=None):
    import cv2
    import numpy as np
    from PIL import Image, ImageDraw, ImageFont
    progresso = progresso or (lambda *a: None)
    cancelado = cancelado or (lambda: False)
    texto = re.sub(r"\s+", " ", (texto or "").strip())
    if not texto:
        raise ErroDesign("Digite o texto que aparece na parte marcada da imagem.")
    if len(texto) > 60:
        texto = texto[:60]
    im = abrir_imagem(origem)
    alvo = _Alvo(np, cv2, _preparar_alvo(np, cv2, im, caixa))

    candidatos = []                     # (caminho, nome para mostrar, família, origem)
    if pc:
        fontes_pc()
        for c, nm in _cache_pc["arquivos"] or []:
            candidatos.append((c, nm[2], nm[0], "pc"))
    if google:
        try:
            nomes_v = {"400": "", "700": " Bold", "400i": " Italic"}
            for c, fam, v in _google_populares(progresso, cancelado):
                candidatos.append((c, fam + nomes_v.get(v, f" {v}"), fam, "google"))
        except ErroDesign:
            if not candidatos:
                raise
    if not candidatos:
        raise ErroDesign("Nenhuma fonte para comparar.")
    resultados = []
    for i, (c, nome, fam, onde) in enumerate(candidatos):
        if cancelado():
            raise ErroDesign("Cancelado.")
        if i % 20 == 0:
            progresso(f"Comparando com {len(candidatos)} fontes… {i}/{len(candidatos)}",
                      40 + i * 60 / len(candidatos))
        m, fonte = _renderizar(np, ImageFont, Image, ImageDraw, c, texto)
        if m is None:
            continue
        m = _recortar(np, m)
        if m is None:
            continue
        if _faltam_letras(np, fonte, Image, ImageDraw, texto):
            continue
        resultados.append((_nota(np, cv2, alvo, m), nome, fam, onde, c))
    if not resultados:
        raise ErroDesign("Nenhuma fonte conseguiu escrever esse texto.")
    resultados.sort(key=lambda r: r[0])
    # uma entrada por família (a melhor variante dela)
    vistos, top = set(), []
    for r in resultados:
        if r[2].lower() in vistos:
            continue
        vistos.add(r[2].lower())
        top.append(r)
        if len(top) >= 12:
            break
    melhor = top[0][0]
    saida = []
    for nota, nome, fam, onde, c in top:
        m, _ = _renderizar(np, ImageFont, Image, ImageDraw, c, texto)
        m = np.pad(_recortar(np, m), 3)
        pv = Image.fromarray(((1 - m) * 255).astype("uint8"))
        pv.thumbnail((560, 64))
        buf = io.BytesIO()
        pv.save(buf, "PNG")
        parecido = max(1, min(99, int(round(100 * (1 / (1 + max(0.0, nota - melhor * 0.6)))))))
        saida.append({"nome": nome, "familia": fam, "origem": onde, "parecido": parecido,
                      "imagem": "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()})
    t = np.pad(alvo.m.astype("uint8"), 3)
    pv = Image.fromarray((1 - t) * 255)
    pv.thumbnail((560, 64))
    buf = io.BytesIO()
    pv.save(buf, "PNG")
    return {"itens": saida, "alvo": "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode(),
            "total": len(resultados)}


PASTA_DESIGN = None      # Configurações → Onde salvar → Design (o app preenche); vazio = Downloads


def pasta_downloads(padrao=False):
    if PASTA_DESIGN and not padrao:
        return PASTA_DESIGN
    if os.name == "nt":
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                                r"Software\Microsoft\Windows\CurrentVersion\Explorer\Shell Folders") as k:
                return winreg.QueryValueEx(k, "{374DE290-123F-4565-9164-39C4925E467B}")[0]
        except OSError:
            pass
    return os.path.join(os.path.expanduser("~"), "Downloads")


if __name__ == "__main__":  # teste rápido
    print(len(fontes_google()), "do Google;", len(fontes_pc()), "no PC", file=sys.stderr)
