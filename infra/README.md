# infra/README.md — Infrastructure Folder Guide

This folder contains deployment artifacts and setup documentation for running ODA on AWS.

## Files
- `AWS_SETUP_SPEC.md`  
  Phase 1 AWS setup: run the container on a schedule (ECR + ECS Fargate + EventBridge + CloudWatch Logs + optional S3).

- `docker/Dockerfile`  
  Container image definition used for local Docker runs and AWS ECS.

- `aws/` *(optional, if you decide to keep JSON/IaC here later)*  
  Task definition templates, EventBridge schedule templates, IAM policy snippets.

## What “Phase 1” includes
- Scheduled container execution on AWS (no servers)
- Logs in CloudWatch
- Optional output upload to S3
- Scheduler timezone must be explicitly set in EventBridge (`America/New_York`) for 9:02 AM ET runs

## What Phase 1 does NOT require
- SES email delivery (Phase 2)
- Secrets Manager hardening (Phase 3)
- Bedrock / AgentCore (optional later)

For detailed instructions, follow `AWS_SETUP_SPEC.md`.
