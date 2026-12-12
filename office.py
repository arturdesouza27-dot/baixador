"""Conversões de documentos usando programas que já estão no computador.

- Microsoft Office (Word, Excel, PowerPoint): é o que mantém a formatação mais fiel.
  Controlado por PowerShell (COM), sem abrir janelas.
- LibreOffice (gratuito): usado quando o Office não está instalado.
Nada é enviado para a internet.
"""
import glob
import os
import shutil
import subprocess
import tempfile

SEM_JANELA = 0x08000000 if os.name == "nt" else 0   # CREATE_NO_WINDOW

# formatos do "Salvar como" de cada programa do Office
WORD_FMT = {"docx": 16, "doc": 0, "rtf": 6, "txt": 7, "html": 10, "odt": 23, "pdf": 17, "xps": 18}
EXCEL_FMT = {"xlsx": 51, "xls": 56, "csv": 62, "ods": 60, "pdf": "pdf"}
PPT_FMT = {"pptx": 24, "ppt": 1, "odp": 35, "pdf": 32, "png": 18, "jpg": 17}

EXT_WORD = {"docx", "doc", "docm", "odt", "rtf", "txt", "htm", "html", "dotx", "wpd", "pdf"}
EXT_EXCEL = {"xlsx", "xls", "xlsm", "ods", "csv"}
EXT_PPT = {"pptx", "ppt", "pptm", "odp", "ppsx", "pps"}


class ErroOffice(Exception):
    pass


# ------------------------------------------------------------------ o que está instalado
def _tem_com(progid):
    if os.name != "nt":
        return False
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, progid + r"\CLSID"):
            return True
    except OSError:
        return False


def libreoffice():
    """Caminho do soffice (LibreOffice), ou None."""
    achado = shutil.which("soffice") or shutil.which("libreoffice")
    if achado:
        return achado
    if os.name == "nt":
        for base in (os.environ.get("ProgramFiles", r"C:\Program Files"),
                     os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")):
            c = os.path.join(base, "LibreOffice", "program", "soffice.exe")
            if os.path.exists(c):
                return c
    return None


_cache = None


def disponiveis():
    """{'word': bool, 'excel': bool, 'powerpoint': bool, 'libreoffice': bool}"""
    global _cache
    if _cache is None:
        _cache = {"word": _tem_com("Word.Application"), "excel": _tem_com("Excel.Application"),
                  "powerpoint": _tem_com("PowerPoint.Application"), "libreoffice": bool(libreoffice())}
    return _cache


# ------------------------------------------------------------------ Microsoft Office (PowerShell + COM)
_PS_WORD = r'''
$ErrorActionPreference = 'Stop'
$w = New-Object -ComObject Word.Application
try {
  $w.Visible = $false; $w.DisplayAlerts = 0
  $d = $w.Documents.Open($env:BX_IN, $false, $true, $false)
  try { $d.SaveAs2($env:BX_OUT, [int]$env:BX_FMT) } finally { $d.Close($false) }
} finally { $w.Quit() }
'''
_PS_EXCEL = r'''
$ErrorActionPreference = 'Stop'
$x = New-Object -ComObject Excel.Application
try {
  $x.Visible = $false; $x.DisplayAlerts = $false
  $wb = $x.Workbooks.Open($env:BX_IN, 0, $true)
  try {
    if ($env:BX_FMT -eq 'pdf') { $wb.ExportAsFixedFormat(0, $env:BX_OUT, 0) }
    else { $wb.SaveAs($env:BX_OUT, [int]$env:BX_FMT) }
  } finally { $wb.Close($false) }
} finally { $x.Quit() }
'''
_PS_PPT = r'''
$ErrorActionPreference = 'Stop'
$p = New-Object -ComObject PowerPoint.Application
try {
  $a = $p.Presentations.Open($env:BX_IN, -1, 0, 0)
  try { $a.SaveAs($env:BX_OUT, [int]$env:BX_FMT) } finally { $a.Close() }
} finally { $p.Quit() }
'''


def _powershell(script, entrada, saida, fmt, tempo=900):
    env = dict(os.environ, BX_IN=os.path.abspath(entrada), BX_OUT=os.path.abspath(saida), BX_FMT=str(fmt))
    r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", "-"],
                       input=script, text=True, capture_output=True, env=env, timeout=tempo,
                       creationflags=SEM_JANELA)
    if r.returncode != 0:
        msg = (r.stderr or r.stdout or "").strip().splitlines()
        raise ErroOffice("O Office não conseguiu converter: " + (msg[0] if msg else "erro desconhecido"))



_PS_ATUALIZAR = r'''
$ErrorActionPreference = 'Stop'
$w = New-Object -ComObject Word.Application
try {
  $w.Visible = $false; $w.DisplayAlerts = 0
  $d = $w.Documents.Open($env:BX_IN, $false, $false, $false)
  try {
    foreach ($t in $d.TablesOfContents) { $t.Update() }
    $d.Fields.Update() | Out-Null
    $d.Save()
    if ($env:BX_FMT -eq 'pdf') { $d.ExportAsFixedFormat($env:BX_OUT, 17) }
  } finally { $d.Close($false) }
} finally { $w.Quit() }
'''


def word_atualizar(docx, pdf=None):
    """Abre o .docx no Word (escondido), atualiza sumário e números de página e salva; com pdf, gera o PDF também."""
    _powershell(_PS_ATUALIZAR, docx, pdf or docx, "pdf" if pdf else "-", tempo=300)

def com_word(entrada, saida, destino_ext):
    _powershell(_PS_WORD, entrada, saida, WORD_FMT[destino_ext])


def com_excel(entrada, saida, destino_ext):
    _powershell(_PS_EXCEL, entrada, saida, EXCEL_FMT[destino_ext])


def com_powerpoint(entrada, saida, destino_ext):
    _powershell(_PS_PPT, entrada, saida, PPT_FMT[destino_ext])


# ------------------------------------------------------------------ LibreOffice
FILTROS_LO = {"pdf": "pdf", "docx": "docx:MS Word 2007 XML", "doc": "doc:MS Word 97", "odt": "odt",
              "rtf": "rtf", "txt": "txt:Text (encoded):UTF8", "html": "html",
              "xlsx": "xlsx:Calc MS Excel 2007 XML", "xls": "xls:MS Excel 97", "ods": "ods",
              "csv": "csv:Text - txt - csv (StarCalc):44,34,76", "pptx": "pptx:Impress MS PowerPoint 2007 XML",
              "ppt": "ppt:MS PowerPoint 97", "odp": "odp"}


def lo_converter(entrada, saida, destino_ext, tempo=900):
    soffice = libreoffice()
    if not soffice:
        raise ErroOffice("LibreOffice não encontrado.")
    with tempfile.TemporaryDirectory() as tmp:
        perfil = "file:///" + os.path.join(tmp, "perfil").replace("\\", "/").lstrip("/")
        cmd = [soffice, f"-env:UserInstallation={perfil}", "--headless", "--norestore",
               "--convert-to", FILTROS_LO.get(destino_ext, destino_ext), "--outdir", tmp, os.path.abspath(entrada)]
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=tempo, creationflags=SEM_JANELA)
        gerados = [g for g in glob.glob(os.path.join(tmp, "*." + destino_ext))]
        if not gerados:
            raise ErroOffice("O LibreOffice não conseguiu converter. " + (r.stderr or "").strip()[:200])
        shutil.move(gerados[0], saida)


# ------------------------------------------------------------------ escolha automática
def programa_para(origem_ext, destino_ext):
    """Qual programa usar para converter origem -> destino (ou None)."""
    d = disponiveis()
    o, t = origem_ext.lower(), destino_ext.lower()
    if o in EXT_WORD and t in WORD_FMT and d["word"]:
        return "word"
    if o in EXT_EXCEL and t in EXCEL_FMT and d["excel"]:
        return "excel"
    if o in EXT_PPT and t in PPT_FMT and t not in ("png", "jpg") and d["powerpoint"]:
        return "powerpoint"
    if d["libreoffice"] and o != "pdf" and t in FILTROS_LO:
        return "libreoffice"
    return None


def converter(entrada, saida, destino_ext):
    o = os.path.splitext(entrada)[1].lstrip(".").lower()
    prog = programa_para(o, destino_ext)
    if prog == "word":
        com_word(entrada, saida, destino_ext)
    elif prog == "excel":
        com_excel(entrada, saida, destino_ext)
    elif prog == "powerpoint":
        com_powerpoint(entrada, saida, destino_ext)
    elif prog == "libreoffice":
        lo_converter(entrada, saida, destino_ext)
    else:
        raise ErroOffice("Para converter esse tipo de documento é preciso ter o Microsoft Office "
                         "ou o LibreOffice (gratuito) instalado.")
    if not os.path.exists(saida):
        raise ErroOffice("A conversão não gerou o arquivo.")
    return prog
