# One small VM that runs every agent as a Docker container.
# No external IP: Cloud NAT gives egress and IAP is the only way in (SSH).
# The host service account can read only the secrets this file creates.

resource "google_compute_network" "this" {
  name                    = "${var.name}-net"
  auto_create_subnetworks = false
}

resource "google_compute_subnetwork" "this" {
  name                     = "${var.name}-subnet"
  ip_cidr_range            = "10.20.0.0/24"
  region                   = var.region
  network                  = google_compute_network.this.id
  private_ip_google_access = true
}

resource "google_compute_router" "this" {
  name    = "${var.name}-router"
  region  = var.region
  network = google_compute_network.this.id
}

resource "google_compute_router_nat" "this" {
  name                               = "${var.name}-nat"
  router                             = google_compute_router.this.name
  region                             = var.region
  nat_ip_allocate_option             = "AUTO_ONLY"
  source_subnetwork_ip_ranges_to_nat = "ALL_SUBNETWORKS_ALL_IP_RANGES"
}

resource "google_compute_firewall" "iap_ssh" {
  name          = "${var.name}-allow-iap-ssh"
  network       = google_compute_network.this.id
  direction     = "INGRESS"
  priority      = 800
  source_ranges = ["35.235.240.0/20"] # Google's IAP forwarding range
  target_tags   = [var.name]
  allow {
    protocol = "tcp"
    ports    = ["22"]
  }
}

resource "google_compute_firewall" "deny_all_ingress" {
  name          = "${var.name}-deny-all-ingress"
  network       = google_compute_network.this.id
  direction     = "INGRESS"
  priority      = 900
  source_ranges = ["0.0.0.0/0"]
  target_tags   = [var.name]
  deny {
    protocol = "all"
  }
}

resource "google_compute_firewall" "egress_web_only" {
  name               = "${var.name}-egress-web-only"
  network            = google_compute_network.this.id
  direction          = "EGRESS"
  priority           = 800
  destination_ranges = ["0.0.0.0/0"]
  target_tags        = [var.name]
  allow {
    protocol = "tcp"
    ports    = ["80", "443"]
  }
}

resource "google_compute_firewall" "egress_deny_rest" {
  name               = "${var.name}-egress-deny-rest"
  network            = google_compute_network.this.id
  direction          = "EGRESS"
  priority           = 900
  destination_ranges = ["0.0.0.0/0"]
  target_tags        = [var.name]
  deny {
    protocol = "all"
  }
}

# ── Identity and secrets ─────────────────────────────────────────────────────
resource "google_service_account" "host" {
  account_id   = "${var.name}-host"
  display_name = "Agent host ${var.name}"
}

resource "google_project_iam_member" "host_log" {
  project = var.project
  role    = "roles/logging.logWriter"
  member  = "serviceAccount:${google_service_account.host.email}"
}

resource "google_secret_manager_secret" "agent" {
  for_each  = toset(concat(var.secret_names, ["${var.secrets_prefix}shared-repo-deploy-key"]))
  secret_id = each.value
  replication {
    auto {}
  }
}

resource "google_secret_manager_secret_iam_member" "host_reads" {
  for_each  = google_secret_manager_secret.agent
  secret_id = each.value.id
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.host.email}"
}

# ── VM ───────────────────────────────────────────────────────────────────────
locals {
  host_dir = "${path.module}/../../runtime/host"
}

resource "google_compute_instance" "host" {
  name         = var.name
  machine_type = var.machine_type
  zone         = var.zone
  tags         = [var.name]

  boot_disk {
    initialize_params {
      image = "debian-cloud/debian-12"
      size  = var.disk_gb
      type  = "pd-balanced"
    }
  }

  network_interface {
    subnetwork = google_compute_subnetwork.this.id
  }

  shielded_instance_config {
    enable_secure_boot          = true
    enable_vtpm                 = true
    enable_integrity_monitoring = true
  }

  service_account {
    email  = google_service_account.host.email
    scopes = ["cloud-platform"] # IAM on the service account is the real limit
  }

  scheduling {
    provisioning_model          = var.use_spot ? "SPOT" : "STANDARD"
    preemptible                 = var.use_spot
    automatic_restart           = !var.use_spot
    on_host_maintenance         = var.use_spot ? "TERMINATE" : "MIGRATE"
    instance_termination_action = var.use_spot ? "STOP" : null
  }

  metadata = {
    enable-oslogin         = "TRUE"
    block-project-ssh-keys = "TRUE"
    startup-script = templatefile("${path.module}/startup.sh.tftpl", {
      install_sh    = filebase64("${local.host_dir}/install.sh")
      fetch_secret  = filebase64("${local.host_dir}/fetch-secret")
      repo_url      = var.repo_url
      repo_branch   = var.repo_branch
      project       = var.project
      deploy_key_id = startswith(var.repo_url, "https://") ? "" : "${var.secrets_prefix}shared-repo-deploy-key"
    })
  }

  allow_stopping_for_update = true

  lifecycle {
    ignore_changes = [boot_disk[0].initialize_params[0].image]
  }
}
