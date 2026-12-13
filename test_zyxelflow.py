#!/usr/bin/env python3
"""Offline unit tests for ZyxelFlow (stdlib unittest, no live device).

Covers the vendor telnet form automation added in v1.6.8:
  * parse_telnet_form  - locate the RemMagTELNET form (named + fallback)
  * WebUI.telnet_payload - exact POST body the vendor save JS reproduces
  * WebUI.enable_telnet  - POST + page read-back confirmation
  * WebUI.telnet_state   - read-only form snapshot

Everything runs against an in-memory fake device: WebUI.req is swapped for a
stateful stub, so no socket is ever opened and nothing on the real ODU is
touched.  Run with:  python -m unittest test_zyxelflow -v
"""
import os
import re
import shutil
import subprocess
import unittest

import ZyxelFlow as zf


def find_posix_bash():
    """Return a bash that passes -c scripts to the shell verbatim.

    On Windows ``shutil.which("bash")`` may resolve to WSL's bash.exe, which
    can mangle a ``-c`` script passed through the Windows launcher; Git Bash
    is native and reliable, so prefer it and probe each candidate first.
    """
    cands = []
    for p in (r"C:\Program Files\Git\usr\bin\bash.exe",
              r"C:\Program Files\Git\bin\bash.exe",
              shutil.which("bash"),
              shutil.which("sh")):
        if p and p not in cands and os.path.exists(p):
            cands.append(p)
    probe = 'f() { echo "[$1]"; }\nf Airtel\n'
    for b in cands:
        try:
            out = subprocess.check_output(
                [b, "-c", probe], universal_newlines=True,
                stderr=subprocess.DEVNULL)
        except (OSError, subprocess.SubprocessError):
            continue
        if "[Airtel]" in out:
            return b
    return None


def telnet_html(selected_iface: str = "Disable") -> str:
    """Render a RemMagTELNET.cgi page with `selected_iface` chosen.

    Mirrors the real vendor page's shape closely enough for FormParser:
    a named form, the three preserved hidden fields, the interface <select>,
    the radioFlag radios, and eight blank txttelnetip slots.
    """
    opts = []
    for val in ("Disable", "LAN", "WAN", "Both"):
        sel = " selected" if val == selected_iface else ""
        opts.append('<option value="%s"%s>%s</option>' % (val, sel, val))
    ip_inputs = "\n".join(
        '<input type="text" name="txttelnetip%d" value="">' % i
        for i in range(1, 9)
    )
    return """
    <html><body>
    <form name="RemMagTELNET" action="/cgi-bin/RemMagTELNET.cgi" method="post">
      <input type="hidden" name="RemMagTELNET_H" value="0">
      <input type="hidden" name="PageNum" value="7">
      <input type="hidden" name="Activate_H" value="1">
      <input type="hidden" name="Application_H" value="TELNET">
      <select name="TELNETAccessInterface">%s</select>
      <input type="radio" name="radioFlag" value="0" checked>
      %s
      <input type="radio" name="CommonActivateRDO" value="Yes">
      <input type="radio" name="CommonDisActivateRDO" value="No" checked>
      <input type="submit" name="btntelnet1" value="all">
    </form>
    </body></html>
    """ % ("".join(opts), ip_inputs)


class FakeDevice:
    """Stateful stand-in for the vendor CGI.

    GET  (data is None)  -> render the current telnet page.
    POST (data is a dict) -> record it and apply TELNETAccessInterface, so a
    subsequent GET reflects the change (exercises the read-back path).
    """

    def __init__(self, iface: str = "Disable"):
        self.iface = iface
        self.last_post = None
        self.get_paths = []
        self.post_paths = []

    def req(self, path, data=None, ajax=False, timeout=15):
        if data is not None:
            self.post_paths.append(path)
            self.last_post = dict(data)
            self.iface = data.get("TELNETAccessInterface", self.iface)
            return ""  # vendor returns a short ajax ack, body unused
        self.get_paths.append(path)
        return telnet_html(self.iface)


def make_api(iface="Disable"):
    api = zf.WebUI("192.0.2.1")  # TEST-NET-1, never routed
    dev = FakeDevice(iface)
    api.req = dev.req  # swap the only method that would touch the network
    return api, dev


class ParseTelnetFormTests(unittest.TestCase):
    def test_named_form_found(self):
        form = zf.parse_telnet_form(telnet_html("LAN"))
        self.assertIsNotNone(form)
        self.assertEqual(form["fields"]["TELNETAccessInterface"], "LAN")
        self.assertEqual(form["fields"]["PageNum"], "7")

    def test_selected_option_read_back(self):
        self.assertEqual(
            zf.parse_telnet_form(telnet_html("WAN"))["fields"]["TELNETAccessInterface"],
            "WAN",
        )

    def test_fallback_unnamed_form(self):
        html = (
            '<form id="x"><select name="TELNETAccessInterface">'
            '<option value="LAN" selected>LAN</option></select></form>'
        )
        form = zf.parse_telnet_form(html)
        self.assertIsNotNone(form)
        self.assertEqual(form["fields"]["TELNETAccessInterface"], "LAN")

    def test_no_telnet_form_returns_none(self):
        self.assertIsNone(zf.parse_telnet_form("<html><form name='x'></form></html>"))


class TelnetPayloadTests(unittest.TestCase):
    def test_core_fields(self):
        api, _ = make_api("Disable")
        p = api.telnet_payload("LAN")
        self.assertEqual(p["RemMagTELNET_H"], "1")
        self.assertEqual(p["TELNETAccessInterface"], "LAN")
        self.assertEqual(p["btntelnet1"], "all")
        self.assertEqual(p["radioFlag"], "1")
        self.assertEqual(p["CommonActivateRDO"], "Yes")
        self.assertEqual(p["CommonDisActivateRDO"], "No")

    def test_hidden_fields_preserved_from_page(self):
        api, _ = make_api("Disable")
        p = api.telnet_payload("LAN")
        self.assertEqual(p["PageNum"], "7")
        self.assertEqual(p["Activate_H"], "1")
        self.assertEqual(p["Application_H"], "TELNET")

    def test_all_eight_ip_slots_defaulted(self):
        api, _ = make_api("Disable")
        p = api.telnet_payload("LAN")
        for i in range(1, 9):
            self.assertEqual(p["txttelnetip%d" % i], "0.0.0.0")

    def test_service_port_not_posted(self):
        # The vendor JS comments TELNETservicePort out; we must not send it.
        api, _ = make_api("Disable")
        self.assertNotIn("TELNETservicePort", api.telnet_payload("LAN"))

    def test_interface_passthrough(self):
        api, _ = make_api("Disable")
        for iface in ("LAN", "WAN", "Both", "Disable"):
            self.assertEqual(
                api.telnet_payload(iface)["TELNETAccessInterface"], iface
            )

    def test_payload_build_is_read_only(self):
        # Building the payload must only GET, never POST.
        api, dev = make_api("Disable")
        api.telnet_payload("LAN")
        self.assertEqual(dev.post_paths, [])
        self.assertTrue(all("RemMagTELNET" in p for p in dev.get_paths))


class EnableTelnetTests(unittest.TestCase):
    def test_enable_posts_and_reads_back(self):
        api, dev = make_api("Disable")
        result = api.enable_telnet("LAN")
        self.assertEqual(result, "LAN")  # page reads back the new interface
        self.assertEqual(dev.last_post["TELNETAccessInterface"], "LAN")
        self.assertEqual(dev.last_post["RemMagTELNET_H"], "1")
        self.assertIn("/cgi-bin/RemMagTELNET.cgi", dev.post_paths)

    def test_enable_targets_the_telnet_cgi_only(self):
        api, dev = make_api("Disable")
        api.enable_telnet("LAN")
        self.assertTrue(all("RemMagTELNET.cgi" in p for p in dev.post_paths))

    def test_telnet_state_is_read_only(self):
        api, dev = make_api("LAN")
        state = api.telnet_state()
        self.assertEqual(state["TELNETAccessInterface"], "LAN")
        self.assertEqual(dev.post_paths, [])  # no POST on a state read


def make_cfg(**over):
    """Minimal Cfg for offline logic tests (no network, no config file)."""
    cfg = zf.Cfg(
        host="192.0.2.1", web_pass="serial123", root_pass="", serial="serial123",
        code="", key="", ssh_tool="ssh", port=22, yes=True, dry=False,
        color="never", ascii_mode=True,
    )
    for k, v in over.items():
        setattr(cfg, k, v)
    return cfg


def _diag(tok, uid="0", set_="md5", r1="$", a1="$", rh=34, ah=34):
    return (
        "ZF_%s_DIAG uid=%s set=%s rh=%d ah=%d r1=%s a1=%s link=file ssh=0\n"
        "ZF_%s_DONE\n" % (tok, uid, set_, rh, ah, r1, a1, tok)
    )


class TelnetRepairResultNoProbeTests(unittest.TestCase):
    """The reorder's validator path: set root password BEFORE SSH is up, so
    probe_ssh=False must confirm the shadow write WITHOUT probing SSH."""

    def setUp(self):
        self._save = zf.save_config
        self._probe = zf.ssh_login_probe
        self._ascii = zf.ASCII
        zf.ASCII = True  # ASCII [ok]/[x] markers: deterministic + cp1252-safe
        zf.save_config = lambda *a, **k: None

        def _no_probe(*a, **k):
            raise AssertionError("ssh_login_probe must not run when probe_ssh=False")

        zf.ssh_login_probe = _no_probe

    def tearDown(self):
        zf.save_config = self._save
        zf.ssh_login_probe = self._probe
        zf.ASCII = self._ascii

    def test_good_run_returns_true_without_ssh_probe(self):
        tok = "DEAD"
        self.assertTrue(
            zf._telnet_repair_result(make_cfg(), _diag(tok), tok, "telnet :23",
                                     probe_ssh=False)
        )

    def test_not_root_fails(self):
        tok = "BEEF"
        self.assertFalse(
            zf._telnet_repair_result(make_cfg(), _diag(tok, uid="1000"), tok,
                                     "telnet :23", probe_ssh=False)
        )

    def test_hash_not_written_fails(self):
        tok = "F00D"
        self.assertFalse(
            zf._telnet_repair_result(make_cfg(), _diag(tok, set_="none", r1="*",
                                                       a1="*"), tok,
                                     "telnet :23", probe_ssh=False)
        )

    def test_script_did_not_finish_fails(self):
        tok = "CAFE"
        out = "ZF_%s_DIAG uid=0 set=md5 rh=34 ah=34 r1=$ a1=$ link=file ssh=0\n" % tok
        self.assertFalse(
            zf._telnet_repair_result(make_cfg(), out, tok, "telnet :23",
                                     probe_ssh=False)
        )


class AuthLockoutPauseTests(unittest.TestCase):
    """The deploy backoff: pause out the stock auth lockout before retrying a
    write, instead of opening another login straight into the lockout."""

    def setUp(self):
        self._remaining = zf.auth_lock_remaining
        self._sleep = zf.time.sleep
        self._ascii = zf.ASCII
        zf.ASCII = True
        self.slept = []
        zf.time.sleep = lambda s: self.slept.append(s)

    def tearDown(self):
        zf.auth_lock_remaining = self._remaining
        zf.time.sleep = self._sleep
        zf.ASCII = self._ascii

    def test_waits_when_locked(self):
        zf.auth_lock_remaining = lambda host, timeout=2.0: 20.0
        cfg = make_cfg()
        cfg._login_fail_at = 999.0
        self.assertTrue(zf.auth_lockout_pause(cfg, "write x"))
        self.assertEqual(len(self.slept), 1)
        self.assertAlmostEqual(self.slept[0], 21.0, places=3)
        self.assertEqual(cfg._login_fail_at, 0.0)  # cleared so retry re-probes

    def test_wait_is_capped(self):
        zf.auth_lock_remaining = lambda host, timeout=2.0: 300.0
        self.assertTrue(zf.auth_lockout_pause(make_cfg()))
        self.assertEqual(self.slept[0], zf.LOCKOUT_WAIT_CAP)

    def test_no_wait_when_unlocked(self):
        zf.auth_lock_remaining = lambda host, timeout=2.0: 0.0
        self.assertFalse(zf.auth_lockout_pause(make_cfg()))
        self.assertEqual(self.slept, [])

    def test_no_wait_in_dry_run(self):
        zf.auth_lock_remaining = lambda host, timeout=2.0: 20.0
        self.assertFalse(zf.auth_lockout_pause(make_cfg(dry=True)))
        self.assertEqual(self.slept, [])


class AuthLockoutDrainTests(unittest.TestCase):
    """The deploy fix: drain the whole lockout (poll to zero) before spending a
    login, so a stage's opening batch does not time out and cascade into a
    per-file retry storm."""

    def setUp(self):
        self._remaining = zf.auth_lock_remaining
        self._sleep = zf.time.sleep
        self._ascii = zf.ASCII
        zf.ASCII = True
        self.slept = []
        zf.time.sleep = lambda s: self.slept.append(s)

    def tearDown(self):
        zf.auth_lock_remaining = self._remaining
        zf.time.sleep = self._sleep
        zf.ASCII = self._ascii

    def test_drains_across_multiple_windows(self):
        # Countdown that only clears after two polled windows.
        seq = [30.0, 12.0, 0.0]
        zf.auth_lock_remaining = lambda host, timeout=2.0: seq.pop(0) if seq else 0.0
        cfg = make_cfg()
        cfg._login_fail_at = 5.0
        self.assertTrue(zf.auth_lockout_drain(cfg))
        self.assertEqual(len(self.slept), 2)      # waited two windows to reach 0
        self.assertEqual(cfg._login_fail_at, 0.0)  # cleared for the retry

    def test_no_wait_when_unlocked(self):
        zf.auth_lock_remaining = lambda host, timeout=2.0: 0.0
        self.assertFalse(zf.auth_lockout_drain(make_cfg()))
        self.assertEqual(self.slept, [])

    def test_each_window_is_capped(self):
        seq = [300.0, 0.0]
        zf.auth_lock_remaining = lambda host, timeout=2.0: seq.pop(0) if seq else 0.0
        self.assertTrue(zf.auth_lockout_drain(make_cfg()))
        self.assertEqual(self.slept[0], zf.LOCKOUT_WAIT_CAP)

    def test_no_wait_in_dry_run(self):
        zf.auth_lock_remaining = lambda host, timeout=2.0: 30.0
        self.assertFalse(zf.auth_lockout_drain(make_cfg(dry=True)))
        self.assertEqual(self.slept, [])


class ApnExplicitRoundTripTests(unittest.TestCase):
    """The carrier-agnostic pSIM APN: an explicitly pinned APN persists across
    save/apply; an un-pinned (auto-detect) unit never gets marked explicit, so
    the device picks the carrier from the IMSI (Jio/VI/BSNL/Airtel)."""

    def setUp(self):
        self._load = zf.load_store
        self._write = zf.write_store
        self._ascii = zf.ASCII
        zf.ASCII = True
        self.store = {"devices": {}, "active": "", "codes": {}}
        zf.load_store = lambda: self.store

        def _w(s):
            self.store = s
            return True

        zf.write_store = _w

    def tearDown(self):
        zf.load_store = self._load
        zf.write_store = self._write
        zf.ASCII = self._ascii

    def test_default_cfg_is_not_explicit(self):
        self.assertFalse(make_cfg().apn_explicit)

    def test_explicit_apn_persists(self):
        cfg = make_cfg(serial="EXPL1", apn="bsnlnet", apn_explicit=True)
        self.assertTrue(zf.save_config(cfg))
        back = make_cfg()
        self.assertTrue(zf.apply_device(back, cfg.device_id))
        self.assertEqual(back.apn, "bsnlnet")
        self.assertTrue(back.apn_explicit)

    def test_auto_apn_round_trips_as_not_explicit(self):
        cfg = make_cfg(serial="AUTO1", apn="jionet", apn_explicit=False)
        self.assertTrue(zf.save_config(cfg))
        back = make_cfg(apn_explicit=True)  # must be overwritten to False
        self.assertTrue(zf.apply_device(back, cfg.device_id))
        self.assertFalse(back.apn_explicit)


class Base64WriteScriptTests(unittest.TestCase):
    """The deploy write fix: files are shipped base64 + openssl, which carries
    tabs (and control bytes / long lines) through the PTY that a raw heredoc
    silently ate.  The wire form must contain NO tab and decode byte-exact."""

    def test_tabbed_content_wire_form_has_no_tab(self):
        import base64 as _b64
        content = "{\n\t\"k\": {\n\t\t\"v\": [ \"read\" ]\n\t}\n}\n"  # tab-indented
        data = (content.rstrip("\n") + "\n").encode("utf-8")
        script = zf._file_write_script("/usr/share/x.json", data, 0o644, "TOK")
        # The base64 payload lines carry the file; none may contain a raw tab.
        block = zf._b64_block(data)
        self.assertNotIn("\t", block)
        self.assertNotIn("\t", script.replace("tr -dc", ""))  # no tab in the script
        self.assertIn("openssl base64 -d", script)
        # Round-trips byte-exact back to the original bytes.
        self.assertEqual(_b64.b64decode(block.replace("\n", "")), data)

    def test_long_line_is_wrapped(self):
        data = (b"x" * 5000) + b"\n"
        block = zf._b64_block(data)
        self.assertTrue(all(len(ln) <= 76 for ln in block.split("\n")))

    def test_raw_fallback_uses_plain_heredoc(self):
        data = b"hello\n"
        s = zf._file_write_script("/tmp/f", data, 0o644, "TOK", raw=True)
        self.assertIn("cat > /tmp/f", s)
        self.assertNotIn("openssl", s)

    def test_openssl_missing_detector(self):
        self.assertTrue(zf._looks_openssl_missing("sh: openssl: not found"))
        self.assertTrue(zf._looks_openssl_missing("base64: applet not found"))
        self.assertFalse(zf._looks_openssl_missing("WROTE_TOK_355"))


class CarrierApnTableTests(unittest.TestCase):
    """Device-side APN auto-detect: sim_switch.sh carrier_apn() must map each
    Indian carrier's IMSI to the right data APN (kept in step with net_up.sh)."""

    @classmethod
    def setUpClass(cls):
        cls.bash = find_posix_bash()
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                            "payload", "sim_switch.sh")
        with open(path, "r", encoding="utf-8") as fh:
            src = fh.read()
        m = re.search(r"^carrier_apn\(\) \{.*?^\}", src, re.M | re.S)
        cls.fn = m.group(0) if m else None

    def _apn(self, imsi):
        out = subprocess.check_output(
            [self.bash, "-c", "%s\ncarrier_apn %s" % (self.fn, imsi)],
            universal_newlines=True)
        return out.strip()

    def test_each_carrier_maps(self):
        if not self.bash or not self.fn:
            self.skipTest("bash or carrier_apn() unavailable")
        self.assertEqual(self._apn("405840123456789"), "jionet")           # Jio
        self.assertEqual(self._apn("404450123456789"), "airtelfwamdu.com")  # Airtel
        self.assertEqual(self._apn("404780123456789"), "www")              # VI
        self.assertEqual(self._apn("404760123456789"), "bsnlnet")          # BSNL
        self.assertEqual(self._apn("310260123456789"), "jionet")           # foreign -> default


class ApnDetectConsistencyTests(unittest.TestCase):
    """All device-side APN maps (net_up.sh detect_apn, sim_switch.sh
    carrier_apn, odu_watchdog.sh detect_apn) must agree, and the watchdog must
    never delete /data/custom_apn just because the pSIM's IMSI changed."""

    ROOT = os.path.dirname(os.path.abspath(__file__))

    def _fn(self, fname, name):
        with open(os.path.join(self.ROOT, "payload", fname), "r",
                  encoding="utf-8") as fh:
            src = fh.read()
        m = re.search(r"^%s\(\) \{.*?^\}" % re.escape(name), src, re.M | re.S)
        return m.group(0) if m else None

    def test_maps_agree_across_scripts(self):
        bash = find_posix_bash()
        if not bash:
            self.skipTest("bash unavailable")
        fns = {
            "net_up": self._fn("net_up.sh", "detect_apn"),
            "sim_switch": self._fn("sim_switch.sh", "carrier_apn"),
            "watchdog": self._fn("odu_watchdog.sh", "detect_apn"),
        }
        for label, fn in fns.items():
            self.assertTrue(fn, "%s APN map missing" % label)
        expected = {
            "405840123456789": "jionet",
            "404450123456789": "airtelfwamdu.com",
            "404780123456789": "www",
            "404760123456789": "bsnlnet",
            "404680123456789": "mtnl.net",
            "310260123456789": "jionet",
        }
        for imsi, apn in expected.items():
            for label, fn in fns.items():
                call = "carrier_apn" if label == "sim_switch" else "detect_apn"
                out = subprocess.check_output(
                    [bash, "-c", "%s\n%s %s" % (fn, call, imsi)],
                    universal_newlines=True).strip()
                self.assertEqual(out, apn, "%s(%s)" % (label, imsi))

    def test_watchdog_does_not_wipe_custom_apn_on_imsi_change(self):
        with open(os.path.join(self.ROOT, "payload", "odu_watchdog.sh"), "r",
                  encoding="utf-8") as fh:
            src = fh.read()
        self.assertNotIn("esim:404*|psim:405*", src)
        self.assertIn("pSIM APN set to", src)
        start = src.index("CUR_IMSI=")
        step6 = src[start:src.index("update_led", start)]
        self.assertIn("detect_apn", step6)
        self.assertIn('mv -f /data/custom_apn.tmp /data/custom_apn', step6)

    def test_vendor_status_has_no_blind_jionet_fallback(self):
        with open(os.path.join(self.ROOT, "payload", "vendor_status.sh"), "r",
                  encoding="utf-8") as fh:
            src = fh.read()
        self.assertNotIn("|| CUR_APN=jionet", src)
        self.assertIn("apn_for_carrier", src)
        bash = find_posix_bash()
        fn = self._fn("vendor_status.sh", "apn_for_carrier")
        if not bash or not fn:
            self.skipTest("bash or apn_for_carrier() unavailable")
        for carrier, apn in (("Jio", "jionet"), ("Airtel", "airtelfwamdu.com"),
                             ("Vi", "www"), ("BSNL", "bsnlnet"),
                             ("MTNL", "mtnl.net")):
            out = subprocess.check_output(
                [bash, "-c", "%s\napn_for_carrier %s" % (fn, carrier)],
                universal_newlines=True).strip()
            self.assertEqual(out, apn, carrier)


class CarrierPresetTests(unittest.TestCase):
    """Carrier presets in cellular.lua + the static overview.htm dropdown."""

    ROOT = os.path.dirname(os.path.abspath(__file__))

    def _read(self, name):
        with open(os.path.join(self.ROOT, "payload", name), "r",
                  encoding="utf-8") as fh:
            return fh.read()

    def test_presets_cover_vi_bsnl_airtel(self):
        lua = self._read("cellular.lua")
        m = re.search(r"local PRESETS = \{(.*?)\n\}", lua, re.S)
        self.assertIsNotNone(m)
        entries = re.findall(
            r'id = "([^"]+)".*?sim = "([^"]+)", apn = "([^"]*)", rat = (\d+)',
            m.group(1), re.S)
        got = {i: (sim, apn, int(rat)) for i, sim, apn, rat in entries}
        self.assertEqual(got, {
            "jio5g": ("psim", "jionet", 15),
            "jioauto": ("psim", "jionet", 19),
            "airtel5g": ("psim", "airtelfwamdu.com", 15),
            "airtel": ("psim", "airtelfwamdu.com", 19),
            "vi5g": ("psim", "www", 15),
            "vi": ("psim", "www", 19),
            "bsnl5g": ("psim", "bsnlnet", 15),
            "bsnl": ("psim", "bsnlnet", 19),
            "airtelesim": ("esim", "", 0),
        })
        # Every pSIM carrier has both a 5G-only (RAT 15) and a 4G/5G auto
        # (RAT 19) preset on the carrier's APN.
        for auto_id, fiveg_id, apn in (
                ("jioauto", "jio5g", "jionet"),
                ("airtel", "airtel5g", "airtelfwamdu.com"),
                ("vi", "vi5g", "www"),
                ("bsnl", "bsnl5g", "bsnlnet")):
            self.assertEqual(got[auto_id], ("psim", apn, 19))
            self.assertEqual(got[fiveg_id], ("psim", apn, 15))

    def test_overview_dropdown_lists_every_preset(self):
        lua = self._read("cellular.lua")
        htm = self._read("overview.htm")
        m = re.search(r"local PRESETS = \{(.*?)\n\}", lua, re.S)
        ids = re.findall(r'id = "([^"]+)"', m.group(1))
        sel = htm[htm.index('id="co-preset"'):htm.index('</select>', htm.index('id="co-preset"'))]
        opts = re.findall(r'<option value="([^"]+)">', sel)
        self.assertEqual(opts, ids)

    def test_preset_error_lists_ids_dynamically(self):
        lua = self._read("cellular.lua")
        self.assertNotIn("use jio5g, jioauto, airtelesim", lua)
        self.assertIn("table.concat(ids", lua)

    def test_status_probes_batched_for_speed(self):
        lua = self._read("cellular.lua")
        self.assertIn("local function run_batch(secs, items)", lua)
        start = lua.index("local function collect_status()")
        end = lua.index("function api_status()")
        body = lua[start:end]
        self.assertIn("local B = run_batch(15, {", body)
        probe_block = body.split("})\n", 1)[0]
        for probe in ("AT+CPIN?", "AT+CIMI", "AT+COPS?", "AT+CSQ",
                      "AT+C5GREG?", "AT+CEREG?", "AT+ECSQ",
                      "AT+EDMFAPP=6,3", "AT+EDMFAPP=6,10", "AT+EPBSEH?",
                      "AT+CGDCONT?", "AT+EMMCHLCK?", "AT+CLCK=", "AT+ESIMMAP?",
                      "--nw_get_rat", "--data_call_get", "--get_imei",
                      "ip -o -4 addr show", "464-clatd", "nat46/control"):
            self.assertIn(probe, probe_block, probe)
        # Only the rare CEREG-mode and numeric-COPS fallbacks may call at_cmd
        # one at a time in the hot path.
        self.assertLessEqual(body.count("at_cmd("), 2)
        self.assertNotIn("sys.exec(", probe_block)
        pstart = lua.index("local function psim_present()")
        pend = lua.index("local function pid_alive")
        pb = lua[pstart:pend]
        self.assertIn("run_batch(10, {", pb)
        self.assertNotIn("at_cmd(", pb)
        self.assertIn("local esi_map = st.esi_map", lua)
        self.assertNotIn('local esi_map_raw = at_cmd("AT+ESIMMAP?")', lua)


class _HookFakeSSH:
    """Capture the stage-4 hook script and answer with computed markers."""

    def __init__(self, cfg, mode="psim"):
        self.cfg = cfg
        self.mode = mode
        self.scripts = []

    def check(self):
        return True

    def run(self, script, timeout=60):
        self.scripts.append(script)
        m = re.search(r"M=(ZF_[A-Za-z0-9]+)", script)
        tok = m.group(1) if m else "ZF_NONE"
        return 0, ("%s_MODE=%s\n%s_HOOKS=1\n%s_RC_OK\n"
                   % (tok, self.mode, tok, tok))


class Stage4HookScriptTests(unittest.TestCase):
    """Stage 4 deploy resolves an empty /data/sim_mode from ESIMMAP and never
    seeds the eSIM APN onto a pSIM; the hook script formatting must stay valid."""

    def setUp(self):
        self._save = (zf.SSH, zf.vendor_snapshot, zf.deploy_payload,
                      zf.save_config, zf.ASCII)
        zf.ASCII = True
        zf.vendor_snapshot = lambda cfg: None
        zf.deploy_payload = lambda ssh, names: (len(names), len(names))
        self.saved = []
        zf.save_config = lambda cfg: self.saved.append(cfg.sim_mode) or True

    def tearDown(self):
        (zf.SSH, zf.vendor_snapshot, zf.deploy_payload,
         zf.save_config, zf.ASCII) = self._save

    def _deploy(self, cfg, resolved="psim"):
        fake = _HookFakeSSH(cfg, resolved)
        zf.SSH = lambda c: fake
        self.assertTrue(zf.stage4_deploy(cfg))
        self.assertTrue(fake.scripts)
        return fake.scripts[0]

    def test_psim_auto_does_not_seed_esim_apn(self):
        cfg = make_cfg(sim_mode="psim", apn_explicit=False)
        script = self._deploy(cfg, "psim")
        self.assertIn("SIM_MODE=$(tr -d", script)
        self.assertIn("AT+ESIMMAP?", script)
        self.assertIn("printf '%s\\n' \"$SIM_MODE\" > /data/sim_mode", script)
        self.assertIn("[ -n '' ] && [ ! -s /data/custom_apn ]", script)
        self.assertIn('[ "$SIM_MODE" != "psim" ]', script)
        self.assertNotIn("airtelfwamdu.com", script)
        self.assertEqual(cfg.sim_mode, "psim")
        self.assertIn("psim", self.saved)

    def test_psim_pinned_apn_is_seeded(self):
        cfg = make_cfg(sim_mode="psim", apn="bsnlnet", apn_explicit=True)
        script = self._deploy(cfg, "psim")
        self.assertIn("[ -n 'bsnlnet' ]", script)
        self.assertIn("printf '%s\\n' 'bsnlnet' > /data/custom_apn", script)

    def test_esim_keeps_vendor_apn(self):
        cfg = make_cfg(sim_mode="esim")
        script = self._deploy(cfg, "esim")
        self.assertIn("[ -n 'airtelfwamdu.com' ]", script)

    def test_unknown_slot_resolves_from_device(self):
        cfg = make_cfg(sim_mode="")
        script = self._deploy(cfg, "psim")
        self.assertIn("[ -n '' ]", script)
        self.assertNotIn("airtelfwamdu.com", script)
        self.assertEqual(cfg.sim_mode, "psim")


class Stage4DataPsimScriptTests(unittest.TestCase):
    """Stage 4 -> Bring up pSIM must adopt pSIM when /data/sim_mode is empty
    and the modem already reports ESIMMAP=1, before running net_up.sh."""

    def test_sim_mode_adopted_before_net_up(self):
        old, old_ascii = zf.SSH, zf.ASCII
        zf.ASCII = True
        fake = _HookFakeSSH(make_cfg(), "psim")

        def _run(script, timeout=60):
            fake.scripts.append(script)
            return 0, "--- net_up ---\n10:00:00 done\n"

        fake.run = _run
        zf.SSH = lambda c: fake
        try:
            zf._stage4_data_psim(make_cfg(), refresh_state=False)
        finally:
            zf.SSH = old
            zf.ASCII = old_ascii
        script = fake.scripts[0]
        self.assertIn("AT+ESIMMAP?", script)
        self.assertIn("printf 'psim\\n' > /data/sim_mode", script)
        self.assertIn("/data/net_up.sh", script)


if __name__ == "__main__":
    unittest.main(verbosity=2)
