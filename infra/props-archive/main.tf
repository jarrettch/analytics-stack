# Nightly NBA props export to S3. Design: apps/api/specs/props_archive_automation.md
# How to run it: README.md

terraform {
  required_version = ">= 1.11"
  required_providers {
    aws     = { source = "hashicorp/aws", version = "~> 6.0" }
    archive = { source = "hashicorp/archive", version = "~> 2.7" }
  }
  # The bucket name comes from s3.tfbackend at init. The repo is public.
  backend "s3" {
    key          = "terraform/props-archive.tfstate"
    region       = "us-east-2"
    encrypt      = true
    use_lockfile = true
  }
}

provider "aws" {
  region = "us-east-2"
}

variable "bucket" {
  description = "Existing archive bucket."
  type        = string
}

variable "alert_email" {
  type = string
}

variable "db_host" {
  description = "Supabase session pooler host."
  type        = string
}

variable "db_user" {
  description = "props_archiver.<project ref>"
  type        = string
}

variable "schedule_enabled" {
  description = "Runs the nightly export and its no-success alarm. Turn off when the season's rows are gone."
  type        = bool
  default     = false
}

locals {
  name               = "props-archive"
  password_parameter = "/props-archive/db-password"
}

data "aws_caller_identity" "current" {}

# ---------------------------------------------------------------- bucket

# Created by hand before Terraform. It holds the only full copy of trimmed rows
# outside the laptop, so Terraform must never delete it.
import {
  to = aws_s3_bucket.archive
  id = var.bucket
}

resource "aws_s3_bucket" "archive" {
  bucket = var.bucket
  lifecycle {
    prevent_destroy = true
  }
}

import {
  to = aws_s3_bucket_versioning.archive
  id = var.bucket
}

resource "aws_s3_bucket_versioning" "archive" {
  bucket = aws_s3_bucket.archive.id
  versioning_configuration {
    status = "Enabled"
  }
  lifecycle {
    prevent_destroy = true
  }
}

import {
  to = aws_s3_bucket_public_access_block.archive
  id = var.bucket
}

resource "aws_s3_bucket_public_access_block" "archive" {
  bucket                  = aws_s3_bucket.archive.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
  lifecycle {
    prevent_destroy = true
  }
}

# ---------------------------------------------------------------- Lambda

data "archive_file" "package" {
  type        = "zip"
  source_dir  = "${path.module}/build"
  output_path = "${path.module}/package.zip"
  excludes    = ["requirements.txt"] # only there for the check below
}

resource "aws_cloudwatch_log_group" "lambda" {
  name              = "/aws/lambda/${local.name}"
  retention_in_days = 30
}

resource "aws_iam_role" "lambda" {
  name = "${local.name}-lambda"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Action    = "sts:AssumeRole"
      Principal = { Service = "lambda.amazonaws.com" }
    }]
  })
}

# No delete, and nothing outside props/, which also keeps it away from
# Terraform's state in the same bucket.
resource "aws_iam_role_policy" "lambda" {
  name = "export"
  role = aws_iam_role.lambda.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect   = "Allow"
        Action   = ["s3:GetObject", "s3:PutObject"]
        Resource = "${aws_s3_bucket.archive.arn}/props/*"
      },
      {
        Effect   = "Allow"
        Action   = "ssm:GetParameter"
        Resource = "arn:aws:ssm:us-east-2:${data.aws_caller_identity.current.account_id}:parameter${local.password_parameter}"
      },
      {
        Effect   = "Allow"
        Action   = ["logs:CreateLogStream", "logs:PutLogEvents"]
        Resource = "${aws_cloudwatch_log_group.lambda.arn}:*"
      },
    ]
  })
}

resource "aws_lambda_function" "export" {
  function_name    = local.name
  role             = aws_iam_role.lambda.arn
  runtime          = "python3.13"
  architectures    = ["arm64"]
  handler          = "handler.handler"
  filename         = data.archive_file.package.output_path
  source_code_hash = data.archive_file.package.output_base64sha256
  memory_size      = 1024
  timeout          = 300

  environment {
    variables = {
      BUCKET  = var.bucket
      DB_HOST = var.db_host
      DB_USER = var.db_user
      # Only the name. The value is set by hand, so it never reaches this state.
      DB_PASSWORD_PARAMETER = local.password_parameter
    }
  }

  depends_on = [aws_cloudwatch_log_group.lambda, aws_iam_role_policy.lambda]

  lifecycle {
    precondition {
      condition = alltrue([
        for source in ["handler.py", "requirements.txt", "../../scripts/archive_player_props.py"] :
        try(filesha256("${path.module}/build/${basename(source)}"), "") == filesha256("${path.module}/${source}")
      ])
      error_message = "build/ is out of date. Run ./build.sh first."
    }
  }
}

# ---------------------------------------------------------------- schedule

resource "aws_iam_role" "scheduler" {
  name = "${local.name}-scheduler"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Action    = "sts:AssumeRole"
      Principal = { Service = "scheduler.amazonaws.com" }
      Condition = { StringEquals = { "aws:SourceAccount" = data.aws_caller_identity.current.account_id } }
    }]
  })
}

resource "aws_iam_role_policy" "scheduler" {
  name = "invoke"
  role = aws_iam_role.scheduler.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect   = "Allow"
      Action   = "lambda:InvokeFunction"
      Resource = aws_lambda_function.export.arn
    }]
  })
}

# After the 4:00 closing-lines job, clear of the props sweeps (08:07-22:45).
resource "aws_scheduler_schedule" "nightly" {
  name                         = local.name
  state                        = var.schedule_enabled ? "ENABLED" : "DISABLED"
  schedule_expression          = "cron(30 4 * * ? *)"
  schedule_expression_timezone = "America/New_York"
  flexible_time_window {
    mode = "OFF"
  }
  target {
    arn      = aws_lambda_function.export.arn
    role_arn = aws_iam_role.scheduler.arn
  }
}

# ---------------------------------------------------------------- alerts

resource "aws_sns_topic" "alerts" {
  name = "${local.name}-alerts"
}

resource "aws_sns_topic_subscription" "email" {
  topic_arn = aws_sns_topic.alerts.arn
  protocol  = "email"
  endpoint  = var.alert_email
}

resource "aws_cloudwatch_metric_alarm" "failed" {
  alarm_name          = "${local.name}-failed"
  alarm_description   = "The props export failed. Nothing is lost: rows stay in Postgres at least two weeks. Check the logs in /aws/lambda/${local.name}."
  namespace           = "AWS/Lambda"
  metric_name         = "Errors"
  dimensions          = { FunctionName = aws_lambda_function.export.function_name }
  statistic           = "Sum"
  period              = 300
  evaluation_periods  = 1
  threshold           = 1
  comparison_operator = "GreaterThanOrEqualToThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.alerts.arn]
}

# Catches what the first alarm can't, such as a schedule that never starts.
# Hours without a run have no data, which counts against it.
#
# It exists only while the schedule is on. Alarms email when their state changes,
# so one left in ALARM all summer would stay silent when the schedule returns.
resource "aws_cloudwatch_metric_alarm" "no_success" {
  count               = var.schedule_enabled ? 1 : 0
  alarm_name          = "${local.name}-no-success"
  alarm_description   = "The props export hasn't succeeded in 26 hours. Check the schedule, then the logs in /aws/lambda/${local.name}."
  evaluation_periods  = 26
  datapoints_to_alarm = 26
  threshold           = 1
  comparison_operator = "LessThanThreshold"
  treat_missing_data  = "breaching"
  alarm_actions       = [aws_sns_topic.alerts.arn]

  metric_query {
    id          = "successes"
    expression  = "runs - errors"
    label       = "Successful exports"
    return_data = true
  }
  metric_query {
    id = "runs"
    metric {
      namespace   = "AWS/Lambda"
      metric_name = "Invocations"
      dimensions  = { FunctionName = aws_lambda_function.export.function_name }
      stat        = "Sum"
      period      = 3600
    }
  }
  metric_query {
    id = "errors"
    metric {
      namespace   = "AWS/Lambda"
      metric_name = "Errors"
      dimensions  = { FunctionName = aws_lambda_function.export.function_name }
      stat        = "Sum"
      period      = 3600
    }
  }
}

# Counts usage before credits, so a runaway cost shows up while credits hide it.
resource "aws_budgets_budget" "monthly" {
  name         = "${local.name}-monthly"
  budget_type  = "COST"
  limit_amount = "1"
  limit_unit   = "USD"
  time_unit    = "MONTHLY"
  cost_types {
    include_credit = false
    include_refund = false
  }
  notification {
    comparison_operator        = "GREATER_THAN"
    threshold                  = 100
    threshold_type             = "PERCENTAGE"
    notification_type          = "ACTUAL"
    subscriber_email_addresses = [var.alert_email]
  }
}
