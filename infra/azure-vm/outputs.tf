output "resource_group_name" {
  value = azurerm_resource_group.autobots.name
}

output "vm_name" {
  value = azurerm_linux_virtual_machine.autobots.name
}

output "vm_size" {
  value = azurerm_linux_virtual_machine.autobots.size
}

output "location" {
  value = azurerm_linux_virtual_machine.autobots.location
}

output "public_ip_address" {
  value = azurerm_public_ip.autobots.ip_address
}

output "ssh_command" {
  value = "ssh -i ~/.ssh/oci_autobots.key ${var.admin_username}@${azurerm_public_ip.autobots.ip_address}"
}

output "studio_tunnel_command" {
  value = "ssh -i ~/.ssh/oci_autobots.key -L 8787:127.0.0.1:8787 ${var.admin_username}@${azurerm_public_ip.autobots.ip_address}"
}
