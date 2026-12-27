packer {
  required_plugins {
    hcloud = {
      source  = "github.com/hetznercloud/hcloud"
      version = "~> 1.7"
    }
  }
}

variable "location" {
  type = string
}

source "hcloud" "test" {
  image        = trimspace(file("${path.root}/../image.txt")) # needs the right working directory
  server_type  = "cx23"
  location     = var.location
  ssh_username = "root"
}

build {
  sources = ["source.hcloud.test"]
}
