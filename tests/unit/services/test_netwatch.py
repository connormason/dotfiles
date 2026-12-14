"""
Tests for netwatch classification, incident tracking, and gateway parsing
"""
from __future__ import annotations

import configparser
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import jinja2
import pytest

import netwatch

ALL_UP    = dict.fromkeys(netwatch.WIRED_FIELDS, 1.0)
REPO_ROOT = Path(__file__).resolve().parents[3]


# ==================================================================================================
# Helpers
# ==================================================================================================


def _render_connection(psk: str) -> str:
    """
    Render the role's NetworkManager keyfile with plain Jinja
    """
    path     = REPO_ROOT / 'roles' / 'netwatch' / 'templates' / 'att-probe.nmconnection.j2'
    template = jinja2.Template(path.read_text(encoding='utf-8'), undefined=jinja2.StrictUndefined)

    return template.render(
        netwatch_wifi_iface='wlan0',
        netwatch_wifi_ssid='gateway',
        netwatch_wifi_psk=psk,
        netwatch_wifi_band='bg',
        netwatch_wifi_route_table=100,
    )


# ==================================================================================================
# Unit tests
# ==================================================================================================


class TestWifiConnection:
    """
    Tests for roles/netwatch/templates/att-probe.nmconnection.j2
    """
    def test_routes_stay_out_of_the_main_table(self) -> None:
        """
        The link keeps its routes in its own table, selected only by interface
        """
        parser = configparser.ConfigParser(interpolation=None)
        parser.read_string(_render_connection('passphrase'))

        assert parser['ipv4']['route-table']   == '100'
        assert parser['ipv4']['routing-rule1'] == 'priority 1000 oif wlan0 table 100'
        assert parser['ipv6']['method']        == 'disabled'

    def test_backslashes_in_the_passphrase_are_escaped(self) -> None:
        """
        Keyfiles treat a backslash as an escape, so each one is doubled
        """
        assert 'psk=pass\\\\word1\n' in _render_connection('pass\\word1')


class TestProbeRound:
    """
    Tests for probe_round
    """
    @pytest.mark.parametrize(('isp', 'probed'), [('', False), ('203.0.113.1', True)])
    def test_isp_probe_waits_for_an_address(self, monkeypatch: pytest.MonkeyPatch, isp: str, probed: bool) -> None:
        """
        The ISP gateway is probed only once the AT&T box has reported it
        """
        monkeypatch.setattr(netwatch, 'ping',       lambda _host,   _iface: 1.0)
        monkeypatch.setattr(netwatch, 'dns',        lambda _server, _iface: 1.0)
        monkeypatch.setattr(netwatch, 'wifi_iface', lambda: None)

        with ThreadPoolExecutor() as pool:
            assert ('isp' in netwatch.probe_round(pool, isp)) is probed


class TestClassifyWired:
    """
    Tests for classify_wired
    """
    @pytest.mark.parametrize(
        ('down', 'expected'),
        [
            ((),                                'ok'),
            (('att',),                          'ok'),
            (('inet1',),                        'ok'),
            (('dns_deco',),                     'ok'),
            (('dns_deco', 'dns_public'),        'dns'),
            (('inet1', 'inet2'),                'att_upstream'),
            (('inet1', 'inet2', 'att'),         'deco_to_att'),
            (('inet1', 'inet2', 'att', 'deco'), 'local'),
        ],
    )
    def test_verdict(self, down: tuple[str, ...], expected: str) -> None:
        """
        Each failure pattern maps to its segment
        """
        assert netwatch.classify_wired({**ALL_UP, **dict.fromkeys(down)}) == expected


class TestClassifyWifi:
    """
    Tests for classify_wifi
    """
    @pytest.mark.parametrize(
        ('results', 'expected'),
        [
            ({},                                                         'absent'),
            ({'wifi_att': None, 'wifi_inet1': None, 'wifi_inet2': None}, 'link_down'),
            ({'wifi_att': 2.0,  'wifi_inet1': None, 'wifi_inet2': None}, 'inet_down'),
            ({'wifi_att': 2.0,  'wifi_inet1': 9.0,  'wifi_inet2': None}, 'ok'),
        ],
    )
    def test_verdict(self, results: dict[str, float | None], expected: str) -> None:
        """
        Wi-Fi results distinguish a dead link from a dead internet
        """
        assert netwatch.classify_wifi(results) == expected


class TestIncidentTracker:
    """
    Tests for IncidentTracker
    """
    def test_single_blip_is_ignored(self) -> None:
        """
        One bad round opens nothing
        """
        tracker = netwatch.IncidentTracker()
        assert tracker.update('t0', 'att_upstream', 'ok') is None
        assert tracker.update('t1', 'ok',           'ok') is None
        assert tracker.update('t2', 'att_upstream', 'ok') is None

    def test_open_and_close(self) -> None:
        """
        An incident keeps its first bad time, first recovery time, and most local verdict
        """
        tracker = netwatch.IncidentTracker()
        tracker.update('t0', 'att_upstream', 'ok')

        opened = tracker.update('t1', 'deco_to_att', 'ok')
        assert opened is not None
        assert opened[0] == 'open'
        assert tracker.update('t2', 'ok', 'ok') is None

        closed = tracker.update('t3', 'ok', 'ok')
        assert closed is not None

        kind, incident = closed
        assert (kind, incident['start'], incident['end'], incident['wired']) == ('close', 't0', 't2', 'deco_to_att')
        assert 'attic cable' in incident['conclusion']


class TestConclude:
    """
    Tests for conclude
    """
    def test_both_paths_down_blames_att(self) -> None:
        """
        Failure on both paths points at AT&T
        """
        assert 'not your network' in netwatch.conclude('att_upstream', Counter(inet_down=3))

    def test_deco_unreachable_but_wifi_fine_clears_att(self) -> None:
        """
        Working Wi-Fi during a local outage rules AT&T's service out, but not the Deco's cable to the AT&T box
        """
        conclusion = netwatch.conclude('local', Counter(ok=4))
        assert 'AT&T service is fine' in conclusion
        assert 'its AT&T cable'       in conclusion

    def test_without_wifi(self) -> None:
        """
        Absent Wi-Fi is stated rather than guessed around
        """
        assert 'no usable Wi-Fi' in netwatch.conclude('deco_to_att', Counter(absent=3))


class TestParseRxDbm:
    """
    Tests for parse_rx_dbm
    """
    def test_entities_between_words(self) -> None:
        """
        The gateway separates the label and value with non-breaking spaces
        """
        assert netwatch.parse_rx_dbm('<h1>Rx Power&nbsp;&nbsp;Currently -165</h1>') == '-16.5'
        assert netwatch.parse_rx_dbm('<h1>Tx Power</h1>') == ''


class TestParsing:
    """
    Tests for parse_tables and first_value
    """
    def test_first_value(self) -> None:
        """
        The first matching row wins, so IPv4 counters are not overwritten by IPv6
        """
        page = (
            '<table><tr><th>Receive Errors</th><td>\n3 </td></tr>'
            '<tr><th>Receive Errors</th><td>9</td></tr></table>'
        )
        rows = netwatch.parse_tables(page)

        assert netwatch.first_value(rows, 'Receive Errors') == '3'
        assert netwatch.first_value(rows, 'Missing')        == ''
