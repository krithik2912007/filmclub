<#
.SYNOPSIS
    LOCAL ONLY (operator-executed): Creates an encrypted-transport, non-overwriting
    PostgreSQL custom-format backup (-Fc), verifies size & exit code, computes SHA-256,
    and writes a credential-free .manifest.json file.

.DESCRIPTION
    - Never hardcodes or logs database credentials, URLs, hostnames, or secrets.
    - Passes connection attributes via temporary process-scoped PG* environment variables
      cleared unconditionally in a finally block.
    - Refuses to overwrite existing backup files.
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [ValidateSet('preview', 'production', 'local_drill')]
    [string]$EnvironmentLabel,

    [string]$OutputDir = (Join-Path $env:LOCALAPPDATA 'filmfest-backups'),

    [string]$ConnectionEnvVar = '',

    [string]$BackupFileName = '',

    [string]$PgBinDir = 'C:\Program Files\PostgreSQL\18\bin'
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

function Resolve-PgTool {
    param([string]$ToolName, [string]$PreferredDir)
    $candidate = Join-Path $PreferredDir $ToolName
    if (Test-Path -LiteralPath $candidate) {
        return $candidate
    }
    $cmd = Get-Command $ToolName -ErrorAction SilentlyContinue
    if ($null -ne $cmd) {
        return $cmd.Source
    }
    throw "Required PostgreSQL client binary '$ToolName' not found in '$PreferredDir' or PATH."
}

function ConvertFrom-SecureStringToPlain {
    param([System.Security.SecureString]$SecureValue)
    $bstr = [System.Runtime.InteropServices.Marshal]::SecureStringToBSTR($SecureValue)
    try {
        return [System.Runtime.InteropServices.Marshal]::PtrToStringUni($bstr)
    }
    finally {
        [System.Runtime.InteropServices.Marshal]::ZeroFreeBSTR($bstr)
    }
}

function ConvertFrom-PostgresUrl {
    param([string]$RawInput)

    $normalized = ''
    $rawAuthority = $null
    $rawUserInfo = $null
    $escapedUserInfo = $null
    $userInfoParts = $null
    [System.Uri]$parsedUri = $null

    try {
        $normalized = if ($null -eq $RawInput) { '' } else { [string]$RawInput }
        if ($normalized.Length -gt 0 -and $normalized[0] -eq [char]0xFEFF) {
            $normalized = $normalized.Substring(1)
        }
        $normalized = $normalized.Trim()

        if ([string]::IsNullOrWhiteSpace($normalized)) {
            throw 'Empty connection string supplied. Aborting backup.'
        }

        if ((($normalized.StartsWith('"') -and $normalized.EndsWith('"')) -or ($normalized.StartsWith("'") -and $normalized.EndsWith("'"))) -and $normalized.Length -ge 2) {
            $normalized = $normalized.Substring(1, $normalized.Length - 2).Trim()
        }

        if ($normalized -match '^DATABASE_URL=(.*)$') {
            $normalized = $Matches[1].Trim()
            if ((($normalized.StartsWith('"') -and $normalized.EndsWith('"')) -or ($normalized.StartsWith("'") -and $normalized.EndsWith("'"))) -and $normalized.Length -ge 2) {
                $normalized = $normalized.Substring(1, $normalized.Length - 2).Trim()
            }
        }

        if ([string]::IsNullOrWhiteSpace($normalized)) {
            throw 'Empty connection string supplied. Aborting backup.'
        }

        if ($normalized -match '[\x00-\x1F\x7F\u200B-\u200D\u2060\uFEFF]') {
            throw 'Connection URL contains unexpected control or zero-width characters. Aborting without printing input.'
        }

        if ($normalized -match '^(?i)(?:psql(?:\s|$)|PGPASSWORD=)') {
            throw 'Received a psql/PGPASSWORD shell command instead of a PostgreSQL connection URL. Expected postgres:// or postgresql:// URI.'
        }

        if ($normalized -notmatch '^(?i)(postgres|postgresql)://') {
            throw 'Unsupported or missing URL scheme. Expected an absolute postgres:// or postgresql:// URI.'
        }

        if (-not [System.Uri]::TryCreate($normalized, [System.UriKind]::Absolute, [ref]$parsedUri) -or $null -eq $parsedUri) {
            throw 'Invalid PostgreSQL connection URL or port. Expected postgres:// or postgresql:// absolute URI.'
        }

        if ($parsedUri.Scheme -notin @('postgres', 'postgresql')) {
            throw "Unsupported URL scheme '$($parsedUri.Scheme)'. Expected postgres:// or postgresql://."
        }

        if (-not [string]::IsNullOrEmpty($parsedUri.Fragment)) {
            throw 'Connection URL contains an unencoded "#" character; percent-encode reserved characters in credentials (e.g. %23).'
        }

        if ($normalized -notmatch '^(?i)(?:postgres|postgresql)://([^/?#]+)') {
            throw 'Invalid PostgreSQL connection URL authority section.'
        }
        $rawAuthority = $Matches[1]
        $atCount = @($rawAuthority.ToCharArray() | Where-Object { $_ -eq '@' }).Count
        if ($atCount -lt 1) {
            throw 'Connection URL must include username and password.'
        }
        if ($atCount -gt 1) {
            throw 'Connection URL contains an unencoded "@" in credentials; percent-encode reserved characters (e.g. %40).'
        }

        $authSplit = $rawAuthority -split '@', 2
        $rawUserInfo = $authSplit[0]
        $rawHostPort = $authSplit[1]
        if ($rawUserInfo -notmatch '^(?:[^%]|%[0-9A-Fa-f]{2})*$') {
            throw 'Malformed percent-encoding in PostgreSQL connection URL credentials.'
        }

        if ($rawHostPort -match ':([^:\[\]]*)$') {
            $rawPortText = $Matches[1]
            $portNum = 0
            if ([string]::IsNullOrWhiteSpace($rawPortText) -or -not [int]::TryParse($rawPortText, [ref]$portNum) -or $portNum -lt 1 -or $portNum -gt 65535) {
                throw 'Invalid PostgreSQL port number in connection URL. Expected 1-65535.'
            }
        }

        $escapedUserInfo = $parsedUri.GetComponents([System.UriComponents]::UserInfo, [System.UriFormat]::UriEscaped)
        $userInfoParts = $escapedUserInfo -split ':', 2
        if ($userInfoParts.Length -lt 2) {
            throw 'Connection URL must include username and password.'
        }

        try {
            $userDecoded = [System.Uri]::UnescapeDataString($userInfoParts[0])
            $passDecoded = [System.Uri]::UnescapeDataString($userInfoParts[1])
        }
        catch {
            throw 'Malformed percent-encoding in PostgreSQL connection URL credentials.'
        }

        $hostVal = $parsedUri.Host
        $portVal = if ($parsedUri.Port -gt 0) { [string]$parsedUri.Port } else { '5432' }
        $dbVal = $parsedUri.AbsolutePath.TrimStart('/')

        if ([string]::IsNullOrWhiteSpace($hostVal) -or [string]::IsNullOrWhiteSpace($dbVal) -or $dbVal.Contains('/') -or [string]::IsNullOrWhiteSpace($userDecoded) -or [string]::IsNullOrWhiteSpace($passDecoded)) {
            throw 'Connection URL is missing valid host, database name, username, or password.'
        }

        $sslVal = if ($hostVal -in @('localhost', '127.0.0.1')) { 'prefer' } else { 'require' }
        if ($parsedUri.Query -match '(?:^\?|&)sslmode=([^&]+)') {
            $sslVal = [System.Uri]::UnescapeDataString($Matches[1])
        }

        return [pscustomobject]@{
            User     = $userDecoded
            Password = $passDecoded
            Host     = $hostVal
            Port     = $portVal
            Database = $dbVal
            SslMode  = $sslVal
        }
    }
    finally {
        $RawInput = $null
        $normalized = $null
        $rawAuthority = $null
        $rawUserInfo = $null
        $escapedUserInfo = $null
        $userInfoParts = $null
    }
}

$pgDumpPath = Resolve-PgTool -ToolName 'pg_dump.exe' -PreferredDir $PgBinDir
$psqlPath = Resolve-PgTool -ToolName 'psql.exe' -PreferredDir $PgBinDir

if (-not (Test-Path -LiteralPath $OutputDir)) {
    New-Item -ItemType Directory -Path $OutputDir -Force | Out-Null
}

$rawUrl = ''
if (-not [string]::IsNullOrWhiteSpace($ConnectionEnvVar)) {
    $envItem = Get-Item -Path "Env:$ConnectionEnvVar" -ErrorAction SilentlyContinue
    if ($null -eq $envItem -or [string]::IsNullOrWhiteSpace($envItem.Value)) {
        throw "Environment variable '$ConnectionEnvVar' is empty or not defined."
    }
    $rawUrl = $envItem.Value
}
else {
    $secureInput = Read-Host -Prompt "Enter external PostgreSQL URL for [$EnvironmentLabel] (input masked)" -AsSecureString
    $rawUrl = ConvertFrom-SecureStringToPlain -SecureValue $secureInput
}

$conn = ConvertFrom-PostgresUrl -RawInput $rawUrl
$rawUrl = $null
$pgUser = $conn.User
$pgPass = $conn.Password
$pgHost = $conn.Host
$pgPort = $conn.Port
$pgDb = $conn.Database
$sslMode = $conn.SslMode
$conn = $null

$timestampUtc = (Get-Date).ToUniversalTime().ToString('yyyyMMddTHHmmssZ')
$uniqueTag = [guid]::NewGuid().ToString('N').Substring(0, 6)
if (-not [string]::IsNullOrWhiteSpace($BackupFileName)) {
    if ([System.IO.Path]::GetFileName($BackupFileName) -ne $BackupFileName -or $BackupFileName.Contains('..')) {
        throw "Invalid BackupFileName '$BackupFileName'. Supply a plain filename without directory components."
    }
    $backupPath = Join-Path $OutputDir $BackupFileName
}
else {
    $baseName = "filmfest_${EnvironmentLabel}_${timestampUtc}_pid${PID}_${uniqueTag}"
    $backupPath = Join-Path $OutputDir "${baseName}.dump"
}
$manifestPath = "${backupPath}.manifest.json"
$dumpStarted = $false

if ((Test-Path -LiteralPath $backupPath) -or (Test-Path -LiteralPath $manifestPath)) {
    throw "Collision detected: '$backupPath' or its manifest already exists. Refusing to overwrite."
}

$prevEnv = @{
    PGHOST     = $env:PGHOST
    PGPORT     = $env:PGPORT
    PGDATABASE = $env:PGDATABASE
    PGUSER     = $env:PGUSER
    PGPASSWORD = $env:PGPASSWORD
    PGSSLMODE  = $env:PGSSLMODE
}

try {
    $env:PGHOST = $pgHost
    $env:PGPORT = $pgPort
    $env:PGDATABASE = $pgDb
    $env:PGUSER = $pgUser
    $env:PGPASSWORD = $pgPass
    $env:PGSSLMODE = $sslMode

    $pgPass = $null

    Write-Host "[$EnvironmentLabel] Verifying PostgreSQL server metadata (credentials hidden)..."
    $metaOutput = & $psqlPath -X -A -t -F '|' -c "SELECT current_database(), version();"
    if ($LASTEXITCODE -ne 0 -or [string]::IsNullOrWhiteSpace(($metaOutput | Out-String))) {
        throw "psql metadata check failed with exit code $LASTEXITCODE."
    }

    $metaLine = (($metaOutput | Select-Object -First 1) -split '\|', 2)
    $resolvedDbName = $metaLine[0].Trim()
    $pgServerVersion = if ($metaLine.Length -gt 1) { $metaLine[1].Trim() } else { 'unknown' }
    $pgDumpVersion = ((& $pgDumpPath --version) | Select-Object -First 1).Trim()

    Write-Host "[$EnvironmentLabel] Running custom-format pg_dump (-Fc) to '$backupPath'..."
    $dumpStarted = $true
    & $pgDumpPath -Fc --no-owner --no-acl -f $backupPath
    if ($LASTEXITCODE -ne 0) {
        throw "pg_dump failed with exit code $LASTEXITCODE."
    }

    if (-not (Test-Path -LiteralPath $backupPath)) {
        throw "Backup verification failed: file '$backupPath' was not created."
    }

    $fileInfo = Get-Item -LiteralPath $backupPath
    if ($fileInfo.Length -le 0) {
        throw "Backup verification failed: file '$backupPath' is 0 bytes."
    }

    $hashResult = Get-FileHash -LiteralPath $backupPath -Algorithm SHA256
    $manifestObj = [ordered]@{
        schema_version    = 1
        environment_label = $EnvironmentLabel
        created_at_utc    = $timestampUtc
        database_name     = $resolvedDbName
        postgresql_version = $pgServerVersion
        pg_dump_version   = $pgDumpVersion
        format            = 'PostgreSQL custom (-Fc)'
        backup_filename   = $fileInfo.Name
        size_bytes        = $fileInfo.Length
        sha256            = $hashResult.Hash.ToLowerInvariant()
        ssl_mode_used     = $sslMode
        contains_secrets  = $false
    }

    $manifestObj | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath $manifestPath -Encoding UTF8

    Write-Host "Backup completed and verified successfully:"
    Write-Host "  Backup File : $backupPath ($($fileInfo.Length) bytes)"
    Write-Host "  Manifest    : $manifestPath"
    Write-Host "  SHA-256     : $($manifestObj.sha256)"
}
catch {
    if ($dumpStarted -and (Test-Path -LiteralPath $backupPath)) {
        Write-Warning "Removing incomplete backup file '$backupPath' due to error."
        Remove-Item -LiteralPath $backupPath -Force -ErrorAction SilentlyContinue
    }
    throw
}
finally {
    foreach ($k in $prevEnv.Keys) {
        if ($null -eq $prevEnv[$k]) {
            Remove-Item -Path "Env:$k" -ErrorAction SilentlyContinue
        }
        else {
            Set-Item -Path "Env:$k" -Value $prevEnv[$k]
        }
    }
}
