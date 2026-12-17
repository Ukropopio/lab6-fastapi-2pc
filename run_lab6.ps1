param(
    [Parameter(Mandatory = $true, Position = 0)]
    [ValidateSet("1.1","1.2","1.3","2.1","2.2","2.3","2.4","2.5","2.6","state","reset")]
    [string]$Scenario,

    [string]$ShopHost = "100.31.69.179",
    [string]$BankHost = "54.89.101.45",
    [string]$WarehouseHost = "54.162.89.209",
    [ValidateSet("naive", "atomic")]
    [string]$Mode = "naive",
    [string]$KeyPath = "$HOME\Downloads\lab6-key.pem",
    [string]$RemoteDir = "/opt/lab6/repo",
    [int]$TimeoutSec = 360
)

$ErrorActionPreference = "Stop"

if (-not (Test-Path -LiteralPath $KeyPath)) {
    throw "SSH key not found: $KeyPath. Pass -KeyPath with the correct .pem path."
}
$SshExe = (Get-Command ssh.exe -ErrorAction Stop).Source
$ShopUrl = "http://${ShopHost}:8080"

function Invoke-SshCommand {
    param(
        [Parameter(Mandatory = $true)][string]$HostName,
        [Parameter(Mandatory = $true)][string]$Command
    )

    Write-Host "`n>>> $HostName : $Command" -ForegroundColor Cyan
    $sshArgs = @(
        "-T", "-i", $KeyPath,
        "-o", "BatchMode=yes",
        "-o", "ConnectTimeout=10",
        "-o", "StrictHostKeyChecking=accept-new",
        "ec2-user@$HostName",
        $Command
    )
    $output = & $SshExe @sshArgs 2>&1
    $exitCode = $LASTEXITCODE
    if ($output) { $output | ForEach-Object { Write-Host $_ } }
    if ($exitCode -ne 0) {
        throw "SSH command on $HostName failed with exit code $exitCode."
    }
}

function Invoke-SshCapture {
    param(
        [Parameter(Mandatory = $true)][string]$HostName,
        [Parameter(Mandatory = $true)][string]$Command
    )
    $sshArgs = @(
        "-T", "-i", $KeyPath,
        "-o", "BatchMode=yes",
        "-o", "ConnectTimeout=10",
        "-o", "StrictHostKeyChecking=accept-new",
        "ec2-user@$HostName",
        $Command
    )
    $output = & $SshExe @sshArgs 2>&1
    $exitCode = $LASTEXITCODE
    $text = ($output | ForEach-Object { "$_" }) -join "`n"
    if ($exitCode -ne 0) {
        throw "SSH read command on $HostName failed with exit code $exitCode. $text"
    }
    return $text.Trim()
}

function Set-WarehouseNaiveReservation {
    param([AllowEmptyString()][string]$Line)

    if ($Line -and $Line -notmatch '^NAIVE_RESERVATION=[01]$') {
        throw "Refusing unexpected NAIVE_RESERVATION value: $Line"
    }

    $command = "sudo sed -i '/^NAIVE_RESERVATION=/d' /etc/lab6-warehouse.env"
    if ($Line) {
        $command += " && printf '%s\n' '$Line' | sudo tee -a /etc/lab6-warehouse.env >/dev/null"
    }
    $command += " && sudo systemctl restart warehouse && for i in `$(seq 1 30); do curl -fsS http://127.0.0.1:8081/health >/dev/null 2>&1 && exit 0; sleep 1; done; echo Warehouse health check timed out >&2; exit 1"

    Invoke-SshCommand -HostName $WarehouseHost -Command $command
}

function Invoke-Scenario12 {
    if ($Mode -eq "atomic") {
        Write-Host "Running scenario 1.2 in atomic mode..." -ForegroundColor Yellow
        Invoke-SshCommand -HostName $ShopHost -Command "cd $RemoteDir && bash scripts/scenario_1_2.sh atomic"
        return
    }

    if ([string]::IsNullOrWhiteSpace($WarehouseHost)) {
        throw "Naive scenario 1.2 requires the Warehouse EC2 public IP. Run: .\\run_lab6.ps1 1.2 -WarehouseHost <WAREHOUSE_PUBLIC_IP>"
    }

    Write-Host "Reading the current Warehouse NAIVE_RESERVATION setting..." -ForegroundColor Yellow
    $originalLine = Invoke-SshCapture -HostName $WarehouseHost -Command "sudo grep -m1 '^NAIVE_RESERVATION=' /etc/lab6-warehouse.env || true"
    if ($originalLine -and $originalLine -notmatch '^NAIVE_RESERVATION=[01]$') {
        throw "Unexpected original Warehouse setting '$originalLine'. No changes were made."
    }

    $restoreRequired = $false
    try {
        # Set this before the SSH call so cleanup also runs if restart/health-check fails.
        $restoreRequired = $true
        Write-Host "Enabling NAIVE_RESERVATION=1 on Warehouse..." -ForegroundColor Yellow
        Set-WarehouseNaiveReservation -Line "NAIVE_RESERVATION=1"

        Write-Host "Running 20 concurrent buyers against the naive Warehouse implementation..." -ForegroundColor Yellow
        Invoke-SshCommand -HostName $ShopHost -Command "cd $RemoteDir && bash scripts/scenario_1_2.sh naive"
    }
    finally {
        if ($restoreRequired) {
            Write-Host "Restoring the original Warehouse NAIVE_RESERVATION setting..." -ForegroundColor Yellow
            Set-WarehouseNaiveReservation -Line $originalLine
            Write-Host "Warehouse configuration restored." -ForegroundColor Green
        }
    }
}

function Start-RemoteScriptJob {
    param([string]$HostName, [string]$ScriptPath)

    return Start-Job -ArgumentList @($SshExe, $KeyPath, $HostName, $RemoteDir, $ScriptPath) -ScriptBlock {
        param($Ssh, $Key, $Target, $Directory, $Script)
        $remote = "cd $Directory && bash $Script"
        $result = & $Ssh -T -i $Key `
            -o BatchMode=yes `
            -o ConnectTimeout=10 `
            -o StrictHostKeyChecking=accept-new `
            "ec2-user@$Target" $remote 2>&1
        $code = $LASTEXITCODE
        if ($result) { $result }
        if ($code -ne 0) { throw "Remote script $Script failed on $Target with exit code $code." }
    }
}

function Complete-RemoteScriptJob {
    param([System.Management.Automation.Job]$Job, [int]$WaitSeconds = 360)

    $completed = Wait-Job -Job $Job -Timeout $WaitSeconds
    if (-not $completed) {
        throw "Remote scenario did not finish within $WaitSeconds seconds."
    }
    $output = Receive-Job -Job $Job -ErrorAction Stop
    if ($output) { $output | ForEach-Object { Write-Host $_ } }
    if ($Job.State -ne "Completed") {
        throw "Remote scenario job ended in state $($Job.State)."
    }
    Remove-Job -Job $Job -Force
}

function Set-BankService {
    param([ValidateSet("start", "stop")][string]$Action)

    if ($Action -eq "start") {
        Invoke-SshCommand -HostName $BankHost -Command 'sudo systemctl start bank && for i in $(seq 1 30); do curl -fsS http://127.0.0.1:8082/health >/dev/null 2>&1 && exit 0; sleep 1; done; echo Bank health check timed out >&2; exit 1'
    }
    else {
        Invoke-SshCommand -HostName $BankHost -Command "sudo systemctl stop bank && if sudo systemctl is-active --quiet bank; then exit 1; fi"
    }
}

function Get-ShopJson {
    param([string]$Path)
    return Invoke-RestMethod -Method Get -Uri "$ShopUrl$Path" -TimeoutSec 5
}

function Test-PreparedItems {
    param($Items)
    foreach ($item in @($Items)) {
        if ($null -ne $item -and $item.state -eq "PREPARED") { return $true }
    }
    return $false
}

function Test-Flag {
    param($Value)
    $text = [string]$Value
    return ($Value -eq $true -or $text -eq "1" -or $text.ToLowerInvariant() -in @("true", "yes", "y", "acked"))
}

function Wait-ShopPrepared {
    param([int]$WaitSeconds)
    Write-Host "Waiting until both Warehouse and Bank report PREPARED..." -ForegroundColor Yellow
    $deadline = (Get-Date).AddSeconds($WaitSeconds)
    while ((Get-Date) -lt $deadline) {
        try {
            $body = Get-ShopJson "/admin/participants"
            if ((Test-PreparedItems $body.warehouse) -and (Test-PreparedItems $body.bank)) {
                Write-Host "Both participants are PREPARED." -ForegroundColor Green
                return
            }
        } catch { }
        Start-Sleep -Milliseconds 500
    }
    throw "Timed out waiting for both participants to enter PREPARED."
}

function Wait-ShopAbort {
    param([int]$WaitSeconds)
    Write-Host "Waiting for durable ABORT to appear in Shop tx-log..." -ForegroundColor Yellow
    $deadline = (Get-Date).AddSeconds($WaitSeconds)
    while ((Get-Date) -lt $deadline) {
        try {
            $rows = @(Get-ShopJson "/admin/tx-log")
            $abort = $rows | Where-Object { $_.decision -eq "ABORT" -and $_.failure_reason -eq "service_unavailable" } | Select-Object -First 1
            if ($null -ne $abort) {
                Write-Host "ABORT recorded: $($abort.tx_id)" -ForegroundColor Green
                return
            }
        } catch { }
        Start-Sleep -Milliseconds 500
    }
    throw "Timed out waiting for ABORT."
}

function Wait-ShopPartialCommit {
    param([int]$WaitSeconds)
    Write-Host "Waiting for durable COMMIT + Warehouse ACK + missing Bank ACK..." -ForegroundColor Yellow
    $deadline = (Get-Date).AddSeconds($WaitSeconds)
    while ((Get-Date) -lt $deadline) {
        try {
            $rows = @(Get-ShopJson "/admin/tx-log")
            $partial = $rows | Where-Object {
                $_.decision -eq "COMMIT" -and
                (Test-Flag $_.warehouse_acked) -and
                -not (Test-Flag $_.bank_acked)
            } | Select-Object -First 1
            if ($null -ne $partial) {
                Write-Host "Durable partial COMMIT observed: $($partial.tx_id)" -ForegroundColor Green
                return
            }
        } catch { }
        Start-Sleep -Milliseconds 500
    }
    throw "Timed out waiting for COMMIT with only Warehouse ACK."
}

function Invoke-Scenario22 {
    $job = $null
    $bankStopped = $false
    try {
        # Reset must happen while both participants are healthy.
        Set-BankService "start"
        Invoke-SshCommand -HostName $ShopHost -Command "cd $RemoteDir && python3 scripts/lab6_tests.py reset"

        Set-BankService "stop"
        $bankStopped = $true
        $job = Start-RemoteScriptJob -HostName $ShopHost -ScriptPath "scripts/scenario_2_2.sh"

        # The Python runner posts the order and then waits for Bank recovery.
        Wait-ShopAbort -WaitSeconds 45
        Set-BankService "start"
        $bankStopped = $false
        Complete-RemoteScriptJob -Job $job -WaitSeconds 180
        $job = $null
    }
    finally {
        if ($bankStopped) {
            Write-Warning "Restoring Bank in cleanup..."
            Set-BankService "start"
        }
        if ($job) {
            if ($job.State -eq "Running") { Wait-Job -Job $job -Timeout 90 | Out-Null }
            if ($job.State -eq "Completed") {
                $out = Receive-Job -Job $job -ErrorAction SilentlyContinue
                if ($out) { $out | ForEach-Object { Write-Host $_ } }
            }
            Remove-Job -Job $job -Force -ErrorAction SilentlyContinue
        }
    }
}

function Invoke-Scenario24 {
    $job = $null
    $bankStopped = $false
    try {
        Set-BankService "start"
        $job = Start-RemoteScriptJob -HostName $ShopHost -ScriptPath "scripts/scenario_2_4.sh"

        # The remote script sets DECISION_DELAY=120, resets the system, and
        # starts an order. Stop Bank only after both participants are PREPARED.
        Wait-ShopPrepared -WaitSeconds 120
        Set-BankService "stop"
        $bankStopped = $true

        # Wait until Shop has durably committed and Warehouse has ACKed. Only then
        # restore Bank; the Shop recovery worker must deliver the missing COMMIT.
        Wait-ShopPartialCommit -WaitSeconds $TimeoutSec
        Set-BankService "start"
        $bankStopped = $false
        Complete-RemoteScriptJob -Job $job -WaitSeconds $TimeoutSec
        $job = $null
    }
    finally {
        if ($bankStopped) {
            Write-Warning "Restoring Bank in cleanup..."
            Set-BankService "start"
        }
        if ($job) {
            if ($job.State -eq "Running") { Wait-Job -Job $job -Timeout 120 | Out-Null }
            if ($job.State -eq "Completed") {
                $out = Receive-Job -Job $job -ErrorAction SilentlyContinue
                if ($out) { $out | ForEach-Object { Write-Host $_ } }
            }
            Remove-Job -Job $job -Force -ErrorAction SilentlyContinue
        }
    }
}

switch ($Scenario) {
    "1.2" { Invoke-Scenario12; break }
    "2.2" { Invoke-Scenario22; break }
    "2.3" { Invoke-SshCommand -HostName $ShopHost -Command "cd $RemoteDir && bash scripts/scenario_2_3.sh"; break }
    "2.4" { Invoke-Scenario24; break }
    default {
        $remoteCommand = switch ($Scenario) {
            "1.1"   { "cd $RemoteDir && bash scripts/scenario_1_1.sh" }
            "1.2"   { "cd $RemoteDir && bash scripts/scenario_1_2.sh" }
            "1.3"   { "cd $RemoteDir && bash scripts/scenario_1_3.sh" }
            "2.1"   { "cd $RemoteDir && bash scripts/scenario_2_1.sh" }
            "2.5"   { "cd $RemoteDir && bash scripts/scenario_2_5.sh" }
            "2.6"   { "cd $RemoteDir && bash scripts/scenario_2_6.sh" }
            "state" { "cd $RemoteDir && python3 scripts/lab6_tests.py state" }
            "reset" { "cd $RemoteDir && python3 scripts/lab6_tests.py reset" }
        }
        Invoke-SshCommand -HostName $ShopHost -Command $remoteCommand
    }
}
