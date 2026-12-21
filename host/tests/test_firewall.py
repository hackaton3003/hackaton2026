"""host/lib/common.sh allowlist against the real nft, in a throwaway user + network namespace (D111, ENV-5, §9).

No root needed: `unshare -rn` gives the test its own empty netfilter. Skipped where nft or user namespaces are
missing. Checks that the ruleset loads, that nft_table_ok accepts it only for mailnet's current bridge and only
with every drop in place, and that the pull sets open and close together.
"""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

HOST = Path(__file__).resolve().parents[1]
COMMON = HOST / "lib" / "common.sh"


def _ns_ok() -> bool:
    if not shutil.which("nft") or not shutil.which("unshare"):
        return False
    return subprocess.run(["unshare", "-rn", "nft", "list", "ruleset"], capture_output=True).returncode == 0


pytestmark = pytest.mark.skipif(not _ns_ok(), reason="needs nft and unprivileged user namespaces")


def conflist(bridge="nerdctl1", extra_bridge=False) -> str:
    plugins = [{"type": "bridge", "bridge": bridge, "ipam": {"type": "host-local"}}, {"type": "firewall"}]
    if extra_bridge:
        plugins.append({"type": "bridge", "bridge": "other0"})
    return json.dumps({"cniVersion": "1.0.0", "name": "mailnet", "plugins": plugins})


@pytest.fixture
def cni(tmp_path):
    d = tmp_path / "cni"
    d.mkdir()
    (d / "nerdctl-mailnet.conflist").write_text(conflist(), encoding="utf-8")
    return d


def ns(cni: Path, script: str) -> subprocess.CompletedProcess:
    """Run bash with common.sh sourced, in a fresh user + network namespace."""
    return subprocess.run(["unshare", "-rn", "bash", "-c", f'. "{COMMON}"; {script}'],
                          env={"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "CNI_NETCONF": str(cni)},
                          capture_output=True, text=True, timeout=20)


def test_ruleset_loads_and_is_ok(cni):
    r = ns(cni, "nft_apply_rules && nft_table_ok && nft list table inet mailsentinel")
    assert r.returncode == 0, r.stderr
    fwd = r.stdout
    assert 'iifname "nerdctl1" meta nfproto ipv6 counter packets 0 bytes 0 drop' in fwd
    assert 'iifname "nerdctl1" ip saddr != 10.89.0.0/24 counter packets 0 bytes 0 drop' in fwd
    assert 'iifname "nerdctl1" ip saddr != 10.89.0.2 ip daddr @google4 tcp dport 443 accept' in fwd
    assert 'oifname "nerdctl1" counter packets 0 bytes 0 drop' in fwd
    # DNS only for a pulling Ollama (pull4), never for the VM's subnet as such
    dns = [line.strip() for line in fwd.splitlines() if "dport 53" in line]
    assert dns and all("ip saddr @pull4" in line for line in dns)


def test_spoof_and_ipv6_drops_come_before_any_accept(cni):
    r = ns(cni, "nft_apply_rules && nft list chain inet mailsentinel forward")
    assert r.returncode == 0, r.stderr
    rules = [line.strip() for line in r.stdout.splitlines() if "nerdctl1" in line]
    assert rules[0].startswith('iifname "nerdctl1" meta nfproto ipv6')
    assert rules[1].startswith('iifname "nerdctl1" ip saddr != 10.89.0.0/24')
    first_accept = next(i for i, line in enumerate(rules) if line.endswith("accept"))
    assert first_accept == 2


@pytest.mark.parametrize("rule", [
    'iifname "nerdctl1" meta nfproto ipv6',
    'iifname "nerdctl1" ip saddr != 10.89.0.0/24',
    'oifname "nerdctl1" counter',
])
def test_table_not_ok_when_a_forward_drop_is_missing(cni, rule):
    script = (f"nft_apply_rules; h=$(nft -a list chain inet mailsentinel forward | grep -F '{rule}' "
              "| sed -E 's/.*# handle ([0-9]+)$/\\1/'); nft delete rule inet mailsentinel forward handle $h; "
              "nft_table_ok")
    assert ns(cni, script).returncode == 1


def test_table_not_ok_for_another_bridge_or_without_config(cni):
    conf = cni / "nerdctl-mailnet.conflist"
    assert ns(cni, f"nft_apply_rules; echo '{conflist('nerdctl2')}' > '{conf}'; nft_table_ok").returncode == 1
    assert ns(cni, f"nft_apply_rules; rm '{conf}'; nft_table_ok").returncode == 1
    assert ns(cni, "nft_table_ok").returncode == 1  # no table at all


@pytest.mark.parametrize("content", [
    conflist("br;drop"), conflist("x" * 16), conflist(extra_bridge=True), '{"plugins": []}', "not json",
])
def test_bridge_name_must_be_one_sane_name(cni, content):
    (cni / "nerdctl-mailnet.conflist").write_text(content, encoding="utf-8")
    r = ns(cni, "mailnet_bridge || { echo FAIL; exit 1; }; nft_apply_rules")
    assert r.returncode == 1 and "FAIL" in r.stdout


def test_symlinked_config_is_refused(cni, tmp_path):
    real = tmp_path / "elsewhere.conflist"
    real.write_text(conflist(), encoding="utf-8")
    conf = cni / "nerdctl-mailnet.conflist"
    conf.unlink()
    conf.symlink_to(real)
    assert ns(cni, "mailnet_bridge").returncode == 1


def test_pull_opens_https_and_dns_for_ollama_only_and_flush_closes_both(cni, tmp_path):
    # upstream_dns reads the host's resolv.conf; stub it so the test doesn't depend on this PC's DNS setup.
    script = ("nft_apply_rules; upstream_dns() { echo 192.0.2.53; }; nft_open_pull; "
              "nft list set inet mailsentinel pull4; nft list set inet mailsentinel dns4; echo ---; "
              "nft_flush_sets; nft list set inet mailsentinel pull4; nft list set inet mailsentinel dns4")
    r = ns(cni, script)
    assert r.returncode == 0, r.stderr
    opened, closed = r.stdout.split("---")
    assert "10.89.0.2" in opened and "192.0.2.53" in opened
    assert "elements" not in closed


def test_unknown_bridge_loads_the_fallback_drops_and_fails(cni):
    """Security LOW 1 (D113): an nftables restart without the CNI config never leaves mailnet open."""
    (cni / "nerdctl-mailnet.conflist").unlink()
    r = ns(cni, "nft_apply_rules; echo rc=$?; nft list table inet mailsentinel; nft_table_ok || echo NOT-OK")
    assert "rc=1" in r.stdout and "NOT-OK" in r.stdout
    assert "ip saddr 10.89.0.0/24 counter packets 0 bytes 0 drop" in r.stdout
    assert "ip daddr 10.89.0.0/24 counter packets 0 bytes 0 drop" in r.stdout
    # code review (D114): IPv6 on nerdctl's bridges is dropped too, as in the real table (D111)
    for rule in ('iifname "br-*" meta nfproto ipv6 counter packets 0 bytes 0 drop',
                 'oifname "nerdctl*" meta nfproto ipv6 counter packets 0 bytes 0 drop'):
        assert rule in r.stdout


def test_pull_refuses_without_upstream_dns(cni):
    r = ns(cni, "nft_apply_rules; upstream_dns() { :; }; nft_open_pull || echo REFUSED; "
                "nft list set inet mailsentinel pull4")
    assert "REFUSED" in r.stdout and "elements" not in r.stdout
