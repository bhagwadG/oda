# infra/AWS_SETUP_SPEC.md — Phase 1 AWS Setup (ECR + ECS Fargate + EventBridge + CloudWatch + Optional S3)

## Goal
Run the ODA container on AWS on a schedule (Mon/Wed/Fri 9:02am ET), capture logs, store outputs in S3, and send a results email with a **PDF attachment**.

This spec assumes:
- You can run the container locally (`docker build` works).
- You have an AWS account with billing enabled.
- You are okay starting with env vars in the ECS task definition (Secrets Manager hardening comes later).

---

## Architecture (Phase 1)
- **ECR**: stores Docker image
- **ECS Fargate**: runs the task
- **EventBridge Scheduler**: triggers runs on schedule
- **CloudWatch Logs**: stores run logs
- **S3**: stores artifacts produced by the run (source of truth)
- **SES**: sends an email to configured recipients with a **PDF attachment** of the opportunity brief

> Note: SES may start in **sandbox**. In sandbox mode you must verify both sender and recipient identities (or request production access). Phase 1 includes the sandbox-friendly path.

---

## 0) Pick AWS region
Choose one region and stick to it for Phase 1 (recommended: `us-east-1`).

---

## 1) Create an S3 bucket (required in Phase 1)
1. Open S3 → Create bucket
2. Name: `YOUR_BUCKET_NAME` (e.g., `oda-artifacts-<yourname>`)
3. Keep defaults (block public access ON)

Recommended prefix layout:
- `oda/outputs/YYYY-MM-DD_<type>_<slug>/...`

---

## 2) Set up SES (required in Phase 1)
### 2.1 Verify sender identity
1. Open SES (in your chosen region) → Verified identities → Create identity
2. Choose **Email address** (quickest) or **Domain** (better long-term)
3. Verify `email.from` you will use (must match config)

### 2.2 If SES is in sandbox (common)
- Also verify the **recipient** email(s) in `email.to`.
- OR request production access later.

### 2.3 Optional: Configuration set
Skip for now unless you already use SES configuration sets.

---

## 3) Create an ECR repository
1. Open ECR → Repositories → Create repository
2. Name: `oda`
3. Keep defaults

---

## 4) Build and push the Docker image to ECR
### 4.1 Authenticate Docker to ECR
In your terminal (replace region/account):
```bash
aws ecr get-login-password --region us-east-1 \
  | docker login --username AWS --password-stdin <ACCOUNT_ID>.dkr.ecr.us-east-1.amazonaws.com