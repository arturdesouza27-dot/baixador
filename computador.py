"""Computador: check-up, limpar temporários, o que ocupa espaço, desinstalar programas e o que inicia com o Windows.

Tudo roda aqui no PC, sem internet. Nada é apagado sem a pessoa pedir: limpar só tira arquivos temporários
(com mais de um dia) e a Lixeira; desinstalar abre o desinstalador do próprio programa.
"""
import ctypes
import os
import shutil
import string
import subprocess
import tempfile
import time

WIN = os.name == "nt"


def _tam(b):
    for u, n in (("GB", 1 << 30), ("MB", 1 << 20), ("KB", 1 << 10)):
        if b >= n:
            return f"{b / n:.1f} {u}".replace(".", ",")
    return f"{b} B"


# ---------------------------------------------------------------------- discos e memória
def discos():
    saida = []
    letras = [f"{l}:\\" for l in string.ascii_uppercase] if WIN else ["/"]
    for raiz in letras:
        if WIN:
            try:
                tipo = ctypes.windll.kernel32.GetDriveTypeW(raiz)
            except Exception:  # noqa: BLE001
                tipo = 3
            if tipo not in (2, 3):          # removível ou disco fixo (pula CD, rede, inexistente)
                continue
        try:
            u = shutil.disk_usage(raiz)
        except OSError:
            continue
        if u.total:
            saida.append({"raiz": raiz, "total": u.total, "livre": u.free, "usado": u.used,
                          "pct": round(u.used * 100 / u.total)})
    return saida


def memoria():
    if WIN:
        class M(ctypes.Structure):
            _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                        ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                        ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                        ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                        ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
        m = M()
        m.dwLength = ctypes.sizeof(M)
        ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
        return {"total": m.ullTotalPhys, "livre": m.ullAvailPhys}
    try:
        d = {l.split(":")[0]: int(l.split()[1]) * 1024 for l in open("/proc/meminfo") if l.split()[1:]}
        return {"total": d.get("MemTotal", 0), "livre": d.get("MemAvailable", 0)}
    except (OSError, ValueError):
        return {"total": 0, "livre": 0}


def ligado_ha():
    """Segundos desde que o PC foi ligado (ou reiniciado)."""
    if WIN:
        f = ctypes.windll.kernel32.GetTickCount64
        f.restype = ctypes.c_ulonglong
        return f() / 1000
    try:
        return float(open("/proc/uptime").read().split()[0])
    except (OSError, ValueError):
        return 0


# ---------------------------------------------------------------------- temporários
def _pastas_temp():
    p = [("temp", "Arquivos temporários (seus)", tempfile.gettempdir())]
    if WIN:
        p.append(("wintemp", "Arquivos temporários do Windows", os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "Temp")))
        local = os.environ.get("LOCALAPPDATA", "")
        if local:
            p.append(("miniaturas", "Miniaturas de fotos (o Windows refaz sozinho)", os.path.join(local, "Microsoft", "Windows", "Explorer")))
    return p


def _medir(pasta, filtro=None, limite=400000):
    tot, n, pilha = 0, 0, [pasta]
    while pilha and n < limite:
        atual = pilha.pop()
        try:
            with os.scandir(atual) as it:
                for e in it:
                    try:
                        if e.is_symlink():
                            continue
                        if e.is_dir(follow_symlinks=False):
                            pilha.append(e.path)
                        elif not filtro or filtro(e):
                            tot += e.stat(follow_symlinks=False).st_size
                            n += 1
                    except OSError:
                        continue
        except OSError:
            continue
    return tot, n


def _velho(e, horas=24):
    try:
        return time.time() - e.stat(follow_symlinks=False).st_mtime > horas * 3600
    except OSError:
        return False


def _filtro(chave):
    if chave == "miniaturas":
        return lambda e: e.name.lower().startswith(("thumbcache_", "iconcache_")) and e.name.lower().endswith(".db")
    return _velho


def lixeira():
    if not WIN:
        return 0, 0
    class Q(ctypes.Structure):
        _fields_ = [("cbSize", ctypes.c_ulong), ("i64Size", ctypes.c_longlong), ("i64NumItems", ctypes.c_longlong)]
    q = Q()
    q.cbSize = ctypes.sizeof(Q)
    try:
        ctypes.windll.shell32.SHQueryRecycleBinW(None, ctypes.byref(q))
        return q.i64Size, q.i64NumItems
    except Exception:  # noqa: BLE001
        return 0, 0


def temporarios():
    """O que dá para limpar, com o tamanho de cada coisa."""
    itens = []
    for chave, nome, pasta in _pastas_temp():
        if os.path.isdir(pasta):
            tot, n = _medir(pasta, _filtro(chave))
            itens.append({"chave": chave, "nome": nome, "pasta": pasta, "tamanho": tot, "arquivos": n})
    if WIN:
        tot, n = lixeira()
        itens.append({"chave": "lixeira", "nome": "Lixeira", "pasta": "", "tamanho": tot, "arquivos": n})
    return itens


def limpar(chaves):
    """Apaga só o que foi escolhido. Arquivos em uso são pulados sem erro."""
    livre, apagados, pulados = 0, 0, 0
    pastas = {c: p for c, _, p in _pastas_temp()}
    for chave in chaves or []:
        if chave == "lixeira" and WIN:
            tot, n = lixeira()
            # 1 = sem perguntar (a pessoa já confirmou no app), 2 = sem barra de progresso, 4 = sem som
            if ctypes.windll.shell32.SHEmptyRecycleBinW(None, None, 1 | 2 | 4) in (0, -2147418113):
                livre, apagados = livre + tot, apagados + n
            continue
        pasta = pastas.get(chave)
        if not pasta or not os.path.isdir(pasta):
            continue
        filtro = _filtro(chave)
        for raiz, dirs, arqs in os.walk(pasta, topdown=False):
            for a in arqs:
                c = os.path.join(raiz, a)
                try:
                    st = os.lstat(c)
                    if chave == "miniaturas":
                        if not (a.lower().startswith(("thumbcache_", "iconcache_")) and a.lower().endswith(".db")):
                            continue
                    elif time.time() - st.st_mtime <= 24 * 3600:
                        continue
                    os.remove(c)
                    livre += st.st_size
                    apagados += 1
                except OSError:
                    pulados += 1
            if chave != "miniaturas" and raiz != pasta:
                try:
                    os.rmdir(raiz)          # só sai se ficou vazia
                except OSError:
                    pass
        del filtro
    return {"livre": livre, "apagados": apagados, "pulados": pulados}


# ---------------------------------------------------------------------- o que ocupa espaço
def espaco(pasta, cancelado=None, progresso=None):
    """Tamanho de cada coisa dentro da pasta (maiores primeiro) e os maiores arquivos lá dentro."""
    pasta = os.path.abspath(pasta)
    if not os.path.isdir(pasta):
        raise ValueError("Pasta não encontrada.")
    filhos, maiores, contados = [], [], [0]
    inicio = time.monotonic()

    def andar(p):
        tot, pilha = 0, [p]
        while pilha:
            if cancelado and cancelado():
                break
            atual = pilha.pop()
            try:
                with os.scandir(atual) as it:
                    for e in it:
                        try:
                            if e.is_symlink():
                                continue
                            if e.is_dir(follow_symlinks=False):
                                pilha.append(e.path)
                            else:
                                t = e.stat(follow_symlinks=False).st_size
                                tot += t
                                contados[0] += 1
                                if t > 50 * 1024 * 1024:
                                    maiores.append((t, e.path))
                        except OSError:
                            continue
            except OSError:
                continue
            if progresso and contados[0] % 5000 == 0:
                progresso(contados[0], time.monotonic() - inicio)
        return tot
    try:
        entradas = list(os.scandir(pasta))
    except OSError as e:
        raise ValueError(f"Sem permissão para ler essa pasta: {e}") from e
    for e in entradas:
        try:
            if e.is_symlink():
                continue
            if e.is_dir(follow_symlinks=False):
                filhos.append({"nome": e.name, "caminho": e.path, "pasta": True, "tamanho": andar(e.path)})
            else:
                t = e.stat(follow_symlinks=False).st_size
                contados[0] += 1
                filhos.append({"nome": e.name, "caminho": e.path, "pasta": False, "tamanho": t})
                if t > 50 * 1024 * 1024:
                    maiores.append((t, e.path))
        except OSError:
            continue
    filhos.sort(key=lambda x: -x["tamanho"])
    maiores.sort(reverse=True)
    return {"pasta": pasta, "total": sum(f["tamanho"] for f in filhos), "arquivos": contados[0],
            "itens": filhos[:40], "maiores": [{"caminho": c, "nome": os.path.basename(c), "tamanho": t} for t, c in maiores[:25]],
            "cancelado": bool(cancelado and cancelado())}


# ---------------------------------------------------------------------- programas instalados
_CHAVES_DESINST = [
    ("HKLM", r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall", 0x0100),
    ("HKLM", r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall", 0x0200),
    ("HKCU", r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall", 0),
]


def programas():
    if not WIN:
        return []
    import winreg
    raizes = {"HKLM": winreg.HKEY_LOCAL_MACHINE, "HKCU": winreg.HKEY_CURRENT_USER}
    vistos, saida = set(), []
    for raiz, caminho, vista in _CHAVES_DESINST:
        try:
            k = winreg.OpenKey(raizes[raiz], caminho, 0, winreg.KEY_READ | vista)
        except OSError:
            continue
        with k:
            i = 0
            while True:
                try:
                    sub = winreg.EnumKey(k, i)
                except OSError:
                    break
                i += 1
                try:
                    with winreg.OpenKey(k, sub) as s:
                        def v(n, s=s):
                            try:
                                return winreg.QueryValueEx(s, n)[0]
                            except OSError:
                                return None
                        nome, desinst = v("DisplayName"), v("UninstallString")
                        if not nome or not desinst or v("SystemComponent") == 1 or v("ParentKeyName") or v("ReleaseType") in ("Update", "Hotfix", "Security Update"):
                            continue
                        chave = (str(nome).lower(), str(v("DisplayVersion") or ""))
                        if chave in vistos:
                            continue
                        vistos.add(chave)
                        data = str(v("InstallDate") or "")
                        saida.append({"id": f"{raiz}|{vista}|{sub}", "nome": str(nome), "editor": str(v("Publisher") or ""),
                                      "versao": str(v("DisplayVersion") or ""), "tamanho": int(v("EstimatedSize") or 0) * 1024,
                                      "data": f"{data[6:8]}/{data[4:6]}/{data[:4]}" if len(data) == 8 and data.isdigit() else ""})
                except OSError:
                    continue
    saida.sort(key=lambda x: x["nome"].lower())
    return saida


def desinstalar(ident):
    """Abre o desinstalador do próprio programa (ele mesmo pergunta e confirma)."""
    if not WIN:
        raise RuntimeError("Só funciona no Windows.")
    import winreg
    raiz, vista, sub = str(ident).split("|", 2)
    base = {"HKLM": winreg.HKEY_LOCAL_MACHINE, "HKCU": winreg.HKEY_CURRENT_USER}[raiz]
    for caminho in (r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall",):
        with winreg.OpenKey(base, caminho + "\\" + sub, 0, winreg.KEY_READ | int(vista)) as s:
            cmd = winreg.QueryValueEx(s, "UninstallString")[0]
    cmd = os.path.expandvars(str(cmd)).strip()
    if cmd.lower().startswith("msiexec") and "/i" in cmd.lower():
        cmd = cmd.replace("/I", "/X").replace("/i", "/X")     # alguns programas guardam "instalar" em vez de "remover"
    subprocess.Popen(cmd, shell=False)  # noqa: S603 (comando gravado pelo próprio programa no registro)
    return True


# ---------------------------------------------------------------------- o que inicia com o Windows
_RUN = r"Software\Microsoft\Windows\CurrentVersion\Run"
_APROV = r"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved"


def inicializacao():
    if not WIN:
        return []
    import winreg
    itens = []
    fontes = [("HKCU", winreg.HKEY_CURRENT_USER, _RUN, 0, "Run"),
              ("HKLM", winreg.HKEY_LOCAL_MACHINE, _RUN, 0x0100, "Run"),
              ("HKLM", winreg.HKEY_LOCAL_MACHINE, _RUN, 0x0200, "Run32")]
    for raiz, base, caminho, vista, aprov in fontes:
        try:
            k = winreg.OpenKey(base, caminho, 0, winreg.KEY_READ | vista)
        except OSError:
            continue
        with k:
            i = 0
            while True:
                try:
                    nome, valor, _ = winreg.EnumValue(k, i)
                except OSError:
                    break
                i += 1
                itens.append({"id": f"{raiz}|{aprov}|{nome}", "nome": nome, "comando": str(valor),
                              "ligado": _aprovado(base, aprov, nome), "todos": raiz == "HKLM"})
    pastas = [("HKCU", winreg.HKEY_CURRENT_USER, os.path.join(os.environ.get("APPDATA", ""), r"Microsoft\Windows\Start Menu\Programs\Startup")),
              ("HKLM", winreg.HKEY_LOCAL_MACHINE, os.path.join(os.environ.get("PROGRAMDATA", ""), r"Microsoft\Windows\Start Menu\Programs\Startup"))]
    for raiz, base, pasta in pastas:
        try:
            nomes = os.listdir(pasta)
        except OSError:
            continue
        for n in nomes:
            if n.lower() == "desktop.ini":
                continue
            itens.append({"id": f"{raiz}|StartupFolder|{n}", "nome": os.path.splitext(n)[0], "comando": os.path.join(pasta, n),
                          "ligado": _aprovado(base, "StartupFolder", n), "todos": raiz == "HKLM"})
    itens.sort(key=lambda x: x["nome"].lower())
    return itens


def _aprovado(base, aprov, nome):
    import winreg
    try:
        with winreg.OpenKey(base, _APROV + "\\" + aprov) as k:
            v = winreg.QueryValueEx(k, nome)[0]
            return not (isinstance(v, bytes) and v[:1] and v[0] & 1)      # 02 = ligado, 03 = desligado
    except OSError:
        return True


def definir_inicio(ident, ligar):
    """Liga ou desliga do mesmo jeito que o Gerenciador de Tarefas (dá para voltar atrás)."""
    if not WIN:
        raise RuntimeError("Só funciona no Windows.")
    import winreg
    raiz, aprov, nome = str(ident).split("|", 2)
    if aprov not in ("Run", "Run32", "StartupFolder"):
        raise ValueError("Item inválido.")
    base = winreg.HKEY_CURRENT_USER if raiz == "HKCU" else winreg.HKEY_LOCAL_MACHINE
    if ligar:
        dado = b"\x02" + b"\x00" * 11
    else:
        ft = int((time.time() + 11644473600) * 10_000_000)
        dado = b"\x03\x00\x00\x00" + ft.to_bytes(8, "little")
    try:
        with winreg.CreateKeyEx(base, _APROV + "\\" + aprov, 0, winreg.KEY_SET_VALUE) as k:
            winreg.SetValueEx(k, nome, 0, winreg.REG_BINARY, dado)
    except PermissionError as e:
        raise RuntimeError("Esse vale para todos os usuários do PC e precisa de administrador. "
                           "Use o Gerenciador de Tarefas (Ctrl+Shift+Esc) → Aplicativos de inicialização.") from e
    return True


# ---------------------------------------------------------------------- check-up
def checkup():
    """Um resumo com o que está bem e o que dá para melhorar."""
    r = []
    for d in discos():
        livre_pct = round(d["livre"] * 100 / d["total"])
        estado = "erro" if livre_pct < 8 else "aviso" if livre_pct < 15 else "ok"
        dica = " Use “O que ocupa espaço” e “Limpar temporários”." if estado != "ok" else ""
        r.append({"estado": estado, "texto": f"Disco {d['raiz'].rstrip(chr(92))}: {_tam(d['livre'])} livres de {_tam(d['total'])} ({livre_pct}% livre).{dica}"})
    m = memoria()
    if m["total"]:
        uso = round((m["total"] - m["livre"]) * 100 / m["total"])
        r.append({"estado": "aviso" if uso > 85 else "ok",
                  "texto": f"Memória: {uso}% em uso de {_tam(m['total'])}." + (" Feche programas que não está usando (o navegador com muitas abas pesa bastante)." if uso > 85 else "")})
    dias = ligado_ha() / 86400
    if dias:
        r.append({"estado": "aviso" if dias > 7 else "ok",
                  "texto": (f"O PC está ligado há {dias:.0f} dias sem reiniciar. Reiniciar de vez em quando deixa ele mais leve e termina as atualizações."
                            if dias > 7 else ("O PC ligou há menos de 2 horas." if dias * 24 < 2 else f"O PC ligou há {dias * 24:.0f} horas.") if dias < 2 else f"Ligado há {dias:.0f} dias.")})
    tot = sum(t["tamanho"] for t in temporarios())
    r.append({"estado": "aviso" if tot > 2 * (1 << 30) else "ok",
              "texto": f"Temporários e Lixeira: {_tam(tot)} para limpar." + (" Vale limpar em “Limpar temporários”." if tot > 2 * (1 << 30) else "")})
    if WIN:
        ini = [i for i in inicializacao() if i["ligado"]]
        r.append({"estado": "aviso" if len(ini) > 10 else "ok",
                  "texto": f"{len(ini)} programa(s) abrem sozinhos com o Windows." + (" Desligue os que não precisa em “Iniciar com o Windows”: o PC liga mais rápido." if len(ini) > 10 else "")})
    return r
