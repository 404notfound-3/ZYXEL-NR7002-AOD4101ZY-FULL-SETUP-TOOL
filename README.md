# ZyxelFlow

This fork installs native SMS, LuCI voice call controls and CPU protection during Full Deploy. See [service requirements and limits](#sms-voice-calls-and-cpu-protection).

**tool by [Soodsanchit1](https://github.com/Soodsanchit1) (GitHub) · `bossbaby0107` (Discord)**

A single-file, colourful, interactive front-end for the
**Zyxel NR7002 / AOD4101ZY (F4101, MT6890 + Quectel RG500L-ARS)** outdoor unit.

It unlocks a carrier-locked ODU, keeps the stock vendor UI and LuCI alive,
adds native SMS, voice controls and an AT query guard, blocks ACS/TR-069 safely, and
supports both SIM slots:

* **pSIM (internet path, any Indian carrier: Jio / Airtel / Vi / BSNL / MTNL)**
  - brings up a data call with the carrier APN auto-detected from the live SIM
  (or pinned with a custom APN / carrier preset), and shares internet over the
  Ethernet LAN so a downstream router behind the ODU gets online too;
* **Airtel eSIM (legacy / management-only)** - the stock vendor path is kept
  alive and fully reversible, but Airtel has **discontinued the eSIM data
  service**, so no internet is expected on eSIM; no eSIM profile or ICCID is
  ever erased.

The two LuCI switch actions are deliberately the only SIM actions:

| Action | Result |
|--------|--------|
| **Revert back to use eSIM** | stock vendor / management path restored |
| **Apply settings to use pSIM** | pSIM data path brought up, APN auto-detected from the SIM - working internet |

No eSIM profile, ICCID or user file is ever deleted, and switching back to eSIM
restores the stock state. The saved slot intent is written before the radio is
touched, so a wedged modem cannot leave the tool fighting a stale slot. A boot
in either mode keeps that state intact, and nothing changes the stock firmware.

With auto-switch on, inserting the pSIM brings up the pSIM internet path and
removing it restores the eSIM (management-only) path. The two manual buttons are
always authoritative, and if the tool cannot tell whether a pSIM is present it
stays idle rather than guessing.

> Educational use only. Modifying an ODU voids the warranty and can brick it.
> Do not use it on hardware that is still under an active carrier contract.

---

## What it does

The menu is a work order, top to bottom. Every stage reads the live state of the
device first (`--no-probe` skips that) and tells you what is still missing.

| # | Stage | What happens |
|---|-------|--------------|
| 1 | Connect & SSH | logs in to the vendor web UI, enables and secures SSH with a root password, and sets up boot persistence |
| 2 | Carrier unlock | checks the carrier lock state and clears it where the unit allows, then applies the band / RAT / APN settings |
| 3 | Gateway scripts | deploys the device-side scripts: data-path bring-up, SIM switching, the connection watchdog, the safe ACS block and the live vendor-UI bridge |
| 4 | LuCI & theme | installs the Cellular 5G status app, dark theme and the SMS feature (Messages / Contacts / Settings), and saves the persistence archive |
| 5 | Diagnostics | status card, signal, WAN/data, lock state, logs, PC-side triage and a remote shell |
| 6 | Maintenance | rebuild archive, re-deploy everything, stop watchdogs, reboot, factory reset |

Stages can be opened directly: `python ZyxelFlow.py 4`, or run the guided
work order with `python ZyxelFlow.py w`.

## Usage flow, step by step

`python ZyxelFlow.py --flow` prints this same flow in the terminal without
contacting the device. The short version:

```
prepare -> first run/profile -> one login -> W or F -> verify -> stay on pSIM
```

### 0. Before you start

* ODU powered, pSIM inserted (the working internet path), and the serial
  number from the label (`AZYODC...`) at hand.
* PC on the ODU LAN: Ethernet `192.168.0.2/24`, gateway `192.168.0.1`.
  Wi-Fi can stay connected for normal internet; if it outranks Ethernet,
  test the ODU with `--interface 192.168.0.2`.
* Python 3.10+ and either `plink.exe` (PuTTY) or `ssh.exe` (OpenSSH).
* `zyxelflow.json` stores the profiles and passwords; it is git-ignored.
  Keep it private and never commit it.

### 1. First run - save the profile (once per ODU)

```bat
python ZyxelFlow.py
```

The setup asks for the serial number (the stock web UI password), the ODU IP,
an optional label, the web UI password (blank = serial) and the **root password
to set** on the unit (blank = web UI password). It saves everything under the
serial in `zyxelflow.json`, sets the root password on the device later, and
remembers the profile for every following run. Unit #2
is added with `N` in the menu or `--serial AZYODC...`; `D` / `--list-devices`
switches between saved units.

### 2. One login per run

Opening the wizard, a stage, `S`, `F` or `W` asks for credentials **once**:

* **port 22 already open** - the SSH password that works now (blank = saved /
  web / serial) plus an optional new root password to set;
* **port 22 shut / new unit** - the web UI password and the root password to
  set.

The tool probes `admin` and `root`, remembers the pair that works, escapes the
restricted vendor shell if the login lands there, and only then applies the new
root password. No password is hard-coded.

### 3. Follow the work order (`W`)

`W` resumes where the live device state says you are. Each stage reads the unit
first (`--no-probe` skips that) and reports what is missing.

| Stage | What it does |
|-------|--------------|
| 1 Connect & SSH | vendor web login, enables and secures SSH with a root password, boot + `/data` persistence, login test |
| 2 Carrier unlock | checks the lock state and clears it where the unit allows, then applies the band / RAT / APN settings |
| 3 Gateway scripts | deploys the device-side scripts (data path, SIM switching, watchdog, safe ACS block, vendor-UI bridge, boot hooks) and brings up the matching data path |
| 4 LuCI & theme | 5G status card, dark theme, SMS (Messages / Contacts / Settings views), persistence archive |
| 5 Diagnostics | read-only status, signal, WAN/data, lock state, logs, PC-side triage, remote shell |
| 6 Maintenance | archive rebuild, full redeploy, stop watchdogs, reboot, factory reset |

### 4. One-click full deploy (`F`)

`F` (or `python ZyxelFlow.py f`) runs the whole work order after the access
matrix (`ssh / web`):

1. SSH access, root password and boot persistence;
2. carrier unlock - clears the lock where the unit allows and remembers a
   working code per unit;
3. SIM slot detection, band mask, RAT and the APN that belongs to that slot;
4. the gateway scripts and the mode-aware data path;
5. pSIM: brings up internet and shares it to the Ethernet LAN; eSIM: restores
   the legacy management path only;
6. LuCI 5G card, dark theme and cache clear;
7. SMS: the built-in engine plus the LuCI Messages / Contacts / Settings views;
8. persistence archive and a PC-side ping / DNS / HTTP check plus a per-step
   summary.

Only a failure to enable SSH stops the deploy; every other step reports and
continues.

### 5. SIM switch (`S`)

```bat
python ZyxelFlow.py psim     :: internet path
python ZyxelFlow.py esim     :: legacy/management only
```

* `psim` applies the pSIM APN and data path - this is the internet slot.
* `esim` restores the stock vendor path; Airtel discontinued eSIM data, so no
  internet is expected. No profile, ICCID or user file is erased.
* Auto-switch follows the physical pSIM: inserted -> pSIM, removed -> eSIM.
  A manual action holds until the next insert/remove. Toggle auto in `S -> 3`
  or on the LuCI card.
* Leave the unit on pSIM unless you are actively testing eSIM.

### 6. Verify after any change

* Stage 5: status card, signal, WAN/CLAT, lock state and logs.
* From the PC: `ping 192.168.0.1`, a DNS lookup, an HTTP 204 check and the
  vendor UI at `http://192.168.0.1`.
* About page: the header shows `4G/5G` and the correct `SIM Slot`; no `##...##`
  placeholder.
* Reboot once to prove persistence - the customizations are restored from
  `/data` on every boot.

### 7. If something looks wrong

| Symptom | First check |
|---------|-------------|
| no SSH | stage 1; port 22 and the PC subnet |
| unlock fails | stage 2 / `nck` audit; never guess codes (they burn retries) |
| no internet | stage 5 WAN/data, SIM slot, APN |
| eSIM has no data | expected - the carrier discontinued the service |
| stale LuCI/About | stage 4 redeploy, wait ~30 s for the watchdog, Ctrl+F5 |

Safety: no firmware flash, no `mtd` writes, no profile/ICCID erase and no
factory reset. ACS/TR-069/USP stay blocked. Management can run over Tailscale.
`--dry-run` prints the exact remote script before anything is written.

## One-click full deploy

Press `F` in the menu (or run `python ZyxelFlow.py f`): after the password
prompt it runs the whole work order in one go -

1. SSH access + the root password + persistence,
2. carrier unlock (clears the lock where the unit allows; a working code is
   remembered per unit),
3. **SIM slot detection**, band mask, RAT, and the APN that belongs to that
   slot,
4. the gateway scripts + data path,
5. pSIM: brings up internet and shares it to Ethernet clients and a downstream
   router behind the ODU; eSIM: the legacy management path only (Airtel eSIM
   data is discontinued),
6. LuCI 5G card, dark theme, overview include, cache clear,
7. SMS: the built-in engine plus the LuCI `Cellular -> SMS` page
   (Messages / Contact Book / Settings),
8. persistence archive + a PC-side check and a per-step summary at the end.

On eSIM the tool **never overwrites the vendor APN or the pSIM profile**. If
the slot cannot be detected, it leaves the APN untouched and only applies the
radio mask. It only stops if SSH cannot be enabled; every other step reports
and the deploy continues.

## Requirements

* Python **3.10+** (standard library only, no `pip install`)
* Windows: [PuTTY](https://www.putty.org/) `plink.exe` **or** the OpenSSH client
  (`ssh.exe`, enabled by default on Windows 10/11)
* The ODU reachable on the LAN (default `192.168.0.1`, PC on the same subnet;
  the laptop keeps its normal Wi-Fi internet)

The router-side payload is embedded in `ZyxelFlow.py`, so the file is portable:
copy it alone to another PC and it still deploys everything.

## Quick start

```bat
python ZyxelFlow.py
```

First run asks for:

1. the **serial number printed on the label** (`AZYODC...`) - this is the stock
   web UI password,
2. the ODU IP (`192.168.0.1`),
3. an optional label for the unit (`ghar`, `shop`, `client-A`...),
4. **the root password you want the tool to set** on the unit (blank = same as
   the web UI password). It applies that root password on the device, and it is
   used for every later SSH login.

No password, NCK or unlock code is hard-coded in the script. Passwords are
stored in `zyxelflow.json` next to the script, so keep that file private (it is
git-ignored).

Stock firmware exposes SSH as user **admin** with the web UI password. On newer
firmware that SSH login can land in a restricted vendor shell rather than a root
shell; the tool detects this automatically and obtains a usable root shell, then
sets the root password you choose. It probes `admin` + `root` with the
saved/web/serial passwords and remembers the pair that works. No password or
code is ever hard-coded, and secrets are never printed.

**Stage 1 option 7** (`recover_ssh_access`) is the recovery path: when a normal
login cannot get a root shell, it restores a direct root SSH login and the LAN
`:22` access rule. Stage 1 options 1 and 4 run it automatically when logins
fail.

When you open a stage or the wizard, the tool asks **once per run**:

* **port 22 open** - the SSH password that works *now* (blank = saved / web /
  serial) plus an optional *new* root password to set later. They can differ,
* **new unit** - the web UI password (blank = the serial number) and the root
  password to set on the device.

The full deploy also prints an access matrix first
(`ssh:open / web:open`) so you can see the access paths
before touching the unit.

Then press `W` and follow the work order, or open a single stage.

### Several ODUs

Every profile is keyed by the **serial number**, so unit #2 gets its own host,
passwords, ESMLCK code, APN, **SIM mode**, SSH hostkey and label; nothing is
overwritten.

```
[N] New Zyxel ............ asks serial, IP, label, web password, root password,
                           ESMLCK code and APN, saves the profile, then offers
                           to run the wizard immediately
[D] in the menu .......... list / switch / edit / delete profiles
--list-devices ........... print them and exit
--device AZYODC... ....... work on a saved unit (serial tail, IP, label or number)
--serial AZYODC...  ...... a serial that is not saved yet creates a new profile
```

```bat
python ZyxelFlow.py --list-devices
python ZyxelFlow.py --device 2 4
python ZyxelFlow.py --serial AZYODCXXXXXXXXXXX --root-pass "YourPass" w
python ZyxelFlow.py --device 2 --apn <apn> 4   :: remember the APN per unit
```

### SIM switch

From the menu press `S`, or use the command line:

```bat
python ZyxelFlow.py esim     :: "Revert back to use eSIM" (management-only)
python ZyxelFlow.py psim     :: "Apply settings to use pSIM" (internet path)
```

`esim` restores the legacy vendor/management slot only - on units whose eSIM
carrier has dropped its data service, keep the unit on `psim` for internet. Both
actions still preserve every eSIM profile and user file.

The same two actions can be the only buttons on the LuCI **Cellular 5G NR**
card (`Status -> Overview`). The card writes the intended slot before touching
the radio, so a reboot resumes it, and it does not reload the page or cut the
management LAN. A manual switch is held so the hot-plug daemon does not
immediately undo the button press.

The LuCI Cellular card shows the **status only**: the SIM Slot & Switch and
Auto-switch rows are not rendered in this build. SIM actions stay in the tool's
menu `S` / `ZyxelFlow.py esim|psim`.

### Auto-switch on pSIM insert/remove

With auto-switch on, the slot follows the physical pSIM: insert the pSIM and the
tool switches to the pSIM internet path; remove it and the stock eSIM
(management-only) path is restored. Detection uses a stable read with
hysteresis, so a flaky contact cannot bounce the unit back and forth, and a
manual switch is held until the pSIM is next inserted or removed. A unit that is
still carrier-locked stays on eSIM until it is unlocked (Stage 2), and if a pSIM
bring-up fails it falls back to eSIM and does not retry until the SIM presence or
the lock state changes. The LuCI SIM controls are hidden in this build, so
toggle auto-switch with `S -> 3` in ZyxelFlow; off means manual only.

### Useful flags

```bat
python ZyxelFlow.py --host 192.168.0.1 --serial AZYODCXXXXXXXXXXX 1
python ZyxelFlow.py --code <8-digit-code> 2   :: override the device's own code
python ZyxelFlow.py --apn <apn> 4             :: APN saved in the profile
python ZyxelFlow.py --root-pass "YourPassword" 6   :: skips the root prompt
python ZyxelFlow.py f                         :: one-click full deploy
python ZyxelFlow.py --dry-run 4               :: print, do not touch the device
python ZyxelFlow.py --ascii --color never     :: plain terminal / logging
python ZyxelFlow.py --no-probe                :: no live SSH reads (fast menu)
python ZyxelFlow.py --flow                    :: print the end-to-end usage flow
```

## eSIM status: carrier data discontinued (legacy / management-only)

Airtel has **discontinued the eSIM data service** on this ODU, so eSIM cannot
provide internet. The slot stays fully usable and reversible for management,
and the tool never erases an eSIM profile, ICCID or user file. Keep the unit on
the pSIM for internet; Stage 3 option 3 / the switch action restores the
stock eSIM vendor path when needed.

The stock Airtel eSIM path is kept intact but **management-only**: the ODU does
not route LAN internet over eSIM, so a ping or DNS query from the ODU is not a
valid eSIM internet test. With the data service discontinued, **"no reply from
the carrier"** is the expected result and does not indicate an ODU or script
fault. pSIM mode is the path that routes Ethernet LAN and downstream-router
internet.

## The network lock (ESMLCK)

Stage 2 handles the carrier network lock. It audits the unit read-only, reports
whether it is already unlocked, and clears the lock where the unit allows -
reading everything it needs from that unit itself, never a hardcoded value. Run
Stage 2 (or `ZyxelFlow.py nck` for a read-only check) and follow the on-screen
result. A code that worked is remembered per unit so it is not asked for again.

## OpenWrt side

Stage 3 deploys the device-side scripts - data-path bring-up, SIM switching, the
connection watchdog and the persistence hook - and Stage 4 installs the LuCI
**Cellular 5G NR** card (mode, signal, addresses, with the SIM switch buttons).
The watchdog keeps the data path, LED and web UI healthy on its own, and `/data`
(with its boot-time restore) survives firmware reboots, so the customizations
come back after a reboot. Use the work order (`W`) or full deploy (`F`) - the
tool manages all of this for you; nothing here flashes firmware or touches `mtd`.

## Vendor web UI: live values

After a SIM change the tool keeps the stock web UI showing live values - current
operator, serving cells, the About identity block and the `4G/5G` indicator -
without patching any stock binary. It is set up during Stage 3/4 and refreshed by
the watchdog, so there is no manual step.

## SMS, voice calls and CPU protection

Use **Full Deploy** from this fork after installing compatible firmware. The
standalone `ZyxelFlow.py` includes the router payload. Flashing an unrelated
OpenWrt image alone does not run this installer. The LuCI wizard and its
SMS repair step use the same service installer. Save the persistence archive
after a manual repair.

The reference device was a Zyxel NR7002 / AOD4101ZY running the custom
AArch64 OpenWrt 21.02.7 build. The installer checks the vendor RIL library
fingerprint, native helper integrity, cgroup v2 CPU support and LuCI modules.
It stages and parses the templates before replacing service files. It reports
an incompatible build instead of guessing a different modem ABI. The first
copies of replaced service files are kept under `/data/zyxelflow-service-backup`.
The rest of Full Deploy can still change the router even if this step fails.

* **Cellular > SMS** sends through the built-in Quectel RIL library. The vendor
  inbox at `/xdata/SMS/Inbox` can take a minute to update. New outgoing copies
  are stored in `/data/odu_sms/outgoing`. They are private to the router and
  excluded from the service archive. The earlier prototype's outgoing files
  under `/etc/odu_sms/outgoing` are left untouched. The SIM can change while
  archived messages remain. Use up to 160 printable ASCII characters on one
  line. Deletion and SMS center changes are disabled. A submission or vendor
  sent record does not confirm delivery. Check the recipient before retrying.
* **Telephony > Overview** shows live status and supports dial, answer and
  hang up for a single voice call, including modem mode 20. The modem uses
  `--at_cmd_old` for these operations. Requires carrier voice service and
  appropriate registration. There is no browser microphone or speaker path.
  Each modem command has a timeout. No automatic redial.
* **AT query guard** runs under procd. It caps four known spinning read-only
  queries together at 5% of one CPU and terminates matching orphaned queries
  after sustained CPU use. This mitigates the vendor socket loop. It does
  not replace the modem daemon or repair all AT commands. To opt out, remove
  the marker `/data/odu_sms/guard-enabled`, disable and stop the
  `at-query-guard` init service. Already capped tasks keep the limit until
  exit or reboot. Reinstalling these services enables it again.

Setup checks the SMS backend, call status and guard without sending messages
or dialing. Confirm registration, a received SMS, call controls, and internet
access on your own device after reboot. Live tests may incur carrier charges.

### Maintaining the native helper

`payload/sms_ril.c` is compiled for AArch64 musl against the matching
device's `libqlril.so`. The vendor library is not distributed here.
The ASCII payload `sms_ril.b64` contains the compiled shared object.
For a rebuild, use a matching cross-toolchain with the library in the linker
search path, for example

```sh
aarch64-linux-musl-gcc -Os -fPIC -shared -o odu_sms_ril.so payload/sms_ril.c -lqlril
openssl base64 -in odu_sms_ril.so -out payload/sms_ril.b64
sha256sum odu_sms_ril.so
```

Update the helper digest in `payload/install_services.sh` after reviewing
the build. A new vendor library requires ABI validation. Run
`python tools/embed_payload.py`, then `python tools/embed_payload.py --check`
and `python -m unittest discover`. Install the optional `lupa` package to
include Lua 5.1 simulations.

## Editing the payload

The device-side files live in `payload/` and are bundled into the single
`ZyxelFlow.py` by `tools/embed_payload.py`. A `payload/` folder next to the
script overrides the embedded copy at runtime, which is handy while iterating.

## Safety

* no firmware flashing, no `mtd` writes, no WAN VLAN changes, no eSIM profile
  deletion;
* reboot / factory reset always ask, `--yes` does **not** bypass them;
* `--dry-run` prints the exact remote script instead of running it;
* the archive is verified (size, core files and the overview include) before it
  replaces the old one.

## Troubleshooting

| Symptom | Fix |
|---------|-----|
| `SSH is not up` | stage 1 option 4; check the PC subnet and that port 22 answers |
| `SSH landed in the vendor CLI ... no root shell could be opened` | stage 1 option 4/1/2; if it still fails run stage 1 option 7 (recovery access) |
| port 22 open but no known password logs in | run stage 1 option 7 (recovery access) to reset the root login; else option 1 |
| recovery access was rejected | check the web UI password / serial in `[A]`; only one login is tried to avoid the stock lockout. `[A]` saves the password, then retry option 7 |
| `web login failed` | use the unit's stock web credentials; after the LuCI deploy the vendor CGI is gone - that is expected |
| `MIPC_SIM_STATUS_NOT_INSERT` | reseat the SIM tray / clean the contacts; the SIM must show ready |
| no internet after a SIM swap | run the matching switch action, then stage 3 option 3 and option 4 |
| About shows `##ACCESS_TECH##` instead of `4G/5G` | re-run stage 3 option 1, wait for the watchdog, then reload the page |
| eSIM says connected but nothing passes | if your eSIM carrier has discontinued its data service, the pSIM is the internet path. Stage 5 option 8 is a legacy diagnostic only |
| pSIM has no internet | stage 3 option 3 (data-path bring-up), then option 4 to verify from the PC |
| LuCI looks unchanged | stage 4 option 3 (cache clear) + Ctrl+F5 in the browser |

## Credits

* **Soodsanchit1** - tool, device bring-up, 464XLAT/LuCI work ·
  [GitHub](https://github.com/Soodsanchit1)
* **bossbaby0107** - Discord

Issues, logs and test reports:
<https://github.com/Soodsanchit1/ZYXEL-NR7002-AOD4101ZY-FULL-SETUP-TOOL/issues>

`ZyxelFlow.py --about` prints the same box inside the tool.
