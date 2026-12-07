# Lab

The lab is one disposable VM, its firewall rules and the application recipes.

| Folder | Content |
| --- | --- |
| `lab/vm/` | The scripts that make, start and stop the VM. They run on the Mac. One script, `guest-prepare.sh`, runs in the VM and installs the tools. |
| `lab/network/` | The firewall rules, the local host names and the server budget. They apply in the VM. |
| `lab/apps/` | One Compose recipe for each application |
| `lab/state/` | The VM disk, the SSH key and the application data. Git ignores this folder. |

## The VM

A Debian 13 ARM64 cloud image under QEMU with Apple Hypervisor acceleration.
Each experiment runs in this VM: the application containers, the headless Chromium and the WAN firewall.
Nothing here changes the firewall of the developer host.

## Requirements

A Mac with Apple Silicon and these commands: `qemu-system-aarch64` (`brew install qemu`), `curl`, `shasum`, `ssh`, `rsync`, `hdiutil`.
Keep about 8 GiB of disk free. The base image is 410 MiB.

## Commands

Run each command on the Mac, in the repository root.

```sh
lab/vm/prepare.sh       # download and verify the pinned image, make the disk, the SSH key and the cloud-init seed
lab/vm/start.sh         # boot in the background, then wait for SSH and cloud-init
lab/vm/sync.sh push     # copy this checkout to /home/lab/offkeep-lab in the VM
lab/vm/ssh.sh 'cd offkeep-lab && lab/vm/guest-prepare.sh kiwix'   # install the tools, then prepare each named application
lab/vm/sync.sh pull     # copy each experiments/<name>/results/ folder to the Mac
lab/vm/stop.sh
```

`prepare.sh` deletes the VM disk and makes a new one. All VM state is in `lab/state/vm/`, which Git ignores.

The disk uses `discard=unmap`. After you delete large files in the VM, run `lab/vm/ssh.sh 'sudo fstrim -v /'` to give the space back to the Mac.
A restart of the VM stops the containers. `/tmp` in the VM is in memory, so its files do not stay after a restart.

## Network

QEMU uses user-mode networking. Only SSH is forwarded, on `127.0.0.1:2223` of the Mac.

| Address in the VM | Meaning |
| --- | --- |
| `10.0.2.2` | The Mac host |
| `10.0.2.3` | The DNS forwarder |
| The rest of `10.0.2.0/24` | NAT to the internet |

The isolation rules treat all of `10.0.2.0/24` as WAN. The only exception is the SSH reply to `10.0.2.2`, which keeps the control channel open.

`lab/network/isolation.sh` loads `lab/network/isolation.nft` as the table `inet offkeep_lab`. The table has output and forward hooks, so it covers the VM and each container.

| Mode | Effect |
| --- | --- |
| `observe` | Logs each new WAN connection. Use it for N0. |
| `isolate` | Logs and drops each WAN connection, then clears the connection table. Use it for N1. |
| `off` | Removes the table |

The script runs only if `/etc/offkeep-lab-vm` exists. Cloud-init writes that file only in this VM.

## Applications

| Recipe | Used by | What it does |
| --- | --- | --- |
| `lab/apps/kiwix/` | `detect`, `analytics`, `updates` | `kiwix-serve` 3.8.2 serves each archive in `lab/state/apps/kiwix/serve/` on port 8090. Each runner puts only its own archives there. `updates` uses only the `kiwix-serve` program of the image. |
| `lab/apps/caddy/` | `analytics` | Caddy 2.10.2 in front of `kiwix-serve`, at `http://kiwix.lab/`. It writes the JSON access log that the 2 analytics tools read. It also serves Matomo. |
| `lab/apps/offspot/` | `analytics` | Offspot Metrics 0.3.1, as shipped, at `http://metrics.lab:8085/`. One package for each corpus archive. |
| `lab/apps/matomo/` | `analytics` | Matomo 5.14.3 with MariaDB 11.8.8 in a lean configuration, at `http://matomo.lab:8084/` |

Each recipe has a `prepare.sh`. It gets the pinned images while the VM is connected. `lab/vm/guest-prepare.sh` runs it for each application that you name.
`lab/apps/accounts.env` holds one synthetic administrator account. It is for this VM only.

`lab/network/hosts` gives the 3 local names. Caddy and Offspot Metrics select a site by its name.
`lab/network/labserver.slice` is the server budget of `analytics`: 4 CPU and 4 GiB with no swap.

## Verified on 2026-12-04

| Probe | `observe` | `isolate` |
| --- | --- | --- |
| VM to `1.1.1.1:443` | Open | Blocked |
| VM to DNS for `example.org` | Resolves | Blocked |
| Container to `1.1.1.1:443` | Open | Blocked |
