variable "aws_region" {
  description = "AWS region for primary resources"
  type        = string
  default     = "us-east-1"
}

variable "environment" {
  description = "Environment name"
  type        = string
  default     = "production"
}

variable "project_name" {
  description = "Project name for resource tagging"
  type        = string
  default     = "inferops"
}

variable "allowed_cidr_blocks" {
  description = "CIDR blocks allowed to access the clusters"
  type        = list(string)
  default     = ["0.0.0.0/0"]
}