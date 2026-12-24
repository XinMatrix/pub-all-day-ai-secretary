# Register a per-user logon task. The launcher and all data stay outside the repo.
[CmdletBinding(DefaultParameterSetName='Install')]
param(
    [Parameter(Mandatory,ParameterSetName='Install')][string]$Pythonw,
    [Parameter(Mandatory,ParameterSetName='Install')][string]$Launcher,
    [Parameter(Mandatory,ParameterSetName='Remove')][switch]$Remove
)
$ErrorActionPreference='Stop'
$identity=[Security.Principal.WindowsIdentity]::GetCurrent()
$name='Secretary80-Background-'+$identity.User.Value
if ($Remove) {
    Unregister-ScheduledTask -TaskName $name -TaskPath '\' -Confirm:$false
    return
}
$exe=(Get-Item -LiteralPath $Pythonw -ErrorAction Stop).FullName
$scriptPath=(Get-Item -LiteralPath $Launcher -ErrorAction Stop).FullName
if ([IO.Path]::GetFileName($exe) -ne 'pythonw.exe' -or [IO.Path]::GetExtension($scriptPath) -ne '.py') {
    throw 'Expected pythonw.exe and a local Python launcher.'
}
$action=New-ScheduledTaskAction -Execute $exe -Argument ('-I -B -X utf8 "' + $scriptPath + '"') -WorkingDirectory (Split-Path $scriptPath)
$trigger=New-ScheduledTaskTrigger -AtLogOn -User $identity.Name
$principal=New-ScheduledTaskPrincipal -UserId $identity.Name -LogonType Interactive -RunLevel Limited
$settings=New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable -MultipleInstances IgnoreNew -ExecutionTimeLimit ([timespan]::Zero) -RestartCount 5 -RestartInterval (New-TimeSpan -Minutes 1)
# Do not overwrite any existing task.
Register-ScheduledTask -TaskName $name -TaskPath '\' -Action $action -Trigger $trigger -Settings $settings -Principal $principal -Description 'Secretary80 phone agent and local maintenance page' -ErrorAction Stop
