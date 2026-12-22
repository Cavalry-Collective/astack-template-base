output "connect" {
  value = "gcloud compute ssh ${var.name} --project=${var.project} --zone=${var.zone} --tunnel-through-iap"
}

output "host_service_account" {
  value = google_service_account.host.email
}

output "deploy_key_secret" {
  value = "${var.secrets_prefix}shared-repo-deploy-key"
}
