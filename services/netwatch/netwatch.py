"""
Home network outage logger: probes each hop over the wired path (and over Wi-Fi straight to the AT&T gateway, when
available), records gateway health, and attributes each outage to a segment.
"""
from __future__ import annotations

import csv
import html
import http.client
import json
import os
import re
import secrets
import socket
import struct
import subprocess
import sys
import time
import urllib.request
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING
from typing import Any

if TYPE_CHECKING:
    from collections.abc import Callable

# ==================================================================================================
# Configuration
# ==================================================================================================

DECO             = os.environ.get('DECO_IP', '192.168.68.1')
ATT              = os.environ.get('ATT_IP', '192.168.1.254')
INET             = ('1.1.1.1', '8.8.8.8')
WIRED_IFACE      = os.environ.get('WIRED_IFACE', 'br0')
WIRED_PHY        = os.environ.get('WIRED_PHY', 'enp42s0')
DATA_DIR         = Path(os.environ.get('DATA_DIR', '/data'))
INTERVAL         = float(os.environ.get('INTERVAL', '5'))
GATEWAY_EVERY    = float(os.environ.get('GATEWAY_EVERY', '60'))
ROUNDS_TO_CHANGE = 2

# Ordered from most local to most remote; an incident keeps the most local verdict it observes
WIRED_VERDICTS: dict[str, str] = {
    'local':        'NAS cannot reach the Deco or anything beyond (Deco, its AT&T cable, switch, or NAS link)',
    'deco_to_att':  'Deco answers but the AT&T box does not (attic cable, AT&T LAN port, or the AT&T box)',
    'att_upstream': 'AT&T box answers but the internet does not (AT&T line, or Deco to AT&T hand-off)',
    'dns':          'Internet reachable by address but both DNS resolvers fail',
}

WIFI_FIELDS  = ('wifi_att', 'wifi_inet1', 'wifi_inet2', 'wifi_dns')
WIRED_FIELDS = ('deco', 'att', 'isp', 'inet1', 'inet2', 'dns_deco', 'dns_public')


# ==================================================================================================
# Classification
# ==================================================================================================


def classify_wired(r: dict[str, float | None]) -> str:
    """
    Attribute one probe round on the wired path to a segment

    :param r: probe name to round-trip milliseconds, or None on failure
    :return: 'ok' or a key of WIRED_VERDICTS
    """
    if (r['inet1'] is None) and (r['inet2'] is None):
        if r['att'] is not None:
            return 'att_upstream'
        return 'deco_to_att' if r['deco'] is not None else 'local'
    if (r['dns_deco'] is None) and (r['dns_public'] is None):
        return 'dns'
    return 'ok'


def classify_wifi(r: dict[str, float | None]) -> str:
    """
    Summarize one probe round on the Wi-Fi path

    :param r: probe name to round-trip milliseconds, or None on failure
    :return: 'absent', 'link_down' (AT&T box unreachable), 'inet_down', or 'ok'
    """
    if 'wifi_att' not in r:
        return 'absent'
    if r['wifi_att'] is None:
        return 'link_down'
    if (r['wifi_inet1'] is None) and (r['wifi_inet2'] is None):
        return 'inet_down'
    return 'ok'


def conclude(wired: str, wifi: Counter[str]) -> str:
    """
    Combine the wired verdict with the Wi-Fi tally of an incident

    :param wired: key of WIRED_VERDICTS
    :param wifi: count of Wi-Fi results across the bad rounds
    :return: plain-language conclusion
    """
    usual = wifi.most_common(1)[0][0] if wifi else 'absent'
    if wired == 'deco_to_att':
        if usual == 'ok':
            return 'Internet worked over Wi-Fi: suspect the attic cable, AT&T LAN port, or Deco WAN port'
        if usual == 'link_down':
            return 'AT&T box unreachable by cable AND Wi-Fi: suspect the AT&T box (or weak Wi-Fi signal)'
        if usual == 'inet_down':
            return 'Cable path and AT&T internet both failed: suspect the AT&T box or line'
    if (wired == 'local') and (usual == 'ok'):
        # A Deco that has lost its uplink can stop answering the LAN too, so its cable to the AT&T box stays a suspect
        return 'AT&T service is fine (Wi-Fi worked): suspect the Deco, its AT&T cable, switch, or NAS cable'
    if wired == 'att_upstream':
        if usual == 'ok':
            return 'Internet worked over Wi-Fi but not through the Deco: suspect the Deco or IP passthrough'
        if usual == 'inet_down':
            return 'Internet failed on both paths: AT&T box or line, not your network'
    return f'{WIRED_VERDICTS[wired]}; no usable Wi-Fi comparison'


class IncidentTracker:
    """
    Turns a stream of per-round verdicts into incidents, ignoring single blips
    """
    def __init__(self) -> None:
        self.current: dict[str, Any] | None      = None
        self._bad:    list[tuple[str, str, str]] = []
        self._good                               = 0

    def update(self, when: str, wired: str, wifi: str) -> tuple[str, dict[str, Any]] | None:
        """
        Feed one round

        :param when: ISO timestamp of the round
        :param wired: wired verdict
        :param wifi: Wi-Fi verdict
        :return: ('open', incident) or ('close', incident) on a transition, else None
        """
        if self.current is None:
            if wired == 'ok':
                self._bad.clear()
                return None

            self._bad.append((when, wired, wifi))
            if len(self._bad) < ROUNDS_TO_CHANGE:
                return None

            self.current = {
                'start':  self._bad[0][0],
                'end':    None,
                'wired':  wired,
                'rounds': Counter(),
                'wifi':   Counter(),
            }
            for _, seen_wired, seen_wifi in self._bad:
                self._add(self.current, seen_wired, seen_wifi)

            self._bad.clear()
            return 'open', self.current

        if wired != 'ok':
            self._good = 0
            self._add(self.current, wired, wifi)
            return None

        self._good += 1
        if self._good == 1:
            self.current['end'] = when
        if self._good < ROUNDS_TO_CHANGE:
            return None

        done, self.current, self._good = self.current, None, 0
        done['conclusion'] = conclude(done['wired'], done['wifi'])
        return 'close', done

    @staticmethod
    def _add(incident: dict[str, Any], wired: str, wifi: str) -> None:
        order = list(WIRED_VERDICTS)
        incident['wired'] = min(incident['wired'], wired, key=order.index)
        incident['rounds'][wired] += 1
        incident['wifi'][wifi]    += 1


# ==================================================================================================
# Probes
# ==================================================================================================


def wifi_iface() -> str | None:
    """
    Find the first wireless interface

    :return: interface name, or None if no Wi-Fi hardware is initialized
    """
    for path in sorted(Path('/sys/class/net').glob('*/wireless')):
        return path.parent.name
    return None


def ping(host: str, iface: str) -> float | None:
    """
    Send one ICMP echo through an interface

    :param host: IPv4 address
    :param iface: interface to bind to
    :return: round-trip milliseconds, or None on failure
    """
    try:
        out = subprocess.run(
            ['ping', '-n', '-c', '1', '-W', '2', '-I', iface, host],
            capture_output=True,
            text=True,
            timeout=4,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return None
    else:
        match = re.search(r'time=([\d.]+) ms', out.stdout)
        return float(match.group(1)) if out.returncode == 0 and match else None


def dns(server: str, iface: str, name: str = 'example.com') -> float | None:
    """
    Resolve an A record against a specific server through an interface

    :param server: resolver IPv4 address
    :param iface: interface to bind to
    :param name: hostname to query
    :return: round-trip milliseconds, or None on failure
    """
    ident  = secrets.randbelow(65536)
    labels = b''.join(bytes([len(p)]) + p.encode() for p in name.split('.'))
    query  = struct.pack('>HHHHHH', ident, 0x0100, 1, 0, 0, 0) + labels + b'\x00' + struct.pack('>HH', 1, 1)

    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_BINDTODEVICE, iface.encode())      # type: ignore[attr-defined]
            sock.settimeout(2)

            start = time.monotonic()
            sock.sendto(query, (server, 53))
            reply = sock.recv(512)
    except OSError:
        return None
    else:
        got, flags, _, answers = struct.unpack('>HHHH', reply[:8])
        if (got != ident) or (flags & 0x000F) or (not answers):
            return None
        return round((time.monotonic() - start) * 1000, 1)


def probe_round(pool: ThreadPoolExecutor, isp: str) -> dict[str, float | None]:
    """
    Run every probe concurrently

    :param pool: thread pool to run on
    :param isp: ISP gateway address, or an empty string while unknown (that probe is then skipped)
    :return: probe name to round-trip milliseconds, or None on failure
    """
    jobs: dict[str, tuple[Callable[[str, str], float | None], str, str]] = {
        'deco':       (ping, DECO,    WIRED_IFACE),
        'att':        (ping, ATT,     WIRED_IFACE),
        'inet1':      (ping, INET[0], WIRED_IFACE),
        'inet2':      (ping, INET[1], WIRED_IFACE),
        'dns_deco':   (dns,  DECO,    WIRED_IFACE),
        'dns_public': (dns,  INET[0], WIRED_IFACE),
    }
    if isp:
        jobs['isp'] = (ping, isp, WIRED_IFACE)
    if wlan := wifi_iface():
        jobs.update({
            'wifi_att':   (ping, ATT,     wlan),
            'wifi_inet1': (ping, INET[0], wlan),
            'wifi_inet2': (ping, INET[1], wlan),
            'wifi_dns':   (dns,  INET[0], wlan),
        })

    futures = {key: pool.submit(func, host, iface) for key, (func, host, iface) in jobs.items()}
    return {key: future.result() for key, future in futures.items()}


# ==================================================================================================
# AT&T gateway status
# ==================================================================================================


def parse_tables(page: str) -> list[list[str]]:
    """
    Extract table rows from a gateway status page

    :param page: raw HTML
    :return: rows of stripped cell text
    """
    rows: list[list[str]] = []
    for row in re.findall(r'(?is)<tr[^>]*>(.*?)</tr>', page):
        cells = re.findall(r'(?is)<t[hd][^>]*>(.*?)</t[hd]>', row)
        rows.append([' '.join(html.unescape(re.sub(r'<[^>]+>', ' ', c)).split()) for c in cells])
    return rows


def first_value(rows: list[list[str]], label: str) -> str:
    """
    Read the first value cell of the first row with a given label

    :param rows: parsed table rows
    :param label: exact text of the first cell
    :return: value text, or an empty string if absent
    """
    return next((r[1] for r in rows if len(r) > 1 and r[0] == label), '')


class _BoundConnection(http.client.HTTPConnection):
    def __init__(self, host: str, iface: str) -> None:
        super().__init__(host, timeout=30)
        self.iface = iface

    def connect(self) -> None:
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_BINDTODEVICE, self.iface.encode())    # type: ignore[attr-defined]
        self.sock.settimeout(self.timeout)
        self.sock.connect((self.host, self.port))


def fetch_page(page: str) -> tuple[str, str] | None:
    """
    Fetch a gateway status page by cable, falling back to Wi-Fi

    :param page: page name without extension
    :return: (HTML, path used), or None if both paths fail
    """
    for path, iface in (('wired', WIRED_IFACE), ('wifi', wifi_iface())):
        if iface is None:
            continue

        conn = _BoundConnection(ATT, iface)
        try:
            conn.request('GET', f'/cgi-bin/{page}.ha')
            response = conn.getresponse()
            if response.status == 200:
                return response.read().decode(errors='replace'), path
        except (OSError, http.client.HTTPException):
            continue
        finally:
            conn.close()

    return None


def isp_gateway() -> str:
    """
    Ask the AT&T box for its upstream gateway, so the address never has to be configured

    :return: IPv4 address, or an empty string if the box did not answer
    """
    result = fetch_page('broadbandstatistics')
    return first_value(parse_tables(result[0]), 'Gateway IPv4 Address') if result else ''


def parse_rx_dbm(page: str) -> str:
    """
    Read received optical power from the fiber status page

    :param page: raw HTML
    :return: power in dBm (the page reports tenths), or an empty string if absent
    """
    text  = html.unescape(re.sub(r'<[^>]+>', ' ', page))
    match = re.search(r'Rx Power\s+Currently\s+(-?\d+)', text)
    return str(int(match[1]) / 10) if match else ''


def gateway_snapshot() -> dict[str, str]:
    """
    Collect the gateway readings that matter for diagnosis

    :return: field name to value; 'reached_via' is 'none' if the gateway did not answer
    """
    snap = {'reached_via': 'none'}
    if result := fetch_page('sysinfo'):
        rows = parse_tables(result[0])
        snap.update(reached_via=result[1], uptime=first_value(rows, 'Time Since Last Reboot'))
    if result := fetch_page('broadbandstatistics'):
        rows = parse_tables(result[0])
        snap.update(
            broadband=first_value(rows, 'Broadband Connection'),
            wan_ip=first_value(rows, 'Broadband IPv4 Address'),
            pon=first_value(rows, 'PON Link Status'),
            wan_rx_errors=first_value(rows, 'Receive Errors'),
        )
    if result := fetch_page('lanstatistics'):
        rows = parse_tables(result[0])
        for key, label in (
            ('lan_tx_errors',   'Transmit Errors'),
            ('lan_tx_discards', 'Transmit Discards'),
            ('lan_rx_errors',   'Receive Errors'),
            ('lan_rx_discards', 'Receive Discards'),
        ):
            snap[key] = first_value(rows, label)

    if result := fetch_page('fiberstat'):
        snap['rx_dbm'] = parse_rx_dbm(result[0])

    try:
        snap['nas_link_changes'] = Path(f'/sys/class/net/{WIRED_PHY}/carrier_changes').read_text().strip()
    except OSError:
        snap['nas_link_changes'] = ''

    return snap


# ==================================================================================================
# Recording
# ==================================================================================================


def append_csv(path: Path, fields: list[str], row: dict[str, Any]) -> None:
    """
    Append a row, writing the header for a new file

    :param path: CSV file
    :param fields: column order
    :param row: values by column; missing columns are left empty
    """
    new = not path.exists()
    with path.open('a', newline='') as handle:
        writer = csv.DictWriter(handle, fields, extrasaction='ignore')
        if new:
            writer.writeheader()
        writer.writerow(row)


def append_json(path: Path, record: dict[str, Any]) -> None:
    """
    Append one JSON line

    :param path: JSON Lines file
    :param record: serializable record
    """
    with path.open('a') as handle:
        handle.write(json.dumps(record) + '\n')


def notify(message: str) -> None:
    """
    Publish to ntfy when configured; failures are reported and swallowed

    :param message: notification body
    """
    url, token = os.environ.get('NTFY_URL'), os.environ.get('NTFY_TOKEN')
    if not url or not token:
        return

    headers: dict[str, str] = {'Authorization': f'Bearer {token}', 'Title': 'netwatch'}

    request = urllib.request.Request(url, data=message.encode(), headers=headers)  # noqa: S310
    try:
        urllib.request.urlopen(request, timeout=5).close()  # noqa: S310
    except OSError as e:
        print(f'ntfy publish failed: {e}', file=sys.stderr, flush=True)


def record_gateway(when: str, event: str, fields: list[str]) -> None:
    """
    Take a gateway snapshot and append it

    :param when: ISO timestamp of the round that asked for it
    :param event: 'periodic', 'open', or 'close'
    :param fields: CSV column order
    """
    append_csv(DATA_DIR / 'gateway.csv', fields, {'time': when, 'event': event, **gateway_snapshot()})


def run() -> None:
    """
    Probe forever, recording samples, gateway readings, and incidents
    """
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    tracker, last_gateway, isp = IncidentTracker(), 0.0, ''

    sample_fields  = ['time', 'wired', 'wifi', *WIRED_FIELDS, *WIFI_FIELDS]
    gateway_fields = [
        'time', 'event', 'reached_via', 'uptime', 'broadband', 'pon', 'wan_ip', 'rx_dbm',
        'wan_rx_errors', 'lan_tx_errors', 'lan_tx_discards', 'lan_rx_errors', 'lan_rx_discards', 'nas_link_changes',
    ]

    # Gateway pages can take many seconds, so they are read on their own thread and never delay probing
    with ThreadPoolExecutor(max_workers=16) as pool, ThreadPoolExecutor(max_workers=1) as scraper:
        upstream = scraper.submit(isp_gateway)
        while True:
            started = time.monotonic()
            now     = datetime.now().astimezone().isoformat(timespec='seconds')
            if (not isp) and upstream.done():
                isp = upstream.result()
                if not isp:
                    upstream = scraper.submit(isp_gateway)

            results     = probe_round(pool, isp)
            wired, wifi = classify_wired(results), classify_wifi(results)
            append_csv(
                DATA_DIR / f'samples-{now[:10]}.csv',
                sample_fields,
                {'time': now, 'wired': wired, 'wifi': wifi, **results},
            )

            event = tracker.update(now, wired, wifi)
            if event or (started - last_gateway >= GATEWAY_EVERY):
                kind = event[0] if event else 'periodic'
                scraper.submit(record_gateway, now, kind, gateway_fields)
                last_gateway = started
            if event:
                kind, incident = event
                append_json(DATA_DIR / 'incidents.jsonl', {'event': kind, **incident})
                print(f'{kind}: {json.dumps(incident)}', flush=True)
                if kind == 'close':
                    notify(f'Outage {incident["start"]} to {incident["end"]}: {incident["conclusion"]}')

            time.sleep(max(0.0, INTERVAL - (time.monotonic() - started)))


def report() -> None:
    """
    Print every recorded incident
    """
    path    = DATA_DIR / 'incidents.jsonl'
    records = [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []
    closed  = {r['start']: r for r in records if r['event'] == 'close'}

    opened = [r for r in records if r['event'] == 'open']
    if not opened:
        print('No incidents recorded.')

    for record in opened:
        if done := closed.get(record['start']):
            # Recomputed from the tallies, so a corrected rule also applies to outages already recorded
            conclusion = conclude(done['wired'], Counter(done['wifi']))
            print(f'{done["start"]} -> {done["end"]}  [{done["wired"]}]  {conclusion}')
        else:
            print(f'{record["start"]} -> (no recovery recorded)  [{record["wired"]}]')


if __name__ == '__main__':
    report() if sys.argv[1:] == ['report'] else run()
