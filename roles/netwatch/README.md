[Project Root](../../README.md) > [Roles](../README.md) > **netwatch**

# netwatch

Gives the [`netwatch`](../../services/README.md#netwatch) outage logger a second path to the internet: a Wi-Fi link from
the NAS straight to the AT&T gateway, bypassing the cable between the gateway and the home router.

The role installs the Wi-Fi firmware, reloads the driver if no wireless interface exists, and writes a NetworkManager
connection named `att-probe`. The connection's routes live in a separate routing table consulted only by traffic bound
to the wireless interface, so the NAS keeps using the cable for everything else.

It does nothing until the inventory sets `netwatch_wifi_ssid`.

| Variable                         | Default                 | Purpose                                    |
| -------------------------------- | ----------------------- | ------------------------------------------ |
| `netwatch_wifi_ssid`             | `""`                    | Network name of the AT&T gateway           |
| `netwatch_wifi_psk`              | `""`                    | Its passphrase; vault-encrypt it           |
| `netwatch_wifi_band`             | `bg`                    | `bg` for 2.4 GHz (longer range), `a` for 5 |
| `netwatch_wifi_route_table`      | `100`                   | Routing table for the link                 |
| `netwatch_wifi_module`           | `mt7921e`               | Driver to reload after installing firmware |
| `netwatch_wifi_firmware_package` | `firmware-misc-nonfree` | Package carrying the firmware              |

While connected, services the NAS publishes are also reachable from the gateway's Wi-Fi network.
