# Deployment mode: GCP, one e2 VM, Docker

One Spot e2 VM with no external IP. Cloud NAT gives egress and IAP is the only
way in. Secrets come from Secret Manager; Terraform creates each secret (no
value) and lets only the host's service account read it. On preemption the VM
stops, and a Cloud Scheduler job starts it again within 2 minutes of capacity
returning.

## Apply

```bash
gcloud storage buckets create gs://<bucket> --location=<region> --uniform-bucket-level-access
gcloud storage buckets update gs://<bucket> --versioning
cp backend.hcl.example backend.hcl            # fill in
terraform init -backend-config=backend.hcl
terraform plan -out tfplan
terraform apply tfplan
```

`secret_names` in `terraform.tfvars` lists the secrets to create; setup fills it
from the rendered agents. Add values with the commands
`tools/py setup/apply.py secrets` prints, then connect with the
`connect` output and watch `/var/log/agents-sync.log`.
