
data "aws_vpc" "default" {
  default = true
}

data "aws_subnets" "default" {
  filter {
    name   = "vpc-id"
    values = [data.aws_vpc.default.id]
  }
}

data "aws_subnet" "selected" {
  for_each = toset(data.aws_subnets.default.ids)
  id       = each.value
}

data "aws_ami" "al2023" {
  most_recent = true
  owners      = ["137112412989"]

  filter {
    name   = "name"
    values = ["al2023-ami-2023.*-x86_64"]
  }

  filter {
    name   = "architecture"
    values = ["x86_64"]
  }
}

resource "random_id" "suffix" {
  byte_length = 4
}

locals {
  name            = "${var.project_name}-${random_id.suffix.hex}"
  receipts_bucket = "${var.project_name}-${random_id.suffix.hex}-receipts"

  subnet_ids = slice(
    data.aws_subnets.default.ids,
    0,
    min(2, length(data.aws_subnets.default.ids))
  )

  app_subnet_id = [
    for subnet in values(data.aws_subnet.selected) :
    subnet.id
    if contains(
      ["us-east-1a", "us-east-1b", "us-east-1c", "us-east-1d", "us-east-1f"],
      subnet.availability_zone
    )
  ][0]
}

resource "aws_security_group" "shop" {
  name        = "${local.name}-shop-sg"
  description = "Public shop API; SSH limited to operator IP"
  vpc_id      = data.aws_vpc.default.id

  ingress {
    description = "Public shop API"
    from_port   = 8080
    to_port     = 8080
    protocol    = "tcp"
    cidr_blocks = ["0.0.0.0/0"]
  }

  ingress {
    description = "SSH from operator only"
    from_port   = 22
    to_port     = 22
    protocol    = "tcp"
    cidr_blocks = [var.ssh_cidr]
  }

  egress {
    from_port   = 0
    to_port     = 0
    protocol    = "-1"
    cidr_blocks = ["0.0.0.0/0"]
  }

  tags = {
    Name = "${local.name}-shop-sg"
  }
}

resource "aws_security_group" "warehouse" {
  name        = "${local.name}-warehouse-sg"
  description = "Warehouse accepts API only from shop SG"
  vpc_id      = data.aws_vpc.default.id

  ingress {
    description     = "Warehouse API from shop SG"
    from_port       = 8081
    to_port         = 8081
    protocol        = "tcp"
    security_groups = [aws_security_group.shop.id]
  }

  ingress {
    description = "SSH from operator only"
    from_port   = 22
    to_port     = 22
    protocol    = "tcp"
    cidr_blocks = [var.ssh_cidr]
  }

  egress {
    from_port   = 0
    to_port     = 0
    protocol    = "-1"
    cidr_blocks = ["0.0.0.0/0"]
  }

  tags = {
    Name = "${local.name}-warehouse-sg"
  }
}

resource "aws_security_group" "bank" {
  name        = "${local.name}-bank-sg"
  description = "Bank accepts API only from shop SG"
  vpc_id      = data.aws_vpc.default.id

  ingress {
    description     = "Bank API from shop SG"
    from_port       = 8082
    to_port         = 8082
    protocol        = "tcp"
    security_groups = [aws_security_group.shop.id]
  }

  ingress {
    description = "SSH from operator only"
    from_port   = 22
    to_port     = 22
    protocol    = "tcp"
    cidr_blocks = [var.ssh_cidr]
  }

  egress {
    from_port   = 0
    to_port     = 0
    protocol    = "-1"
    cidr_blocks = ["0.0.0.0/0"]
  }

  tags = {
    Name = "${local.name}-bank-sg"
  }
}

resource "aws_security_group" "rds" {
  name        = "${local.name}-rds-sg"
  description = "MySQL from the three application security groups only"
  vpc_id      = data.aws_vpc.default.id

  ingress {
    description = "MySQL from app instances"
    from_port   = 3306
    to_port     = 3306
    protocol    = "tcp"

    security_groups = [
      aws_security_group.shop.id,
      aws_security_group.warehouse.id,
      aws_security_group.bank.id
    ]
  }

  egress {
    from_port   = 0
    to_port     = 0
    protocol    = "-1"
    cidr_blocks = ["0.0.0.0/0"]
  }

  tags = {
    Name = "${local.name}-rds-sg"
  }
}

resource "aws_db_subnet_group" "main" {
  name       = "${local.name}-db-subnets"
  subnet_ids = local.subnet_ids

  tags = {
    Name = "${local.name}-db-subnets"
  }
}

resource "aws_db_instance" "main" {
  identifier              = "${local.name}-mysql"
  engine                  = "mysql"
  engine_version          = "8.0"
  instance_class          = "db.t3.micro"
  allocated_storage       = 20
  max_allocated_storage   = 30
  storage_type            = "gp2"
  db_name                 = null
  username                = var.db_master_username
  password                = var.db_master_password
  port                    = 3306
  db_subnet_group_name    = aws_db_subnet_group.main.name
  vpc_security_group_ids  = [aws_security_group.rds.id]
  publicly_accessible     = false
  multi_az                = false
  skip_final_snapshot     = true
  deletion_protection     = false
  backup_retention_period = 0
  apply_immediately       = true

  tags = {
    Name = "${local.name}-mysql"
  }
}

resource "aws_s3_bucket_public_access_block" "main" {
  bucket                  = local.receipts_bucket
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_server_side_encryption_configuration" "main" {
  bucket = local.receipts_bucket

  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256"
    }
  }
}

resource "aws_instance" "warehouse" {
  ami                         = data.aws_ami.al2023.id
  instance_type               = var.instance_type
  key_name                    = var.key_name
  subnet_id                   = local.app_subnet_id
  associate_public_ip_address = true
  vpc_security_group_ids      = [aws_security_group.warehouse.id]
  iam_instance_profile        = "LabInstanceProfile"

  user_data = templatefile("${path.module}/user_data/participant.sh.tftpl", {
    service            = "warehouse"
    port               = 8081
    db_host            = aws_db_instance.main.address
    db_user            = "warehouse_user"
    db_password        = var.warehouse_db_password
    db_name            = "warehouse"
    repo_url           = var.repo_url
    repo_branch        = var.repo_branch
    internal_api_token = var.internal_api_token
    naive_flag         = "NAIVE_RESERVATION=0"
  })

  user_data_replace_on_change = true

  tags = {
    Name = "${local.name}-warehouse"
  }

  depends_on = [aws_db_instance.main]
}

resource "aws_instance" "bank" {
  ami                         = data.aws_ami.al2023.id
  instance_type               = var.instance_type
  key_name                    = var.key_name
  subnet_id                   = local.app_subnet_id
  associate_public_ip_address = true
  vpc_security_group_ids      = [aws_security_group.bank.id]
  iam_instance_profile        = "LabInstanceProfile"

  user_data = templatefile("${path.module}/user_data/participant.sh.tftpl", {
    service            = "bank"
    port               = 8082
    db_host            = aws_db_instance.main.address
    db_user            = "bank_user"
    db_password        = var.bank_db_password
    db_name            = "bank"
    repo_url           = var.repo_url
    repo_branch        = var.repo_branch
    internal_api_token = var.internal_api_token
    naive_flag         = "NAIVE_CHARGE=0"
  })

  user_data_replace_on_change = true

  tags = {
    Name = "${local.name}-bank"
  }

  depends_on = [aws_db_instance.main]
}

resource "aws_instance" "shop" {
  ami                         = data.aws_ami.al2023.id
  instance_type               = var.instance_type
  key_name                    = var.key_name
  subnet_id                   = local.app_subnet_id
  associate_public_ip_address = true
  vpc_security_group_ids      = [aws_security_group.shop.id]
  iam_instance_profile        = "LabInstanceProfile"

  user_data = templatefile("${path.module}/user_data/shop.sh.tftpl", {
    repo_url              = var.repo_url
    repo_branch           = var.repo_branch
    db_host               = aws_db_instance.main.address
    db_master_username    = var.db_master_username
    db_master_password    = var.db_master_password
    shop_db_password      = var.shop_db_password
    warehouse_db_password = var.warehouse_db_password
    bank_db_password      = var.bank_db_password
    internal_api_token    = var.internal_api_token

    warehouse_url = "http://${aws_instance.warehouse.private_ip}:8081"
    bank_url      = "http://${aws_instance.bank.private_ip}:8082"

    s3_bucket  = local.receipts_bucket
    aws_region = var.aws_region
  })

  user_data_replace_on_change = true

  tags = {
    Name = "${local.name}-shop"
  }

  depends_on = [
    aws_db_instance.main,
    aws_instance.warehouse,
    aws_instance.bank
  ]
}
