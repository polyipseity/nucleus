# src/nucleus_vm/macOS/packer.pkr.hcl - Packer template for building a macOS guest using
# the Packer Tart plugin.  Only runs on Apple Silicon macOS hosts; Tart uses
# Apple's Virtualization.framework which is not available on other platforms.
#
# Pulls a base macOS image from the Cirrus CI OCI registry and provisions it
# for use as the nucleus macOS guest declared in src/nucleus_vm/manifests/VMs.json.
#
# Usage (from repo root):
#   cd src/nucleus_vm/macOS && packer init . && packer build \
#     [-var macos_version=tahoe]                 \
#     [-var vm_id=MacBook]                       \
#     .
#
# Prerequisites:
#   - tart CLI installed (brew install openai/tools/tart)
#   - packer installed (pkgs.packer in managedPackages)
#   - Apple Silicon Mac (Tart requires Virtualization.framework)
#
# The resulting VM is stored in ~/virtual machines/tart/vms/<vm_id>/
# (via the ~/.tart symlink created by nucleus vm setup).
# Start with: tart run <vm_id> [--no-graphics]
#
# Source: https://github.com/cirruslabs/packer-plugin-tart
#         https://github.com/cirruslabs/tart
#         https://github.com/cirruslabs/macos-image-templates
#
# Base image OCI reference is pinned by digest.  Run `nucleus update lockfile` to update;
# the lockfile (src/lockfiles/lockfile.json) is the source of truth.

variable "macos_version" {
  type        = string
  description = "macOS version to provision (tahoe, sequoia, sonoma, ventura, etc.)."
}

variable "vm_id" {
  type        = string
  default     = "MacBook"
  description = "ID of the tart VM to create (stored in ~/virtual machines/tart/vms/<vm_id> via ~/.tart symlink)."
}

variable "cpus" {
  type        = number
  default     = 4
  description = "vCPUs for the VM (match VMs.json cpus)."
}

variable "memory_gib" {
  type        = number
  default     = 8
  description = "RAM in GiB (match VMs.json ram, rounded up to whole GiB)."
}

variable "disk_size_gib" {
  type        = number
  default     = 128
  description = "Disk size in GiB (match VMs.json diskSize, rounded up to whole GiB)."
}

variable "guest_username" {
  type        = string
  default     = "admin"
  description = "Primary guest login username to provision."
}

variable "guest_password" {
  type        = string
  default     = "admin"
  description = "Primary guest login password to provision."
}

variable "ssh_username" {
  type        = string
  default     = "admin"
  description = "SSH username for Packer communicator (matches Cirrus CI base image default)."
}

variable "tart_image_ref" {
  type        = string
  description = "Full OCI image reference for the tart base image (e.g. 'ghcr.io/cirruslabs/macos-sequoia-base@sha256:...').  Pass from lockfile vm-setup.tart-images section."
}

variable "ssh_password" {
  type        = string
  default     = "admin"
  description = "SSH password for Packer communicator (matches Cirrus CI base image default)."
}

variable "vm_hostname" {
  type        = string
  description = "Guest hostname from the VMs.json hostname field, applied via scutil (HostName/ComputerName/LocalHostName)."
}

packer {
  required_plugins {
    tart = {
      source  = "github.com/cirruslabs/tart"
      version = "1.20.0"
    }
  }
}

# Pull the official Cirrus CI base macOS image from GHCR.
# Base images ship with Xcode, Homebrew, and an admin user (admin/admin).
# Source: https://github.com/cirruslabs/macos-image-templates
source "tart-cli" "macos" {
  # vm_base_name comes from lockfile vm-setup.tart-images section (passed via -var).
  vm_base_name = var.tart_image_ref
  vm_name      = var.vm_id

  cpu_count    = var.cpus
  memory_gb    = var.memory_gib
  disk_size_gb = var.disk_size_gib

  communicator = "ssh"

  # Default credentials for all Cirrus CI base macOS images.
  ssh_username = var.ssh_username
  ssh_password = var.ssh_password
  ssh_timeout  = "120s"
}

build {
  sources = ["source.tart-cli.macos"]

  # Set the hostname to match the nucleus host display name convention
  # (host name equals display name: MacBook for the macOS guest).
  provisioner "shell" {
    inline = [
      "sudo scutil --set HostName ${var.vm_hostname}",
      "sudo scutil --set ComputerName ${var.vm_hostname}",
      "sudo scutil --set LocalHostName ${var.vm_hostname}",
      "if id -u '${var.guest_username}' >/dev/null 2>&1; then sudo dscl . -passwd '/Users/${var.guest_username}' '${var.guest_password}'; else sudo sysadminctl -addUser '${var.guest_username}' -fullName '${var.guest_username}' -password '${var.guest_password}' -admin; fi",
      "echo 'macOS VM provisioned via Packer Tart'",
    ]
  }

  # Bootstrap the nucleus configuration (apply mode).
  provisioner "shell" {
    inline = [
      "cd ~/dev/nucleus && ./scripts/bootstrap.sh --apply",
    ]
  }
}
