import json
import subprocess
import sys
import time

XEN_HOST = "172.30.30.247"

MIN_HOST_PERCENT = 20
MIN_SR_PERCENT = 20


# ---------------------------------------------------
# SSH EXECUTION
# ---------------------------------------------------
def ssh(cmd):

    full_cmd = f"ssh root@{XEN_HOST} '{cmd}'"

    result = subprocess.run(
        full_cmd,
        shell=True,
        capture_output=True,
        text=True
    )

    if result.returncode != 0:
        raise Exception(result.stderr.strip())

    return result.stdout.strip()


# ---------------------------------------------------
# SAFE SSH
# ---------------------------------------------------
def safe_ssh(cmd):

    try:
        return ssh(cmd)

    except Exception as e:

        print(f"\nERROR:\n{e}")

        return None


# ---------------------------------------------------
# CHECK VM EXISTS
# ---------------------------------------------------
def vm_exists(vm_name):

    out = safe_ssh(
        f"xe vm-list "
        f"name-label='{vm_name}' "
        f"is-control-domain=false "
        f"params=uuid --minimal"
    )

    return bool(out and out.strip())


# ---------------------------------------------------
# GET VM UUID
# ---------------------------------------------------
def get_vm_uuid(vm_name):

    out = safe_ssh(
        f"xe vm-list "
        f"name-label='{vm_name}' "
        f"is-control-domain=false "
        f"params=uuid --minimal"
    )

    return out.strip() if out else None


# ---------------------------------------------------
# GET HOSTS
# ---------------------------------------------------
def get_hosts():

    out = safe_ssh(
        "xe host-list params=uuid --minimal"
    )

    if not out:
        return []

    return [
        x.strip()
        for x in out.split(",")
        if x.strip()
    ]


# ---------------------------------------------------
# GET HOST MEMORY
# ---------------------------------------------------
def get_host_memory(host_uuid):

    total = int(
        safe_ssh(
            f"xe host-list "
            f"uuid={host_uuid} "
            f"params=memory-total "
            f"--minimal"
        )
    )

    try:

        free = int(
            safe_ssh(
                f"xe host-compute-free-memory "
                f"host={host_uuid}"
            )
        )

    except:

        free = int(
            safe_ssh(
                f"xe host-compute-free-memory "
                f"uuid={host_uuid}"
            )
        )

    return total, free


# ---------------------------------------------------
# GET BEST SR
# ---------------------------------------------------
def get_best_sr(required_gb):

    sr_list = safe_ssh(
        "xe sr-list params=uuid --minimal"
    )

    if not sr_list:
        return None

    srs = [
        s.strip()
        for s in sr_list.split(",")
        if s.strip()
    ]

    fallback = None

    for sr in srs:

        try:

            sr_type = safe_ssh(
                f"xe sr-param-get "
                f"uuid={sr} "
                f"param-name=type"
            )

            if sr_type in ["iso", "udev"]:
                continue

            size = int(
                safe_ssh(
                    f"xe sr-param-get "
                    f"uuid={sr} "
                    f"param-name=physical-size"
                )
            )

            used = int(
                safe_ssh(
                    f"xe sr-param-get "
                    f"uuid={sr} "
                    f"param-name=physical-utilisation"
                )
            )

            free = size - used

            free_percent = (free / size) * 100

            free_gb = free / (1024 ** 3)

            projected = free_gb - required_gb

            projected_percent = (
                projected / (size / (1024 ** 3))
            ) * 100

            print(
                f"SR {sr} | "
                f"Projected Free "
                f"{projected_percent:.2f}%"
            )

            if (
                free_percent >= MIN_SR_PERCENT
                and projected_percent >= MIN_SR_PERCENT
            ):

                print(f"Selected SR: {sr}")

                return sr

            if not fallback and projected_percent > 20:

                fallback = sr

        except:
            continue

    if fallback:

        print(f"Using fallback SR: {fallback}")

        return fallback

    return None


# ---------------------------------------------------
# SELECT HOST
# ---------------------------------------------------
def select_host(memory_gb, storage_gb):

    hosts = get_hosts()

    for h in hosts:

        total, free = get_host_memory(h)

        free_gb = free / (1024 ** 3)

        projected = free_gb - memory_gb

        percent = (
            projected / (total / (1024 ** 3))
        ) * 100

        print(
            f"Host {h} | "
            f"RAM after deployment "
            f"{percent:.2f}%"
        )

        if percent < MIN_HOST_PERCENT:
            continue

        sr = get_best_sr(storage_gb)

        if sr:
            return h, sr

    return None, None


# ---------------------------------------------------
# NETWORK LOOKUP
# Supports:
# 115
# VLAN115
# MGMT
# SRV-MGMT
# PHY-MGMT
# ---------------------------------------------------
def get_network(network_input):

    search = str(network_input).strip().lower()

    print(f"Searching network for: {network_input}")

    network_list = safe_ssh(
        "xe network-list params=uuid --minimal"
    )

    if not network_list:
        return None

    networks = [
        x.strip()
        for x in network_list.split(",")
        if x.strip()
    ]

    for net_uuid in networks:

        try:

            network_name = safe_ssh(
                f"xe network-param-get "
                f"uuid={net_uuid} "
                f"param-name=name-label"
            )

            if not network_name:
                continue

            network_name_lower = network_name.lower()

            print(
                f"Checking Network: "
                f"{network_name}"
            )

            # -----------------------------------------
            # EXACT MATCH
            # -----------------------------------------
            if search == network_name_lower:

                print(
                    f"Exact match found: "
                    f"{network_name}"
                )

                return net_uuid

            # -----------------------------------------
            # PARTIAL MATCH
            # -----------------------------------------
            if search in network_name_lower:

                print(
                    f"Partial match found: "
                    f"{network_name}"
                )

                return net_uuid

            # -----------------------------------------
            # VLAN NUMBER MATCH
            # -----------------------------------------
            if search.isdigit():

                if f"-{search}" in network_name_lower:

                    print(
                        f"VLAN ID match found: "
                        f"{network_name}"
                    )

                    return net_uuid

                if f"vlan{search}" in network_name_lower:

                    print(
                        f"VLAN name match found: "
                        f"{network_name}"
                    )

                    return net_uuid

        except Exception as e:

            print(f"Network lookup error: {e}")

            continue

    print(f"No network match for {network_input}")

    return None


# ---------------------------------------------------
# EXISTING VIFS
# ---------------------------------------------------
def get_existing_vifs(vm_uuid):

    vifs = {}

    vif_uuids = safe_ssh(
        f"xe vif-list "
        f"vm-uuid={vm_uuid} "
        f"params=uuid --minimal"
    )

    if not vif_uuids:
        return vifs

    for vif in vif_uuids.split(","):

        vif = vif.strip()

        if not vif:
            continue

        try:

            device = safe_ssh(
                f"xe vif-param-get "
                f"uuid={vif} "
                f"param-name=device"
            )

            network_uuid = safe_ssh(
                f"xe vif-param-get "
                f"uuid={vif} "
                f"param-name=network-uuid"
            )

            network_name = safe_ssh(
                f"xe network-list "
                f"uuid={network_uuid} "
                f"params=name-label "
                f"--minimal"
            )

            vifs[int(device)] = {
                "vif_uuid": vif,
                "network_uuid": network_uuid,
                "network_name": network_name
            }

        except:
            continue

    return vifs


# ---------------------------------------------------
# CPU VALIDATION
# ---------------------------------------------------
def validate_cpu(vcpus, cores_per_socket):

    return vcpus % cores_per_socket == 0


# ---------------------------------------------------
# AUTO CPU TOPOLOGY
# ---------------------------------------------------
def auto_cpu_topology(vcpus):

    topology = [8, 6, 5, 4, 3, 2, 1]

    for c in topology:

        if vcpus % c == 0:

            sockets = int(vcpus / c)

            return sockets, c

    return 1, vcpus


# ---------------------------------------------------
# LOAD JSON
# ---------------------------------------------------
try:

    with open("vm_config.json") as f:

        vms = json.load(f)

except Exception as e:

    print(f"\nJSON ERROR:\n{e}")

    sys.exit(1)


# ---------------------------------------------------
# MAIN LOOP
# ---------------------------------------------------
for vm in vms:

    try:

        name = vm["vm_name"]

        print("\n==============================")
        print(f"Processing VM: {name}")
        print("==============================")

        vm_uuid = None

        networks = vm.get("networks", [])

        # ---------------------------------------------------
        # VM EXISTS
        # ---------------------------------------------------
        if vm_exists(name):

            print(f"VM '{name}' already exists")

            vm_uuid = get_vm_uuid(name)

        else:

            template = vm["template"]

            desc = vm.get("description", "")

            tags = vm.get("tags", [])

            vcpus = vm["vcpus"]

            mem_gb = vm["memory_gb"]

            mem_bytes = mem_gb * 1024 * 1024 * 1024

            os_disk = vm["os_disk_gb"]

            data_disks = vm.get("data_disks", [])

            total_storage = os_disk + sum(data_disks)

            sockets = vm.get("sockets")

            cores_per_socket = vm.get(
                "cores_per_socket"
            )

            if not sockets or not cores_per_socket:

                sockets, cores_per_socket = (
                    auto_cpu_topology(vcpus)
                )

            if not validate_cpu(
                vcpus,
                cores_per_socket
            ):

                print("Invalid CPU topology")

                continue

            host, sr = select_host(
                mem_gb,
                total_storage
            )

            if not host or not sr:

                print("No suitable host/SR")

                continue

            # ---------------------------------------------------
            # CREATE VM
            # ---------------------------------------------------
            vm_uuid = safe_ssh(
                f'xe vm-install '
                f'template="{template}" '
                f'new-name-label="{name}" '
                f'sr-uuid={sr}'
            )

            if not vm_uuid:

                print("VM creation failed")

                continue

            print(f"VM UUID: {vm_uuid}")

            # ---------------------------------------------------
            # REMOVE AFFINITY
            # ---------------------------------------------------
            safe_ssh(
                f"xe vm-param-clear "
                f"uuid={vm_uuid} "
                f"param-name=affinity"
            )

            # ---------------------------------------------------
            # DESCRIPTION
            # ---------------------------------------------------
            safe_ssh(
                f'xe vm-param-set '
                f'uuid={vm_uuid} '
                f'name-description="{desc}"'
            )

            # ---------------------------------------------------
            # CPU
            # ---------------------------------------------------
            safe_ssh(
                f'xe vm-param-set '
                f'uuid={vm_uuid} '
                f'VCPUs-max={vcpus} '
                f'VCPUs-at-startup={vcpus} '
                f'platform:cores-per-socket='
                f'{cores_per_socket}'
            )

            # ---------------------------------------------------
            # MEMORY
            # ---------------------------------------------------
            safe_ssh(
                f'xe vm-memory-limits-set '
                f'uuid={vm_uuid} '
                f'static-min={mem_bytes} '
                f'static-max={mem_bytes} '
                f'dynamic-min={mem_bytes} '
                f'dynamic-max={mem_bytes}'
            )

            # ---------------------------------------------------
            # TAGS
            # ---------------------------------------------------
            for t in tags:

                safe_ssh(
                    f'xe vm-param-add '
                    f'uuid={vm_uuid} '
                    f'param-name=tags '
                    f'param-key={t}'
                )

            # ---------------------------------------------------
            # OS DISK LABEL
            # ---------------------------------------------------
            os_vdi = safe_ssh(
                f"xe vbd-list "
                f"vm-uuid={vm_uuid} "
                f"type=Disk "
                f"params=vdi-uuid "
                f"--minimal"
            ).split(",")[0]

            safe_ssh(
                f'xe vdi-param-set '
                f'uuid={os_vdi} '
                f'name-label="{name}_OS_Disk" '
                f'name-description="{name}_OS_Disk"'
            )

            # ---------------------------------------------------
            # DATA DISKS
            # ---------------------------------------------------
            device = 1

            for size in data_disks:

                disk_name = (
                    f"{name}_Data_Disk{device}"
                )

                print(
                    f"Creating disk {disk_name}"
                )

                vdi = safe_ssh(
                    f'xe vdi-create '
                    f'sr-uuid={sr} '
                    f'name-label="{disk_name}" '
                    f'name-description="{disk_name}" '
                    f'virtual-size={size}GiB '
                    f'type=user'
                )

                if not vdi:
                    continue

                safe_ssh(
                    f'xe vbd-create '
                    f'vm-uuid={vm_uuid} '
                    f'vdi-uuid={vdi} '
                    f'device={device} '
                    f'bootable=false '
                    f'mode=RW '
                    f'type=Disk'
                )

                safe_ssh(
                    f'xe vdi-param-set '
                    f'uuid={vdi} '
                    f'name-label="{disk_name}" '
                    f'name-description="{disk_name}"'
                )

                device += 1

        # ---------------------------------------------------
        # NIC HANDLING
        # ---------------------------------------------------
        existing_vifs = get_existing_vifs(vm_uuid)

        for device, net_input in enumerate(networks):

            network_uuid = get_network(net_input)

            if not network_uuid:

                print(
                    f"Network/VLAN "
                    f"'{net_input}' not found"
                )

                continue

            # ---------------------------------------------------
            # KEEP OLD NICS SAME
            # ---------------------------------------------------
            if device in existing_vifs:

                print(
                    f"NIC {device} exists "
                    f"- keeping OLD VLAN"
                )

                continue

            # ---------------------------------------------------
            # CREATE NEW NIC
            # ---------------------------------------------------
            print(
                f"Creating NIC {device} "
                f"for {net_input}"
            )

            safe_ssh(
                f'xe vif-create '
                f'vm-uuid={vm_uuid} '
                f'network-uuid={network_uuid} '
                f'device={device}'
            )

            print(
                f"NIC {device} attached successfully"
            )

        # ---------------------------------------------------
        # START VM
        # ---------------------------------------------------
        power_state = safe_ssh(
            f"xe vm-param-get "
            f"uuid={vm_uuid} "
            f"param-name=power-state"
        )

        if power_state.lower() == "halted":

            safe_ssh(
                f"xe vm-start uuid={vm_uuid}"
            )

            print("VM started")

        print(f"{name} processed successfully")

        time.sleep(2)

    except Exception as e:

        print(
            f"\nDeployment failed for {name}"
        )

        print(str(e))

        continue


print("\nALL VM DEPLOYMENTS COMPLETED")
