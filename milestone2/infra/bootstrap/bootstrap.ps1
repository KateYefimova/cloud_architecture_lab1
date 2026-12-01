<#
One-time setup: the S3 bucket that holds the Terraform state of milestone2/infra
(shared by CI and laptops). Safe to run again: an existing bucket is reused.

    $env:AWS_PROFILE = "academy"; $env:AWS_REGION = "us-east-1"
    .\bootstrap.ps1 -Owner kate-yefimova

Why a script and not Terraform: the AWS provider's aws_s3_bucket always reads
the bucket's Object Lock configuration (on create and on every refresh), and
in the AWS Academy sandbox the voclabs role has an explicit deny on
s3:GetBucketObjectLockConfiguration. Terraform cannot manage a bucket there at
all; the calls below only need Create/Put permissions. The S3 *backend* does
not make that call, so storing state in the bucket works.

Writes ..\backend.hcl so `terraform init -backend-config=backend.hcl` works.
#>
param(
    [Parameter(Mandatory = $true)] [string] $Owner,
    [string] $Region = "us-east-1"
)

$account = aws sts get-caller-identity --query Account --output text
if ($LASTEXITCODE -ne 0 -or -not $account) {
    throw "No valid AWS credentials. Run: `$env:AWS_PROFILE = 'academy' (see VERIFICATION.md)"
}
$bucket = "kv-m2-tfstate-$account"
Write-Host "Account $account, region $Region, bucket $bucket"

aws s3api head-bucket --bucket $bucket --region $Region 2>$null
if ($LASTEXITCODE -eq 0) {
    Write-Host "ok    bucket already exists, reusing it"
} else {
    if ($Region -eq "us-east-1") {
        aws s3api create-bucket --bucket $bucket --region $Region | Out-Null
    } else {
        aws s3api create-bucket --bucket $bucket --region $Region --create-bucket-configuration "LocationConstraint=$Region" | Out-Null
    }
    if ($LASTEXITCODE -ne 0) { throw "create-bucket failed (see the error above)" }
    Write-Host "ok    bucket created"
}

# Hardening. New buckets already block public access and encrypt with SSE-S3
# by default, so a denied call here is reported but not fatal.
function Set-BucketOption([string] $What, [scriptblock] $Command) {
    & $Command | Out-Null
    if ($LASTEXITCODE -eq 0) { Write-Host "ok    $What" } else { Write-Warning "$What failed (not fatal)" }
}
Set-BucketOption "versioning on (every state version is kept)" {
    aws s3api put-bucket-versioning --bucket $bucket --region $Region --versioning-configuration "Status=Enabled"
}
Set-BucketOption "default encryption SSE-S3" {
    aws s3api put-bucket-encryption --bucket $bucket --region $Region --server-side-encryption-configuration "Rules=[{ApplyServerSideEncryptionByDefault={SSEAlgorithm=AES256}}]"
}
Set-BucketOption "public access blocked" {
    aws s3api put-public-access-block --bucket $bucket --region $Region --public-access-block-configuration "BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true"
}
Set-BucketOption "tags Owner=$Owner, Project=kv-m2" {
    aws s3api put-bucket-tagging --bucket $bucket --region $Region --tagging "TagSet=[{Key=Owner,Value=$Owner},{Key=Project,Value=kv-m2},{Key=ManagedBy,Value=bootstrap.ps1}]"
}

$backend = Join-Path $PSScriptRoot "..\backend.hcl"
"bucket = `"$bucket`"`nregion = `"$Region`"`n" | Set-Content -Path $backend -Encoding ascii
Write-Host ""
Write-Host "Done. Wrote $((Resolve-Path $backend).Path)"
Write-Host "GitHub variable TF_STATE_BUCKET = $bucket"
