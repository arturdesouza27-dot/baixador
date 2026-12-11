"""Ajuda a descobrir por que o app não abre.

- Um .exe sem janela de console engole os erros. Aqui tudo vai para "log.txt"
  (em %APPDATA%\\<app>), inclusive falhas que derrubam o programa de uma vez.
- No Windows a janela usa o Microsoft Edge WebView2. Se ele faltar, avisa e
  oferece o link oficial de instalação.
"""
import ctypes
import os
import sys
import time

_arquivo_log = None
LINK_WEBVIEW2 = "https://go.microsoft.com/fwlink/p/?LinkId=2124703"
_CHAVES_WEBVIEW2 = ("{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}",   # runtime
                    "{2CD8A007-E189-409D-A2C8-9AF4EF3C72AA}",   # beta
                    "{0D50BFEC-CD6A-4F9A-964C-C7416E3ACB10}",   # dev
                    "{65C35B14-6C1D-4122-AC46-7148CC9D6497}")   # canary


def pasta_app(nome):
    base = os.environ.get("APPDATA") or os.path.join(os.path.expanduser("~"), ".config")
    return os.path.join(base, nome)


def iniciar(nome_pasta, app, versao):
    """Chamar logo no começo, antes de importar o pywebview."""
    global _arquivo_log
    try:
        pasta = pasta_app(nome_pasta)
        os.makedirs(pasta, exist_ok=True)
        _arquivo_log = open(os.path.join(pasta, "log.txt"), "w", encoding="utf-8", buffering=1)
        if sys.stdout is None:
            sys.stdout = _arquivo_log
        if sys.stderr is None:
            sys.stderr = _arquivo_log
        import faulthandler
        faulthandler.enable(_arquivo_log)
        os.environ.setdefault("PYWEBVIEW_LOG", "debug")
        import platform
        passo(f"{app} {versao} | Python {sys.version.split()[0]} | {platform.platform()} | "
              f"exe={getattr(sys, 'frozen', False)} | pasta={os.path.dirname(sys.executable)}")
    except Exception:  # noqa: BLE001
        pass


def passo(texto):
    linha = f"[{time.strftime('%H:%M:%S')}] {texto}"
    for destino in {id(f): f for f in (_arquivo_log, sys.__stdout__) if f}.values():
        try:
            print(linha, file=destino, flush=True)
        except Exception:  # noqa: BLE001
            pass


def versao_webview2():
    """Versão do WebView2 instalada ('' se não achar). Só no Windows."""
    if os.name != "nt":
        return "não se aplica"
    import winreg
    for chave in _CHAVES_WEBVIEW2:
        for raiz, sub in ((winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients"),
                          (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\EdgeUpdate\Clients"),
                          (winreg.HKEY_CURRENT_USER, r"Software\Microsoft\EdgeUpdate\Clients")):
            try:
                with winreg.OpenKey(raiz, sub + "\\" + chave) as k:
                    v, _ = winreg.QueryValueEx(k, "pv")
                    if v and v != "0.0.0.0":
                        return str(v)
            except OSError:
                continue
    return ""


def conferir_webview2(app):
    """Devolve False se o usuário preferiu sair para instalar o WebView2."""
    v = versao_webview2()
    passo(f"WebView2: {v or 'NÃO encontrado'}")
    if v or os.name != "nt":
        return True
    r = ctypes.windll.user32.MessageBoxW(
        None,
        f"O {app} precisa do “Microsoft Edge WebView2” para mostrar a janela, "
        "e ele não foi encontrado neste computador.\n\n"
        "Quer abrir a página oficial da Microsoft para instalar? (é gratuito e rápido)\n\n"
        "Depois de instalar, abra o app de novo.",
        app, 0x4 | 0x30)  # Sim/Não + ícone de aviso
    if r == 6:  # Sim
        import webbrowser
        webbrowser.open(LINK_WEBVIEW2)
        return False
    return True


def erro_fatal(app, exc, nome_pasta):
    import traceback
    texto = "".join(traceback.format_exception(exc))
    passo("ERRO FATAL:\n" + texto)
    caminho = os.path.join(pasta_app(nome_pasta), "erro.txt")
    try:
        with open(caminho, "w", encoding="utf-8") as f:
            f.write(texto)
    except OSError:
        caminho = "(não foi possível salvar)"
    msg = (f"O {app} não conseguiu abrir.\n\n{str(exc)[:400]}\n\n"
           f"Detalhes salvos em:\n{caminho}")
    if os.name == "nt":
        ctypes.windll.user32.MessageBoxW(None, msg, app, 0x10)
    else:
        print(msg, file=sys.__stderr__ or sys.stderr)
