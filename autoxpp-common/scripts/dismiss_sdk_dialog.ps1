Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes

$root = [System.Windows.Automation.AutomationElement]::RootElement
$p = Get-Process devenv -ErrorAction SilentlyContinue | Where-Object { $_.MainWindowHandle -ne [IntPtr]::Zero } | Select-Object -First 1
if (-not $p) { Write-Host "VS_NOT_RUNNING"; exit 1 }

# Find VS main window by PID (dialog is a child, not a separate top-level window)
$pidCond = New-Object System.Windows.Automation.PropertyCondition(
    [System.Windows.Automation.AutomationElement]::ProcessIdProperty, $p.Id)
$vsWindow = $root.FindFirst([System.Windows.Automation.TreeScope]::Children, $pidCond)
if (-not $vsWindow) { Write-Host "VS_WINDOW_NOT_FOUND"; exit 1 }

# Find OK button inside VS window tree
$btnCond = New-Object System.Windows.Automation.AndCondition(
    (New-Object System.Windows.Automation.PropertyCondition(
        [System.Windows.Automation.AutomationElement]::NameProperty, "OK")),
    (New-Object System.Windows.Automation.PropertyCondition(
        [System.Windows.Automation.AutomationElement]::ControlTypeProperty,
        [System.Windows.Automation.ControlType]::Button))
)
$okBtn = $vsWindow.FindFirst([System.Windows.Automation.TreeScope]::Descendants, $btnCond)
if ($okBtn) {
    $okBtn.GetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern).Invoke()
    Write-Host "SDK_DIALOG_DISMISSED"
} else {
    Write-Host "NO_DIALOG_FOUND"
}
