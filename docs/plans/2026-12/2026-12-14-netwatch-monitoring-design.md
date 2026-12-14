# netwatch monitoring: design

## Problem

Whole-home internet outages. Path: fiber -> AT&T BGW320 (IP passthrough) -> long cable through the attic -> TP-Link
Deco router -> switches -> NAS. The cable is suspected.

## Design

- `services/netwatch`: probe logger with host networking. Wired probes cross every segment; Wi-Fi probes skip the attic
  cable and the Deco, so a disagreement between the two locates the fault.
- `services/smokeping`: latency and loss graphs per hop, at `smokeping.local`.
- `roles/netwatch`: Wi-Fi firmware and a NetworkManager link whose routes sit in table 100, so the NAS's default route,
  containers and Tailscale stay on the cable. Inert until the inventory names the network.
- ntfy: recovery notices go to the existing `nas-alerts` topic. Phones reach the server over the tailnet on port 8443.

## Teardown

Once the fault is found, disable both services (see `services/README.md`), remove the role from the playbook, and delete
the `att-probe` connection with `nmcli connection delete att-probe`.
