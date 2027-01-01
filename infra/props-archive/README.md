# Nightly NBA props export

Copies settled NBA props dates from Supabase to S3 at 4:30 AM ET. Design and
costs: `apps/api/specs/props_archive_automation.md`.

## Set up

Needs Terraform, `uv` and the AWS CLI, signed in with `aws login`. Create two
files here. Git ignores both, because the repo is public.

`s3.tfbackend`, for Terraform's own state:

```hcl
bucket = "<bucket name>"
```

`private.auto.tfvars`:

```hcl
bucket      = "<bucket name>"
alert_email = "<address for failure emails>"
db_host     = "<Supabase session pooler host>"
db_user     = "props_archiver.<project ref>"
```

Then store the password for `props_archiver`, which Terraform never sees:

```bash
printf "Password: "; read -rs PW; aws ssm put-parameter --region us-east-2 \
  --name /props-archive/db-password --type SecureString --overwrite --value "$PW"; unset PW
```

## Deploy

```bash
./build.sh
terraform init -backend-config=s3.tfbackend
terraform plan -out=deploy.tfplan
terraform apply deploy.tfplan
```

Rerun `build.sh` after changing `handler.py`, `requirements.txt` or
`scripts/archive_player_props.py`. Terraform refuses to deploy an old build.

## Run it now

```bash
aws lambda invoke --function-name props-archive --cli-read-timeout 310 /dev/stdout
aws logs tail /aws/lambda/props-archive --since 1h
```

## Turn the schedule on or off

Set `schedule_enabled` in `private.auto.tfvars` and deploy. It also creates or
removes the "no success in 26 hours" alarm. Before turning it back on, run the
Lambda once by hand, or that alarm emails right away. Turn it off in the summer, once the last NBA rows
are trimmed, because an empty table fails the run.
