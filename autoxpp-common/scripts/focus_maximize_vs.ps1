param(
    [string]$Target = "VS",  # "VS" to show/maximize VS
    [switch]$Restore,         # Restore invisible VS window (SW_RESTORE then SW_MAXIMIZE)
    [switch]$Hide             # DEPRECATED — does nothing. Kept for backward compatibility.
)

Add-Type -TypeDefinition @"
using System;
using System.Runtime.InteropServices;
public class VSWindow {
    [DllImport("user32.dll")]
    public static extern bool ShowWindow(IntPtr hWnd, int nCmdShow);
    [DllImport("user32.dll")]
    public static extern bool SetForegroundWindow(IntPtr hWnd);
    [DllImport("user32.dll")]
    public static extern void keybd_event(byte bVk, byte bScan, uint dwFlags, UIntPtr dwExtraInfo);

    public static void ForceForeground(IntPtr hWnd) {
        keybd_event(0xA4, 0, 0, UIntPtr.Zero);  // VK_LMENU down
        SetForegroundWindow(hWnd);
        keybd_event(0xA4, 0, 2, UIntPtr.Zero);  // VK_LMENU up
    }
}
"@

# Find VS by process name + valid window handle (title can be empty during load)
$p = Get-Process devenv -ErrorAction SilentlyContinue |
    Where-Object { $_.MainWindowHandle -ne [IntPtr]::Zero } | Select-Object -First 1

if (-not $p) {
    Write-Host "VS_NOT_RUNNING"
    exit 1
}

if ($Hide) {
    # DEPRECATED: Minimizing VS is banned — causes invisible window issues.
    # This flag is kept only for backward compatibility. It now does nothing.
    Write-Host "VS_HIDE_DEPRECATED"
    Write-Host "Minimize is banned. VS stays visible."
    return
}

if ($Restore) {
    # Recovery for invisible VS window.
    # First SW_RESTORE (9) to undo any minimized/invisible state,
    # then SW_MAXIMIZE (3) to bring to full screen.
    [VSWindow]::ShowWindow($p.MainWindowHandle, 9)  # SW_RESTORE
    Start-Sleep -Milliseconds 500
    [VSWindow]::ShowWindow($p.MainWindowHandle, 3)  # SW_MAXIMIZE
    Start-Sleep -Milliseconds 300
    [VSWindow]::ForceForeground($p.MainWindowHandle)
    Write-Host "VS_RESTORED"
    return
}

# Default: Show VS (maximize + foreground)
[VSWindow]::ShowWindow($p.MainWindowHandle, 3)  # SW_MAXIMIZE
Start-Sleep -Milliseconds 300
[VSWindow]::ForceForeground($p.MainWindowHandle)
Write-Host "VS_MAXIMIZED"
