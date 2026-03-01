# Feature 08 — AWS Deployment (Terraform)

**Owner**: @Claude
**Status**: SPEC-DRAFT-3

## 1) Goal

Deploy ODA to AWS so it runs on a schedule, uploads run artifacts to S3, and sends email via SES — all secrets managed by AWS Secrets Manager. Target-state infrastructure is defined in Terraform under `infra/terraform/` (to be created in this feature scope).

Scheduling must be aligned with app cadence semantics (configured in `oda_config.yaml`, default timezone `Asia/Kolkata`), not hardcoded to a conflicting day-set.

## 2) Non-goals

- No VPC / private networking — use default VPC; ECS task needs outbound internet only
- No blue/green or canary deployment
- No multi-region
- No Bedrock / AgentCore
- No CI/CD pipeline (manual `terraform apply` + `push_image.sh` is fine for V1)
- No changes to discovery/scoring stage logic
- Minimal deployment-integration app changes are allowed (e.g., S3 upload plumbing and config wiring)

---

## 2.5) Implementation Status Gate (Must Pass First)

This deployment spec depends on app-layer delivery wiring that is not yet fully implemented in current code.

Before Terraform validation/deploy is considered "implementation-ready", complete and merge:
- `S3Config` + `DeliveryConfig` in `src/oda/config.py`
- Environment overrides in config load path:
  - `ODA_S3_ENABLED`, `ODA_S3_BUCKET`, `ODA_S3_PREFIX`
  - `ODA_EMAIL_FROM`, `ODA_EMAIL_TO`
- `src/oda/s3_uploader.py`
- S3 invocation + soft-failure handling in `src/oda/output.py`
- `meta.s3_upload` schema in `src/oda/schemas/meta.py`

Also align `config/oda_config.yaml` with typed config models in the same change set (no unsupported keys; same defaults/shape).

---

## 3) Architecture

```
EventBridge Scheduler (cron)
        ↓
ECS Fargate task (oda container from ECR)
        ↓ reads secrets from
AWS Secrets Manager (LLM API keys)
        ↓ writes artifacts to
S3 bucket  (oda/outputs/YYYY-MM-DD_<type>_<slug>/)
        ↓ sends email via
SES (SendRawEmail with PDF attachment)
        ↓ logs to
CloudWatch Logs (/oda/runs)
```

---

## 4) Terraform Layout

```
infra/terraform/
  main.tf           # provider + backend config
  variables.tf      # all input vars with descriptions + defaults
  outputs.tf        # ECR URL, cluster ARN, task definition ARN, S3 bucket name
  ecr.tf            # ECR repository "oda"
  ecs.tf            # ECS cluster + Fargate task definition
  iam.tf            # task execution role + task role + policies
  eventbridge.tf    # EventBridge Scheduler rule
  s3.tf             # artifacts bucket
  cloudwatch.tf     # log group /oda/runs (retention 30 days)
  secrets.tf        # Secrets Manager secrets (placeholder values)
infra/scripts/
  push_image.sh     # docker build + ECR login + docker push
  deploy.sh         # terraform init + plan + apply
```

---

## 5) Terraform Implementation Contracts

### 5A) variables.tf — required vars (no defaults)
```hcl
variable "aws_region"      {}   # e.g. "us-east-1"
variable "aws_account_id"  {}   # 12-digit account ID
variable "s3_bucket_name"  {}   # must be globally unique, e.g. "oda-artifacts-123456789012-us-east-1"
variable "email_from"      {}   # verified SES sender address
variable "email_to_csv"    {}   # comma-separated recipients, e.g. "a@b.com,c@d.com"
```

### 5B) variables.tf — optional vars (with defaults)
```hcl
variable "image_tag"              { default = "latest" }
variable "s3_prefix"              { default = "oda/outputs" }
variable "schedule_expression"    { default = "cron(2 9 ? * FRI *)" }       # Friday 09:02 local scheduler time
variable "schedule_timezone"      { default = "America/New_York" }           # required for 9:02 AM ET correctness
variable "task_cpu"               { default = "512" }
variable "task_memory"            { default = "1024" }
variable "log_retention_days"     { default = 30 }
```

> Cadence must remain aligned across Terraform schedule and app config (`cadence.scheduled_day` + `cadence.pattern` + timezone).  
> If one changes, update the other in the same change set.

### 5C) ecr.tf
- Resource: `aws_ecr_repository.oda` — name `"oda"`, image scanning on push enabled, `MUTABLE` tags

### 5D) iam.tf
Two roles:

**Execution role** (`oda-ecs-execution-role`) — used by ECS agent to pull image and write logs:
- Managed policy: `AmazonECSTaskExecutionRolePolicy`
- Inline policy: `secretsmanager:GetSecretValue` on `arn:aws:secretsmanager:*:*:secret:oda/*`

**Task role** (`oda-ecs-task-role`) — used by the running container:
- Inline policy `oda-task-policy`:
  - `s3:PutObject` on `arn:aws:s3:::${var.s3_bucket_name}/${var.s3_prefix}/*`
  - `ses:SendRawEmail` on `*`
  - `secretsmanager:GetSecretValue` on `arn:aws:secretsmanager:*:*:secret:oda/*`

### 5E) secrets.tf
Create placeholder secrets (values set manually after `terraform apply`):
```
oda/openai_api_key     # optional if provider=openai
oda/anthropic_api_key  # optional if provider=anthropic
```
- `recovery_window_in_days = 0` (allow immediate delete during dev)
- Output the secret ARNs for reference

### 5F) ecs.tf
- `aws_ecs_cluster.oda` — name `"oda"`
- `aws_ecs_task_definition.oda`:
  - family: `"oda"`
  - requires_compatibilities: `["FARGATE"]`
  - network_mode: `"awsvpc"`
  - cpu / memory: from vars
  - execution_role_arn: execution role
  - task_role_arn: task role
  - Container definition (single container `"oda"`):
    - image: `${var.aws_account_id}.dkr.ecr.${var.aws_region}.amazonaws.com/oda:${var.image_tag}`
    - command: `["python", "-m", "oda", "run", "--scheduled"]`
    - environment (non-secret):
      - `ODA_CONFIG_PATH` = `config/oda_config.yaml`
      - `AWS_DEFAULT_REGION` = `var.aws_region`
      - `ODA_S3_ENABLED` = `"true"`              # enables delivery.s3 upload path
      - `ODA_S3_BUCKET` = `var.s3_bucket_name`   # read by s3_uploader; overrides config default
      - `ODA_S3_PREFIX` = `var.s3_prefix`
      - `ODA_EMAIL_FROM` = `var.email_from`
      - `ODA_EMAIL_TO` = `var.email_to_csv`      # comma-separated recipients
    - secrets (pulled from Secrets Manager at task start):
      - `OPENAI_API_KEY` from `oda/openai_api_key` (when using OpenAI)
      - `ANTHROPIC_API_KEY` from `oda/anthropic_api_key` (when using Anthropic)
    - logConfiguration: `awslogs` driver, log group `/oda/runs`, stream prefix `oda`

### 5G) eventbridge.tf
- `aws_scheduler_schedule.oda`:
  - schedule_expression: `var.schedule_expression`
  - schedule_expression_timezone: `var.schedule_timezone`
  - flexible_time_window: `{ mode = "OFF" }`
  - target:
    - arn: ECS cluster ARN
    - role_arn: scheduler IAM role (separate small role with `ecs:RunTask` + `iam:PassRole`)
    - ecs_parameters: task definition, launch type FARGATE, network config (public IP enabled, default subnets)

### 5H) s3.tf
- `aws_s3_bucket.oda_artifacts` — name from var, force_destroy true (dev convenience)
- `aws_s3_bucket_public_access_block` — all block public access settings true

### 5I) cloudwatch.tf
- `aws_cloudwatch_log_group.oda` — name `/oda/runs`, retention `var.log_retention_days`

---

## 6) App Changes — S3 Upload

### 6A) New file: `src/oda/s3_uploader.py`
```python
def upload_run_outputs(out_dir: Path, config: S3Config) -> S3UploadResult:
    """Upload all files in out_dir to S3 under config.prefix/run_id/."""
```
- `S3UploadResult` — dataclass: `uploaded: bool`, `files_uploaded: int`, `s3_prefix: str`, `error: str = ""`
- Uses `boto3.client("s3")` — boto3 is already an optional dep (`[aws]` extra)
- Key pattern: `{config.prefix}/{out_dir.name}/{filename}`
- All exceptions caught internally — soft failure like emailer
- Only runs when `config.enabled = True` and `config.bucket` is non-empty
- `S3Config.bucket` and `S3Config.prefix` also read from env vars `ODA_S3_BUCKET` / `ODA_S3_PREFIX` at call time (env overrides config file value; lets ECS inject without baking a prod config YAML)
- `S3Config.enabled` reads env var `ODA_S3_ENABLED` (truthy values: `1,true,yes,on`) at call time

Implementation prerequisite:
- Current codebase still needs `S3Config`, `DeliveryConfig`, `s3_uploader.py`, and env-override handling added.
- Terraform behavior in this spec assumes those app changes are implemented in the same feature branch.

### 6B) Config additions (`src/oda/config.py`)
```python
class S3Config(BaseModel):
    enabled: bool = False
    bucket: str = ""
    prefix: str = "oda/outputs"

class DeliveryConfig(BaseModel):
    local_write_enabled: bool = True
    s3: S3Config = Field(default_factory=S3Config)

# Add to OdaConfig:
delivery: DeliveryConfig = Field(default_factory=DeliveryConfig)
```

Add environment override handling in `load_config()` (or a dedicated helper) for:
- `ODA_S3_ENABLED`
- `ODA_S3_BUCKET`
- `ODA_S3_PREFIX`
- `ODA_EMAIL_FROM`
- `ODA_EMAIL_TO` (comma-separated list)

### 6C) `config/oda_config.yaml` additions
```yaml
delivery:
  local_write_enabled: true
  s3:
    enabled: false   # set true in ECS via ODA_S3_ENABLED env var
    bucket: ""       # set via ODA_S3_BUCKET env var
    prefix: "oda/outputs"
```
YAML-model parity rule:
- Keep `delivery` and `aws` YAML structure strictly aligned with `OdaConfig` typed models.
- Do not add unsupported keys to YAML without adding typed fields in `src/oda/config.py`.

### 6D) `src/oda/output.py` — call uploader after artifacts written
After `write_run_outputs` writes all `.md` files and `meta.json`, and after PDF/email:
```python
if config.delivery.s3.enabled:
    s3_result = upload_run_outputs(out_dir, config.delivery.s3)
    # append s3_result stats to meta.json meta.s3_upload field
    # soft failure: log error, append to meta.errors, never raise
```

### 6E) `src/oda/schemas/meta.py` additions
```python
class S3UploadStats(BaseModel):
    uploaded: bool = False
    files_uploaded: int = 0
    s3_prefix: str = ""
    error: str = ""

# Add to MetaJson:
s3_upload: S3UploadStats = Field(default_factory=S3UploadStats)
```

---

## 7) Scripts

### `infra/scripts/push_image.sh`
```bash
#!/usr/bin/env bash
# Usage: ./push_image.sh <aws_account_id> <region> [tag]
# Builds the Docker image and pushes to ECR.
set -euo pipefail
ACCOUNT=$1; REGION=$2; TAG=${3:-latest}
REPO="$ACCOUNT.dkr.ecr.$REGION.amazonaws.com/oda"
aws ecr get-login-password --region "$REGION" | docker login --username AWS --password-stdin "$REPO"
docker build -f infra/docker/Dockerfile -t "oda:$TAG" .
docker tag "oda:$TAG" "$REPO:$TAG"
docker push "$REPO:$TAG"
echo "Pushed $REPO:$TAG"
```

### `infra/scripts/deploy.sh`
```bash
#!/usr/bin/env bash
# Usage: ./deploy.sh
# Runs terraform init + plan + apply from infra/terraform/.
set -euo pipefail
cd "$(dirname "$0")/../terraform"
terraform init
terraform plan -out=tfplan
terraform apply tfplan
```

---

## 8) Test Requirements

### New file: `tests/test_s3_uploader.py`
- `test_upload_success` — mock boto3 `put_object`; verify `uploaded=True`, `files_uploaded` count, `s3_prefix`
- `test_upload_disabled_returns_not_uploaded` — `S3Config(enabled=False)` → `uploaded=False`, boto3 never called
- `test_upload_soft_failure` — boto3 raises `ClientError` → `uploaded=False`, `error` populated, never raises
- `test_upload_no_boto3` — `sys.modules` injection removes boto3 → `ImportError` → `uploaded=False`, never raises
- `test_s3_key_pattern` — verify key = `{prefix}/{run_folder}/{filename}`
- `test_env_override_enables_and_sets_bucket` — `S3Config(enabled=False, bucket="")` + env vars `ODA_S3_ENABLED=true`, `ODA_S3_BUCKET=my-bucket` → upload proceeds with correct bucket

### Existing tests: minimal changes required
- Terraform files have no Python tests (validated by `terraform validate` in scripts)
- `test_output_pdf_email.py` extended: add assertion that `meta["s3_upload"]` key exists in output

### `conftest.py` — no changes needed
`_no_live_http` only patches `SafeFetcher.fetch`; it does **not** block boto3 calls.
`s3_uploader` tests must mock boto3 client methods (`put_object`) and/or mock boto3 import paths directly.

---

## 9) Acceptance Criteria

- [ ] `terraform init && terraform plan` completes without errors (given valid vars)
- [ ] App delivery wiring (Section 2.5) is implemented and merged before infra rollout
- [ ] `push_image.sh` builds and pushes image to ECR
- [ ] ECS task runs manually via AWS console → container starts, pipeline runs, outputs appear in S3
- [ ] EventBridge schedule triggers task using configured scheduler timezone (verify in CloudWatch Logs)
- [ ] Secrets Manager values set → LLM API key picked up by container at runtime
- [ ] SES email sent with PDF attachment on SHIP run
- [ ] `meta.json` contains `s3_upload.uploaded=true` and correct `s3_prefix`
- [ ] ECS env overrides are honored (`ODA_S3_ENABLED`, `ODA_S3_BUCKET`, `ODA_S3_PREFIX`, `ODA_EMAIL_FROM`, `ODA_EMAIL_TO`)
- [ ] All new Python tests pass (`pytest tests/test_s3_uploader.py -v`)
- [ ] `terraform destroy` cleanly removes all resources

---

## 10) Deployment Order (First Time)

1. Complete app delivery wiring from Section 2.5 (config/env/S3/meta + tests)
2. Create `infra/terraform/*` files from this spec and run `terraform validate`
3. `terraform apply` → creates ECR, S3, IAM, ECS cluster, EventBridge, CloudWatch, Secrets Manager placeholders
4. Set real secret values in Secrets Manager (`oda/openai_api_key` or `oda/anthropic_api_key`)
5. `push_image.sh` → build + push Docker image
6. Run ECS task manually once to verify end-to-end
7. EventBridge schedule takes over from there
