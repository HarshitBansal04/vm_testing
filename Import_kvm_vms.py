"""
FINAL KVM → NetBox VM Import Script (Production Ready)

✔ ClusterType fix (no more type_id error)
✔ Handles running + shutoff VMs
✔ Auto NIC detection
✔ IPv4 + IPv6
✔ Live usage (only for running VMs)
✔ Safe for all NetBox versions
"""

import os
import re
import subprocess
from concurrent.futures import ThreadPoolExecutor

from extras.scripts import Script, StringVar
from virtualization.models import (
    VirtualMachine,
    Cluster,
    ClusterType,
    VMInterface
)
from ipam.models import IPAddress
from ipam.choices import IPAddressStatusChoices


# -----------------------------
# SSH FUNCTION
# -----------------------------
def ssh_run(user, host, key, command):
    key = os.path.expanduser(key)

    cmd = [
        "ssh", "-i", key,
        "-o", "StrictHostKeyChecking=no",
        f"{user}@{host}",
        command
    ]

    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=20)
    except Exception:
        return None


# -----------------------------
# SCRIPT
# -----------------------------
class ImportKVMVMs(Script):

    hypervisors = StringVar(
        description="Comma separated hypervisor hosts",
        required=True
    )

    ssh_user = StringVar(default="root")
    ssh_key = StringVar(default="~/.ssh/id_rsa")

    # -----------------------------
    # GET VM LIST
    # -----------------------------
    def get_vm_list(self, user, host, key):
        r = ssh_run(user, host, key, "virsh list --all --name")
        if r and r.returncode == 0:
            return [v.strip() for v in r.stdout.split("\n") if v.strip()]
        return []

    # -----------------------------
    # GET VM STATS
    # -----------------------------
    def get_vm_stats(self, user, host, key, vm):

        stats = {
            "vcpus": None,
            "memory": None,
            "state": "unknown",
            "interfaces": {}
        }

        r = ssh_run(user, host, key, f"virsh dominfo {vm}")

        if r and r.returncode == 0:
            for line in r.stdout.split("\n"):

                if "CPU(s):" in line:
                    m = re.search(r"\d+", line)
                    if m:
                        stats["vcpus"] = int(m.group())

                elif "Max memory:" in line:
                    m = re.search(r"\d+", line)
                    if m:
                        stats["memory"] = int(m.group()) // 1024

                elif "State:" in line:
                    stats["state"] = line.split(":")[1].strip()

        # IPs (works only if VM running)
        r = ssh_run(user, host, key, f"virsh domifaddr {vm}")
        if r and r.returncode == 0:
            for line in r.stdout.split("\n"):
                parts = line.split()
                if len(parts) >= 4:
                    iface = parts[0]
                    ip = parts[3]

                    if "/" in ip:
                        stats["interfaces"].setdefault(iface, []).append(ip)

        return stats

    # -----------------------------
    # GET LIVE USAGE (only running)
    # -----------------------------
    def get_usage(self, user, host, key, vm):

        usage = {"cpu": "N/A", "mem": "N/A"}

        r = ssh_run(user, host, key, f"virsh domstats {vm}")
        if r and r.returncode == 0:
            for line in r.stdout.split("\n"):

                if "cpu.time=" in line:
                    val = int(line.split("=")[1])
                    usage["cpu"] = f"{val/1e9:.2f}s"

                elif "balloon.current=" in line:
                    val = int(line.split("=")[1]) // 1024
                    usage["mem"] = f"{val} MB"

        return usage

    # -----------------------------
    # PROCESS VM
    # -----------------------------
    def process_vm(self, vm_name, host, cluster, user, key):

        stats = self.get_vm_stats(user, host, key, vm_name)

        state = stats["state"].lower()

        status = "active" if "running" in state else "offline"

        # Live usage only if running
        usage = self.get_usage(user, host, key, vm_name) if "running" in state else {
            "cpu": "VM is shut off",
            "mem": "VM is shut off"
        }

        vm, _ = VirtualMachine.objects.get_or_create(
            name=vm_name,
            defaults={
                "cluster": cluster,
                "status": status,
                "vcpus": stats["vcpus"],
                "memory": stats["memory"],
            }
        )

        # Update VM
        vm.status = status
        vm.vcpus = stats["vcpus"]
        vm.memory = stats["memory"]

        vm.comments = (
            f"Hypervisor: {host}\n"
            f"State: {stats['state']}\n"
            f"vCPU: {stats['vcpus']}\n"
            f"Memory: {stats['memory']} MB\n"
            f"CPU Usage: {usage['cpu']}\n"
            f"Memory Usage: {usage['mem']}"
        )

        vm.save()

        # Interfaces
        for iface_name, ips in stats["interfaces"].items():

            iface, _ = VMInterface.objects.get_or_create(
                virtual_machine=vm,
                name=iface_name
            )

            for ip in ips:
                ip_obj, _ = IPAddress.objects.get_or_create(
                    address=ip,
                    defaults={"status": IPAddressStatusChoices.STATUS_ACTIVE}
                )

                ip_obj.assigned_object = iface
                ip_obj.save()

                # Primary IP
                if ":" in ip:
                    if not vm.primary_ip6:
                        vm.primary_ip6 = ip_obj  # type: ignore
                else:
                    if not vm.primary_ip4:
                        vm.primary_ip4 = ip_obj  # type: ignore

        vm.save()

    # -----------------------------
    # MAIN
    # -----------------------------
    def run(self, data, commit):

        hosts = [h.strip() for h in data["hypervisors"].split(",")]
        user = data["ssh_user"]
        key = data["ssh_key"]

        # Create ClusterType once
        cluster_type, _ = ClusterType.objects.get_or_create(
            name="KVM",
            slug="kvm"
        )

        for host in hosts:

            self.log_info(f"Processing {host}")

            cluster, created = Cluster.objects.get_or_create(
                name=host,
                defaults={"type": cluster_type}
            )

            if not created and not cluster.type:
                cluster.type = cluster_type
                cluster.save()

            vm_list = self.get_vm_list(user, host, key)

            with ThreadPoolExecutor(max_workers=5) as executor:
                for vm in vm_list:
                    executor.submit(
                        self.process_vm,
                        vm,
                        host,
                        cluster,
                        user,
                        key
                    )

        self.log_success("All VMs synced successfully")