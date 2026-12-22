Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes
Add-Type -TypeDefinition @"
using System;
using System.Runtime.InteropServices;
using System.Threading;
public class SolutionDialogHelper {
    [DllImport("user32.dll")]
    public static extern bool SetCursorPos(int X, int Y);
    [DllImport("user32.dll")]
    public static extern void mouse_event(uint dwFlags, int dx, int dy, uint dwData, UIntPtr dwExtraInfo);
    [DllImport("user32.dll")]
    public static extern void keybd_event(byte bVk, byte bScan, uint dwFlags, UIntPtr dwExtraInfo);
    [DllImport("user32.dll")]
    public static extern bool SetForegroundWindow(IntPtr hWnd);
    [DllImport("user32.dll")]
    public static extern bool ShowWindow(IntPtr hWnd, int nCmdShow);

    public static void ClickAt(int x, int y) {
        SetCursorPos(x, y);
        Thread.Sleep(100);
        mouse_event(0x0002, 0, 0, 0, UIntPtr.Zero);
        mouse_event(0x0004, 0, 0, 0, UIntPtr.Zero);
    }

    public static void ForceForeground(IntPtr hWnd) {
        ShowWindow(hWnd, 3);
        Thread.Sleep(200);
        keybd_event(0xA4, 0, 0, UIntPtr.Zero);
        SetForegroundWindow(hWnd);
        keybd_event(0xA4, 0, 2, UIntPtr.Zero);
    }
}
"@

$p = Get-Process devenv -ErrorAction SilentlyContinue | Where-Object { $_.MainWindowHandle -ne [IntPtr]::Zero } | Select-Object -First 1
if (-not $p) { Write-Host "VS_NOT_RUNNING"; exit 1 }

$root = [System.Windows.Automation.AutomationElement]::RootElement
$pidCond = New-Object System.Windows.Automation.PropertyCondition(
    [System.Windows.Automation.AutomationElement]::ProcessIdProperty, $p.Id)
$vsWindow = $root.FindFirst([System.Windows.Automation.TreeScope]::Children, $pidCond)

# Focus VS first
[SolutionDialogHelper]::ForceForeground($p.MainWindowHandle)
Start-Sleep -Milliseconds 500

# Find the "Select Solution:" combobox by EXACT name match
# CRITICAL: Do NOT search all comboboxes -- VS toolbar has "Solution Configurations"
# and "Solution Platforms" comboboxes that will match a partial "Solution" search.
# The Power Platform dialog's combobox is named exactly "Select Solution:".
$solutionComboCond = New-Object System.Windows.Automation.AndCondition(
    (New-Object System.Windows.Automation.PropertyCondition(
        [System.Windows.Automation.AutomationElement]::NameProperty, "Select Solution:")),
    (New-Object System.Windows.Automation.PropertyCondition(
        [System.Windows.Automation.AutomationElement]::ControlTypeProperty,
        [System.Windows.Automation.ControlType]::ComboBox))
)
$solutionCombo = $vsWindow.FindFirst([System.Windows.Automation.TreeScope]::Descendants, $solutionComboCond)

if (-not $solutionCombo) {
    Write-Host "COMBO_NOT_FOUND: No 'Select Solution:' combobox found"
    # List all comboboxes for diagnostics
    $allComboCond = New-Object System.Windows.Automation.PropertyCondition(
        [System.Windows.Automation.AutomationElement]::ControlTypeProperty,
        [System.Windows.Automation.ControlType]::ComboBox)
    $allCombos = $vsWindow.FindAll([System.Windows.Automation.TreeScope]::Descendants, $allComboCond)
    Write-Host "All comboboxes ($($allCombos.Count)):"
    foreach ($c in $allCombos) { Write-Host "  '$($c.Current.Name)'" }
    exit 1
}

Write-Host "Found 'Select Solution:' combobox"

# Expand, find "Default", select it
try {
    $ec = $solutionCombo.GetCurrentPattern([System.Windows.Automation.ExpandCollapsePattern]::Pattern)
    $ec.Expand()
    Start-Sleep -Milliseconds 800

    $listItemCond = New-Object System.Windows.Automation.PropertyCondition(
        [System.Windows.Automation.AutomationElement]::ControlTypeProperty,
        [System.Windows.Automation.ControlType]::ListItem)
    $items = $solutionCombo.FindAll([System.Windows.Automation.TreeScope]::Descendants, $listItemCond)
    Write-Host "Items: $($items.Count)"

    $selected = $false
    foreach ($item in $items) {
        Write-Host "  '$($item.Current.Name)'"
        if ($item.Current.Name -match "Default") {
            try {
                $item.GetCurrentPattern([System.Windows.Automation.SelectionItemPattern]::Pattern).Select()
                Write-Host "  -> Selected 'Default' via SelectionItemPattern"
                $selected = $true
            } catch {
                $itemRect = $item.Current.BoundingRectangle
                [SolutionDialogHelper]::ClickAt([int]($itemRect.X + $itemRect.Width / 2), [int]($itemRect.Y + $itemRect.Height / 2))
                Write-Host "  -> Selected 'Default' via click"
                $selected = $true
            }
            break
        }
    }

    if (-not $selected -and $items.Count -gt 0) {
        # Fall back to first item
        $first = $items[0]
        Write-Host "  'Default' not found, selecting first: '$($first.Current.Name)'"
        try {
            $first.GetCurrentPattern([System.Windows.Automation.SelectionItemPattern]::Pattern).Select()
        } catch {
            $itemRect = $first.Current.BoundingRectangle
            [SolutionDialogHelper]::ClickAt([int]($itemRect.X + $itemRect.Width / 2), [int]($itemRect.Y + $itemRect.Height / 2))
        }
    }

    $ec.Collapse()
    Start-Sleep -Milliseconds 500
} catch {
    Write-Host "ExpandCollapse failed: $_"
}

# Click Done button
Start-Sleep -Milliseconds 500
$vsWindow = $root.FindFirst([System.Windows.Automation.TreeScope]::Children, $pidCond)

$allBtnCond = New-Object System.Windows.Automation.PropertyCondition(
    [System.Windows.Automation.AutomationElement]::ControlTypeProperty,
    [System.Windows.Automation.ControlType]::Button)
$allBtns = $vsWindow.FindAll([System.Windows.Automation.TreeScope]::Descendants, $allBtnCond)
$doneClicked = $false
foreach ($btn in $allBtns) {
    if ($btn.Current.Name.Trim() -eq "Done") {
        $rect = $btn.Current.BoundingRectangle
        $cx = [int]($rect.X + $rect.Width / 2)
        $cy = [int]($rect.Y + $rect.Height / 2)
        Write-Host "Done button at ($cx, $cy)"
        # Focus click first, then actual click
        [SolutionDialogHelper]::ForceForeground($p.MainWindowHandle)
        Start-Sleep -Milliseconds 300
        [SolutionDialogHelper]::ClickAt($cx, $cy)
        Start-Sleep -Milliseconds 300
        [SolutionDialogHelper]::ClickAt($cx, $cy)
        Write-Host "DONE_CLICKED"
        $doneClicked = $true
        break
    }
}

if (-not $doneClicked) {
    Write-Host "DONE_NOT_FOUND"
}
