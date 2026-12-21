output "us_kubeconfig" {
  description = "Kubeconfig for US cluster"
  value       = module.us_region.kubeconfig
  sensitive   = true
}

output "in_kubeconfig" {
  description = "Kubeconfig for IN cluster"
  value       = module.in_region.kubeconfig
  sensitive   = true
}

output "ecr_repository_url" {
  description = "ECR repository URL for Docker images"
  value       = module.us_region.ecr_repository_url
}