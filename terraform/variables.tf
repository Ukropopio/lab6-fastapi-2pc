
variable "aws_region" {
  type    = string
  default = "us-east-1"

  validation {
    condition     = var.aws_region == "us-east-1"
    error_message = "AWS Academy lab resources must be deployed in us-east-1."
  }
}

variable "project_name" {
  type    = string
  default = "lab6-2pc"
}

variable "instance_type" {
  type    = string
  default = "t3.micro"

  validation {
    condition = contains(
      ["t3.micro", "t3.small", "t3.medium", "t3.large"],
      var.instance_type
    )
    error_message = "Use an allowed instance type up to large."
  }
}

variable "key_name" {
  type        = string
  description = "Existing EC2 key pair name in us-east-1."
}

variable "ssh_cidr" {
  type        = string
  description = "89.19.112.163/32"
}

variable "repo_url" {
  type        = string
  description = "https://github.com/Ukropopio/lab6-fastapi-2pc.git"
}

variable "repo_branch" {
  type    = string
  default = "main"
}

variable "db_master_username" {
  type    = string
  default = "labadmin"
}

variable "db_master_password" {
  type      = string
  sensitive = true

  validation {
    condition = (
      length(var.db_master_password) >= 12 &&
      can(regex("^[A-Za-z0-9]+$", var.db_master_password))
    )
    error_message = "Use at least 12 alphanumeric characters for the lab DB master password."
  }
}

variable "shop_db_password" {
  type      = string
  sensitive = true

  validation {
    condition = (
      length(var.shop_db_password) >= 12 &&
      can(regex("^[A-Za-z0-9]+$", var.shop_db_password))
    )
    error_message = "Use at least 12 alphanumeric characters."
  }
}

variable "warehouse_db_password" {
  type      = string
  sensitive = true

  validation {
    condition = (
      length(var.warehouse_db_password) >= 12 &&
      can(regex("^[A-Za-z0-9]+$", var.warehouse_db_password))
    )
    error_message = "Use at least 12 alphanumeric characters."
  }
}

variable "bank_db_password" {
  type      = string
  sensitive = true

  validation {
    condition = (
      length(var.bank_db_password) >= 12 &&
      can(regex("^[A-Za-z0-9]+$", var.bank_db_password))
    )
    error_message = "Use at least 12 alphanumeric characters."
  }
}

variable "internal_api_token" {
  type      = string
  sensitive = true

  validation {
    condition = (
      length(var.internal_api_token) >= 24 &&
      can(regex("^[A-Za-z0-9]+$", var.internal_api_token))
    )
    error_message = "Use at least 24 alphanumeric characters."
  }
}
