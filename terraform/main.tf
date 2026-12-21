terraform {
  required_version = ">= 1.5.0"
  
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 5.0"
    }
    kubernetes = {
      source  = "hashicorp/kubernetes"
      version = "~> 2.23"
    }
    helm = {
      source  = "hashicorp/helm"
      version = "~> 2.10"
    }
  }
  
  backend "s3" {
    bucket = "inferops-terraform-state"
    key    = "infrastructure/terraform.tfstate"
    region = "us-east-1"
  }
}

provider "aws" {
  region = var.aws_region
}

provider "kubernetes" {
  config_path = "~/.kube/config"
}

provider "helm" {
  kubernetes {
    config_path = "~/.kube/config"
  }
}

module "us_region" {
  source = "./modules/eks"
  
  cluster_name    = "inferops-us"
  region          = var.aws_region
  vpc_cidr        = "10.0.0.0/16"
  private_subnets = ["10.0.1.0/24", "10.0.2.0/24"]
  public_subnets  = ["10.0.101.0/24", "10.0.102.0/24"]
  
  node_group_config = {
    instance_types = ["t3.medium"]
    capacity_type  = "ON_DEMAND"
    min_size       = 2
    max_size       = 10
    desired_size   = 3
  }
  
  tags = {
    Environment = "production"
    Region      = "us"
    Project     = "inferops"
  }
}

module "in_region" {
  source = "./modules/eks"
  
  cluster_name    = "inferops-in"
  region          = "ap-south-1"
  vpc_cidr        = "10.1.0.0/16"
  private_subnets = ["10.1.1.0/24", "10.1.2.0/24"]
  public_subnets  = ["10.1.101.0/24", "10.1.102.0/24"]
  
  node_group_config = {
    instance_types = ["t3.medium"]
    capacity_type  = "ON_DEMAND"
    min_size       = 2
    max_size       = 10
    desired_size   = 3
  }
  
  tags = {
    Environment = "production"
    Region      = "in"
    Project     = "inferops"
  }
}

output "us_cluster_endpoint" {
  value = module.us_region.cluster_endpoint
}

output "us_cluster_certificate" {
  value = module.us_region.cluster_certificate_authority_data
}

output "in_cluster_endpoint" {
  value = module.in_region.cluster_endpoint
}

output "in_cluster_certificate" {
  value = module.in_region.cluster_certificate_authority_data
}