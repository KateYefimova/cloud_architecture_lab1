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
