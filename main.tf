terraform {
  required_version = ">= 1.0"
}

resource "null_resource" "bulk_vm_deploy" {

  triggers = {
    always_run = timestamp()
  }

  provisioner "local-exec" {

    command = <<EOT
python3 scripts/deploy_vm.py
EOT

  }
}
