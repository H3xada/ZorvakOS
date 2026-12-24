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
# The controls of ZorvakOS Setup by name, used as a person would: press, fill, read.
function Window {
    $named = New-Object System.Windows.Automation.PropertyCondition $automation::NameProperty, 'ZorvakOS Setup'
    $automation::RootElement.FindFirst($scope::Children, $named)
}
function Find($id) {
    $window = Window
    if ($window) { $window.FindFirst($scope::Descendants, (New-Object System.Windows.Automation.PropertyCondition $automation::AutomationIdProperty, $id)) }
}
function Press($id) {
    $button = Find $id
    if (-not $button) { throw "no button $id" }
    if (-not $button.Current.IsEnabled) { throw "$id cannot be pressed" }
    $button.GetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern).Invoke()
}
function Fill($id, $text) { (Find $id).GetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern).SetValue($text) }
function Choose($id, $text) {
    $box = Find $id
    $box.GetCurrentPattern([System.Windows.Automation.ExpandCollapsePattern]::Pattern).Expand()
    Start-Sleep 1
    $item = $box.FindFirst($scope::Descendants, (New-Object System.Windows.Automation.PropertyCondition $automation::NameProperty, $text))
    $item.GetCurrentPattern([System.Windows.Automation.SelectionItemPattern]::Pattern).Select()
    $box.GetCurrentPattern([System.Windows.Automation.ExpandCollapsePattern]::Pattern).Collapse()
}
function Page {
    $window = Window
    if (-not $window) { return 'closed' }
    $window.FindAll($scope::Descendants, [System.Windows.Automation.Condition]::TrueCondition) |
        Where-Object { $_.Current.AutomationId -match '^[a-zA-Z]+$' } | ForEach-Object { $_.Current.AutomationId + ': ' + $_.Current.Name }
}

try { $text = . $Command 2>&1 | Out-String -Width 300 } catch { $text = "ERROR $_" }
[IO.File]::WriteAllText('C:\answer.txt', $text)
