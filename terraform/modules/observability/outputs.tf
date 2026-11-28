output "log_group_name" {
  description = "CloudWatch log group name"
  value       = aws_cloudwatch_log_group.k3s.name
}

output "log_group_arn" {
  description = "CloudWatch log group ARN"
  value       = aws_cloudwatch_log_group.k3s.arn
}

output "dashboard_name" {
  description = "CloudWatch dashboard name"
  value       = aws_cloudwatch_dashboard.k3s.dashboard_name
}

output "dashboard_arn" {
  description = "CloudWatch dashboard ARN"
  value       = aws_cloudwatch_dashboard.k3s.dashboard_arn
}

output "dashboard_url" {
  description = "CloudWatch dashboard URL"
  value       = "https://${data.aws_region.current.name}.console.aws.amazon.com/cloudwatch/home?region=${data.aws_region.current.name}#dashboards:name=${aws_cloudwatch_dashboard.k3s.dashboard_name}"
}

output "cpu_alarm_names" {
  description = "CPU alarm names"
  value       = [aws_cloudwatch_metric_alarm.master_cpu.alarm_name, aws_cloudwatch_metric_alarm.worker_cpu.alarm_name]
}

output "cpu_alarm_arns" {
  description = "CPU alarm ARNs"
  value       = [aws_cloudwatch_metric_alarm.master_cpu.arn, aws_cloudwatch_metric_alarm.worker_cpu.arn]
}