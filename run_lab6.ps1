param(
    [Parameter(Mandatory = $true, Position = 0)]
    [ValidateSet("1.1","1.2","1.3","2.1","2.2","2.3","2.4","2.5","2.6","state","reset")]
    [string]$Scenario,

    [string]$ShopHost = "100.31.69.179",
    [string]$BankHost = "54.89.101.45",
    [string]$KeyPath = "$HOME\Downloads\lab6-key.pem",
    [string]$RemoteDir = "/opt/lab6/repo"
)

$ErrorActionPreference = "Stop"

if (-not (Test-Path -LiteralPath $KeyPath)) {
    throw "SSH key not found: $KeyPath. Pass -KeyPath with the correct .pem path."
}


function Invoke-Remote([string]$HostName, [string]$Command) {
    Write-Host "`n>>> $HostName : $Command" -ForegroundColor Cyan

    & ssh -tt -i $KeyPath `
        -o StrictHostKeyChecking=accept-new `
        "ec2-user@$HostName" `
        "bash -lc '$Command'"

    if ($LASTEXITCODE -ne 0) {
        throw "Remote command failed with exit code $LASTEXITCODE"
    }
}


$remoteCommand = switch ($Scenario) {
    "1.1"       { "cd $RemoteDir && bash scripts/scenario_1_1.sh" }
    "1.2"       { "cd $RemoteDir && bash scripts/scenario_1_2.sh" }
    "1.3"       { "cd $RemoteDir && bash scripts/scenario_1_3.sh" }
    "2.1"       { "cd $RemoteDir && bash scripts/scenario_2_1.sh" }
    "2.2"       { "cd $RemoteDir && bash scripts/scenario_2_2.sh" }
    "2.3"       { "cd $RemoteDir && bash scripts/scenario_2_3.sh" }
    "2.4"       { "cd $RemoteDir && bash scripts/scenario_2_4.sh" }
    "2.5"       { "cd $RemoteDir && bash scripts/scenario_2_5.sh" }
    "2.6"       { "cd $RemoteDir && bash scripts/scenario_2_6.sh" }
    "state"     { "cd $RemoteDir && python3 scripts/lab6_tests.py state" }
    "reset"     { "cd $RemoteDir && python3 scripts/lab6_tests.py reset" }
}

# 2.2-2.4 are failure-injection tests. Their wrappers alone do not create
# the required outage/crash timing, so avoid pretending they test the full case.
if ($Scenario -in @("2.2","2.3","2.4")) {
    throw @"
Scenario $Scenario requires coordinated failure injection (stop/restart Bank
or kill Shop during the PREPARED/DECISION_DELAY window). To avoid a false
positive, run its dedicated procedure rather than this basic launcher.
"@
}

Invoke-Remote -HostName $ShopHost -Command $remoteCommand
