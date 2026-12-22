# Spot only: preemption stops the VM, and nothing starts it again by itself.
# A Cloud Scheduler job runs a Workflow every 2 minutes that starts it when stopped.

locals {
  autostart = var.use_spot ? 1 : 0
}

resource "google_service_account" "autostart" {
  count        = local.autostart
  account_id   = "${var.name}-autostart"
  display_name = "Agent host autostart (${var.name})"
  project      = var.project
}

# Least privilege: a custom role with ONLY get + start (instanceAdmin.v1 would also
# allow setMetadata → rewriting the startup-script → root code-exec on next boot).
resource "google_project_iam_custom_role" "autostart" {
  count       = local.autostart
  role_id     = "agentsAutostart_${replace(var.name, "-", "_")}"
  title       = "Agent host autostart (${var.name})"
  description = "Get and start the agent host VM — used only by the autostart workflow."
  project     = var.project
  permissions = [
    "compute.instances.get",
    "compute.instances.start",
  ]
}

# Bound on THIS instance only.
resource "google_compute_instance_iam_member" "autostart_start" {
  count         = local.autostart
  project       = var.project
  zone          = var.zone
  instance_name = google_compute_instance.host.name
  role          = google_project_iam_custom_role.autostart[0].id
  member        = "serviceAccount:${google_service_account.autostart[0].email}"
}

# Scheduler invokes the workflow execution as this SA.
resource "google_project_iam_member" "autostart_invoker" {
  count   = local.autostart
  project = var.project
  role    = "roles/workflows.invoker"
  member  = "serviceAccount:${google_service_account.autostart[0].email}"
}

resource "google_workflows_workflow" "autostart" {
  count           = local.autostart
  name            = "${var.name}-autostart"
  region          = var.region
  project         = var.project
  service_account = google_service_account.autostart[0].id
  # $${...} escapes Terraform interpolation → literal Workflows expressions.
  source_contents = <<-EOT
    main:
      steps:
        - get:
            call: googleapis.compute.v1.instances.get
            args:
              project: ${var.project}
              zone: ${var.zone}
              instance: ${google_compute_instance.host.name}
            result: inst
        - maybeStart:
            switch:
              - condition: $${inst.status != "RUNNING" and inst.status != "STAGING" and inst.status != "PROVISIONING"}
                steps:
                  - start:
                      call: googleapis.compute.v1.instances.start
                      args:
                        project: ${var.project}
                        zone: ${var.zone}
                        instance: ${google_compute_instance.host.name}
        - done:
            return: $${inst.status}
  EOT
}

resource "google_cloud_scheduler_job" "autostart" {
  count     = local.autostart
  name      = "${var.name}-autostart"
  region    = var.region
  project   = var.project
  schedule  = "*/2 * * * *"
  time_zone = "Etc/UTC"

  http_target {
    http_method = "POST"
    uri         = "https://workflowexecutions.googleapis.com/v1/${google_workflows_workflow.autostart[0].id}/executions"
    oauth_token {
      service_account_email = google_service_account.autostart[0].email
    }
  }
}
