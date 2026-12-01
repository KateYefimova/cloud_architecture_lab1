terraform {
  required_version = ">= 1.10"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.0"
    }
  }

  # State lives in S3 (bucket from bootstrap/bootstrap.ps1), shared by CI and laptops.
  # Partial config: bucket/region come from backend.hcl locally or from
  # -backend-config in CI. use_lockfile = S3-native locking, no DynamoDB.
  backend "s3" {
    key          = "milestone2/app.tfstate"
    use_lockfile = true
    encrypt      = true
  }
}

provider "aws" {
  region = var.region

  default_tags {
    tags = {
      Project   = var.project
      Milestone = "2"
      ManagedBy = "terraform"
      Owner     = var.owner
    }
  }
}
