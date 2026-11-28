variable "log_group_name" {
  description = "CloudWatch log group name"
  type        = string
}

variable "log_retention_days" {
  description = "Log retention in days"
  type        = number
}

variable "k3s_master_instance_id" {
  description = "k3s master instance ID"
  type        = string
}

variable "k3s_worker_instance_id" {
  description = "k3s worker instance ID"
  type        = string
}

variable "cpu_alarm_threshold" {
  description = "CPU alarm threshold percentage"
  type        = number
}

variable "cpu_alarm_evaluation_periods" {
  description = "CPU alarm evaluation periods"
  type        = number
}

variable "environment" {
  description = "Environment name"
  type        = string
}