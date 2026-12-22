variable "project" {
  description = "GCP project id."
  type        = string
}

variable "region" {
  type    = string
  default = "asia-southeast1"
}

variable "zone" {
  type    = string
  default = "asia-southeast1-a"
}

variable "name" {
  description = "Host name and prefix for its network, router and service accounts."
  type        = string
  validation {
    # 20 at most: the autostart service account id "<name>-autostart" must fit in 30.
    condition     = can(regex("^[a-z][a-z0-9-]{2,19}$", var.name))
    error_message = "Use lowercase letters, digits and dashes, 3 to 20 characters, starting with a letter."
  }
}

variable "machine_type" {
  description = "e2-small (2 GB) fits one or two agents; e2-micro (1 GB) fits one light agent with swap."
  type        = string
  default     = "e2-small"
}

variable "use_spot" {
  description = "Spot VM. Preemption stops it (disk kept) and a scheduler starts it again every 2 minutes until capacity returns."
  type        = bool
  default     = true
}

variable "disk_gb" {
  type    = number
  default = 30
}

variable "repo_url" {
  description = "SSH URL of the agents repo, e.g. ssh://git@ssh.github.com:443/acme/acme-agents.git"
  type        = string
}

variable "repo_branch" {
  type    = string
  default = "main"
}

variable "secrets_prefix" {
  description = "Prefix of every agent secret name in Secret Manager. Must match deploy.secrets.prefix in project.yaml, e.g. agents-"
  type        = string
  default     = "agents-"
}

variable "secret_names" {
  description = "Secret Manager secrets to create (containers only; values are added with gcloud). The setup skill lists them from the rendered secrets."
  type        = list(string)
  default     = []
}
