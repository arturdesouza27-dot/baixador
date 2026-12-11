; Instalador do Baixador (Inno Setup 6). Montado pelo GitHub Actions a partir de dist\Baixador.
#ifndef Versao
  #define Versao "3.0"
#endif

[Setup]
AppId={{6B1C2E4A-5D3F-4B7A-9C21-0B41AD0F0001}
AppName=Baixador
AppVersion={#Versao}
AppPublisher=Baixador
DefaultDirName={localappdata}\Programs\Baixador
DisableDirPage=yes
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
OutputDir=saida
OutputBaseFilename=Instalar Baixador
SetupIconFile=icone.ico
UninstallDisplayIcon={app}\Baixador.exe
UninstallDisplayName=Baixador
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
CloseApplications=force
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible

[Languages]
Name: "pt"; MessagesFile: "compiler:Languages\BrazilianPortuguese.isl"

[Tasks]
Name: "atalho"; Description: "Criar atalho na Área de Trabalho"; GroupDescription: "Atalhos:"

[Files]
Source: "dist\Baixador\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{userprograms}\Baixador"; Filename: "{app}\Baixador.exe"
Name: "{userdesktop}\Baixador"; Filename: "{app}\Baixador.exe"; Tasks: atalho

[Run]
Filename: "{app}\Baixador.exe"; Parameters: "--instalar-menu"; Flags: runhidden waituntilterminated; StatusMsg: "Ligando o menu do botão direito..."
Filename: "{app}\Baixador.exe"; Description: "Abrir o Baixador agora"; Flags: nowait postinstall skipifsilent
; atualização automática (instalador rodando em silêncio): abre o app de novo no fim
Filename: "{app}\Baixador.exe"; Flags: nowait; Check: WizardSilent

[UninstallRun]
Filename: "{app}\Baixador.exe"; Parameters: "--remover-menu"; Flags: runhidden waituntilterminated; RunOnceId: "RemoverMenu"
