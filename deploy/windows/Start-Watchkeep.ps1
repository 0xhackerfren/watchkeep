[CmdletBinding()]
param(
    [ValidateSet('Fixture','Doctor','Test','Snapshot','Report','Mcp')]
    [string]$Action = 'Fixture',
    [ValidateSet('pfsense','proxmox','wazuh')]
    [string]$Source = 'pfsense',
    [string]$Endpoint,
    [string]$CaFile
)
$ErrorActionPreference = 'Stop'
$Repo = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$Python = Join-Path $Repo '.venv\Scripts\python.exe'
if (-not (Test-Path $Python)) { throw 'Run Setup-Watchkeep.ps1 first.' }
$Saved = @{}
function Set-TemporaryEnv([string]$Name, [string]$Value) {
    if (-not $Saved.ContainsKey($Name)) {
        $Saved[$Name] = [Environment]::GetEnvironmentVariable($Name, 'Process')
    }
    [Environment]::SetEnvironmentVariable($Name, $Value, 'Process')
}
function Read-PrivateCredential([string]$Name) {
    $Secure = Read-Host "Enter $Name (hidden; this process only)" -AsSecureString
    $Pointer = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($Secure)
    try {
        Set-TemporaryEnv $Name ([Runtime.InteropServices.Marshal]::PtrToStringBSTR($Pointer))
    } finally {
        [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($Pointer)
        $Secure.Dispose()
    }
}
try {
    $Prefix = 'WATCHKEEP_' + $Source.ToUpperInvariant()
    if ($Endpoint) { Set-TemporaryEnv ($Prefix + '_ENDPOINT') $Endpoint }
    if ($CaFile) { Set-TemporaryEnv ($Prefix + '_CA_FILE') (Resolve-Path $CaFile).Path }
    if ($Action -notin @('Fixture','Doctor')) {
        $Sources = if ($Action -eq 'Test') { @($Source) } else { @('pfsense','proxmox','wazuh') }
        foreach ($Item in $Sources) {
            $ItemPrefix = 'WATCHKEEP_' + $Item.ToUpperInvariant()
            $Configured = [Environment]::GetEnvironmentVariable($ItemPrefix + '_ENDPOINT', 'Process')
            if (-not $Configured) {
                if ($Action -eq 'Test') { throw "Supply -Endpoint for $Item or set its ENDPOINT environment variable." }
                continue
            }
            $Suffix = switch ($Item) { 'pfsense' { '_API_KEY' }; 'proxmox' { '_TOKEN' }; 'wazuh' { '_JWT' } }
            $CredentialName = $ItemPrefix + $Suffix
            if (-not [Environment]::GetEnvironmentVariable($CredentialName, 'Process')) {
                Read-PrivateCredential $CredentialName
            }
        }
    }
    switch ($Action) {
        'Fixture' { & $Python -m watchkeep.cli snapshot }
        'Doctor' { & $Python -m watchkeep.cli doctor }
        'Test' { & $Python -m watchkeep.cli connect $Source }
        'Snapshot' { & $Python -m watchkeep.cli snapshot --live }
        'Report' { & $Python -m watchkeep.cli report --live }
        'Mcp' {
            Set-TemporaryEnv 'WATCHKEEP_MODE' 'live'
            & $Python -m watchkeep.mcp_server
        }
    }
    $ResultCode = $LASTEXITCODE
} finally {
    foreach ($Name in $Saved.Keys) {
        [Environment]::SetEnvironmentVariable($Name, $Saved[$Name], 'Process')
    }
}
exit $ResultCode
