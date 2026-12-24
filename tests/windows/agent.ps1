# Runs in the test's Windows: takes commands from vm.py on the host and sends back what they print.
# Each command runs in its own process, so one that hangs can be ended.
param([switch]$Install, [string]$Command)
$ProgressPreference = 'SilentlyContinue'
if ($Install) {
    Copy-Item $PSCommandPath C:\agent.ps1
    # Programs that ask for administrator rights get them without a question, as nobody is there to answer.
    Set-ItemProperty HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Policies\System ConsentPromptBehaviorAdmin 0
    powercfg /change monitor-timeout-ac 0
    powercfg /change standby-timeout-ac 0
    $run = New-ScheduledTaskAction powershell.exe '-ExecutionPolicy Bypass -WindowStyle Minimized -File C:\agent.ps1'
    $who = New-ScheduledTaskPrincipal -UserId Tester -LogonType Interactive -RunLevel Highest
    $how = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -ExecutionTimeLimit 0
    Register-ScheduledTask agent -Action $run -Principal $who -Settings $how -Trigger (New-ScheduledTaskTrigger -AtLogOn) | Out-Null
    Start-ScheduledTask agent
    exit
}

if (-not $Command) {
    while ($true) {
        try {
            $next = Invoke-WebRequest http://10.0.2.100:8111/next -UseBasicParsing -TimeoutSec 60
            if ($next.StatusCode -ne 200) { continue }
            $id = $next.Headers['X-Id']
            [IO.File]::WriteAllText('C:\command.ps1', $next.Content, (New-Object Text.UTF8Encoding $true))
            Remove-Item C:\answer.txt -ErrorAction Ignore
            $child = Start-Process powershell.exe '-ExecutionPolicy Bypass -File C:\agent.ps1 -Command C:\command.ps1' -WindowStyle Hidden -PassThru
            if (-not $child.WaitForExit(1000 * $next.Headers['X-Seconds'])) {
                $child.Kill()
                $process = Get-Process ZorvakOS-Setup -ErrorAction Ignore
                $text = "HUNG, the program responds: $($process.Responding)"
            } else { $text = Get-Content C:\answer.txt -Raw }
            Invoke-WebRequest "http://10.0.2.100:8111/done?$id" -Method Post -Body ([Text.Encoding]::UTF8.GetBytes("$text ")) -UseBasicParsing -TimeoutSec 60 | Out-Null
        } catch { Start-Sleep 2 }
    }
}

Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes
$automation = [System.Windows.Automation.AutomationElement]
$scope = [System.Windows.Automation.TreeScope]
# The controls of ZorvakOS Setup by the words on them, used as a person would: press, fill, choose, read.
$types = [System.Windows.Automation.ControlType]
function All {
    $named = New-Object System.Windows.Automation.PropertyCondition $automation::NameProperty, 'ZorvakOS Setup'
    foreach ($window in $automation::RootElement.FindAll($scope::Children, $named)) {
        $window.FindAll($scope::Descendants, [System.Windows.Automation.Condition]::TrueCondition)
    }
}
function Use($control, $pattern) { $control.GetCurrentPattern(([type]"System.Windows.Automation.$pattern")::Pattern) }
function Press($text) {
    $button = All | Where-Object { $_.Current.ControlType -eq $types::Button -and $_.Current.Name -eq $text } | Select-Object -First 1
    if (-not $button) { throw "no button $text" }
    if (-not $button.Current.IsEnabled) { throw "$text cannot be pressed" }
    (Use $button InvokePattern).Invoke()
}
# Fields are counted from the top, from 0.
function Fill($number, $text) {
    $field = @(All | Where-Object { $_.Current.ClassName -match '\.EDIT\.' })[$number]
    (Use $field ValuePattern).SetValue($text)
}
function Choose($text) {
    $box = All | Where-Object { $_.Current.ControlType -eq $types::ComboBox } | Select-Object -First 1
    (Use $box ExpandCollapsePattern).Expand()
    Start-Sleep 1
    $item = $box.FindFirst($scope::Descendants, (New-Object System.Windows.Automation.PropertyCondition $automation::NameProperty, $text))
    (Use $item SelectionItemPattern).Select()
    (Use $box ExpandCollapsePattern).Collapse()
}
function Page {
    $lines = All | ForEach-Object { $_.Current.ControlType.ProgrammaticName.Replace('ControlType.', '') + '|' + ($_.Current.Name -replace '\s+', ' ') }
    if ($lines) { $lines } else { 'closed' }
}

try { $text = . $Command 2>&1 | Out-String -Width 300 } catch { $text = "ERROR $_" }
[IO.File]::WriteAllText('C:\answer.txt', $text)
