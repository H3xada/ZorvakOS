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

Add-Type -Namespace Test -Name Windows -MemberDefinition @'
public delegate bool Each(IntPtr window, IntPtr extra);
[DllImport("user32.dll")] public static extern bool EnumChildWindows(IntPtr parent, Each each, IntPtr extra);
[DllImport("user32.dll")] public static extern bool IsWindowEnabled(IntPtr window);
[DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr window);
[DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr window);
[DllImport("user32.dll")] public static extern bool PostMessageW(IntPtr window, uint message, IntPtr a, IntPtr b);
[DllImport("user32.dll", CharSet = CharSet.Unicode)] public static extern IntPtr SendMessageW(IntPtr window, uint message, IntPtr a, string b);
[DllImport("user32.dll", CharSet = CharSet.Unicode)] public static extern IntPtr SendMessageW(IntPtr window, uint message, IntPtr a, System.Text.StringBuilder b);
[DllImport("user32.dll", CharSet = CharSet.Unicode)] public static extern int GetClassNameW(IntPtr window, System.Text.StringBuilder name, int size);
public static System.Collections.Generic.List<IntPtr> Inside(IntPtr parent) {
    var found = new System.Collections.Generic.List<IntPtr>();
    EnumChildWindows(parent, delegate(IntPtr w, IntPtr e) { if (IsWindowVisible(w)) found.Add(w); return true; }, IntPtr.Zero);
    return found;
}
'@
$windows = [Test.Windows]

# The controls of ZorvakOS Setup by the words on them: press, fill, choose, read.
function Main { (Get-Process ZorvakOS-Setup -ErrorAction Ignore | Where-Object MainWindowHandle | Select-Object -First 1).MainWindowHandle }
function All($kind = '') {
    $main = Main
    if (-not $main) { return }
    foreach ($handle in $windows::Inside($main)) {
        $class = New-Object Text.StringBuilder 200
        $windows::GetClassNameW($handle, $class, 200) | Out-Null
        $type = switch -regex ("$class") { '\.button\.' { 'Button' } '\.static\.' { 'Text' } '\.edit\.' { 'Field' } '\.combobox\.' { 'Choice' } default { 'Other' } }
        if ($kind -and $type -ne $kind) { continue }
        $text = New-Object Text.StringBuilder 4000
        if ($type -ne 'Field') { $windows::SendMessageW($handle, 0x0D, [IntPtr]4000, $text) | Out-Null }
        [pscustomobject]@{ Handle = $handle; Type = $type; Text = "$text" -replace '\s+', ' ' }
    }
}
function Press($text) {
    $button = All Button | Where-Object Text -eq $text | Select-Object -First 1
    if (-not $button) { throw "no button $text" }
    if (-not $windows::IsWindowEnabled($button.Handle)) { throw "$text cannot be pressed" }
    $windows::SetForegroundWindow((Main)) | Out-Null
    $windows::PostMessageW($button.Handle, 0xF5, [IntPtr]::Zero, [IntPtr]::Zero) | Out-Null
    Start-Sleep 1
}
# Fields are counted from the top, from 0.
function Fill($number, $text) { $windows::SendMessageW(@(All Field)[$number].Handle, 0x0C, [IntPtr]::Zero, [string]$text) | Out-Null }
function Choose($number) { $windows::SendMessageW(@(All Choice)[0].Handle, 0x14E, [IntPtr]$number, [string]$null) | Out-Null }
function Page {
    $lines = All | Where-Object Type -ne 'Other' | ForEach-Object { $_.Type + '|' + $_.Text }
    if ($lines) { $lines } else { 'closed' }
}

try { $text = . $Command 2>&1 | Out-String -Width 300 } catch { $text = "ERROR $_" }
[IO.File]::WriteAllText('C:\answer.txt', $text)
