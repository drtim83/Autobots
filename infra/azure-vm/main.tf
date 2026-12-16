provider "azurerm" {
  subscription_id = var.subscription_id

  features {
    resource_group {
      prevent_deletion_if_contains_resources = false
    }
  }
}

resource "azurerm_resource_group" "autobots" {
  name     = var.resource_group_name
  location = var.location
  tags     = var.tags
}

resource "azurerm_virtual_network" "autobots" {
  name                = "${var.vm_name}-vnet"
  address_space       = ["172.16.0.0/16"]
  location            = azurerm_resource_group.autobots.location
  resource_group_name = azurerm_resource_group.autobots.name
  tags                = var.tags
}

resource "azurerm_subnet" "autobots" {
  name                 = "${var.vm_name}-subnet"
  resource_group_name  = azurerm_resource_group.autobots.name
  virtual_network_name = azurerm_virtual_network.autobots.name
  address_prefixes     = ["172.16.0.0/24"]
}

resource "azurerm_public_ip" "autobots" {
  name                = "${var.vm_name}-ip"
  location            = azurerm_resource_group.autobots.location
  resource_group_name = azurerm_resource_group.autobots.name
  allocation_method   = "Static"
  sku                 = "Standard"
  tags                = var.tags
}

resource "azurerm_network_security_group" "autobots" {
  name                = "${var.vm_name}-nsg"
  location            = azurerm_resource_group.autobots.location
  resource_group_name = azurerm_resource_group.autobots.name
  tags                = var.tags

  security_rule {
    name                       = "SSH"
    priority                   = 300
    direction                  = "Inbound"
    access                     = "Allow"
    protocol                   = "Tcp"
    source_port_range          = "*"
    destination_port_range     = "22"
    source_address_prefix      = var.allowed_ssh_cidr
    destination_address_prefix = "*"
  }
}

resource "azurerm_network_interface" "autobots" {
  name                = "${var.vm_name}-nic"
  location            = azurerm_resource_group.autobots.location
  resource_group_name = azurerm_resource_group.autobots.name
  tags                = var.tags

  ip_configuration {
    name                          = "ipconfig1"
    subnet_id                     = azurerm_subnet.autobots.id
    private_ip_address_allocation = "Dynamic"
    public_ip_address_id          = azurerm_public_ip.autobots.id
  }
}

resource "azurerm_network_interface_security_group_association" "autobots" {
  network_interface_id      = azurerm_network_interface.autobots.id
  network_security_group_id = azurerm_network_security_group.autobots.id
}

resource "azurerm_linux_virtual_machine" "autobots" {
  name                            = var.vm_name
  location                        = azurerm_resource_group.autobots.location
  resource_group_name             = azurerm_resource_group.autobots.name
  size                            = var.vm_size
  admin_username                  = var.admin_username
  disable_password_authentication = true
  network_interface_ids           = [azurerm_network_interface.autobots.id]
  tags                            = var.tags

  admin_ssh_key {
    username   = var.admin_username
    public_key = trimspace(file(pathexpand(var.ssh_public_key_path)))
  }

  os_disk {
    name                 = "${var.vm_name}-osdisk"
    caching              = "ReadWrite"
    storage_account_type = var.os_disk_type
    disk_size_gb         = var.os_disk_size_gb
  }

  source_image_reference {
    publisher = "Canonical"
    offer     = "ubuntu-24_04-lts"
    sku       = "server"
    version   = "latest"
  }

  custom_data = base64encode(templatefile("${path.module}/cloud-init.yaml.tftpl", {
    admin_username     = var.admin_username
    swap_size_gb       = var.swap_size_gb
    day29_teardown_utc = var.day29_teardown_utc
    telegram_chat_id   = var.telegram_chat_id
    subscription_id    = var.subscription_id
    resource_group     = var.resource_group_name
  }))
}
