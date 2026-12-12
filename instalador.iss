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
; tema escuro, como o app (Inno Setup 6.6 ou mais novo); nas versões antigas fica o padrão
#if Ver >= EncodeVer(6,6,0)
WizardStyle=modern dark hidebevels
#else
WizardStyle=modern
#endif
; o próprio instalador fecha o Baixador aberto (ver InitializeSetup): pedir para o Windows fechar a
; janela do app mostrava um erro do .NET ('master')
CloseApplications=no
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
Filename: "{app}\Baixador.exe"; Parameters: "--atualizado"; Flags: nowait; Check: WizardSilent

[UninstallRun]
Filename: "{app}\Baixador.exe"; Parameters: "--remover-menu"; Flags: runhidden waituntilterminated; RunOnceId: "RemoverMenu"

[Code]
// Fecha o Baixador (e janelas do Visualizar) que estiverem abertos antes de copiar os arquivos.
// Sem /T: a árvore de processos do app pode incluir este próprio instalador.
procedure FecharBaixador();
var
  Codigo: Integer;
begin
  Exec(ExpandConstant('{sys}\taskkill.exe'), '/F /IM Baixador.exe', '', SW_HIDE, ewWaitUntilTerminated, Codigo);
  Sleep(400);
end;

function InitializeSetup(): Boolean;
begin
  FecharBaixador();
  Result := True;
end;

function InitializeUninstall(): Boolean;
begin
  FecharBaixador();
  Result := True;
end;
