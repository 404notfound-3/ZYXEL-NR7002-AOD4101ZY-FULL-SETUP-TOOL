"""Offline checks. Install lupa to exercise the Lua 5.1 code as well."""
import base64
import hashlib
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch, Mock

import ZyxelFlow as z

try:
    from lupa.lua51 import LuaRuntime
except ImportError:
    LuaRuntime = None


class Services(unittest.TestCase):
    def test_standalone_payload(self):
        with patch.object(z, "PAYLOAD_DIR", "absent-directory"):
            for name in z.SERVICE_FILES:
                self.assertEqual(z.payload(name), Path("payload", name).read_text())
        so = base64.b64decode(z.payload("sms_ril.b64"))
        self.assertEqual(so[:4], b"\x7fELF")
        self.assertEqual(int.from_bytes(so[18:20], "little"), 183)
        self.assertIn(hashlib.sha256(so).hexdigest(), z.payload("install_services.sh"))
        self.assertIn("etc/init.d/at-query-guard", z.ARCHIVE_PATHS)
        self.assertIn("usr/lib/odu_sms_ril.so", z.ARCHIVE_PATHS)
        self.assertFalse(any("outgoing" in p or "Inbox" in p for p in z.ARCHIVE_PATHS))

    def test_install_result(self):
        for result, expected in [((0, "ZF_SERVICES_OK\n"), True),
                                 ((1, "incompatible firmware"), False),
                                 ((0, ""), False)]:
            ssh = Mock()
            ssh.run.side_effect = [(0, "ZF_DIR=/tmp/zfsvc.A12345\n"), result, (0, "")]
            with patch.object(z, "SSH", return_value=ssh), patch.object(
                    z, "write_remote_batch", side_effect=lambda ssh, items, *a: set(range(len(items)))):
                self.assertEqual(z.stage5_sms_install(Mock(dry=False)), expected)
                self.assertIn("sh install_services.sh", ssh.run.call_args_list[1].args[0])

    @unittest.skipUnless(LuaRuntime, "needs lupa")
    def test_voice_install_and_reinstall(self):
        runtime = LuaRuntime()
        runtime.execute('package.loaded["luci.template.parser"]={parse=function()return true end}')
        installer = z.payload("install_services.sh")
        bare = installer.split("<<'LUA'\n", 1)[1].split("\nLUA", 1)[0]
        script = z.payload("voice_prepare.lua")
        panel = z.payload("voice_panel.htm")
        action = z.payload("voice_action.lua")
        root = os.getcwd()
        with tempfile.TemporaryDirectory() as tmp:
            try:
                os.chdir(tmp)
                Path("voice_action.lua").write_bytes(action.encode())
                Path("voice_panel.htm").write_bytes(panel.encode())
                for stock in (False, True):
                    Path("telephony.lua").write_bytes(bare.encode())
                    sim = "<fieldset>SIM</fieldset>" if stock else ""
                    page = '<h2>Telephony</h2>' + sim + '<fieldset class="cbi-section">\n<legend><%:Call Control%></legend>old</fieldset>'
                    Path("overview.htm").write_bytes(page.encode())
                    for _ in range(2):
                        runtime.execute(script)
                        html = Path("overview.htm").read_text()
                        self.assertEqual(html.count('id="voicebox"'), 1)
                        self.assertIn(sim, html)
                        self.assertEqual(Path("telephony.lua").read_text().count("test_post_security"), 1)
            finally:
                os.chdir(root)

    @unittest.skipUnless(LuaRuntime, "needs lupa")
    def test_call_states(self):
        lua = LuaRuntime()
        for name in z.SERVICE_FILES:
            if name.endswith(".lua"):
                lua.compile(z.payload(name).removeprefix("#!/usr/bin/lua"))
        lua.execute('package.loaded.nixio={open=function()return {lock=function()return true end,close=function()end}end}')
        call = lua.execute(z.payload("voice_control.lua")).call
        for mode in [0, 20]:
            for state, op, expected in [(4,"answer","ATA"), (0,"hangup","AT+CHUP"),
                                         (3,"hangup","AT+CHUP"), (2,"dial",None),
                                         (0,"answer",None)]:
                commands = []
                def modem(cmd):
                    if cmd == "AT+CLCC":
                        return f"AT response:+CLCC: 1,1,{state},{mode},0\r\nOK\r\n"
                    commands.append(cmd)
                    return "OK"
                result = call(op, "+123456789", modem)
                self.assertEqual(result.ok, bool(expected))
                self.assertEqual(commands, [expected] if expected else [])


    @unittest.skipUnless(LuaRuntime, "needs lupa")
    def test_sms_without_radio(self):
        lua = LuaRuntime()
        lua.execute("""
            package.loaded["luci.jsonc"]={stringify=function(v)return v end}
            package.loaded["nixio.fs"]={}
            print=function(v) result=v end
            package.loadlib=function()
              return function(number,body)
                submitted=body
                return -102
              end
            end
        """)
        engine = z.payload("odu_sms.lua").removeprefix("#!/usr/bin/lua")
        for body, expected in [("line\nbreak", "line break"), ("test\u00a0message", "test message"),
                               ("x"*161, None), (" ", None), ("a\u2603", None)]:
            lua.globals().submitted = None
            lua.globals().arg = lua.table_from(["send", "+123456789", body])
            lua.execute(engine)
            self.assertEqual(lua.globals().submitted, expected)
            self.assertFalse(lua.globals().result.ok)

    def test_service_failure_stops_activation(self):
        ssh = Mock()
        ssh.run.side_effect = [(0, "ZF_DIR=/tmp/zfsvc.A12345\n"), (0, "")]
        with patch.object(z, "SSH", return_value=ssh), patch.object(
                z, "write_remote_batch", return_value=set()), patch.object(
                z, "write_remote", return_value=False):
            self.assertFalse(z.stage5_sms_install(Mock(dry=False)))
        self.assertNotIn("sh install_services.sh 2>&1", ssh.run.call_args_list[-1].args[0])
