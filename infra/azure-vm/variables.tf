variable "subscription_id" {
  description = "Azure Subscription ID where the VM will be deployed."
  type        = string
}

variable "resource_group_name" {
  description = "Name of the Azure Resource Group."
  type        = string
  default     = "autobots-rg"
}

variable "location" {
  description = "Azure region for the VM (e.g. malaysiawest, japaneast, southeastasia)."
  type        = string
  default     = "malaysiawest"
}

variable "vm_name" {
  description = "Azure Linux VM name."
  type        = string
  default     = "autobots-vm"
}

variable "vm_size" {
  description = "VM SKU (12-month free eligible options include Standard_B2ats_v2 or Standard_B1s)."
  type        = string
  default     = "Standard_B2ats_v2"
}

variable "admin_username" {
  description = "Linux admin username for SSH access."
  type        = string
  default     = "azureuser"
}

variable "ssh_public_key_path" {
  description = "Path to the SSH public key file used for admin login."
  type        = string
  default     = "~/.ssh/oci_autobots.pub"
}

variable "allowed_ssh_cidr" {
  description = "Source CIDR allowed to reach TCP/22 SSH (restrict to your IP/32 when possible)."
  type        = string
  default     = "*"
}

variable "os_disk_size_gb" {
  description = "OS disk size in GiB."
  type        = number
  default     = 30
}

variable "os_disk_type" {
  description = "Managed OS disk storage SKU."
  type        = string
  default     = "StandardSSD_LRS"
}

variable "swap_size_gb" {
  description = "Swapfile size in GiB configured by cloud-init (helpful on 1 GiB free VMs)."
  type        = number
  default     = 2
}

variable "day29_teardown_utc" {
  description = "Optional systemd OnCalendar UTC timestamp (e.g. '2027-01-13 01:05:00 UTC') to stop Autobots and shut down before trial expiry."
  type        = string
  default     = ""
}

variable "telegram_chat_id" {
  description = "Optional Telegram numeric chat ID for Day-29 shutdown alert (token read at runtime from ~/.autobots/.env)."
  type        = string
  default     = ""
}

variable "tags" {
  description = "Resource tags applied to all Azure resources."
  type        = map(string)
  default = {
    project    = "Autobots"
    managed_by = "terraform"
  }
}
