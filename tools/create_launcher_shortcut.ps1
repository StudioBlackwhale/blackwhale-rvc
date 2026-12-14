param(
    [string]$ProjectRoot = (Split-Path -Parent $PSScriptRoot),
    [string]$OutputPath = "",
    [string]$IconPath = ""
)

$ErrorActionPreference = "Stop"
$ProjectRoot = [System.IO.Path]::GetFullPath($ProjectRoot)
$ProfilePath = Join-Path $ProjectRoot 'rvc-build.json'
$Development = $false
if (Test-Path -LiteralPath $ProfilePath) {
    $Profile = Get-Content -LiteralPath $ProfilePath -Raw | ConvertFrom-Json
    if ($Profile.version -ne 1 -or $Profile.channel -ne 'development') { throw 'Invalid development profile.' }
    $Development = $true
}
$AppName = if ($Development) { 'Blackwhale RVCv2 Client [DEV]' } else { 'Blackwhale RVCv2 Client' }
$AppId = if ($Development) { 'StudioBlackwhale.RVCv2.Development' } else { 'NewRVCv2.RealtimeClient.Custom' }
$Launcher = Join-Path $ProjectRoot $(if ($Development) { 'BlackwhaleRVC-Dev.exe' } elseif (Test-Path -LiteralPath (Join-Path $ProjectRoot 'BlackwhaleRVC.exe')) { 'BlackwhaleRVC.exe' } else { 'start.exe' })
$TaskbarIcon = Join-Path $ProjectRoot "rvc_ui_layout_prototype\app_icon_outlined.ico"
$Icon = if ($IconPath) { [System.IO.Path]::GetFullPath($IconPath) } elseif (Test-Path -LiteralPath $TaskbarIcon -PathType Leaf) { $TaskbarIcon } else { Join-Path $ProjectRoot "rvc_ui_layout_prototype\app_icon.ico" }
if (-not (Test-Path -LiteralPath $Launcher -PathType Leaf)) { throw "Launcher not found: $Launcher" }
if (-not (Test-Path -LiteralPath $Icon -PathType Leaf)) { throw "Icon not found: $Icon" }
if (-not $OutputPath) { $OutputPath = Join-Path $ProjectRoot ($AppName + '.lnk') }
$OutputPath = [System.IO.Path]::GetFullPath($OutputPath)

if (-not ("ShortcutWriter" -as [type])) {
    Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
using System.Runtime.InteropServices.ComTypes;

[ComImport, Guid("00021401-0000-0000-C000-000000000046")]
class ShellLink { }

[ComImport, InterfaceType(ComInterfaceType.InterfaceIsIUnknown), Guid("000214F9-0000-0000-C000-000000000046")]
interface IShellLinkW {
    void GetPath(IntPtr file, int maxPath, IntPtr data, uint flags);
    void GetIDList(out IntPtr idList);
    void SetIDList(IntPtr idList);
    void GetDescription(IntPtr name, int maxName);
    void SetDescription([MarshalAs(UnmanagedType.LPWStr)] string name);
    void GetWorkingDirectory(IntPtr directory, int maxPath);
    void SetWorkingDirectory([MarshalAs(UnmanagedType.LPWStr)] string directory);
    void GetArguments(IntPtr args, int maxPath);
    void SetArguments([MarshalAs(UnmanagedType.LPWStr)] string args);
    void GetHotkey(out short hotkey);
    void SetHotkey(short hotkey);
    void GetShowCmd(out int showCommand);
    void SetShowCmd(int showCommand);
    void GetIconLocation(IntPtr iconPath, int iconPathLength, out int iconIndex);
    void SetIconLocation([MarshalAs(UnmanagedType.LPWStr)] string iconPath, int iconIndex);
    void SetRelativePath([MarshalAs(UnmanagedType.LPWStr)] string path, uint reserved);
    void Resolve(IntPtr window, uint flags);
    void SetPath([MarshalAs(UnmanagedType.LPWStr)] string path);
}

[StructLayout(LayoutKind.Sequential, Pack = 4)]
struct PropertyKey {
    public Guid formatId;
    public uint propertyId;
    public PropertyKey(Guid formatId, uint propertyId) { this.formatId = formatId; this.propertyId = propertyId; }
}

[StructLayout(LayoutKind.Explicit, Size = 24)]
struct PropVariant {
    [FieldOffset(0)] public ushort valueType;
    [FieldOffset(8)] public IntPtr pointerValue;
}

[ComImport, InterfaceType(ComInterfaceType.InterfaceIsIUnknown), Guid("886D8EEB-8CF2-4446-8D02-CDBA1DBDCF99")]
interface IPropertyStore {
    uint GetCount();
    PropertyKey GetAt(uint propertyIndex);
    void GetValue(ref PropertyKey key, out PropVariant value);
    void SetValue(ref PropertyKey key, ref PropVariant value);
    void Commit();
}

public static class ShortcutWriter {
    public static void Create(string output, string target, string workingDirectory, string icon, string appId, string appName) {
        object instance = new ShellLink();
        try {
            IShellLinkW link = (IShellLinkW)instance;
            link.SetPath(target);
            link.SetWorkingDirectory(workingDirectory);
            link.SetArguments("");
            link.SetDescription(appName);
            link.SetIconLocation(icon, 0);
            PropertyKey key = new PropertyKey(new Guid("9F4C2855-9F79-4B39-A8D0-E1D42DE1D5F3"), 5);
            PropVariant value = new PropVariant();
            value.valueType = 31;
            value.pointerValue = Marshal.StringToCoTaskMemUni(appId);
            try {
                IPropertyStore store = (IPropertyStore)instance;
                store.SetValue(ref key, ref value);
                store.Commit();
            } finally {
                Marshal.FreeCoTaskMem(value.pointerValue);
            }
            ((IPersistFile)instance).Save(output, true);
        } finally {
            Marshal.FinalReleaseComObject(instance);
        }
    }
}
'@
}

[ShortcutWriter]::Create(
    $OutputPath,
    $Launcher,
    $ProjectRoot,
    $Icon,
    $AppId,
    $AppName
)

$Shell = New-Object -ComObject Shell.Application
$Folder = $Shell.Namespace((Split-Path -Parent $OutputPath))
$Item = $Folder.ParseName((Split-Path -Leaf $OutputPath))
$SavedAppId = $Item.ExtendedProperty("System.AppUserModel.ID")
if ($SavedAppId -ne $AppId) {
    throw "Shortcut AppUserModelID verification failed: $SavedAppId"
}

$WshShell = New-Object -ComObject WScript.Shell
$Saved = $WshShell.CreateShortcut($OutputPath)
if ([System.IO.Path]::GetFullPath($Saved.TargetPath) -ne $Launcher) {
    throw "Shortcut target verification failed: $($Saved.TargetPath)"
}
if ($Saved.IconLocation -ne ($Icon + ",0")) {
    throw "Shortcut icon verification failed: $($Saved.IconLocation)"
}
Write-Output "Created: $OutputPath"
Write-Output "Target: $($Saved.TargetPath)"
Write-Output "Icon: $($Saved.IconLocation)"
Write-Output "AppUserModelID: $SavedAppId"
