# Creates .env from .env.example and fills every LOCAL secret (JWT, internal token, DB/broker/admin passwords)
# with a random value. Azure values (endpoint, key, deployments, connection string) must still be pasted in by you.
#
#   powershell -ExecutionPolicy Bypass -File scripts\new-env.ps1
param([switch]$Force)

$root = Split-Path -Parent $PSScriptRoot
$example = Join-Path $root ".env.example"
$target = Join-Path $root ".env"
if ((Test-Path $target) -and -not $Force) {
    Write-Host ".env already exists - use -Force to overwrite it." -ForegroundColor Yellow
    exit 1
}

function New-Secret([int]$len = 40) {
    $chars = (48..57) + (65..90) + (97..122)
    -join (1..$len | ForEach-Object { [char]($chars | Get-Random) })
}

$localSecrets = @("JWT_SECRET", "INTERNAL_SERVICE_TOKEN", "ADMIN_PASSWORD", "RABBITMQ_PASSWORD",
                  "AUTH_DB_PASSWORD", "CUSTOMER_DB_PASSWORD", "ACCOUNT_DB_PASSWORD",
                  "TRANSACTION_DB_PASSWORD", "NOTIFICATION_DB_PASSWORD")

$lines = Get-Content $example | ForEach-Object {
    $line = $_
    foreach ($key in $localSecrets) {
        if ($line -match "^$key=") {
            $len = 40
            if ($key -eq "ADMIN_PASSWORD") { $len = 16 }
            $line = "$key=" + (New-Secret $len)
        }
    }
    $line
}
# UTF-8 without BOM so docker compose parses the first line correctly
[System.IO.File]::WriteAllLines($target, $lines, (New-Object System.Text.UTF8Encoding($false)))

$admin = ($lines | Where-Object { $_ -match "^ADMIN_PASSWORD=" }) -replace "ADMIN_PASSWORD=", ""
Write-Host "Created $target" -ForegroundColor Green
Write-Host "ADMIN login: admin@aurorabank.local / $admin   (also stored in .env)"
Write-Host "NEXT: open .env and paste your Azure OpenAI endpoint/key/deployment names and the Blob connection string." -ForegroundColor Cyan
