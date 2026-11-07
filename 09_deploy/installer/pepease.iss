; =====================================================================
; pepease.iss —— 肽省心 Windows 离线安装器（Inno Setup 6）
; 预处理变量由 build_windows.sh 传入：/DAppVersion /DPayloadDir
; 安装形态：当前用户（免管理员），装到 %LocalAppData%\PepEase
; 用户数据（工作区）不在安装目录，卸载/升级不丢
; =====================================================================
#define AppName "肽省心"
#define AppNameEn "PepEase"
#define AppExeName "肽省心.exe"

[Setup]
AppId={{8C6E9D2A-7B41-4C8E-9A55-2F3A6B8C4D10}}
AppName={#AppName} ({#AppNameEn})
AppVersion={#AppVersion}
AppPublisher=PepEase
DefaultDirName={localappdata}\{#AppNameEn}
DefaultGroupName={#AppName}
UninstallDisplayIcon={app}\08_gui\build_icon\AppIcon.ico
OutputDir=.
OutputBaseFilename=PepEase_{#AppVersion}_Windows
Compression=lzma2/max
SolidCompression=yes
ArchitecturesInstallIn64BitMode=x64compatible
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
WizardStyle=modern
DisableProgramGroupPage=yes

[Files]
Source: "{#PayloadDir}\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\runtime\envs\md\pythonw.exe"; \
  Parameters: "-X utf8 ""{app}\08_gui\app.py"""; WorkingDir: "{app}"; \
  IconFilename: "{app}\08_gui\build_icon\AppIcon.ico"
Name: "{group}\{#AppName} 后台开跑"; Filename: "{app}\肽省心 后台开跑.cmd"; \
  WorkingDir: "{app}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\runtime\envs\md\pythonw.exe"; \
  Parameters: "-X utf8 ""{app}\08_gui\app.py"""; WorkingDir: "{app}"; \
  IconFilename: "{app}\08_gui\build_icon\AppIcon.ico"; Tasks: desktopicon

[Tasks]
Name: "desktopicon"; Description: "创建桌面快捷方式"; \
  GroupDescription: "附加任务："

[Dirs]
; 用户工作区在 Documents/PepEase，由程序首启自动创建；这里只确保可写

[Run]
Filename: "{app}\runtime\envs\md\pythonw.exe"; \
  Parameters: "-X utf8 ""{app}\08_gui\app.py"""; \
  Description: "立即启动{#AppName}"; WorkingDir: "{app}"; \
  Flags: nowait postinstall skipifsilent

[UninstallDelete]
; 卸载只清安装目录；用户工作区（Documents/PepEase）与计算数据一律保留
Type: filesandordirs; Name: "{app}\runtime"
