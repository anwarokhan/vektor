; Vektor installer (Inno Setup 6). Built by .github/workflows/windows-build.yml after PyInstaller:
;   iscc /DAppVersion=0.9.0 packaging\vektor.iss
; Installs dist\Vektor into Program Files (one administrator prompt; "Install for me only" is offered too),
; adds Start menu and optional desktop shortcuts, optionally starts Vektor with Windows (in the tray), and
; registers an uninstaller under Settings > Apps. Settings and recordings in %APPDATA%\Vektor are kept.

#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif
#ifndef SignTool
  #define SignTool ""
#endif

[Setup]
AppId={{0C1933E3-332E-45DA-9993-05E237D5EF41}
AppName=Vektor
AppVersion={#AppVersion}
AppVerName=Vektor {#AppVersion} beta
AppPublisher=Anwar Khan
AppComments=Free motion engine for DIY motion simulator rigs (beta)
LicenseFile=..\LICENSE.txt
DefaultDirName={autopf}\Vektor
DefaultGroupName=Vektor
DisableProgramGroupPage=yes
PrivilegesRequired=admin
PrivilegesRequiredOverridesAllowed=dialog
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
WizardStyle=modern
SetupIconFile=..\vektor\ui\assets\vektor.ico
UninstallDisplayIcon={app}\Vektor.exe
UninstallDisplayName=Vektor
OutputDir=..\dist
OutputBaseFilename=Vektor-Setup-{#AppVersion}
Compression=lzma2/max
SolidCompression=yes
CloseApplications=yes
RestartApplications=no
VersionInfoVersion={#AppVersion}
VersionInfoCompany=Anwar Khan
VersionInfoDescription=Vektor installer (beta)
#if SignTool != ""
SignTool={#SignTool}
SignedUninstaller=yes
#endif

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "Add a desktop shortcut"; GroupDescription: "Shortcuts:"
Name: "startup"; Description: "Start Vektor with Windows (it waits in the tray)"; GroupDescription: "Startup:"

[Files]
Source: "..\dist\Vektor\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "..\LICENSE.txt"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\THIRD_PARTY.md"; DestDir: "{app}"; Flags: ignoreversion
; Vektor's windows use Microsoft's WebView2 runtime (part of Windows 10 and 11); installed only if missing
Source: "build\MicrosoftEdgeWebview2Setup.exe"; DestDir: "{tmp}"; Flags: deleteafterinstall; Check: NeedsWebView2

[Icons]
Name: "{group}\Vektor"; Filename: "{app}\Vektor.exe"; WorkingDir: "{app}"
Name: "{group}\Uninstall Vektor"; Filename: "{uninstallexe}"
Name: "{autodesktop}\Vektor"; Filename: "{app}\Vektor.exe"; WorkingDir: "{app}"; Tasks: desktopicon

[Run]
Filename: "{tmp}\MicrosoftEdgeWebview2Setup.exe"; Parameters: "/silent /install"; StatusMsg: "Installing Microsoft WebView2..."; Flags: waituntilterminated; Check: NeedsWebView2
; Start with Windows is the same switch as in Vektor's Settings: a small script in your own Startup folder
Filename: "{app}\Vektor.exe"; Parameters: "--set-startup on"; Flags: runasoriginaluser runhidden waituntilterminated; Tasks: startup
Filename: "{app}\Vektor.exe"; Description: "Open Vektor now"; Flags: runasoriginaluser nowait postinstall skipifsilent

[UninstallRun]
; park, disarm and close a running Vektor, then remove the Start with Windows script
Filename: "{app}\Vektor.exe"; Parameters: "--quit"; Flags: runhidden waituntilterminated; RunOnceId: "VektorQuit"
Filename: "{app}\Vektor.exe"; Parameters: "--set-startup off"; Flags: runhidden waituntilterminated; RunOnceId: "VektorStartupOff"

[Code]
function NeedsWebView2(): Boolean;
var
  V: String;
  K: String;
begin
  K := '\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}';
  Result := not ((RegQueryStringValue(HKLM, 'SOFTWARE\WOW6432Node' + K, 'pv', V) and (V <> '') and (V <> '0.0.0.0')) or
                 (RegQueryStringValue(HKLM, 'SOFTWARE' + K, 'pv', V) and (V <> '') and (V <> '0.0.0.0')) or
                 (RegQueryStringValue(HKCU, 'SOFTWARE' + K, 'pv', V) and (V <> '') and (V <> '0.0.0.0')));
end;

// Before installing over an older version, ask the running Vektor to park, disarm and close.
function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  Code: Integer;
  Old: String;
begin
  Result := '';
  Old := ExpandConstant('{app}\Vektor.exe');
  if FileExists(Old) then
    Exec(Old, '--quit', '', SW_HIDE, ewWaitUntilTerminated, Code);
end;
