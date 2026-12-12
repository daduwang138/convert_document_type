; 文档格式转换器 · Inno Setup 安装脚本
; 用法（见 build_installer.ps1）：ISCC.exe /DAppVersion=1.0.0 installer\convert-tool.iss
; 目标：双击 → UAC → 一次「安装」→ 完成，装完开始菜单/桌面可启动，卸载项齐全。

#ifndef AppVersion
  #define AppVersion "1.0.0"
#endif

#define AppName "文档格式转换器"
#define AppExeName "文档转换服务.exe"
#define SourceDir "..\dist\文档转换服务"

[Setup]
; 固定 AppId，升级安装才能覆盖旧版本而不是装两份。
AppId={{6F1B9C42-7D3E-4A8B-9C51-2E7A4F0D8B31}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher=张卫龙
AppPublisherURL=https://github.com/daduwang138/convert_document_type
AppSupportURL=https://github.com/daduwang138/convert_document_type/issues
DefaultDirName={autopf}\{#AppName}
DefaultGroupName={#AppName}
DisableDirPage=yes
DisableProgramGroupPage=yes
DisableWelcomePage=no
OutputDir=..\dist\installer
OutputBaseFilename=convert-tool-{#AppVersion}-setup
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
; 装到当前用户目录（{localappdata}\Programs）：程序把 storage（任务库与转换结果）写在
; 安装目录下，装进 Program Files 后普通用户无权写，启动就会失败，所以不用 admin 模式。
; 副作用是安装过程 0 次 UAC，双击 → 安装 → 完成。
PrivilegesRequired=lowest
UninstallDisplayName={#AppName}
UninstallDisplayIcon={app}\{#AppExeName}
; 安装包与主程序都未签名时 Windows SmartScreen 会拦一次；拿到 EV 证书后按 README 的
; 「代码签名」一节用 signtool 对 setup.exe 与 {#AppExeName} 签名即可，无需改脚本。

[Languages]
; Inno Setup 官方安装包不带简体中文语言文件，这里随仓库带一份（Unofficial 翻译，UTF-8 BOM）。
Name: "chinesesimplified"; MessagesFile: "ChineseSimplified.isl"

[Tasks]
Name: "desktopicon"; Description: "创建桌面快捷方式"; GroupDescription: "附加任务:"; Flags: checkedonce

[Files]
; 打包构建产物；storage 是运行期数据，不入安装包。
Source: "{#SourceDir}\*"; DestDir: "{app}"; Excludes: "storage\*,*.log"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\{#AppExeName}"; WorkingDir: "{app}"
Name: "{group}\卸载 {#AppName}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExeName}"; WorkingDir: "{app}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#AppExeName}"; Description: "立即启动 {#AppName}"; WorkingDir: "{app}"; Flags: nowait postinstall skipifsilent
