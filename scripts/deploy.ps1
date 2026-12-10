<#
.SYNOPSIS
    Deploy the Kerala Blood Donation Community stack to ap-south-1 (docs/DEPLOYMENT.md).

.DESCRIPTION
    Runs the deployment steps in order and asks before every step that changes AWS:

      checks     local tests, API contract check, sam validate (no AWS calls)
      build      sam build (needs Python 3.13; found through uv if not on PATH)
      deploy     sam deploy (SAM shows the change set and asks again)
      origin     sets AllowedOrigin in parameters/<env>.toml to the WebsiteUrl output,
                 then builds and deploys again (only if it is still the placeholder)
      adminpw    scripts/set_admin_password.py: asks for the admin password at a
                 hidden prompt and stores only its hash (Change 001)
      seed       dev only: scripts/seed_data.py (dry run first)
      reference  scripts/load_reference.py (14 districts, 78 taluks, PIN codes) and
                 scripts/import_centres.py (181 KSACS centres), dry runs first
                 (Change 002; dev and prod)
      frontend   build_frontend.py, s3 sync (dry run first), CloudFront invalidation
      verify     smoke checks against the deployed stack (no data is changed)

    The region is always ap-south-1. Nothing is deleted except files removed
    from the website bucket by "s3 sync --delete" (shown in the dry run first).

.PARAMETER Env
    dev or prod.

.PARAMETER Steps
    Steps to run, in the order listed above. Default: all. adminpw and seed
    run only when their switches are given (or when named in -Steps).

.PARAMETER SetAdminPassword
    Run the adminpw step: set or change the administrator password.

.PARAMETER AdminUsername
    Administrator username for the adminpw step. Default: admin.

.PARAMETER Seed
    dev only. Seed sample reference data and test donors (dev PIN 2580).

.PARAMETER LoadReference
    Run the reference step: add all Kerala districts, taluks and PIN codes, then
    import the KSACS blood centres. Adds only what is missing; safe to repeat.

.PARAMETER PrivacyNoticeVersion
    Privacy notice version label for the frontend build. Default draft-1
    (refused for prod).

.PARAMETER DryRun
    Print the plan and exit. No AWS calls, no changes.

.PARAMETER Yes
    Do not ask before each step (SAM still shows its change set and asks).
    Not allowed for prod.

.EXAMPLE
    .\scripts\deploy.ps1 -Env dev -SetAdminPassword -Seed

.EXAMPLE
    .\scripts\deploy.ps1 -Env dev -Steps build,deploy,frontend,verify

.EXAMPLE
    .\scripts\deploy.ps1 -Env dev -Steps checks,build,deploy,reference,frontend,verify
    Change 002: deploy the code, then load all districts, taluks and KSACS centres.
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [ValidateSet("dev", "prod")]
    [string]$Env,

    [string[]]$Steps = @("all"),

    [switch]$SetAdminPassword,

    [string]$AdminUsername = "admin",

    [switch]$Seed,

    [switch]$LoadReference,

    [string]$PrivacyNoticeVersion = "draft-1",

    [switch]$DryRun,

    [switch]$Yes
)

Set-StrictMode -Version 3.0
$ErrorActionPreference = "Stop"

$Region = "ap-south-1"
$Stack = "kbdc-$Env"
$RepoRoot = Split-Path -Parent $PSScriptRoot
$InfraDir = Join-Path $RepoRoot "infrastructure"
$TomlRel = "parameters/$Env.toml"
$TomlPath = Join-Path $InfraDir $TomlRel
$Placeholder = "https://not-configured.invalid"
$Order = @("checks", "build", "deploy", "origin", "adminpw", "seed", "reference", "frontend", "verify")
$UsernamePattern = '^[a-z0-9][a-z0-9._-]{2,31}$'
$ExpectedAlarms = 20

# ----------------------------------------------------------------------------
# Helpers
# ----------------------------------------------------------------------------

function Write-Title([string]$Text) {
    Write-Host ""
    Write-Host "=== $Text ===" -ForegroundColor Cyan
}

function Write-Note([string]$Text) { Write-Host "    $Text" -ForegroundColor DarkGray }
function Write-Ok([string]$Text) { Write-Host "    OK   $Text" -ForegroundColor Green }
function Write-Bad([string]$Text) { Write-Host "    FAIL $Text" -ForegroundColor Red }

function Stop-Deploy([string]$Message) {
    Write-Host ""
    Write-Host "STOPPED: $Message" -ForegroundColor Red
    exit 1
}

function Confirm-Step([string]$Question) {
    if ($Yes) { return }
    $answer = Read-Host "$Question Type 'yes' to continue"
    if ($answer -ne "yes") { Stop-Deploy "Cancelled by the operator." }
}

function Invoke-Native {
    # Runs an external command and stops on a non-zero exit code.
    param([string]$Description, [scriptblock]$Command)
    Write-Note $Description
    & $Command
    if ($LASTEXITCODE -ne 0) { Stop-Deploy "$Description failed (exit code $LASTEXITCODE)." }
}

function Get-AwsText {
    # Runs an AWS CLI read command and returns its text output.
    # stderr goes to a temp file: in Windows PowerShell 5.1, redirected native
    # stderr becomes a terminating error when ErrorActionPreference is Stop.
    param([string[]]$Arguments)
    $errFile = [IO.Path]::GetTempFileName()
    $ErrorActionPreference = "Continue"
    try {
        $output = & aws @Arguments --region $Region 2>$errFile
        $code = $LASTEXITCODE
        $errText = (Get-Content $errFile -Raw -ErrorAction SilentlyContinue)
    } finally {
        Remove-Item $errFile -Force -ErrorAction SilentlyContinue
    }
    if ($code -ne 0) { Stop-Deploy "aws $($Arguments -join ' ') failed: $errText" }
    return ($output | Out-String).Trim()
}

function Get-StackOutputs {
    $json = Get-AwsText @("cloudformation", "describe-stacks", "--stack-name", $Stack, "--output", "json")
    $stackInfo = ($json | ConvertFrom-Json).Stacks[0]
    $outputs = @{}
    foreach ($o in $stackInfo.Outputs) { $outputs[$o.OutputKey] = $o.OutputValue }
    $outputs["_Status"] = $stackInfo.StackStatus
    return $outputs
}

function Get-TomlOverride([string]$Name) {
    $text = [IO.File]::ReadAllText($TomlPath)
    $m = [regex]::Match($text, $Name + '=\\"([^\\"]*)\\"')
    if ($m.Success) { return $m.Groups[1].Value }
    return $null
}

function Use-Python313 {
    # sam build needs a Python 3.13 interpreter on PATH (runtime python3.13).
    $ErrorActionPreference = "Continue"
    $version = ""
    try { $version = (& python --version 2>&1 | Out-String).Trim() } catch { $version = "" }
    if ($version -match '^Python 3\.13\.') { Write-Note "Using $version"; return }
    if (Get-Command uv -ErrorAction SilentlyContinue) {
        $exe = (& uv python find 3.13 2>$null | Out-String).Trim()
        if ($LASTEXITCODE -eq 0 -and $exe) {
            $env:PATH = (Split-Path $exe) + ";" + $env:PATH
            Write-Note "Using Python 3.13 from uv: $exe (this session only)"
            return
        }
    }
    Stop-Deploy "Python 3.13 not found. Install it with 'uv python install 3.13' (docs/DEPLOYMENT.md section 2.1)."
}

function Test-Boto3 {
    $ErrorActionPreference = "Continue"
    & python -c "import boto3" 2>$null
    if ($LASTEXITCODE -ne 0) { Stop-Deploy "boto3 is not installed for this Python. Run: pip install boto3" }
}

function Get-HttpResult {
    # Returns @{Status; Headers} without throwing on 4xx/5xx (PowerShell 5.1 and 7).
    param([string]$Uri, [hashtable]$Headers = @{})
    try {
        $r = Invoke-WebRequest -Uri $Uri -Headers $Headers -Method Get -UseBasicParsing -TimeoutSec 30
        return @{ Status = [int]$r.StatusCode; Headers = $r.Headers }
    } catch {
        $ex = $_.Exception
        if ($ex.PSObject.Properties["Response"] -and $null -ne $ex.Response) {
            return @{ Status = [int]$ex.Response.StatusCode; Headers = @{} }
        }
        return @{ Status = 0; Headers = @{} }
    }
}

function Get-HeaderValue($Headers, [string]$Name) {
    foreach ($key in @($Headers.Keys)) {
        if ($key -ieq $Name) { return (@($Headers[$key]) -join ",") }
    }
    return $null
}

# ----------------------------------------------------------------------------
# Input checks
# ----------------------------------------------------------------------------

if (-not (Test-Path $TomlPath)) { Stop-Deploy "Missing $TomlPath" }

# Accept "a,b" as one string too (powershell -File passes lists that way).
$Steps = @($Steps | ForEach-Object { $_ -split "," } | ForEach-Object { $_.Trim().ToLower() } | Where-Object { $_ })
foreach ($s in $Steps) {
    if (@("all") + $Order -notcontains $s) { Stop-Deploy "Unknown step '$s'. Use: all, $($Order -join ', ')." }
}
if ($Steps -contains "all") { $selected = $Order } else { $selected = $Order | Where-Object { $Steps -contains $_ } }
if (-not $SetAdminPassword) { $selected = $selected | Where-Object { $_ -ne "adminpw" -or ($Steps -contains "adminpw") } }
if (-not $Seed) { $selected = $selected | Where-Object { $_ -ne "seed" -or ($Steps -contains "seed") } }
if (-not $LoadReference) { $selected = $selected | Where-Object { $_ -ne "reference" -or ($Steps -contains "reference") } }
$selected = @($selected)

$AdminUsername = $AdminUsername.Trim().ToLower()
if ($selected -contains "adminpw" -and $AdminUsername -notmatch $UsernamePattern) {
    Stop-Deploy "-AdminUsername must be 3-32 characters: lower-case letters, digits, '.', '_' or '-'."
}

if ($Env -eq "prod") {
    if ($Yes) { Stop-Deploy "-Yes is not allowed for prod." }
    if ($selected -contains "seed") { Stop-Deploy "seed is dev only." }
    if ($PrivacyNoticeVersion -eq "draft-1" -and $selected -contains "frontend") {
        Stop-Deploy "Pass the approved -PrivacyNoticeVersion for prod (AD-013)."
    }
}

# ----------------------------------------------------------------------------
# Plan
# ----------------------------------------------------------------------------

Write-Title "Plan: $Stack in $Region"
Write-Note "Steps:            $($selected -join ', ')"
Write-Note "Parameter file:   infrastructure/$TomlRel"
Write-Note "AllowedOrigin:    $(Get-TomlOverride 'AllowedOrigin')"
if ($selected -contains "adminpw") { Write-Note "Admin username:   $AdminUsername (password typed at a hidden prompt)" }
if ($selected -contains "reference") { Write-Note "Reference:        14 districts, 78 taluks, PIN codes; 181 KSACS centres (add only)" }
if ($Env -eq "prod") {
    Write-Host "    WARNING: search is public and shows donor contacts. Complete the legal and privacy review (AD-013) before real donors." -ForegroundColor Yellow
}
if ($DryRun) {
    Write-Host ""
    Write-Host "Dry run: nothing was called or changed." -ForegroundColor Yellow
    exit 0
}

$needsAws = @($selected | Where-Object { $_ -ne "checks" }).Count -gt 0
if ($needsAws) {
    Write-Title "AWS account"
    $identity = Get-AwsText @("sts", "get-caller-identity", "--output", "json") | ConvertFrom-Json
    Write-Note "Account: $($identity.Account)"
    Write-Note "Caller:  $($identity.Arn)"
    if ($Env -eq "prod") {
        $answer = Read-Host "You are about to change PROD in account $($identity.Account). Type 'prod' to continue"
        if ($answer -ne "prod") { Stop-Deploy "Cancelled by the operator." }
    } else {
        Confirm-Step "Deploy to $Stack in account $($identity.Account)?"
    }
}

Push-Location $RepoRoot
try {

# ----------------------------------------------------------------------------
# Steps
# ----------------------------------------------------------------------------

function Invoke-Build {
    # Python 3.13 goes first on PATH only for sam build; the later steps
    # (adminpw, seed, frontend) use the normal python, where boto3 is installed.
    $savedPath = $env:PATH
    try {
        Use-Python313
        Push-Location $InfraDir
        try { Invoke-Native "sam build" { sam build --config-file $TomlRel } } finally { Pop-Location }
    } finally {
        $env:PATH = $savedPath
    }
}

function Invoke-Deploy {
    Push-Location $InfraDir
    try { Invoke-Native "sam deploy (review the change set)" { sam deploy --config-file $TomlRel } } finally { Pop-Location }
}

if ($selected -contains "checks") {
    Write-Title "Step: checks (local, no AWS calls)"
    Invoke-Native "Functional tests" { python -m unittest discover tests/functional }
    Invoke-Native "API contract check" { python scripts/check_api_contract.py }
    Push-Location $InfraDir
    try {
        Invoke-Native "sam validate dev" { sam validate --lint --config-file parameters/dev.toml }
        Invoke-Native "sam validate prod" { sam validate --lint --config-file parameters/prod.toml }
    } finally { Pop-Location }
}

if ($selected -contains "build") {
    Write-Title "Step: build"
    Invoke-Build
}

if ($selected -contains "deploy") {
    Write-Title "Step: deploy"
    Confirm-Step "Run sam deploy for ${Stack}?"
    Invoke-Deploy
}

if ($selected -contains "origin") {
    Write-Title "Step: origin (AllowedOrigin)"
    $outputs = Get-StackOutputs
    $site = $outputs["WebsiteUrl"]
    if (-not $site) { Stop-Deploy "Stack output WebsiteUrl not found. Has the first deploy finished?" }
    $current = Get-TomlOverride "AllowedOrigin"
    if ($current -eq $site) {
        Write-Ok "AllowedOrigin already set to $site"
    } else {
        Write-Note "Current: $current"
        Write-Note "New:     $site"
        Confirm-Step "Write the new AllowedOrigin into infrastructure/$TomlRel and deploy again?"
        $text = [IO.File]::ReadAllText($TomlPath)
        Copy-Item $TomlPath "$TomlPath.bak" -Force
        $updated = [regex]::Replace($text, 'AllowedOrigin=\\"[^\\"]*\\"', 'AllowedOrigin=\"' + $site + '\"')
        [IO.File]::WriteAllText($TomlPath, $updated, (New-Object Text.UTF8Encoding $false))
        Write-Ok "Updated $TomlRel (backup: $TomlRel.bak). Commit this change."
        Invoke-Build
        Invoke-Deploy
    }
}

if ($selected -contains "adminpw") {
    Write-Title "Step: adminpw (administrator password)"
    Test-Boto3
    Invoke-Native "Admin password plan (dry run)" { python scripts/set_admin_password.py --env $Env --username $AdminUsername --dry-run }
    Confirm-Step "Set the password for '$AdminUsername' in secret kbdc/$Env/admin-credentials?"
    Write-Note "Type the password twice at the hidden prompt. It is not shown or stored; only its hash is saved."
    Invoke-Native "Set admin password" { python scripts/set_admin_password.py --env $Env --username $AdminUsername }
    Write-Ok "Admin password set. It applies within 5 minutes (Lambda secret cache)."
}

if ($selected -contains "seed") {
    Write-Title "Step: seed (dev sample data)"
    if ($Env -ne "dev") { Stop-Deploy "seed is dev only." }
    Test-Boto3
    Invoke-Native "Seed plan (dry run)" { python scripts/seed_data.py --env dev --dry-run }
    Confirm-Step "Write this seed data to the dev tables?"
    Invoke-Native "Seed dev" { python scripts/seed_data.py --env dev }
}

if ($selected -contains "reference") {
    Write-Title "Step: reference (Kerala districts and taluks, KSACS centres)"
    Test-Boto3
    Invoke-Native "Reference plan (dry run)" { python scripts/load_reference.py --env $Env --dry-run }
    Confirm-Step "Add the missing districts, taluks and PIN codes to kbdc-$Env-reference?"
    Invoke-Native "Load reference data" { python scripts/load_reference.py --env $Env }
    Invoke-Native "Centre plan (dry run)" { python scripts/import_centres.py --env $Env --dry-run }
    Confirm-Step "Add the missing KSACS centres to kbdc-$Env-centres as verified?"
    Invoke-Native "Import centres" { python scripts/import_centres.py --env $Env }
    Write-Ok "Reference data and centres loaded. The public pages show them within a few minutes (caches)."
}

if ($selected -contains "frontend") {
    Write-Title "Step: frontend (build, upload, invalidate)"
    $outputs = Get-StackOutputs
    $bucket = $outputs["WebBucketName"]
    $distId = $outputs["WebDistributionId"]
    if (-not $bucket -or -not $distId) { Stop-Deploy "Stack outputs WebBucketName / WebDistributionId not found." }
    if ((Get-TomlOverride "AllowedOrigin") -eq $Placeholder) {
        Write-Host "    WARNING: AllowedOrigin is still the placeholder; the site cannot call the API until step 'origin' runs." -ForegroundColor Yellow
    }
    Invoke-Native "Build dist/$Env" { python scripts/build_frontend.py --env $Env --privacy-notice-version $PrivacyNoticeVersion }
    $distDir = Join-Path $RepoRoot "dist/$Env"
    if (-not (Test-Path (Join-Path $distDir "index.html"))) { Stop-Deploy "dist/$Env/index.html not found after the build." }
    Invoke-Native "Upload plan (dry run)" { aws s3 sync "$distDir" "s3://$bucket/" --delete --region $Region --dryrun }
    Confirm-Step "Upload these changes to s3://$bucket/ (files not in dist/$Env are deleted from the bucket)?"
    Invoke-Native "Upload" { aws s3 sync "$distDir" "s3://$bucket/" --delete --region $Region --only-show-errors --cache-control "no-cache" }
    $invId = Get-AwsText @("cloudfront", "create-invalidation", "--distribution-id", $distId, "--paths", "/*", "--query", "Invalidation.Id", "--output", "text")
    Write-Note "Invalidation $invId started; waiting for it to finish..."
    Invoke-Native "Wait for invalidation" { aws cloudfront wait invalidation-completed --distribution-id $distId --id $invId --region $Region }
    Write-Ok "Website updated."
}

if ($selected -contains "verify") {
    Write-Title "Step: verify (read-only)"
    $outputs = Get-StackOutputs
    $api = $outputs["ApiBaseUrl"]
    $site = $outputs["WebsiteUrl"]
    $bucket = $outputs["WebBucketName"]
    $failed = 0

    if ($outputs["_Status"] -match 'COMPLETE$' -and $outputs["_Status"] -notmatch 'ROLLBACK') { Write-Ok "Stack status $($outputs['_Status'])" }
    else { Write-Bad "Stack status $($outputs['_Status'])"; $failed++ }

    $r = Get-HttpResult "$api/reference/districts" @{ Origin = $site }
    if ($r.Status -eq 200) { Write-Ok "GET /reference/districts -> 200" } else { Write-Bad "GET /reference/districts -> $($r.Status)"; $failed++ }
    $acao = Get-HeaderValue $r.Headers "Access-Control-Allow-Origin"
    if ($acao -eq $site) { Write-Ok "CORS allows $site" } else { Write-Bad "CORS header is '$acao' (expected $site; run step 'origin')"; $failed++ }

    $r = Get-HttpResult "$api/donors/me"
    if ($r.Status -eq 401) { Write-Ok "GET /donors/me without a token -> 401" } else { Write-Bad "GET /donors/me without a token -> $($r.Status)"; $failed++ }

    $r = Get-HttpResult "$site/"
    if ($r.Status -eq 200) { Write-Ok "Website $site -> 200" } else { Write-Bad "Website $site -> $($r.Status)"; $failed++ }
    foreach ($h in @("Strict-Transport-Security", "Content-Security-Policy", "X-Content-Type-Options")) {
        if (Get-HeaderValue $r.Headers $h) { Write-Ok "Header $h present" } else { Write-Bad "Header $h missing"; $failed++ }
    }

    $r = Get-HttpResult "https://$bucket.s3.$Region.amazonaws.com/index.html"
    if ($r.Status -eq 403) { Write-Ok "Direct S3 access refused (403)" } else { Write-Bad "Direct S3 access returned $($r.Status)"; $failed++ }

    $alarms = Get-AwsText @("cloudwatch", "describe-alarms", "--alarm-name-prefix", "kbdc-$Env-", "--query", "MetricAlarms[].StateValue", "--output", "json") | ConvertFrom-Json
    $alarmCount = @($alarms).Count
    $inAlarm = @($alarms | Where-Object { $_ -eq "ALARM" }).Count
    if ($alarmCount -eq $ExpectedAlarms -and $inAlarm -eq 0) { Write-Ok "$ExpectedAlarms alarms, none in ALARM" }
    else { Write-Bad "$alarmCount alarms found, $inAlarm in ALARM (expected $ExpectedAlarms, none in ALARM)"; $failed++ }

    Write-Host ""
    if ($failed -gt 0) { Stop-Deploy "$failed check(s) failed. See docs/DEPLOYMENT.md section 10." }
    Write-Ok "All automatic checks passed. Do the manual checks in docs/DEPLOYMENT.md section 10 (registration, Edit my details, public search, admin sign-in)."
}

} finally {
    Pop-Location
}

Write-Host ""
Write-Host "Done: $($selected -join ', ') for $Stack." -ForegroundColor Green
