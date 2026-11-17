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
; AppId fixo com o nome antigo: o Windows identifica a instalacao pelo AppId
; (antes igual ao AppName). Mantendo-o, a troca de nome atualiza a versao ja
; instalada em vez de criar uma segunda entrada em Programas instalados.
AppId=Curtailment - Balanco de Demanda
AppName=Ferramenta de Prospecção de Curtailment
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
LicenseFile={#ProjRoot}\termos_de_uso.txt
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
CloseApplications=force
CloseApplicationsFilter=Curtailment.exe

[Languages]
Name: "brazilianportuguese"; MessagesFile: "compiler:Languages\BrazilianPortuguese.isl"
Name: "english"; MessagesFile: "compiler:Default.isl"

[Messages]
; Pagina de licenca usada para os Termos de Uso (texto em termos_de_uso.txt).
brazilianportuguese.WizardLicense=Termos de Uso e Política de Privacidade
brazilianportuguese.LicenseLabel=Leia os Termos de Uso e a Política de Privacidade antes de continuar.
brazilianportuguese.LicenseLabel3=Para prosseguir com a instalação, é obrigatório aceitar os termos abaixo.
english.WizardLicense=Terms of Use and Privacy Policy
english.LicenseLabel=Please read the Terms of Use and Privacy Policy before continuing.
english.LicenseLabel3=You must accept the terms below to continue with the installation.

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
var
  TermosCheckBox: TNewCheckBox;

// Aceite obrigatorio dos Termos de Uso: substitui os botoes "Eu aceito /
// Eu nao aceito" da pagina de licenca por um unico checkbox. O botao Avancar
// so fica habilitado com o checkbox marcado. Em instalacao silenciosa
// (/SILENT, /VERYSILENT) o Inno Setup nao exibe a pagina de licenca.
procedure TermosCheckBoxClick(Sender: TObject);
begin
  WizardForm.LicenseAcceptedRadio.Checked := TermosCheckBox.Checked;
  WizardForm.LicenseNotAcceptedRadio.Checked := not TermosCheckBox.Checked;
  WizardForm.NextButton.Enabled := TermosCheckBox.Checked;
end;

procedure InitializeWizard();
begin
  WizardForm.LicenseAcceptedRadio.Visible := False;
  WizardForm.LicenseNotAcceptedRadio.Visible := False;

  TermosCheckBox := TNewCheckBox.Create(WizardForm);
  TermosCheckBox.Parent := WizardForm.LicensePage;
  TermosCheckBox.Left := WizardForm.LicenseAcceptedRadio.Left;
  TermosCheckBox.Top := WizardForm.LicenseAcceptedRadio.Top;
  TermosCheckBox.Width := WizardForm.LicenseMemo.Width;
  TermosCheckBox.Height := WizardForm.LicenseAcceptedRadio.Height;
  TermosCheckBox.Caption := 'Li e concordo com os Termos de Uso e Política de Privacidade';
  TermosCheckBox.Checked := False;
  TermosCheckBox.OnClick := @TermosCheckBoxClick;
end;

procedure CurPageChanged(CurPageID: Integer);
begin
  if CurPageID = wpLicense then
    WizardForm.NextButton.Enabled := TermosCheckBox.Checked;
end;

// Instalacao silenciosa (/SILENT ou /VERYSILENT) nao exibe a pagina de
// Termos de Uso. Para nao instalar sem aceite, ela so prossegue se o
// parametro /ACEITO_TERMOS for informado por quem executa o instalador
// (ex.: setup_curtailment.exe /VERYSILENT /ACEITO_TERMOS). Sem ele, o
// instalador encerra antes de instalar (codigo de saida 1).
function AceiteTermosNaLinhaDeComando(): Boolean;
var
  I: Integer;
begin
  Result := False;
  for I := 1 to ParamCount do
    if CompareText(ParamStr(I), '/ACEITO_TERMOS') = 0 then
    begin
      Result := True;
      Exit;
    end;
end;

// Mata o processo Curtailment antes de instalar/desinstalar
function InitializeSetup(): Boolean;
var
  ResultCode: Integer;
begin
  if WizardSilent and not AceiteTermosNaLinhaDeComando then
  begin
    Log('Instalacao silenciosa cancelada: informe /ACEITO_TERMOS para aceitar os Termos de Uso e Politica de Privacidade.');
    SuppressibleMsgBox('A instalação silenciosa exige o aceite dos Termos de Uso e Política de Privacidade.' + #13#10 +
      'Execute novamente informando o parâmetro /ACEITO_TERMOS.', mbError, MB_OK, IDOK);
    Result := False;
    Exit;
  end;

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
