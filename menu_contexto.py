"""Menu "Baixador" no botão direito do Explorador de Arquivos (Windows).

Clique com o botão direito num arquivo → Baixador → abre uma lista ao lado com as conversões e
ferramentas daquele tipo de arquivo. O trabalho é feito sem abrir o app: aparece só uma janelinha
de andamento no canto da tela, que vira "Pronto" no fim.

Tudo fica no usuário atual (HKEY_CURRENT_USER): não precisa de administrador e sai sem deixar resto.
No Windows 11 o menu aparece em "Mostrar mais opções", a não ser que o menu clássico esteja ligado
(opção no app).

Vários arquivos selecionados: o Windows abre o programa uma vez para CADA arquivo. As cópias se
organizam: todas escrevem o arquivo numa fila e só a primeira (a "líder") faz o trabalho.
"""
import os
import sys
import tempfile
import threading
import time

CHAVE_RAIZ = r"Software\Classes"
NOME = "Baixador"
PROGID_VER = "Baixador.Visualizador"
# Menu clássico do Windows 11 (o mesmo truque usado por muitos programas; só no usuário atual)
CLSID_CLASSICO = r"Software\Classes\CLSID\{86ca1aa0-34aa-4e8b-a509-50c905bae2a2}"

FERRAMENTAS_PDF = [  # (ação, texto)
    ("pdf_comprimir", "Comprimir PDF"),
    ("pdf_girar", "Girar 90° para a direita"),
    ("pdf_numerar", "Numerar as páginas"),
    ("pdf_juntar", "Juntar os PDFs selecionados"),
]
TEXTOS_FIXOS = dict(FERRAMENTAS_PDF)
TEXTOS_FIXOS["img_pdf"] = "Juntar as imagens selecionadas em um PDF"


# ------------------------------------------------------------------ o que aparece em cada tipo
def _texto_conversao(d):
    r = d["rotulo"]
    if r.startswith("Só o áudio: "):
        texto = "Extrair o áudio em " + r[len("Só o áudio: "):]
    elif r.startswith("Imagens "):
        texto = "Converter em imagens " + r[len("Imagens "):]
    else:
        texto = "Converter para " + r
    if "sem perda" in (d.get("nota") or ""):
        texto += f"  ({d['nota']})"
    return texto


def itens_para(ext):
    """Lista de (ação, texto, separador_antes) para a extensão, conforme o que este PC consegue fazer."""
    import conversor
    import visualizador
    itens = []
    if ext in visualizador.TODOS:
        itens.append(("ver", "Visualizar", False))
    falso = "arquivo." + ext
    tipo = conversor.tipo_de(falso)
    if tipo:
        primeiro = True
        for d in conversor.destinos(falso):
            itens.append((f"conv:{d['ext']}", _texto_conversao(d), primeiro and bool(itens)))
            primeiro = False
    if tipo == "pdf":
        for i, (acao, texto) in enumerate(FERRAMENTAS_PDF):
            itens.append((acao, texto, i == 0))
    elif tipo == "imagem":
        itens.append(("img_pdf", TEXTOS_FIXOS["img_pdf"], True))
    return itens


def extensoes():
    import conversor
    import visualizador
    exts = set(visualizador.TODOS) - set(visualizador.TEXTO)
    for lista in conversor.TIPOS.values():
        exts |= set(lista)
    return sorted(exts)


# ------------------------------------------------------------------ registro
def comando_base():
    """Como o Windows deve chamar o programa."""
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}"'
    py = sys.executable
    pyw = os.path.join(os.path.dirname(py), "pythonw.exe")
    if os.path.exists(pyw):
        py = pyw
    script = os.path.join(os.path.dirname(os.path.abspath(__file__)), "baixador.py")
    return f'"{py}" "{script}"'


def _icone():
    if getattr(sys, "frozen", False):
        return f"{sys.executable},0"
    ico = os.path.join(os.path.dirname(os.path.abspath(__file__)), "icone.ico")
    return ico if os.path.exists(ico) else ""


def _apagar_arvore(winreg, raiz, caminho):
    try:
        with winreg.OpenKey(raiz, caminho, 0, winreg.KEY_ALL_ACCESS) as k:
            while True:
                try:
                    sub = winreg.EnumKey(k, 0)
                except OSError:
                    break
                _apagar_arvore(winreg, raiz, caminho + "\\" + sub)
        winreg.DeleteKey(raiz, caminho)
    except FileNotFoundError:
        pass


def _avisar_explorador():
    try:
        import ctypes
        ctypes.windll.shell32.SHChangeNotify(0x08000000, 0, None, None)  # SHCNE_ASSOCCHANGED
    except Exception:  # noqa: BLE001
        pass


def instalado():
    if os.name != "nt":
        return False
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, rf"{CHAVE_RAIZ}\{PROGID_VER}\shell\open\command") as k:
            return winreg.QueryValue(k, None)
    except OSError:
        return False


def instalar():
    if os.name != "nt":
        raise RuntimeError("O menu do botão direito só existe no Windows.")
    import winreg
    desinstalar(avisar=False)
    H = winreg.HKEY_CURRENT_USER
    cmd = comando_base()
    icone = _icone()

    def chave(caminho, valores=None, padrao=None):
        with winreg.CreateKeyEx(H, caminho, 0, winreg.KEY_WRITE) as k:
            if padrao is not None:
                winreg.SetValueEx(k, "", 0, winreg.REG_SZ, padrao)
            for nome, v in (valores or {}).items():
                if isinstance(v, int):
                    winreg.SetValueEx(k, nome, 0, winreg.REG_DWORD, v)
                else:
                    winreg.SetValueEx(k, nome, 0, winreg.REG_SZ, v)

    # "Abrir com → Visualizador do Baixador" (e dá para deixar como padrão para PSD, SVG…)
    import visualizador
    chave(rf"{CHAVE_RAIZ}\{PROGID_VER}", {"FriendlyTypeName": "Visualizador do Baixador"}, padrao="Visualizador do Baixador")
    if icone:
        chave(rf"{CHAVE_RAIZ}\{PROGID_VER}\DefaultIcon", padrao=icone)
    chave(rf"{CHAVE_RAIZ}\{PROGID_VER}\shell\open", {"FriendlyAppName": "Visualizador do Baixador"})
    chave(rf"{CHAVE_RAIZ}\{PROGID_VER}\shell\open\command", padrao=f'{cmd} --ver "%1"')

    for e in extensoes():
        itens = itens_para(e)
        if not itens:
            continue
        if e in visualizador.TODOS:
            chave(rf"{CHAVE_RAIZ}\.{e}\OpenWithProgids", {PROGID_VER: ""})
        base = rf"{CHAVE_RAIZ}\SystemFileAssociations\.{e}\shell\{NOME}"
        v = {"MUIVerb": NOME, "SubCommands": ""}
        if icone:
            v["Icon"] = icone
        chave(base, v)
        for i, (acao, texto, separador) in enumerate(itens):
            sub = rf"{base}\shell\{i:02d}"
            vv = {"MUIVerb": texto, "MultiSelectModel": "Player"}
            if separador:
                vv["CommandFlags"] = 0x20       # linha antes deste item
            chave(sub, vv)
            arg = '--ver "%1"' if acao == "ver" else f'--acao {acao} "%1"'
            chave(sub + r"\command", padrao=f"{cmd} {arg}")
    _avisar_explorador()
    return True


def desinstalar(avisar=True):
    if os.name != "nt":
        return True
    import winreg
    H = winreg.HKEY_CURRENT_USER
    try:
        exts = extensoes()
    except Exception:  # noqa: BLE001
        exts = []
    for e in set(exts) | {"jpg", "jpeg", "png", "webp", "bmp", "gif", "tif", "tiff", "heic", "heif", "pdf"}:
        _apagar_arvore(winreg, H, rf"{CHAVE_RAIZ}\SystemFileAssociations\.{e}\shell\{NOME}")
        try:
            with winreg.OpenKey(H, rf"{CHAVE_RAIZ}\.{e}\OpenWithProgids", 0, winreg.KEY_SET_VALUE) as k:
                winreg.DeleteValue(k, PROGID_VER)
        except OSError:
            pass
    _apagar_arvore(winreg, H, rf"{CHAVE_RAIZ}\{PROGID_VER}")
    _apagar_arvore(winreg, H, rf"{CHAVE_RAIZ}\*\shell\{NOME}Abrir")   # versão anterior
    if avisar:
        _avisar_explorador()
    return True


def atualizar_se_mudou():
    """Se o programa mudou de lugar (ou de versão), refaz o menu apontando para o lugar novo."""
    atual = instalado()
    if atual and comando_base() not in atual:
        try:
            instalar()
        except OSError:
            pass


# ---- menu clássico do Windows 11 -------------------------------------------------------------
def classico_ligado():
    if os.name != "nt":
        return False
    import winreg
    try:
        winreg.OpenKey(winreg.HKEY_CURRENT_USER, CLSID_CLASSICO + r"\InprocServer32").Close()
        return True
    except OSError:
        return False


def classico(ligar):
    import winreg
    if ligar:
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, CLSID_CLASSICO + r"\InprocServer32", 0, winreg.KEY_WRITE) as k:
            winreg.SetValueEx(k, "", 0, winreg.REG_SZ, "")
    else:
        _apagar_arvore(winreg, winreg.HKEY_CURRENT_USER, CLSID_CLASSICO)
    return classico_ligado()


def reiniciar_explorador():
    import subprocess
    sem_janela = 0x08000000
    subprocess.run(["taskkill", "/f", "/im", "explorer.exe"], creationflags=sem_janela, capture_output=True)
    subprocess.Popen(["explorer.exe"], creationflags=sem_janela)


# ------------------------------------------------------------------ vários arquivos de uma vez
def _fila(nome):
    pasta = os.path.join(tempfile.gettempdir(), "Baixador-fila")
    os.makedirs(pasta, exist_ok=True)
    nome = "".join(c if c.isalnum() or c in "_-" else "_" for c in nome)
    return os.path.join(pasta, nome + ".txt"), os.path.join(pasta, nome + ".trava")


def juntar_selecao(nome, arquivo, silencio=0.8, limite=20.0):
    """Devolve a lista de todos os arquivos selecionados (se este processo for o líder)
    ou None (outro processo vai cuidar do trabalho)."""
    fila, trava = _fila(nome)
    fd = os.open(fila, os.O_WRONLY | os.O_CREAT | os.O_APPEND)
    os.write(fd, (os.path.abspath(arquivo) + "\n").encode("utf-8"))
    os.close(fd)
    try:
        if os.path.exists(trava) and time.time() - os.path.getmtime(trava) > 60:
            os.remove(trava)   # trava esquecida por uma execução que travou
    except OSError:
        pass
    try:
        os.close(os.open(trava, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
    except FileExistsError:
        return None
    try:
        inicio = time.time()
        ultimo, quieto_desde = -1, time.time()
        while time.time() - inicio < limite:
            try:
                tam = os.path.getsize(fila)
            except OSError:
                tam = 0
            if tam != ultimo:
                ultimo, quieto_desde = tam, time.time()
            elif time.time() - quieto_desde >= silencio:
                break
            time.sleep(0.1)
        processando = fila + f".{os.getpid()}"
        os.replace(fila, processando)
        with open(processando, encoding="utf-8") as f:
            itens = [l.strip() for l in f if l.strip()]
        os.remove(processando)
    finally:
        try:
            os.remove(trava)
        except OSError:
            pass
    vistos, lista = set(), []
    for i in itens:
        if i.lower() not in vistos:
            vistos.add(i.lower())
            lista.append(i)
    return lista


# ------------------------------------------------------------------ mensagens
def caixa(texto, titulo=NOME, pergunta=False, erro=False):
    if os.name != "nt":
        print(titulo + ":", texto)
        return False
    import ctypes
    estilo = 0x40 | 0x40000           # ícone de informação, sempre na frente
    if erro:
        estilo = 0x10 | 0x40000
    if pergunta:
        estilo |= 0x4                 # Sim / Não
    return ctypes.windll.user32.MessageBoxW(None, texto, titulo, estilo) == 6


def _mostrar_na_pasta(c):
    if os.name == "nt":
        import subprocess
        subprocess.Popen(["explorer", "/select,", c])


class Andamento:
    """Janelinha discreta no canto da tela (como a de copiar arquivos do Windows).
    Sem interface gráfica disponível, cai para mensagens simples."""

    def __init__(self, titulo, trabalho):
        self.titulo, self.trabalho = titulo, trabalho
        self.cancelado = False
        self._estado = ("Começando…", None)
        self._fim = None

    def progresso(self, texto, pct=None):
        self._estado = (texto, pct)

    def rodar(self):
        try:
            import tkinter as tk
            from tkinter import ttk
        except ImportError:
            return self._sem_janela()
        t = threading.Thread(target=self._trabalhar, daemon=True)
        raiz = tk.Tk()
        raiz.title(NOME)
        raiz.attributes("-topmost", True)
        raiz.resizable(False, False)
        for base in (getattr(sys, "_MEIPASS", ""), os.path.dirname(os.path.abspath(__file__))):
            ico = os.path.join(base, "icone.ico")
            if base and os.path.exists(ico):
                try:
                    raiz.iconbitmap(ico)
                except Exception:  # noqa: BLE001
                    pass
                break
        fundo, texto, suave = "#141414", "#f0efeb", "#a19f99"
        raiz.configure(bg=fundo)
        fonte = ("Segoe UI", 10)
        tk.Label(raiz, text=self.titulo, bg=fundo, fg=texto, font=("Segoe UI Semibold", 11), anchor="w").pack(fill="x", padx=16, pady=(14, 2))
        lbl = tk.Label(raiz, text="Começando…", bg=fundo, fg=suave, font=fonte, anchor="w", width=46, justify="left", wraplength=360)
        lbl.pack(fill="x", padx=16)
        estilo = ttk.Style(raiz)
        try:
            estilo.theme_use("clam")
        except tk.TclError:
            pass
        estilo.configure("B.Horizontal.TProgressbar", troughcolor="#2c2c2a", background="#f0efeb", bordercolor=fundo,
                         lightcolor="#f0efeb", darkcolor="#f0efeb", thickness=4)
        barra = ttk.Progressbar(raiz, style="B.Horizontal.TProgressbar", length=360, mode="indeterminate")
        barra.pack(fill="x", padx=16, pady=(10, 4))
        barra.start(12)
        linha = tk.Frame(raiz, bg=fundo)
        linha.pack(fill="x", padx=12, pady=(6, 12))

        def botao(txt, cmd):
            b = tk.Button(linha, text=txt, command=cmd, bg=fundo, fg=texto, activebackground="#2c2c2a",
                          activeforeground=texto, relief="flat", bd=0, font=fonte, padx=10, pady=3,
                          highlightthickness=1, highlightbackground="#4a4945", cursor="hand2")
            b.pack(side="right", padx=4)
            return b

        def cancelar():
            self.cancelado = True
            lbl.config(text="Cancelando…")
            b_cancel.config(state="disabled")

        b_cancel = botao("Cancelar", cancelar)
        raiz.protocol("WM_DELETE_WINDOW", cancelar)
        raiz.update_idletasks()
        w, h = raiz.winfo_width(), raiz.winfo_height()
        raiz.geometry(f"+{raiz.winfo_screenwidth() - w - 24}+{raiz.winfo_screenheight() - h - 72}")

        def atualizar():
            if self._fim is None:
                txt, pct = self._estado
                lbl.config(text=txt)
                if pct is None:
                    if str(barra["mode"]) != "indeterminate":
                        barra.config(mode="indeterminate")
                        barra.start(12)
                else:
                    if str(barra["mode"]) != "determinate":
                        barra.stop()
                        barra.config(mode="determinate")
                    barra["value"] = pct
                raiz.after(150, atualizar)
                return
            barra.stop()
            ok, conteudo = self._fim
            b_cancel.destroy()
            raiz.protocol("WM_DELETE_WINDOW", raiz.destroy)
            if ok and conteudo:
                barra.config(mode="determinate")
                barra["value"] = 100
                n = len(conteudo)
                nomes = ", ".join(os.path.basename(c) for c in conteudo[:3]) + (f" e mais {n - 3}" if n > 3 else "")
                lbl.config(text=f"✓ Pronto: {nomes}", fg=texto)
                botao("Fechar", raiz.destroy)
                botao("Mostrar na pasta", lambda: (_mostrar_na_pasta(conteudo[0]), raiz.destroy()))
                raiz.after(20000, raiz.destroy)
            elif self.cancelado:
                raiz.destroy()
                return
            else:
                barra.pack_forget()
                lbl.config(text=conteudo or "Nada foi criado.", fg=texto)
                botao("Fechar", raiz.destroy)
            raiz.update_idletasks()
            w2, h2 = raiz.winfo_width(), raiz.winfo_height()
            raiz.geometry(f"+{raiz.winfo_screenwidth() - w2 - 24}+{raiz.winfo_screenheight() - h2 - 72}")

        t.start()
        raiz.after(150, atualizar)
        raiz.mainloop()
        if self._fim is None:      # janela fechada no meio: espera o trabalho parar
            self.cancelado = True
            t.join(timeout=10)

    def _trabalhar(self):
        try:
            criados = self.trabalho(self.progresso, lambda: self.cancelado)
            self._fim = (True, criados)
        except Exception as e:  # noqa: BLE001
            self._fim = (False, f"Não deu certo.\n{str(e)[:400]}")

    def _sem_janela(self):
        self._trabalhar()
        ok, conteudo = self._fim
        if ok and conteudo:
            nomes = "\n".join("• " + os.path.basename(c) for c in conteudo[:8])
            if caixa(f"Pronto!\n\n{nomes}\n\nMostrar na pasta?", pergunta=True):
                _mostrar_na_pasta(conteudo[0])
        elif not self.cancelado:
            caixa(f"{self.titulo}\n\n{conteudo or 'Nada foi criado.'}", erro=True)


# ------------------------------------------------------------------ fazer o trabalho
def _achar_ffmpeg():
    import shutil
    exe = "ffmpeg.exe" if os.name == "nt" else "ffmpeg"
    bases = []
    if getattr(sys, "frozen", False):
        bases += [getattr(sys, "_MEIPASS", ""), os.path.dirname(sys.executable)]
    bases.append(os.path.dirname(os.path.abspath(__file__)))
    for b in bases:
        for p in (os.path.join(b, "ffmpeg", exe), os.path.join(b, exe)):
            if os.path.isfile(p):
                return p
    return shutil.which("ffmpeg")


def _titulo(acao, n):
    if acao.startswith("conv:"):
        t = f"Convertendo para {acao[5:].upper()}"
    else:
        t = TEXTOS_FIXOS.get(acao, acao)
    return t + (f" — {n} arquivos" if n > 1 else "")


def _fazer(acao, arquivos, progresso, cancelado):
    import conversor
    import ferramentas_pdf as P
    conversor.usar_ffmpeg(_achar_ffmpeg())
    if acao.startswith("pdf_"):
        ferramenta, op = {
            "pdf_comprimir": ("comprimir", {"nivel": "medio"}),
            "pdf_girar": ("girar", {"graus": 90}),
            "pdf_numerar": ("numerar", {}),
            "pdf_juntar": ("juntar", {}),
            "pdf_word": ("pdf_word", {}),       # nomes da versão anterior do menu
            "pdf_jpg": ("pdf_imagens", {"formato": "jpg", "dpi": 150}),
            "pdf_texto": ("pdf_texto", {}),
        }[acao]
        if ferramenta == "juntar" and len(arquivos) < 2:
            raise P.ErroPDF("Selecione dois ou mais PDFs para juntar.")
        return P.executar(ferramenta, arquivos, op, "", progresso)
    if acao == "img_pdf":
        progresso("Montando o PDF…", None)
        return [conversor.juntar_imagens_em_pdf(arquivos)]
    destino = acao.split(":", 1)[1] if acao.startswith("conv:") else \
        {"img_jpg": "jpg", "img_png": "png", "aud_mp3": "mp3", "vid_mp4": "mp4", "vid_mp3": "mp3"}[acao]
    criados, erros = [], []
    for n, a in enumerate(arquivos):
        if cancelado():
            break
        nome = os.path.basename(a)
        prefixo = f"{n + 1} de {len(arquivos)}: " if len(arquivos) > 1 else ""

        def prog(texto, pct=None, prefixo=prefixo, nome=nome):
            progresso(f"{prefixo}{nome}\n{texto}", pct)

        try:
            criados += conversor.converter(a, destino, "", prog, cancelado)
        except Exception as e:  # noqa: BLE001
            if not cancelado():
                erros.append(f"{nome}: {e}")
    if erros and not criados:
        raise RuntimeError("\n".join(erros[:5]))
    return criados


def rodar_linha_de_comando(argv):
    """baixador.exe --acao <acao> "<arquivo>" ."""
    if len(argv) < 3:
        caixa("Nenhum arquivo foi recebido.", erro=True)
        return
    acao = argv[1]
    lista = juntar_selecao(acao, argv[2])
    if lista is None:
        return            # outra cópia (a "líder") cuida de todos os selecionados
    arquivos = sorted(lista, key=lambda c: os.path.basename(c).lower())
    Andamento(_titulo(acao, len(arquivos)), lambda prog, canc: _fazer(acao, arquivos, prog, canc)).rodar()
