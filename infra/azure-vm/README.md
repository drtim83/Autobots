# Autobots Azure VM (Terraform + Hybrid Cloud/Mac Relay)

This directory provisions a 12-month-free-eligible Ubuntu 24.04 LTS VM on Microsoft Azure (defaulting to `malaysiawest` / `Standard_B2ats_v2`) and configures it to run **Autobots** 24/7 with systemd, swap, SSH-only ingress, and optional Day-29 auto-shutdown protection.

## Files

- `versions.tf` — Terraform & `hashicorp/azurerm` provider constraints
- `variables.tf` — Input variables (region, VM SKU, SSH public key path, optional Day-29 shutdown timer)
- `main.tf` — Resource Group, VNet/Subnet, Static Public IP, NSG (SSH TCP/22 only), NIC, Linux VM
- `cloud-init.yaml.tftpl` — Swapfile setup, `ffmpeg` + build deps, `uv` installation, `autobots.service`, and optional `autobots-day29-teardown.timer`
- `outputs.tf` — Public IP, SSH command, and Studio SSH tunnel command
- `terraform.tfvars.example` — Sample variables file (copy to `terraform.tfvars`)
- `deploy_to_vm.sh` — Deploys repo code, `~/.autobots` config/OAuth tokens, SQLite backup, and bots to the VM

## 1. Provision VM with Terraform

```bash
cd infra/azure-vm
cp terraform.tfvars.example terraform.tfvars
# Edit terraform.tfvars with your Azure subscription_id (and preferred region/key)

az login
terraform init
terraform plan
terraform apply
```

Note: Azure Free Trial subscriptions frequently return `NotAvailableForSubscription` in `southeastasia` (Singapore); `malaysiawest` (`Standard_B2ats_v2`) or `japaneast` works as a nearby APAC alternative.

## 2. Deploy Autobots Config & Secrets

Stop any local Mac `Autobots.app` server before starting the VM Telegram poller (to avoid Telegram `409 Conflict`), then run:

```bash
./deploy_to_vm.sh "$(terraform output -raw public_ip_address)" ~/.ssh/oci_autobots.key azureuser
```

## 3. Optional: Hybrid Cloud + Mac Relay

To let your 24/7 Azure VM still trigger macOS screenshots, app launches, and `mac_type_in_app` whenever your MacBook is awake:

Create `~/.autobots/relay.json` on your MacBook:

```json
{
  "enabled": true,
  "vm_host": "<VM_PUBLIC_IP>",
  "vm_user": "azureuser",
  "ssh_key": "/Users/<you>/.ssh/oci_autobots.key",
  "remote_port": 8788
}
```

Then open **Autobots.app** on your Mac — it starts only the native macOS Accessibility/Screenshot bridge (`127.0.0.1:8788`) and an auto-reconnecting SSH tunnel (`-R 8788` / `-L 8787`), without starting a duplicate Telegram poller.

## 4. Tear Down Completely

To delete the VM, disk, Public IP, NIC, and VNet cleanly:

```bash
terraform destroy
```
