[Setup]
AppName=Chiron LIS & Moxa NPort Simulator
AppVersion=1.5.8
AppPublisher=Chiron LIS Tools
DefaultDirName=C:\Chiron-LIS-Simulator
UsePreviousAppDir=no
DefaultGroupName=Chiron LIS Simulator
OutputDir=dist
OutputBaseFilename=Chiron-LIS-Simulator-Setup-v1.5.8
Compression=lzma2/ultra64
SolidCompression=yes
PrivilegesRequired=lowest
WizardStyle=modern

[Files]
Source: "dist\Chiron-LIS-Simulator.exe"; DestDir: "{app}"; Flags: ignoreversion
Source: "dist\Moxa-NPort-Simulator.exe"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{group}\Chiron LIS Simulator"; Filename: "{app}\Chiron-LIS-Simulator.exe"
Name: "{group}\Moxa NPort Simulator"; Filename: "{app}\Moxa-NPort-Simulator.exe"
Name: "{autodesktop}\Chiron LIS Simulator"; Filename: "{app}\Chiron-LIS-Simulator.exe"

[Run]
Filename: "{app}\Chiron-LIS-Simulator.exe"; Description: "Launch Chiron LIS Simulator"; Flags: nowait postinstall skipifsilent





