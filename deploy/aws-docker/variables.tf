variable "name" {
  description = "Short name for the host and every resource it owns, e.g. acme-agents."
  type        = string
  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{2,30}$", var.name))
    error_message = "Use lowercase letters, digits and dashes, 3 to 31 characters."
  }
}

variable "region" {
  description = "AWS region for the host."
  type        = string
}

variable "aws_profile" {
  description = "AWS CLI profile Terraform uses. Null uses the default credential chain."
  type        = string
  default     = null
}

variable "instance_type" {
  description = "Graviton (arm64) instance type. t4g.small (2 GiB) fits one or two agents; t4g.micro (1 GiB) fits one light agent with swap."
  type        = string
  default     = "t4g.small"
}

variable "use_spot" {
  description = "Run as a persistent Spot instance that stops (never terminates) on interruption and starts again when capacity returns. Disk and agent state survive."
  type        = bool
  default     = true
}

variable "disk_gb" {
  description = "Root volume size. Holds Docker images, agent data and code checkouts."
  type        = number
  default     = 30
}

variable "repo_url" {
  description = "SSH URL of the agents repo. Use ssh.github.com:443 so egress stays HTTPS-only, e.g. ssh://git@ssh.github.com:443/acme/acme-agents.git"
  type        = string
}

variable "repo_branch" {
  description = "Branch the host deploys."
  type        = string
  default     = "main"
}

variable "secrets_prefix" {
  description = "SSM Parameter Store path every agent secret lives under. Must match deploy.secrets.prefix in project.yaml."
  type        = string
  validation {
    condition     = can(regex("^/[A-Za-z0-9_./-]+[^/]$", var.secrets_prefix))
    error_message = "Use an absolute path with no trailing slash, e.g. /acme-agents."
  }
}

variable "vpc_cidr" {
  description = "CIDR of the host's own small VPC."
  type        = string
  default     = "10.20.0.0/24"
}

variable "monthly_budget_usd" {
  description = "Monthly AWS budget for this host's resources. 0 disables the budget."
  type        = number
  default     = 20
}

variable "budget_email" {
  description = "Email notified at 80% and 100% of the budget. Empty disables the budget."
  type        = string
  default     = ""
}

variable "snapshot_retain_days" {
  description = "Daily snapshots of the host disk to keep. 0 disables snapshots."
  type        = number
  default     = 7
}
