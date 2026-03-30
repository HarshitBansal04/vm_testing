import requests
from django.shortcuts import render
from virtualization.models import VirtualMachine

PROM_URL = "http://172.24.42.141:9091/api/v1/query"


def prom_query(query):
    try:
        r = requests.get(PROM_URL, params={"query": query}, timeout=5)
        data = r.json()
        if data["status"] == "success":
            return data["data"]["result"]
        return []
    except Exception as e:
        print(f"Prometheus query failed: {e}")
        return []


def dashboard_view(request):

    vms = VirtualMachine.objects.all()

    # ===== VM Metrics =====
    cpu_data     = prom_query('rate(libvirt_domain_info_cpu_time_seconds_total[1m]) * 100')
    ram_data     = prom_query('libvirt_domain_info_memory_usage_bytes / 1024 / 1024')
    max_ram_data = prom_query('libvirt_domain_info_maximum_memory_bytes / 1024 / 1024')
    vcpu_data    = prom_query('libvirt_domain_info_virtual_cpus')
    state_data   = prom_query('libvirt_domain_vcpu_state')
    net_rx_data  = prom_query('rate(libvirt_domain_interface_stats_receive_bytes_total[1m]) / 1024')
    net_tx_data  = prom_query('rate(libvirt_domain_interface_stats_transmit_bytes_total[1m]) / 1024')

    # ===== Host Bare Metal Metrics =====
    host_total_ram  = prom_query('node_memory_MemTotal_bytes / 1024 / 1024 / 1024')
    host_free_ram   = prom_query('node_memory_MemAvailable_bytes / 1024 / 1024 / 1024')
    host_cpu_load   = prom_query('node_load1')
    host_cpu_cores  = prom_query('count(node_cpu_seconds_total{mode="idle"})')
    host_disk_total = prom_query('node_filesystem_size_bytes{mountpoint="/"} / 1024 / 1024 / 1024')
    host_disk_free  = prom_query('node_filesystem_free_bytes{mountpoint="/"} / 1024 / 1024 / 1024')

    # ===== Build Maps =====
    cpu_map     = {x["metric"].get("domain", ""): float(x["value"][1]) for x in cpu_data}
    ram_map     = {x["metric"].get("domain", ""): float(x["value"][1]) for x in ram_data}
    max_ram_map = {x["metric"].get("domain", ""): float(x["value"][1]) for x in max_ram_data}
    vcpu_map    = {x["metric"].get("domain", ""): int(float(x["value"][1])) for x in vcpu_data}
    net_rx_map  = {x["metric"].get("domain", ""): float(x["value"][1]) for x in net_rx_data}
    net_tx_map  = {x["metric"].get("domain", ""): float(x["value"][1]) for x in net_tx_data}

    # State: running if any vcpu_state == 1
    state_map = {}
    for x in state_data:
        domain = x["metric"].get("domain", "")
        val = int(float(x["value"][1]))
        if val == 1:
            state_map[domain] = "Running"
        elif domain not in state_map:
            state_map[domain] = "Stopped"

    # ===== Host Values =====
    def first_val(result, default=0):
        if result:
            try:
                return round(float(result[0]["value"][1]), 2)
            except:
                return default
        return default

    host_total_ram_val  = first_val(host_total_ram)
    host_free_ram_val   = first_val(host_free_ram)
    host_used_ram_val   = round(host_total_ram_val - host_free_ram_val, 2)
    host_cpu_load_val   = first_val(host_cpu_load)
    host_cpu_cores_val  = int(first_val(host_cpu_cores))
    host_disk_total_val = first_val(host_disk_total)
    host_disk_free_val  = first_val(host_disk_free)
    host_disk_used_val  = round(host_disk_total_val - host_disk_free_val, 2)

    # ===== Process VMs =====
    total_vcpus     = 0
    total_ram_alloc = 0
    vm_data = []

    for vm in vms:
        name    = vm.name
        cpu     = round(cpu_map.get(name, 0), 2)
        ram     = round(ram_map.get(name, 0), 2)
        max_ram = round(max_ram_map.get(name, 0), 2)
        vcpus   = vcpu_map.get(name, vm.vcpus or 0)
        rx      = round(net_rx_map.get(name, 0), 2)
        tx      = round(net_tx_map.get(name, 0), 2)
        status  = state_map.get(name, "Stopped")

        total_vcpus     += vcpus
        total_ram_alloc += max_ram

        vm_data.append({
            "name":    name,
            "cpu":     cpu,
            "ram":     ram,
            "max_ram": max_ram,
            "vcpus":   vcpus,
            "net_rx":  rx,
            "net_tx":  tx,
            "status":  status,
        })

    return render(request, "netbox_lims/dashboard.html", {
        "vms":             vm_data,
        "total_vcpus":     total_vcpus,
        "total_ram_alloc": round(total_ram_alloc, 2),
        "host_total_ram":  host_total_ram_val,
        "host_used_ram":   host_used_ram_val,
        "host_cpu_cores":  host_cpu_cores_val,
        "host_cpu_load":   host_cpu_load_val,
        "host_disk_total": host_disk_total_val,
        "host_disk_used":  host_disk_used_val,
    })