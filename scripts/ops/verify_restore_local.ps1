<#
.SYNOPSIS
    LOCAL ONLY: Restores a custom-format PostgreSQL backup (.dump) into an isolated local
    verification database on localhost/127.0.0.1 and validates migrations, tables, counts,
    aggregate payment totals, and foreign-key / uniqueness invariants.

.DESCRIPTION
    - Hard-restricted to localhost / 127.0.0.1 so it cannot target preview or production DBs.
    - Blocks reserved and active development/production database names.
    - Verifies SHA-256 against the accompanying .manifest.json before creating or restoring any DB.
    - Supports -SchemaBaseline ('auto', '1fd2d08', 'current') validated strictly from django_migrations.
    - Rejects unknown or partially migrated states without silently downgrading checks.
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [string]$BackupFile,

    [string]$ManifestFile = '',

    [string]$TargetDatabase = ("filmfest2027_restore_drill_" + (Get-Date).ToUniversalTime().ToString('yyyyMMdd_HHmmss')),

    [string]$TargetHost = 'localhost',

    [int]$TargetPort = 5432,

    [string]$TargetUser = 'filmfest_user',

    [string]$PasswordEnvVar = '',

    [ValidateSet('auto', '1fd2d08', 'current')]
    [string]$SchemaBaseline = 'auto',

    [string]$PgBinDir = 'C:\Program Files\PostgreSQL\18\bin',

    [switch]$DropAfterVerify
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

if ($TargetHost -notin @('localhost', '127.0.0.1')) {
    throw "SAFETY BLOCK: TargetHost '$TargetHost' is forbidden. Local restore verification only allows 'localhost' or '127.0.0.1'."
}

$forbiddenDbNames = @(
    'postgres',
    'template0',
    'template1',
    'filmfest2027_dev',
    'rec_film_fest_2027',
    'filmfest2027_prod',
    'filmfest2027_production'
)
if ($TargetDatabase.ToLowerInvariant() -in $forbiddenDbNames) {
    throw "SAFETY BLOCK: Refusing to restore into reserved database name '$TargetDatabase'."
}

if (-not (Test-Path -LiteralPath $BackupFile)) {
    throw "Backup file not found: '$BackupFile'"
}

$backupInfo = Get-Item -LiteralPath $BackupFile
if ($backupInfo.Length -le 0) {
    throw "Backup file is empty (0 bytes): '$BackupFile'"
}

if ([string]::IsNullOrWhiteSpace($ManifestFile)) {
    $autoManifest = "${BackupFile}.manifest.json"
    if (Test-Path -LiteralPath $autoManifest) {
        $ManifestFile = $autoManifest
    }
}

if (-not [string]::IsNullOrWhiteSpace($ManifestFile)) {
    if (-not (Test-Path -LiteralPath $ManifestFile)) {
        throw "Specified manifest file not found: '$ManifestFile'"
    }
    $manifest = Get-Content -LiteralPath $ManifestFile -Raw | ConvertFrom-Json
    $actualHash = (Get-FileHash -LiteralPath $BackupFile -Algorithm SHA256).Hash.ToLowerInvariant()
    if ([string]::IsNullOrWhiteSpace($manifest.sha256) -or ($actualHash -ne $manifest.sha256.ToLowerInvariant())) {
        throw "CHECKSUM MISMATCH: Manifest SHA-256 '$($manifest.sha256)' does not match file SHA-256 '$actualHash'. Aborting restore."
    }
    Write-Host "[OK] SHA-256 checksum verified against manifest ($actualHash)."
}
else {
    Write-Warning 'No manifest file provided/found; proceeding using file size verification only.'
}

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
    throw "Required PostgreSQL client binary '$ToolName' not found."
}

function ConvertFrom-SecureStringToPlain {
    param([System.Security.SecureString]$SecureValue)
    $bstr = [System.Runtime.InteropServices.Marshal]::SecureStringToBSTR($SecureValue)
    try {
        return [System.Runtime.InteropServices.Marshal]::PtrToStringAuto($bstr)
    }
    finally {
        [System.Runtime.InteropServices.Marshal]::ZeroFreeBSTR($bstr)
    }
}

function Compare-MigrationSets {
    param(
        [string[]]$ActualMigrations,
        [string[]]$ExpectedMigrations
    )
    $missing = @($ExpectedMigrations | Where-Object { $_ -notin $ActualMigrations })
    $unexpected = @($ActualMigrations | Where-Object { $_ -notin $ExpectedMigrations })
    return [pscustomobject]@{
        IsExactMatch = ($missing.Count -eq 0 -and $unexpected.Count -eq 0)
        Missing      = $missing
        Unexpected   = $unexpected
    }
}

$migrations1fd2d08 = @(
    'accounts:0001_initial',
    'accounts:0002_otpchallenge',
    'accounts:0003_passwordresettoken',
    'audit:0001_initial',
    'bookings:0001_initial',
    'bookings:0002_alter_bookingmember_year_of_study',
    'events:0001_initial',
    'events:0002_event_assigned_coordinators_event_content_sections',
    'notifications:0001_initial',
    'payments:0001_initial',
    'tickets:0001_initial'
)

$migrationsCurrent = @(
    $migrations1fd2d08 + @(
        'bookings:0003_remove_booking_bookings_bo_event_i_f8e449_idx_and_more',
        'bookings:0004_remove_booking_unique_active_booking_per_leader_event_and_more',
        'bookings:0005_booking_reservation_generation',
        'events:0003_event_capacity_unit_alter_event_capacity',
        'events:0004_create_cache_table',
        'notifications:0002_remove_emailoutbox_notificatio_status_0a7eca_idx_and_more',
        'payments:0002_paymentorderattempt',
        'payments:0003_alter_payment_status_and_more',
        'payments:0004_payment_reservation_generation_and_more',
        'payments:0005_paymentorderattempt_last_error_classification_and_more',
        'payments:0006_reconciliationrun',
        'payments:0007_opsalertstate',
        'payments:0008_opsalertstate_delivered_recipient_hashes_and_more'
    )
)

$pgRestorePath = Resolve-PgTool -ToolName 'pg_restore.exe' -PreferredDir $PgBinDir
$psqlPath = Resolve-PgTool -ToolName 'psql.exe' -PreferredDir $PgBinDir

$localPass = ''
if (-not [string]::IsNullOrWhiteSpace($PasswordEnvVar)) {
    $envItem = Get-Item -Path "Env:$PasswordEnvVar" -ErrorAction SilentlyContinue
    if ($null -eq $envItem -or [string]::IsNullOrWhiteSpace($envItem.Value)) {
        throw "Password environment variable '$PasswordEnvVar' is empty or undefined."
    }
    $localPass = $envItem.Value
}
else {
    $secPass = Read-Host -Prompt "Enter LOCAL PostgreSQL password for '$TargetUser' on ${TargetHost}:${TargetPort}" -AsSecureString
    $localPass = ConvertFrom-SecureStringToPlain -SecureValue $secPass
}

$prevPassword = $env:PGPASSWORD
$createdDb = $false
$failures = New-Object System.Collections.Generic.List[string]

try {
    $env:PGPASSWORD = $localPass
    $localPass = $null

    Write-Host "Creating isolated verification database '$TargetDatabase' on ${TargetHost}:${TargetPort}..."
    & $psqlPath -X -v ON_ERROR_STOP=1 -h $TargetHost -p $TargetPort -U $TargetUser -d postgres -c "CREATE DATABASE `"$TargetDatabase`" OWNER `"$TargetUser`";"
    if ($LASTEXITCODE -ne 0) {
        throw "Failed to create isolated verification database '$TargetDatabase'."
    }
    $createdDb = $true

    Write-Host "Restoring '$BackupFile' with --exit-on-error..."
    & $pgRestorePath --no-owner --no-acl --exit-on-error -h $TargetHost -p $TargetPort -U $TargetUser -d $TargetDatabase $BackupFile
    if ($LASTEXITCODE -ne 0) {
        throw "pg_restore failed with exit code $LASTEXITCODE."
    }
    Write-Host "[OK] pg_restore exited with code 0."

    $tableCheckSql = "SELECT table_name FROM information_schema.tables WHERE table_schema = 'public';"
    $existingTables = @((& $psqlPath -X -A -t -h $TargetHost -p $TargetPort -U $TargetUser -d $TargetDatabase -c $tableCheckSql) | ForEach-Object { $_.Trim() } | Where-Object { $_ })
    if ('django_migrations' -notin $existingTables) {
        throw "SCHEMA VERIFICATION FAILED: Required table 'django_migrations' is missing from restored database."
    }

    Write-Host ""
    Write-Host "=== 1. SCHEMA BASELINE DETECTION (django_migrations) ==="
    $actualMigsSql = @"
SELECT app || ':' || name
FROM django_migrations
WHERE app IN ('accounts', 'audit', 'bookings', 'events', 'notifications', 'payments', 'tickets')
ORDER BY app, name;
"@
    $actualMigrations = @((& $psqlPath -X -A -t -v ON_ERROR_STOP=1 -h $TargetHost -p $TargetPort -U $TargetUser -d $TargetDatabase -c $actualMigsSql) | ForEach-Object { $_.Trim() } | Where-Object { $_ })
    if ($LASTEXITCODE -ne 0) {
        throw "Failed querying django_migrations in restored database."
    }

    $matchOld = Compare-MigrationSets -ActualMigrations $actualMigrations -ExpectedMigrations $migrations1fd2d08
    $matchCurrent = Compare-MigrationSets -ActualMigrations $actualMigrations -ExpectedMigrations $migrationsCurrent

    $resolvedBaseline = ''
    if ($SchemaBaseline -eq 'auto') {
        if ($matchCurrent.IsExactMatch) {
            $resolvedBaseline = 'current'
        }
        elseif ($matchOld.IsExactMatch) {
            $resolvedBaseline = '1fd2d08'
        }
        else {
            throw (
                "SCHEMA VERIFICATION FAILED: Restored database does not match '1fd2d08' or 'current' baselines.`n" +
                "  vs 1fd2d08  -> Missing: [$($matchOld.Missing -join ', ')] | Unexpected: [$($matchOld.Unexpected -join ', ')]`n" +
                "  vs current  -> Missing: [$($matchCurrent.Missing -join ', ')] | Unexpected: [$($matchCurrent.Unexpected -join ', ')]"
            )
        }
    }
    elseif ($SchemaBaseline -eq '1fd2d08') {
        if (-not $matchOld.IsExactMatch) {
            throw (
                "SCHEMA VERIFICATION FAILED: Restored database does not match explicit -SchemaBaseline '1fd2d08'.`n" +
                "  Missing: [$($matchOld.Missing -join ', ')] | Unexpected: [$($matchOld.Unexpected -join ', ')]"
            )
        }
        $resolvedBaseline = '1fd2d08'
    }
    elseif ($SchemaBaseline -eq 'current') {
        if (-not $matchCurrent.IsExactMatch) {
            throw (
                "SCHEMA VERIFICATION FAILED: Restored database does not match explicit -SchemaBaseline 'current'.`n" +
                "  Missing: [$($matchCurrent.Missing -join ', ')] | Unexpected: [$($matchCurrent.Unexpected -join ', ')]"
            )
        }
        $resolvedBaseline = 'current'
    }

    Write-Host "  [PASS] Verified exact schema baseline: '$resolvedBaseline' (-SchemaBaseline '$SchemaBaseline')."

    Write-Host ""
    Write-Host "=== 2. REQUIRED TABLE EXISTENCE ($resolvedBaseline) ==="
    $baseTables = @(
        'django_migrations',
        'accounts_user',
        'events_event',
        'bookings_booking',
        'bookings_bookingmember',
        'payments_payment',
        'payments_webhookevent',
        'tickets_ticket',
        'tickets_checkinlog',
        'notifications_emailoutbox',
        'audit_auditlog'
    )
    $currentOnlyTables = @(
        'payments_paymentorderattempt',
        'payments_financialevent',
        'payments_reconciliationrun',
        'payments_opsalertstate',
        'django_cache'
    )
    $requiredTables = if ($resolvedBaseline -eq 'current') { $baseTables + $currentOnlyTables } else { $baseTables }
    foreach ($tbl in $requiredTables) {
        if ($tbl -in $existingTables) {
            Write-Host "  [PASS] table '$tbl' exists"
        }
        else {
            Write-Host "  [FAIL] table '$tbl' MISSING"
            $failures.Add("Missing table: $tbl")
        }
    }

    Write-Host ""
    Write-Host "=== 3. LATEST MIGRATION HISTORY PER APP ==="
    $migSql = @"
SELECT app, MAX(name) AS latest_migration, COUNT(*) AS applied_count
FROM django_migrations
WHERE app IN ('accounts', 'events', 'bookings', 'payments', 'tickets', 'notifications', 'audit')
GROUP BY app
ORDER BY app;
"@
    & $psqlPath -X -v ON_ERROR_STOP=1 -h $TargetHost -p $TargetPort -U $TargetUser -d $TargetDatabase -c $migSql

    Write-Host "=== 4. RECORD COUNTS (COMPARE 1:1 AGAINST SOURCE DB COUNTS) ==="
    if ($resolvedBaseline -eq 'current') {
        $countsSql = @"
SELECT 'events_event' AS table_name, COUNT(*) AS row_count FROM events_event
UNION ALL SELECT 'bookings_booking', COUNT(*) FROM bookings_booking
UNION ALL SELECT 'bookings_bookingmember', COUNT(*) FROM bookings_bookingmember
UNION ALL SELECT 'payments_payment', COUNT(*) FROM payments_payment
UNION ALL SELECT 'payments_paymentorderattempt', COUNT(*) FROM payments_paymentorderattempt
UNION ALL SELECT 'payments_financialevent', COUNT(*) FROM payments_financialevent
UNION ALL SELECT 'payments_webhookevent', COUNT(*) FROM payments_webhookevent
UNION ALL SELECT 'payments_reconciliationrun', COUNT(*) FROM payments_reconciliationrun
UNION ALL SELECT 'payments_opsalertstate', COUNT(*) FROM payments_opsalertstate
UNION ALL SELECT 'tickets_ticket', COUNT(*) FROM tickets_ticket
UNION ALL SELECT 'tickets_checkinlog', COUNT(*) FROM tickets_checkinlog
UNION ALL SELECT 'notifications_emailoutbox', COUNT(*) FROM notifications_emailoutbox
UNION ALL SELECT 'audit_auditlog', COUNT(*) FROM audit_auditlog;
"@
    }
    else {
        $countsSql = @"
SELECT 'events_event' AS table_name, COUNT(*) AS row_count FROM events_event
UNION ALL SELECT 'bookings_booking', COUNT(*) FROM bookings_booking
UNION ALL SELECT 'bookings_bookingmember', COUNT(*) FROM bookings_bookingmember
UNION ALL SELECT 'payments_payment', COUNT(*) FROM payments_payment
UNION ALL SELECT 'payments_webhookevent', COUNT(*) FROM payments_webhookevent
UNION ALL SELECT 'tickets_ticket', COUNT(*) FROM tickets_ticket
UNION ALL SELECT 'tickets_checkinlog', COUNT(*) FROM tickets_checkinlog
UNION ALL SELECT 'notifications_emailoutbox', COUNT(*) FROM notifications_emailoutbox
UNION ALL SELECT 'audit_auditlog', COUNT(*) FROM audit_auditlog;
"@
    }
    & $psqlPath -X -v ON_ERROR_STOP=1 -h $TargetHost -p $TargetPort -U $TargetUser -d $TargetDatabase -c $countsSql

    Write-Host "=== 5. AGGREGATE PAYMENT AMOUNTS & STATUS DISTRIBUTIONS ==="
    if ($resolvedBaseline -eq 'current') {
        $aggSql = @"
SELECT 'booking' AS entity, status, COUNT(*) AS count, COALESCE(SUM(amount_paise), 0) AS total_paise
FROM bookings_booking GROUP BY status
UNION ALL
SELECT 'payment', status, COUNT(*), COALESCE(SUM(amount_paise), 0)
FROM payments_payment GROUP BY status
UNION ALL
SELECT 'order_attempt', status, COUNT(*), 0
FROM payments_paymentorderattempt GROUP BY status
UNION ALL
SELECT 'financial_event', resolution_status, COUNT(*), COALESCE(SUM(amount_paise), 0)
FROM payments_financialevent GROUP BY resolution_status
UNION ALL
SELECT 'email_outbox', status, COUNT(*), 0
FROM notifications_emailoutbox GROUP BY status
ORDER BY entity, status;
"@
    }
    else {
        $aggSql = @"
SELECT 'booking' AS entity, status, COUNT(*) AS count, COALESCE(SUM(amount_paise), 0) AS total_paise
FROM bookings_booking GROUP BY status
UNION ALL
SELECT 'payment', status, COUNT(*), COALESCE(SUM(amount_paise), 0)
FROM payments_payment GROUP BY status
UNION ALL
SELECT 'email_outbox', status, COUNT(*), 0
FROM notifications_emailoutbox GROUP BY status
ORDER BY entity, status;
"@
    }
    & $psqlPath -X -v ON_ERROR_STOP=1 -h $TargetHost -p $TargetPort -U $TargetUser -d $TargetDatabase -c $aggSql

    Write-Host "=== 6. REFERENTIAL & FINANCIAL INVARIANT CHECKS (MUST ALL BE 0) ==="
    $invariantSql = @"
SELECT 'orphan_bookings_missing_event' AS check_name, COUNT(*) AS anomaly_count
FROM bookings_booking b LEFT JOIN events_event e ON b.event_id = e.id WHERE e.id IS NULL
UNION ALL
SELECT 'orphan_bookings_missing_leader', COUNT(*)
FROM bookings_booking b LEFT JOIN accounts_user u ON b.leader_id = u.id WHERE u.id IS NULL
UNION ALL
SELECT 'orphan_members_missing_booking', COUNT(*)
FROM bookings_bookingmember m LEFT JOIN bookings_booking b ON m.booking_id = b.id WHERE b.id IS NULL
UNION ALL
SELECT 'orphan_payments_missing_booking', COUNT(*)
FROM payments_payment p LEFT JOIN bookings_booking b ON p.booking_id = b.id WHERE b.id IS NULL
UNION ALL
SELECT 'orphan_tickets_missing_booking', COUNT(*)
FROM tickets_ticket t LEFT JOIN bookings_booking b ON t.booking_id = b.id WHERE b.id IS NULL
UNION ALL
SELECT 'duplicate_captured_payment_per_booking', COUNT(*) FROM (
    SELECT booking_id FROM payments_payment WHERE status = 'CAPTURED' GROUP BY booking_id HAVING COUNT(*) > 1
) dup_cap
UNION ALL
SELECT 'duplicate_active_booking_per_leader_event', COUNT(*) FROM (
    SELECT event_id, leader_id FROM bookings_booking
    WHERE status IN ('PENDING_PAYMENT', 'PAYMENT_UNCERTAIN', 'CONFIRMED')
    GROUP BY event_id, leader_id HAVING COUNT(*) > 1
) dup_act
UNION ALL
SELECT 'duplicate_ticket_per_booking', COUNT(*) FROM (
    SELECT booking_id FROM tickets_ticket GROUP BY booking_id HAVING COUNT(*) > 1
) dup_tkt;
"@
    $invOutput = & $psqlPath -X -A -t -F '|' -v ON_ERROR_STOP=1 -h $TargetHost -p $TargetPort -U $TargetUser -d $TargetDatabase -c $invariantSql
    foreach ($line in $invOutput) {
        if ([string]::IsNullOrWhiteSpace($line)) { continue }
        $parts = $line.Trim() -split '\|', 2
        $chk = $parts[0]
        $cnt = [int64]$parts[1]
        if ($cnt -eq 0) {
            Write-Host "  [PASS] $chk = 0"
        }
        else {
            Write-Host "  [FAIL] $chk = $cnt"
            $failures.Add("Invariant failure: $chk returned $cnt")
        }
    }

    Write-Host ""
    Write-Host "=== 7. POSTGRESQL FOREIGN KEY & UNIQUE CONSTRAINTS COUNT ==="
    $constraintSql = @"
SELECT contype, COUNT(*) AS constraint_count
FROM pg_constraint c
JOIN pg_namespace n ON n.oid = c.connamespace
WHERE n.nspname = 'public' AND contype IN ('p', 'f', 'u')
GROUP BY contype
ORDER BY contype;
"@
    & $psqlPath -X -v ON_ERROR_STOP=1 -h $TargetHost -p $TargetPort -U $TargetUser -d $TargetDatabase -c $constraintSql

    if ($failures.Count -gt 0) {
        Write-Error ("Restore verification FAILED:`n - " + ($failures -join "`n - "))
    }

    Write-Host "[OVERALL PASS] Isolated restore ($resolvedBaseline schema) completed and all structural/financial invariants passed on '$TargetDatabase'."
    Write-Host "Reminder: Compare the row counts and aggregate paise totals above 1:1 with read-only counts from the source database."
}
finally {
    if ($DropAfterVerify -and $createdDb) {
        Write-Host "Dropping temporary verification database '$TargetDatabase' (-DropAfterVerify specified)..."
        & $psqlPath -X -h $TargetHost -p $TargetPort -U $TargetUser -d postgres -c "DROP DATABASE IF EXISTS `"$TargetDatabase`";" | Out-Null
    }
    elseif ($createdDb) {
        Write-Host "Verification database retained for manual comparison: '$TargetDatabase'"
        Write-Host ('To remove later: psql -h {0} -p {1} -U {2} -d postgres -c "DROP DATABASE \"{3}\";"' -f $TargetHost, $TargetPort, $TargetUser, $TargetDatabase)
    }

    if ($null -eq $prevPassword) {
        Remove-Item -Path 'Env:PGPASSWORD' -ErrorAction SilentlyContinue
    }
    else {
        $env:PGPASSWORD = $prevPassword
    }
}
