terraform {
  required_version = ">= 1.10"
  required_providers {
    google = {
      source  = "hashicorp/google"
      version = "~> 8.12"
    }
  }
  # State lives in GCS. Supply bucket and prefix with
  # `terraform init -backend-config=backend.hcl` (see backend.hcl.example).
  backend "gcs" {}
}

provider "google" {
  project = var.project
  region  = var.region
}
