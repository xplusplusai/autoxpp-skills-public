Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes
Add-Type -TypeDefinition @"
using System;
using System.Runtime.InteropServices;
using System.Threading;
public class WinCont {
    [DllImport("user32.dll")]
    public static extern bool ShowWindow(IntPtr hWnd, int nCmdShow);
    [DllImport("user32.dll")]
    public static extern bool SetForegroundWindow(IntPtr hWnd);
    [DllImport("user32.dll")]
    public static extern void keybd_event(byte bVk, byte bScan, uint dwFlags, UIntPtr dwExtraInfo);
    [DllImport("user32.dll")]
    public static extern bool SetCursorPos(int X, int Y);
    [DllImport("user32.dll")]
    public static extern void mouse_event(uint dwFlags, int dx, int dy, uint dwData, UIntPtr dwExtraInfo);

    public static void ForceForeground(IntPtr hWnd) {
        ShowWindow(hWnd, 3);
        Thread.Sleep(200);
        keybd_event(0xA4, 0, 0, UIntPtr.Zero);
        SetForegroundWindow(hWnd);
        keybd_event(0xA4, 0, 2, UIntPtr.Zero);
    }

    public static void ClickAt(int x, int y) {
        SetCursorPos(x, y);
        Thread.Sleep(100);
        mouse_event(0x0002, 0, 0, 0, UIntPtr.Zero);
        mouse_event(0x0004, 0, 0, 0, UIntPtr.Zero);
    }
}
"@

$p = Get-Process devenv -ErrorAction SilentlyContinue | Where-Object { $_.MainWindowHandle -ne [IntPtr]::Zero } | Select-Object -First 1
if (-not $p) { Write-Host "VS_NOT_RUNNING"; exit 1 }

$root = [System.Windows.Automation.AutomationElement]::RootElement
$pidCond = New-Object System.Windows.Automation.PropertyCondition(
    [System.Windows.Automation.AutomationElement]::ProcessIdProperty, $p.Id)
$vsWindow = $root.FindFirst([System.Windows.Automation.TreeScope]::Children, $pidCond)

# Try UIA first -- look for "Continue without code" hyperlink/button
$contCond = New-Object System.Windows.Automation.PropertyCondition(
    [System.Windows.Automation.AutomationElement]::NameProperty, "Continue without code")
$contLink = $vsWindow.FindFirst([System.Windows.Automation.TreeScope]::Descendants, $contCond)

if ($contLink) {
    Write-Host "Found 'Continue without code' via UIA"
    try {
        $invoke = $contLink.GetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern)
        $invoke.Invoke()
        Write-Host "CLICKED_VIA_UIA"
    } catch {
        # Fallback to BoundingRectangle
        $rect = $contLink.Current.BoundingRectangle
        $cx = [int]($rect.X + $rect.Width / 2)
        $cy = [int]($rect.Y + $rect.Height / 2)
        Write-Host "UIA Invoke failed, clicking at ($cx, $cy)"
        [WinCont]::ForceForeground($p.MainWindowHandle)
        Start-Sleep -Milliseconds 300
        [WinCont]::ClickAt($cx, $cy)
        Write-Host "CLICKED_VIA_COORDS"
    }
} else {
    Write-Host "LINK_NOT_FOUND - may already be past start page"
}
