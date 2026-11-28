resource "aws_cloudwatch_log_group" "k3s" {
  name              = "/aws/ec2/k3s"
  retention_in_days = var.log_retention_days

  tags = {
    Name = "/aws/ec2/k3s"
  }
}

resource "aws_cloudwatch_dashboard" "k3s" {
  dashboard_name = "k3s-${var.environment}"

  dashboard_body = jsonencode({
    widgets = [
      {
        type   = "metric"
        x      = 0
        y      = 0
        width  = 12
        height = 6
        properties = {
          title  = "EC2 CPU Utilization"
          period = 300
          stat   = "Average"
          region = data.aws_region.current.name
          metrics = [
            ["AWS/EC2", "CPUUtilization", "InstanceId", var.k3s_master_instance_id, { label : "Master" }],
            ["AWS/EC2", "CPUUtilization", "InstanceId", var.k3s_worker_instance_id, { label : "Worker" }]
          ]
          view    = "timeSeries"
          stacked = false
          yAxis = {
            left = {
              label = "CPU %"
              min   = 0
              max   = 100
            }
          }
        }
      },
      {
        type   = "metric"
        x      = 12
        y      = 0
        width  = 12
        height = 6
        properties = {
          title  = "Memory Utilization (CWAgent)"
          period = 300
          stat   = "Average"
          region = data.aws_region.current.name
          metrics = [
            ["CWAgent", "mem_used_percent", "InstanceId", var.k3s_master_instance_id, { label : "Master" }],
            ["CWAgent", "mem_used_percent", "InstanceId", var.k3s_worker_instance_id, { label : "Worker" }]
          ]
          view    = "timeSeries"
          stacked = false
          yAxis = {
            left = {
              label = "Memory %"
              min   = 0
              max   = 100
            }
          }
        }
      },
      {
        type   = "metric"
        x      = 0
        y      = 6
        width  = 12
        height = 6
        properties = {
          title  = "Disk Utilization (CWAgent)"
          period = 300
          stat   = "Average"
          region = data.aws_region.current.name
          metrics = [
            ["CWAgent", "disk_used_percent", "InstanceId", var.k3s_master_instance_id, { label : "Master" }],
            ["CWAgent", "disk_used_percent", "InstanceId", var.k3s_worker_instance_id, { label : "Worker" }]
          ]
          view    = "timeSeries"
          stacked = false
          yAxis = {
            left = {
              label = "Disk %"
              min   = 0
              max   = 100
            }
          }
        }
      },
      {
        type   = "log"
        x      = 12
        y      = 6
        width  = 12
        height = 6
        properties = {
          title   = "K3s Logs Insights"
          region  = data.aws_region.current.name
          query   = "fields @timestamp, @message\n| filter @message like /ERROR/\n| sort @timestamp desc\n| limit 20"
          source  = var.log_group_name
          stacked = false
        }
      }
    ]
  })
}

resource "aws_cloudwatch_metric_alarm" "master_cpu" {
  alarm_name          = "k3s-${var.environment}-master-high-cpu"
  comparison_operator = "GreaterThanThreshold"
  evaluation_periods  = var.cpu_alarm_evaluation_periods
  metric_name         = "CPUUtilization"
  namespace           = "AWS/EC2"
  period              = 300
  statistic           = "Average"
  threshold           = var.cpu_alarm_threshold
  alarm_description   = "This metric monitors EC2 CPU utilization for k3s master"
  alarm_actions       = []
  dimensions = {
    InstanceId = var.k3s_master_instance_id
  }
  tags = {
    Name = "k3s-${var.environment}-master-high-cpu"
  }
}

resource "aws_cloudwatch_metric_alarm" "worker_cpu" {
  alarm_name          = "k3s-${var.environment}-worker-high-cpu"
  comparison_operator = "GreaterThanThreshold"
  evaluation_periods  = var.cpu_alarm_evaluation_periods
  metric_name         = "CPUUtilization"
  namespace           = "AWS/EC2"
  period              = 300
  statistic           = "Average"
  threshold           = var.cpu_alarm_threshold
  alarm_description   = "This metric monitors EC2 CPU utilization for k3s worker"
  alarm_actions       = []
  dimensions = {
    InstanceId = var.k3s_worker_instance_id
  }
  tags = {
    Name = "k3s-${var.environment}-worker-high-cpu"
  }
}

data "aws_region" "current" {}