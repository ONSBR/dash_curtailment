; Inno Setup Script para Curtailment
; Gera o instalador setup_curtailment.exe
;
; Pre-requisito: Inno Setup 6+ instalado
; Uso: iscc /DAppVersion=1.2.0 installer.iss
;      (execute a partir da RAIZ do projeto, onde fica a pasta dist\)
;
; ADAPTADO: caminhos relativos ({#SourcePath}) em vez de hardcode D:\REPOS.
; {#SourcePath} = pasta onde este .iss esta (a raiz do projeto).
;
; A versao vem de fora: o workflow do GitHub passa /DAppVersion com a versao
; do release-notes.json. Sem o parametro, o instalador sai como 0.0.0-dev.

#define ProjRoot SourcePath

#ifndef AppVersion
  #define AppVersion "0.0.0-dev"
#endif

[Setup]
AppName=Curtailment - Balanco de Demanda
AppVersion={#AppVersion}
AppPublisher=ONS
AppPublisherURL=https://www.ons.org.br
DefaultDirName={autopf}\Curtailment
DefaultGroupName=Curtailment
OutputDir={#ProjRoot}\installer
OutputBaseFilename=setup_curtailment
Compression=lzma2/ultra64
SolidCompression=yes
SetupIconFile={#ProjRoot}\source\assets\icon_multi.ico
UninstallDisplayIcon={app}\Curtailment.exe
PrivilegesRequired=lowest
WizardStyle=modern
DisableProgramGroupPage=yes
LicenseFile=
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
CloseApplications=force
CloseApplicationsFilter=Curtailment.exe

[Languages]
Name: "brazilianportuguese"; MessagesFile: "compiler:Languages\BrazilianPortuguese.isl"
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "Criar icone na Area de Trabalho"; GroupDescription: "Icones adicionais:"

[Files]
; Copia toda a pasta dist\Curtailment gerada pelo build_exe.py
Source: "{#ProjRoot}\dist\Curtailment\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\Curtailment"; Filename: "{app}\Curtailment.exe"
Name: "{group}\Desinstalar Curtailment"; Filename: "{uninstallexe}"
Name: "{autodesktop}\Curtailment"; Filename: "{app}\Curtailment.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\Curtailment.exe"; Description: "Abrir Curtailment agora"; Flags: nowait postinstall skipifsilent

[Code]
// Mata o processo Curtailment antes de instalar/desinstalar
function InitializeSetup(): Boolean;
var
  ResultCode: Integer;
begin
  Exec('taskkill.exe', '/F /IM Curtailment.exe', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
  Result := True;
end;

function InitializeUninstall(): Boolean;
var
  ResultCode: Integer;
begin
  Exec('taskkill.exe', '/F /IM Curtailment.exe', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
  // Aguarda o processo liberar a porta
  Sleep(2000);
  Result := True;
end;
