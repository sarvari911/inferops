# ECR Repository
resource "aws_ecr_repository" "inferops" {
  name                 = "${var.cluster_name}/inferops"
  image_tag_mutability = "MUTABLE"
  
  image_scanning_configuration {
    scan_on_push = true
  }
  
  encryption_configuration {
    encryption_type = "AES256"
  }
  
  tags = var.tags
}

# Data sources
data "aws_availability_zones" "available" {
  state = "available"
}