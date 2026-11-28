# VOIZ Pacer: production infrastructure (as deployed on 24-Nov-2026)
# ECS Fargate service + SQS dial queue + RDS Postgres + CloudWatch.
# The simulator's in-memory asyncio.Queue stands in for the SQS queue below,
# and the SQLite store stands in for RDS.

terraform {
  required_providers {
    aws = {
      source = "hashicorp/aws"
    }
  }
}

provider "aws" {
  region = "ap-south-1"
}

variable "vpc_id" { type = string }
variable "public_subnet_ids" { type = list(string) }
variable "private_subnet_ids" { type = list(string) }
variable "alarm_topic_arn" {
  type    = string
  default = ""
}

# ---------------------------------------------------------------- queue
resource "aws_sqs_queue" "dial_dlq" {
  name                      = "voiz-pacer-dial-dlq"
  message_retention_seconds = 1209600
}

resource "aws_sqs_queue" "dial_queue" {
  name                       = "voiz-pacer-dial-queue"
  visibility_timeout_seconds = 900
  message_retention_seconds  = 345600
  redrive_policy = jsonencode({
    deadLetterTargetArn = aws_sqs_queue.dial_dlq.arn
    maxReceiveCount     = 3
  })
}

# ---------------------------------------------------------------- database
resource "aws_security_group" "db" {
  name   = "voiz-pacer-db"
  vpc_id = var.vpc_id

  ingress {
    from_port   = 5432
    to_port     = 5432
    protocol    = "tcp"
    security_groups = [aws_security_group.ecs_tasks.id]
  }

  egress {
    from_port   = 0
    to_port     = 0
    protocol    = "-1"
    cidr_blocks = ["10.0.0.0/8"]
  }
}

resource "aws_security_group" "ecs_tasks" {
  name   = "voiz-pacer-ecs-tasks"
  vpc_id = var.vpc_id

  ingress {
    from_port   = 8080
    to_port     = 8080
    protocol    = "tcp"
    cidr_blocks = ["10.0.0.0/8"]
  }

  egress {
    from_port   = 0
    to_port     = 0
    protocol    = "-1"
    cidr_blocks = ["0.0.0.0/0"]
  }
}

resource "aws_db_subnet_group" "pacer" {
  name       = "voiz-pacer-db"
  subnet_ids = var.private_subnet_ids
}

resource "aws_db_instance" "pacer" {
  identifier              = "voiz-pacer-db"
  engine                  = "postgres"
  engine_version          = "16"
  instance_class          = "db.t3.micro"
  allocated_storage       = 20
  db_name                 = "pacer"
  username                = "pacer_admin"
  manage_master_user_password = true
  publicly_accessible     = false
  multi_az                = true
  storage_encrypted       = true
  backup_retention_period = 14
  skip_final_snapshot     = true
  deletion_protection     = true
  vpc_security_group_ids  = [aws_security_group.db.id]
  db_subnet_group_name    = aws_db_subnet_group.pacer.name
}

resource "aws_secretsmanager_secret" "vendor_api" {
  name                    = "voiz-pacer/vendor-api-key"
  recovery_window_in_days = 7
}

resource "aws_secretsmanager_secret_version" "vendor_api" {
  secret_id = aws_secretsmanager_secret.vendor_api.id
  secret_string = jsonencode({
    VENDOR_API_KEY = "replace-at-deployment"
  })
}

# ---------------------------------------------------------------- logs
resource "aws_kms_key" "pacer_logs" {
  description             = "VOIZ pacer CloudWatch log encryption"
  deletion_window_in_days = 30
  enable_key_rotation     = true
}

resource "aws_kms_alias" "pacer_logs" {
  name          = "alias/voiz-pacer-logs"
  target_key_id = aws_kms_key.pacer_logs.key_id
}

resource "aws_cloudwatch_log_group" "pacer" {
  name              = "/ecs/voiz-pacer"
  retention_in_days = 30
  kms_key_id        = aws_kms_key.pacer_logs.arn
}

# ---------------------------------------------------------------- IAM
resource "aws_iam_role" "task" {
  name = "voiz-pacer-task"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "ecs-tasks.amazonaws.com" }
      Action    = "sts:AssumeRole"
    }]
  })
}

resource "aws_iam_role" "execution" {
  name = "voiz-pacer-execution"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "ecs-tasks.amazonaws.com" }
      Action    = "sts:AssumeRole"
    }]
  })
}

resource "aws_iam_role_policy" "task_sqs" {
  name = "voiz-pacer-task-sqs"
  role = aws_iam_role.task.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect   = "Allow"
      Action = [
        "sqs:SendMessage",
        "sqs:ReceiveMessage",
        "sqs:DeleteMessage",
        "sqs:GetQueueAttributes",
        "sqs:ChangeMessageVisibility",
      ]
      Resource = [
        aws_sqs_queue.dial_queue.arn,
        aws_sqs_queue.dial_dlq.arn,
      ]
    }]
  })
}

resource "aws_iam_role_policy" "execution" {
  name = "voiz-pacer-execution"
  role = aws_iam_role.execution.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect = "Allow"
        Action = [
          "ecr:GetAuthorizationToken",
        ]
        Resource = "*"
      },
      {
        Effect = "Allow"
        Action = [
          "ecr:BatchCheckLayerAvailability",
          "ecr:GetDownloadUrlForLayer",
          "ecr:BatchGetImage",
        ]
        Resource = "arn:aws:ecr:ap-south-1:*:repository/voiz-pacer"
      },
      {
        Effect = "Allow"
        Action = [
          "logs:CreateLogStream",
          "logs:PutLogEvents",
        ]
        Resource = "${aws_cloudwatch_log_group.pacer.arn}:*"
      },
      {
        Effect = "Allow"
        Action = [
          "secretsmanager:GetSecretValue",
        ]
        Resource = [
          aws_secretsmanager_secret.vendor_api.arn,
          aws_db_instance.pacer.master_user_secret[0].secret_arn,
        ]
      },
    ]
  })
}

# ---------------------------------------------------------------- ECS
resource "aws_ecs_cluster" "voiz" {
  name = "voiz"
}

resource "aws_ecs_task_definition" "pacer" {
  family                   = "voiz-pacer"
  requires_compatibilities = ["FARGATE"]
  network_mode             = "awsvpc"
  cpu                      = 256
  memory                   = 512
  task_role_arn            = aws_iam_role.task.arn
  execution_role_arn       = aws_iam_role.execution.arn

  container_definitions = jsonencode([{
    name         = "pacer"
    image        = "123456789012.dkr.ecr.ap-south-1.amazonaws.com/voiz-pacer:latest"
    essential    = true
    stopTimeout  = 120
    environment = [
      { name = "MAX_CONCURRENCY", value = "40" },
      { name = "RUN_SCHEDULER", value = "true" },
      { name = "SHUTDOWN_TIMEOUT_S", value = "660" },
      { name = "HEALTH_PORT", value = "8080" },
      { name = "DB_URL", value = "postgresql://pacer_admin@voiz-pacer-db:5432/pacer" },
      { name = "SQS_QUEUE_URL", value = aws_sqs_queue.dial_queue.url },
    ]
    secrets = [
      {
        name      = "DB_PASSWORD"
        valueFrom = aws_db_instance.pacer.master_user_secret[0].secret_arn
      },
      {
        name      = "VENDOR_API_KEY"
        valueFrom = "${aws_secretsmanager_secret.vendor_api.arn}:VENDOR_API_KEY::"
      },
    ]
    healthCheck = {
      command = [
        "CMD-SHELL",
        "python -c \"import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/health', timeout=3).read()\"",
      ]
      interval    = 30
      timeout     = 5
      retries     = 3
      startPeriod = 30
    }
    logConfiguration = {
      logDriver = "awslogs"
      options = {
        awslogs-group         = aws_cloudwatch_log_group.pacer.name
        awslogs-region        = "ap-south-1"
        awslogs-stream-prefix = "pacer"
      }
    }
  }])
}

resource "aws_ecs_service" "pacer" {
  name            = "voiz-pacer"
  cluster         = aws_ecs_cluster.voiz.id
  task_definition = aws_ecs_task_definition.pacer.arn
  desired_count   = 2
  launch_type     = "FARGATE"

  network_configuration {
    subnets         = var.private_subnet_ids
    security_groups = [aws_security_group.ecs_tasks.id]
    assign_public_ip = false
  }
}

# ---------------------------------------------------------------- autoscaling
resource "aws_appautoscaling_target" "pacer" {
  service_namespace  = "ecs"
  resource_id        = "service/${aws_ecs_cluster.voiz.name}/${aws_ecs_service.pacer.name}"
  scalable_dimension = "ecs:service:DesiredCount"
  min_capacity       = 2
  max_capacity       = 20
}

resource "aws_appautoscaling_policy" "pacer_cpu" {
  name               = "voiz-pacer-cpu"
  service_namespace  = aws_appautoscaling_target.pacer.service_namespace
  resource_id        = aws_appautoscaling_target.pacer.resource_id
  scalable_dimension = aws_appautoscaling_target.pacer.scalable_dimension
  policy_type        = "TargetTrackingScaling"

  target_tracking_scaling_policy_configuration {
    target_value       = 50
    scale_in_cooldown  = 60
    scale_out_cooldown = 60
    predefined_metric_specification {
      predefined_metric_type = "ECSServiceAverageCPUUtilization"
    }
  }

  # ---------------------------------------------------------------- alarms
  resource "aws_cloudwatch_metric_alarm" "dial_queue_age" {
    alarm_name          = "voiz-pacer-dial-queue-age"
    comparison_operator = "GreaterThanThreshold"
    evaluation_periods  = 1
    metric_name         = "ApproximateAgeOfOldestMessage"
    namespace           = "AWS/SQS"
    period              = 60
    statistic           = "Maximum"
    threshold           = 300
    alarm_description   = "Pacer dial work has waited over 5 minutes."
    datapoints_to_alarm = 1
    dimensions = {
      QueueName = aws_sqs_queue.dial_queue.name
    }
    alarm_actions = var.alarm_topic_arn == "" ? [] : [var.alarm_topic_arn]
  }

  resource "aws_cloudwatch_metric_alarm" "dial_dlq" {
    alarm_name          = "voiz-pacer-dial-dlq-not-empty"
    comparison_operator = "GreaterThanThreshold"
    evaluation_periods  = 1
    metric_name         = "ApproximateNumberOfMessagesVisible"
    namespace           = "AWS/SQS"
    period              = 60
    statistic           = "Maximum"
    threshold           = 0
    alarm_description   = "Pacer dial work reached the DLQ after repeated failures."
    datapoints_to_alarm = 1
    dimensions = {
      QueueName = aws_sqs_queue.dial_dlq.name
    }
    alarm_actions = var.alarm_topic_arn == "" ? [] : [var.alarm_topic_arn]
  }

  resource "aws_cloudwatch_metric_alarm" "ecs_no_capacity" {
    alarm_name          = "voiz-pacer-running-tasks-low"
    comparison_operator = "LessThanThreshold"
    evaluation_periods  = 2
    metric_name         = "RunningTaskCount"
    namespace           = "AWS/ECS"
    period              = 60
    statistic           = "Minimum"
    threshold           = 2
    alarm_description   = "Fewer than two Pacer tasks are running."
    datapoints_to_alarm = 2
    dimensions = {
      ClusterName = aws_ecs_cluster.voiz.name
      ServiceName = aws_ecs_service.pacer.name
    }
    alarm_actions = var.alarm_topic_arn == "" ? [] : [var.alarm_topic_arn]
  }

  resource "aws_cloudwatch_metric_alarm" "rds_cpu" {
    alarm_name          = "voiz-pacer-rds-cpu-high"
    comparison_operator = "GreaterThanThreshold"
    evaluation_periods  = 2
    metric_name         = "CPUUtilization"
    namespace           = "AWS/RDS"
    period              = 60
    statistic           = "Average"
    threshold           = 80
    alarm_description   = "RDS CPU is sustained high and may delay shared claims and leases."
    datapoints_to_alarm = 2
    dimensions = {
      DBInstanceIdentifier = aws_db_instance.pacer.identifier
    }
    alarm_actions = var.alarm_topic_arn == "" ? [] : [var.alarm_topic_arn]
  }
}
