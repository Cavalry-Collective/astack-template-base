# Deployment mode: AWS, one Graviton VM, Docker

One Spot `t4g` instance in its own VPC. No inbound ports; you reach it with SSM
Session Manager. Secrets come from SSM Parameter Store under `secrets_prefix`.
On a Spot interruption the instance stops, keeps its disk, and starts again when
capacity returns. Tasks that fall due while it is stopped are skipped.

## Before you start

- An AWS profile with rights to create a VPC, an EC2 instance, IAM roles, DLM and
  Budgets.
- The [Session Manager plugin](https://docs.aws.amazon.com/systems-manager/latest/userguide/session-manager-working-with-install-plugin.html).
- The agents repo on GitHub, with a read-only deploy key (the setup skill shows how).
- For the budget's tag filter: activate the `project` cost allocation tag in
  Billing once.

## Apply

```bash
./bootstrap-state <bucket> <region> [profile]
cp backend.hcl.example backend.hcl            # fill in
terraform init -backend-config=backend.hcl
terraform plan -out tfplan
terraform apply tfplan
```

Put `REPO_DEPLOY_KEY` and every agent secret into Parameter Store
(`tools/py setup/apply.py secrets` prints the commands), then connect with the
`connect` output and watch `/var/log/agents-sync.log`.

## Replace the host

Terraform ignores AMI and bootstrap changes so that a plan never replaces the
host by surprise. To move to a new AMI: stop the agents, snapshot the disk, then
`terraform apply -replace=aws_instance.host`. Agent data, sign-ins and memory are
on the old disk; restore them from the snapshot into `/opt/agents/data`.
