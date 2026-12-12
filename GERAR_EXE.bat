@echo off
chcp 65001 >nul
title Gerando Baixador.exe
cd /d "%~dp0"

echo ============================================
echo   Gerador do "Baixador.exe"
echo ============================================
echo.

for %%F in (baixador.py diagnostico.py ferramentas_pdf.py conversor.py office.py menu_contexto.py visualizador.py ferramentas_extra.py design.py grafico.py ambientes.py reenquadrar.py modelos\rosto_yunet.onnx icone.ico icone.png ui\index.html ui\visualizador.html ui\fontes\SourceSerif4Variable-Roman.ttf.woff) do (
    if not exist "%%F" (
        echo [ERRO] Arquivo "%%F" nao encontrado. Extraia TODO o zip nesta pasta.
        pause
        exit /b 1
    )
)

REM ---- 1. Python ---------------------------------------------------------
set "PY="
where py >nul 2>nul && set "PY=py -3"
if not defined PY (
    where python >nul 2>nul && set "PY=python"
)
if not defined PY (
    echo [!] Python nao encontrado. Instalando pelo winget...
    winget install -e --id Python.Python.3.12 --accept-source-agreements --accept-package-agreements
    echo.
    echo Python instalado. FECHE esta janela e rode o GERAR_EXE.bat de novo.
    pause
    exit /b 1
)
echo [1/5] Python encontrado: %PY%

REM ---- 2. Dependencias -------------------------------------------------
echo [2/5] Instalando yt-dlp, pywebview, PyMuPDF, python-docx, Pillow, OpenCV e PyInstaller...
%PY% -m pip install --upgrade pip >nul
%PY% -m pip install --upgrade "yt-dlp[default]" pywebview pymupdf python-docx pillow pillow-heif segno opencv-python-headless numpy faster-whisper onnxruntime ezdxf pyinstaller
if errorlevel 1 (
    echo [ERRO] Falha ao instalar as dependencias.
    pause
    exit /b 1
)

REM ---- 3. ffmpeg (embutido no .exe) --------------------------------------
if exist "ffmpeg\ffmpeg.exe" if exist "ffmpeg\ffprobe.exe" goto TEM_FFMPEG
echo [3/5] Baixando ffmpeg (~100 MB). A barra abaixo mostra o andamento:
set "URL_FF=https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip"
curl.exe -L --fail --retry 3 --progress-bar -o "ffmpeg.zip" "%URL_FF%"
if errorlevel 1 (
    echo     Tentando de outro jeito, sem barra de progresso. Aguarde...
    powershell -NoProfile -ExecutionPolicy Bypass -Command "$ProgressPreference='SilentlyContinue'; Invoke-WebRequest '%URL_FF%' -OutFile 'ffmpeg.zip'"
)
echo     Descompactando...
powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$ProgressPreference='SilentlyContinue';" ^
  "Expand-Archive 'ffmpeg.zip' -DestinationPath 'ffmpeg_tmp' -Force;" ^
  "New-Item -ItemType Directory -Force 'ffmpeg' | Out-Null;" ^
  "Get-ChildItem 'ffmpeg_tmp' -Recurse -Include ffmpeg.exe,ffprobe.exe | Copy-Item -Destination 'ffmpeg' -Force;" ^
  "Remove-Item 'ffmpeg.zip','ffmpeg_tmp' -Recurse -Force"
if not exist "ffmpeg\ffmpeg.exe" (
    echo [ERRO] Nao foi possivel baixar o ffmpeg.
    pause
    exit /b 1
)
:TEM_FFMPEG
echo [3/5] ffmpeg OK.

REM ---- 4. Deno (runtime JavaScript que o YouTube exige) ------------------
if exist "deno\deno.exe" goto TEM_DENO
echo [4/5] Baixando Deno (~40 MB):
set "URL_DN=https://github.com/denoland/deno/releases/latest/download/deno-x86_64-pc-windows-msvc.zip"
curl.exe -L --fail --retry 3 --progress-bar -o "deno.zip" "%URL_DN%"
if errorlevel 1 (
    echo     Tentando de outro jeito, sem barra de progresso. Aguarde...
    powershell -NoProfile -ExecutionPolicy Bypass -Command "$ProgressPreference='SilentlyContinue'; Invoke-WebRequest '%URL_DN%' -OutFile 'deno.zip'"
)
powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$ProgressPreference='SilentlyContinue';" ^
  "Expand-Archive 'deno.zip' -DestinationPath 'deno' -Force;" ^
  "Remove-Item 'deno.zip' -Force"
if not exist "deno\deno.exe" (
    echo [ERRO] Nao foi possivel baixar o Deno.
    pause
    exit /b 1
)
:TEM_DENO
echo [4/5] Deno OK.

REM ---- 4b. Real-ESRGAN (IA para "Aumentar imagem"; opcional) ------------
if exist "realesrgan\realesrgan-ncnn-vulkan.exe" goto TEM_RE
echo [4/5] Baixando a IA de aumentar imagens, Real-ESRGAN (~45 MB):
set "URL_RE=https://github.com/xinntao/Real-ESRGAN/releases/download/v0.2.5.0/realesrgan-ncnn-vulkan-20220424-windows.zip"
curl.exe -L --fail --retry 3 --progress-bar -o "realesrgan.zip" "%URL_RE%"
if errorlevel 1 (
    powershell -NoProfile -ExecutionPolicy Bypass -Command "$ProgressPreference='SilentlyContinue'; Invoke-WebRequest '%URL_RE%' -OutFile 'realesrgan.zip'"
)
powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$ProgressPreference='SilentlyContinue';" ^
  "if (Test-Path 'realesrgan.zip') {" ^
  "Expand-Archive 'realesrgan.zip' -DestinationPath 're_tmp' -Force;" ^
  "New-Item -ItemType Directory -Force 'realesrgan\models' | Out-Null;" ^
  "Get-ChildItem 're_tmp' -Recurse -Include *.exe,*.dll | Copy-Item -Destination 'realesrgan' -Force;" ^
  "Get-ChildItem 're_tmp' -Recurse -Include *.param,*.bin | Copy-Item -Destination 'realesrgan\models' -Force;" ^
  "Remove-Item 'realesrgan.zip','re_tmp' -Recurse -Force }"
:TEM_RE
set "EXTRA_RE="
if exist "realesrgan\realesrgan-ncnn-vulkan.exe" (
    set "EXTRA_RE=--add-data realesrgan;realesrgan"
    echo [4/5] Real-ESRGAN OK.
) else (
    echo [4/5] Real-ESRGAN nao baixou: "Aumentar imagem" vai usar o modo simples.
)

REM ---- 5. Gerar o .exe --------------------------------------------------
echo [5/5] Gerando o programa (1 a 3 minutos)...
taskkill /im Baixador.exe /f >nul 2>nul
%PY% -m PyInstaller --noconfirm --clean --onedir --windowed ^
  --name "Baixador" ^
  --icon "icone.ico" ^
  --add-data "ui;ui" ^
  --add-data "icone.ico;." ^
  --add-data "icone.png;." ^
  --add-binary "ffmpeg\ffmpeg.exe;ffmpeg" ^
  --add-binary "ffmpeg\ffprobe.exe;ffmpeg" ^
  --add-binary "deno\deno.exe;deno" ^
  --add-data "modelos;modelos" ^
  %EXTRA_RE% ^
  --collect-submodules yt_dlp ^
  --collect-all webview ^
  --hidden-import ferramentas_pdf ^
  --hidden-import conversor ^
  --hidden-import office ^
  --hidden-import menu_contexto ^
  --hidden-import visualizador ^
  --hidden-import ferramentas_extra ^
  --hidden-import design ^
  --hidden-import grafico ^
  --hidden-import ambientes ^
  --hidden-import reenquadrar ^
  --hidden-import cv2 ^
  --hidden-import numpy ^
  --hidden-import segno ^
  --hidden-import tkinter ^
  --hidden-import tkinter.ttk ^
  --hidden-import pillow_heif ^
  --hidden-import legendas ^
  --hidden-import fundo ^
  --hidden-import celular ^
  --hidden-import recursos ^
  --hidden-import cad ^
  --hidden-import texto ^
  --collect-all faster_whisper ^
  --collect-all ctranslate2 ^
  --collect-all onnxruntime ^
  --hidden-import tokenizers ^
  --collect-data ezdxf ^
  --hidden-import ezdxf ^
  --hidden-import ezdxf.addons.odafc ^
  --collect-data docx ^
  --exclude-module pdf2docx ^
  --exclude-module pymupdf.layout ^
  --exclude-module matplotlib ^
  --hidden-import clr ^
  --collect-all pythonnet ^
  --collect-all clr_loader ^
  baixador.py
if errorlevel 1 (
    echo [ERRO] O PyInstaller falhou. Veja as mensagens acima.
    pause
    exit /b 1
)

REM ---- Instala numa pasta fixa (o menu do botao direito aponta para ela) ----
set "DESTINO=%LOCALAPPDATA%\Programs\Baixador"
echo Instalando em "%DESTINO%"...
robocopy "dist\Baixador" "%DESTINO%" /MIR /NFL /NDL /NJH /NJS /NP >nul
if errorlevel 8 (
    echo [ERRO] Nao foi possivel copiar para "%DESTINO%". Feche o Baixador e tente de novo.
    pause
    exit /b 1
)
rmdir /s /q build >nul 2>nul
rmdir /s /q dist >nul 2>nul
del /q "Baixador.spec" >nul 2>nul

REM Atalhos na Area de Trabalho e no Menu Iniciar
powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$w=New-Object -ComObject WScript.Shell;" ^
  "foreach($p in @([Environment]::GetFolderPath('Desktop'), (Join-Path $env:APPDATA 'Microsoft\Windows\Start Menu\Programs'))){" ^
  "$a=$w.CreateShortcut((Join-Path $p 'Baixador.lnk'));" ^
  "$a.TargetPath='%DESTINO%\Baixador.exe'; $a.WorkingDirectory='%DESTINO%'; $a.IconLocation='%DESTINO%\Baixador.exe,0'; $a.Save()}"

REM Registra o menu do botao direito e o "Abrir com > Visualizador"
"%DESTINO%\Baixador.exe" --instalar-menu

echo.
echo ============================================
echo   PRONTO!  O Baixador foi instalado em:
echo   %DESTINO%
echo   - Atalho criado na Area de Trabalho e no Menu Iniciar.
echo   - Botao direito ja configurado (no Windows 11, em
echo     "Mostrar mais opcoes", ou ligue o menu classico no app).
echo ============================================
start "" explorer "%DESTINO%"
pause
