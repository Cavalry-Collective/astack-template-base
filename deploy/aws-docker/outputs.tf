output "instance_id" {
  value = aws_instance.host.id
}

output "connect" {
  description = "Open a shell on the host (needs the Session Manager plugin)."
  value       = "aws ssm start-session --region ${var.region} --target ${aws_instance.host.id}${var.aws_profile == null ? "" : " --profile ${var.aws_profile}"}"
}

output "secrets_prefix" {
  value = var.secrets_prefix
}

output "deploy_key_parameter" {
  description = "Put the repo's read-only deploy key (private half) here before the first boot finishes."
  value       = "${var.secrets_prefix}/shared/REPO_DEPLOY_KEY"
}
