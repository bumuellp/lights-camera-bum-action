# The misspelled variable passes a syntax check, so only the full validation finds it
variable "message" {
  type    = string
  default = "hello"
}

source "null" "test" {
  communicator = "none"
}

build {
  sources = ["source.null.test"]

  provisioner "shell-local" {
    inline = ["echo ${var.mesage}"]
  }
}
