; ======================================================
; Email OTP Autofill — Inno Setup Installer Script
; Compile with: Inno Setup Compiler (https://jrsoftware.org/isinfo.php)
; ======================================================

#define AppName "Email OTP Autofill"
#define AppVersion "1.0.0"
#define AppPublisher "Email OTP Autofill"
#define AppURL "https://github.com/yourusername/email-otp-autofill"
#define AppExeName "EmailOTPAutofill.exe"

[Setup]
AppId={{A1B2C3D4-E5F6-7890-ABCD-EF1234567890}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher={#AppPublisher}
AppPublisherURL={#AppURL}
AppSupportURL={#AppURL}/issues
AppUpdatesURL={#AppURL}/releases
DefaultDirName={autopf}\{#AppName}
DefaultGroupName={#AppName}
AllowNoIcons=yes
; Require Windows 10 or later
MinVersion=10.0.10240
OutputDir=installer\output
OutputBaseFilename=EmailOTPAutofill_Setup_v{#AppVersion}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
; Require 64-bit Windows
ArchitecturesAllowed=x64
ArchitecturesInstallIn64BitMode=x64
; Request user-level install (no admin required)
PrivilegesRequired=lowest
; App icon
SetupIconFile=assets\icons\app_icon.ico
UninstallDisplayIcon={app}\{#AppExeName}
; Show "Launch after install" checkbox
DisableFinishedPage=no

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"
Name: "startupicon"; Description: "Launch automatically when Windows starts"; GroupDescription: "Windows Startup"

[Files]
; Main application bundle (produced by PyInstaller)
Source: "dist\EmailOTPAutofill\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\{#AppName}";       Filename: "{app}\{#AppExeName}"
Name: "{group}\Uninstall {#AppName}"; Filename: "{uninstallexe}"
Name: "{commondesktop}\{#AppName}"; Filename: "{app}\{#AppExeName}"; Tasks: desktopicon

[Registry]
; Windows startup entry (only if user selected the task)
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run";
  ValueType: string; ValueName: "{#AppName}";
  ValueData: """{app}\{#AppExeName}"""; Tasks: startupicon; Flags: uninsdeletevalue

[Run]
Filename: "{app}\{#AppExeName}"; Description: "{cm:LaunchProgram,{#StringChange(AppName, '&', '&&')}}"; Flags: nowait postinstall skipifsilent

[UninstallRun]
; Stop the app before uninstall
Filename: "taskkill.exe"; Parameters: "/F /IM {#AppExeName}"; Flags: skipifdoesntexist runhidden
