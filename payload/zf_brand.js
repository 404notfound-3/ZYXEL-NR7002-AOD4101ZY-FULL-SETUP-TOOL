/* ZyxelFlow vendor-page helper.
 *
 * 1. Header wordmark/subtitle follows the active SIM operator
 *    (vendor_status.sh publishes /html/zf_operator.txt).
 * 2. Removes the cosmetic rdmConstructIAValue diagnostic printed by the
 *    stock CGIs when the vendor management objects are absent.
 * 3. Makes settings controls usable (the stock ACS page hard-codes every
 *    field and Apply as disabled) and queues ACS saves through zf_acs.cgi.
 * 4. Fills the Connect to Cells table from live AT+ECELL / AT+ECSQ data
 *    published in /html/zf_cells.txt.  The stock page reloads its hidden
 *    inputs every 15 s, so the values are re-applied after each reload.
 */
(function () {
  "use strict";

  var OP_URL = "/html/zf_operator.txt";
  var CELL_URL = "/html/zf_cells.txt";
  var ACS_URL = "/html/zf_acs.txt";
  var op = "";
  var cells = null;
  var acs = null;

  function xhrGet(url, cb) {
    var x = new XMLHttpRequest();
    x.open("GET", url, true);
    x.onreadystatechange = function () {
      if (x.readyState !== 4 || x.status !== 200) return;
      cb(x.responseText || "");
    };
    x.send(null);
  }

  function parseKV(txt) {
    var out = {};
    var lines = (txt || "").split(/\r?\n/);
    for (var i = 0; i < lines.length; i++) {
      var p = lines[i].indexOf("=");
      if (p > 0) out[lines[i].slice(0, p)] = lines[i].slice(p + 1);
    }
    return out;
  }

  /* ---------------------------------------------------------------- brand */

  function paint() {
    if (!op) return;
    var subs = document.querySelectorAll("#idDiv_SignalSubtitle");
    for (var i = 0; i < subs.length; i++) {
      if (subs[i].textContent !== op) subs[i].textContent = op;
    }
    var logos = document.querySelectorAll(".logo, .mMenulogo");
    for (var j = 0; j < logos.length; j++) {
      var el = logos[j];
      if (el.getAttribute("data-zf-op") === op) continue;
      el.setAttribute("data-zf-op", op);
      el.style.backgroundImage = "none";
      el.style.width = "auto";
      el.style.minWidth = "115px";
      el.style.height = "49px";
      el.style.lineHeight = "49px";
      el.style.fontSize = "26px";
      el.style.fontWeight = "700";
      el.style.color = "#e40000";
      el.style.letterSpacing = "0.5px";
      el.textContent = op;
    }
  }

  function watch() {
    if (typeof MutationObserver === "undefined") return;
    var sub = document.getElementById("idDiv_SignalSubtitle");
    if (!sub) return;
    var mo = new MutationObserver(paint);
    mo.observe(sub, { childList: true, characterData: true, subtree: true });
  }

  /* ---------------------------------------------------------------- scrub */

  function scrubNode(node) {
    var v = node.nodeValue;
    if (!v || v.indexOf("rdmConstructIAValue") === -1) return;
    var p = node.parentNode;
    if (p && (p.nodeName === "SCRIPT" || p.nodeName === "STYLE")) return;
    var left = v
      .replace(/rdmConstructIAValue\(\):Error!!!\s*iValue should 1~255!!!?/g, "")
      .replace(/^\s+|\s+$/g, "");
    if (left) {
      node.nodeValue = left;
    } else if (p) {
      p.removeChild(node);
    }
  }

  function scrub() {
    var root = document.documentElement;
    if (!root || typeof document.createTreeWalker === "undefined") return;
    var walker = document.createTreeWalker(root, 4, null, false);
    var n;
    while ((n = walker.nextNode())) scrubNode(n);
  }

  /* ------------------------------------------------------------- controls */

  function enableControls() {
    var els = document.querySelectorAll("input,select,textarea,button");
    for (var i = 0; i < els.length; i++) {
      var el = els[i];
      if (el.type === "hidden") continue;
      if (el.disabled) el.disabled = false;
      if (el.readOnly) el.readOnly = false;
      if (el.hasAttribute("disabled")) el.removeAttribute("disabled");
      if (el.hasAttribute("readonly")) el.removeAttribute("readonly");
      if (el.className && /(^|\s)disabled(\s|$)/.test(el.className)) {
        el.className = el.className.replace(/(^|\s)disabled(\s|$)/g, " ");
      }
    }
  }

  /* ------------------------------------------------------------------ ACS */

  function acsValue(id) {
    var e = document.getElementById(id);
    return e ? e.value : "";
  }

  function acsMsg(msg) {
    if (typeof window.showWarnModal === "function") window.showWarnModal(msg);
    else window.alert(msg);
  }

  function acsDisabled() {
    var a = document.getElementById("enableACSCWMP_no");
    if (a) a.checked = true;
    var b = document.getElementById("enableACSInform_no");
    if (b) b.checked = true;
  }

  function acsNote() {
    if (document.getElementById("zf_acs_note")) return;
    var host = document.querySelector(".config-lg-right-content");
    if (!host) return;
    var d = document.createElement("div");
    d.id = "zf_acs_note";
    d.style.cssText = "margin:12px 15px;padding:10px 14px;background:#fff4e5;" +
      "border-left:4px solid #e40000;color:#333;font-size:13px;line-height:1.5";
    d.textContent = "ACS / TR-069 is disabled on this unit. The values below " +
      "are stored locally for reference; ACS traffic stays blocked at the " +
      "firewall and DNS layer.";
    host.appendChild(d);
  }

  function acsApply() {
    var body = "acs_url=" + encodeURIComponent(acsValue("id_inAcsURL"));
    body += "&acs_user=" + encodeURIComponent(acsValue("id_inAcsUSerName"));
    body += "&conn_path=" + encodeURIComponent(acsValue("id_inConnReqPath"));
    body += "&conn_port=" + encodeURIComponent(acsValue("id_inConnReqPort"));
    body += "&conn_user=" + encodeURIComponent(acsValue("id_inConnReqName"));
    body += "&inform=" + encodeURIComponent(acsValue("formInformInterval_Val"));
    var p = acsValue("id_inAcsPwd");
    if (p && !/^\*+$/.test(p)) body += "&acs_pass=" + encodeURIComponent(p);
    var cp = acsValue("id_inConnReqPwd");
    if (cp && !/^\*+$/.test(cp)) body += "&conn_pass=" + encodeURIComponent(cp);

    var x = new XMLHttpRequest();
    x.open("POST", "/cgi-bin/zf_acs.cgi", true);
    x.setRequestHeader("Content-Type", "application/x-www-form-urlencoded");
    x.onreadystatechange = function () {
      if (x.readyState !== 4) return;
      if (x.status === 200) {
        acsDisabled();
        acsMsg("ACS settings saved. ACS / TR-069 remains disabled on this unit.");
      } else {
        acsMsg("ACS save failed (HTTP " + x.status + ").");
      }
    };
    x.send(body);
  }

  function acsIntercept() {
    var btn = document.getElementById("Apply");
    if (btn && !btn.getAttribute("data-zf-acs")) {
      btn.setAttribute("data-zf-acs", "1");
      btn.addEventListener("click", function (ev) {
        ev.preventDefault();
        if (ev.stopImmediatePropagation) ev.stopImmediatePropagation();
        acsApply();
      }, true);
    }
    if (typeof window.cwmpApply === "function" && !window.cwmpApply.zfAcs) {
      var f = function () { acsApply(); };
      f.zfAcs = 1;
      window.cwmpApply = f;
    }
  }

  function acsInit() {
    if (!document.getElementById("id_inAcsURL")) return;
    xhrGet(ACS_URL + "?t=" + new Date().getTime(), function (txt) {
      acs = parseKV(txt);
      var u = document.getElementById("id_inAcsURL");
      if (u && acs.ACS_URL) u.value = acs.ACS_URL;
      var n = document.getElementById("id_inAcsUSerName");
      if (n && acs.ACS_USER) n.value = acs.ACS_USER;
      var p = document.getElementById("id_inConnReqPort");
      if (p && acs.ACS_CONN_PORT) p.value = acs.ACS_CONN_PORT;
      var cp = document.getElementById("id_inConnReqPath");
      if (cp && acs.ACS_CONN_PATH) cp.value = acs.ACS_CONN_PATH;
      var cu = document.getElementById("id_inConnReqName");
      if (cu && acs.ACS_CONN_USER) cu.value = acs.ACS_CONN_USER;
      var iv = document.getElementById("formInformInterval_Val");
      if (iv && acs.ACS_INFORM) iv.value = acs.ACS_INFORM;
      acsDisabled();
      acsNote();
    });
    acsNote();
    acsDisabled();
    acsIntercept();
    acsDisabled();
    window.setInterval(function () {
      acsIntercept();
      var a = document.getElementById("enableACSCWMP_no");
      var b = document.getElementById("enableACSCWMP_yes");
      if (a && b && b.checked) { b.checked = false; a.checked = true; }
    }, 1000);
  }

  /* ---------------------------------------------------------------- cells */

  function setVal(id, v) {
    var e = document.getElementById(id);
    if (e && v !== undefined && v !== null) e.value = v;
  }

  function applyCells() {
    if (!cells) return;
    if (!document.getElementById("In4G_CELL")) return;
    var has4 = cells["4G_CELL"] && cells["4G_CELL"] !== "N/A";
    setVal("In4G_CELL", has4 ? cells["4G_CELL"] : "N/A");
    setVal("In4G_Network", has4 ? cells["4G_NETWORK"] : "N/A");
    setVal("In4G_DCI_NCI", has4 ? cells["4G_DCI_NCI"] : "N/A");
    setVal("In4G_PCI", has4 ? cells["4G_PCI"] : "N/A");
    setVal("In4G_BAND", has4 ? cells["4G_BAND"] : "N/A");
    setVal("In4G_BANDWIDTH", has4 ? cells["4G_BANDWIDTH"] : "N/A");
    setVal("In4G_EARFCN", has4 ? cells["4G_EARFCN"] : "N/A");
    setVal("In4G_RSRP", has4 ? cells["4G_RSRP"] : "--");
    setVal("In4G_RSRQ", has4 ? cells["4G_RSRQ"] : "--");
    setVal("In4G_SINR", has4 ? cells["4G_SINR"] : "--");
    setVal("In4G_Signal", has4 ? cells["4G_SIGNAL"] : "N/A");

    var has5 = cells["5G_CELL"] && cells["5G_CELL"] !== "";
    var tb5 = document.getElementById("idtbody_5GCell");
    if (tb5) tb5.style.display = has5 ? "" : "none";
    var note = document.getElementById("zf_cell_note");
    if (!has5 && has4) {
      if (!note && tb5 && tb5.parentNode) {
        note = document.createElement("div");
        note.id = "zf_cell_note";
        note.style.cssText = "margin:8px 15px;color:#666;font-size:13px";
        note.textContent = "5G NR is not registered; showing the active LTE anchor cell.";
        tb5.parentNode.parentNode.appendChild(note);
      }
    } else if (note && note.parentNode) {
      note.parentNode.removeChild(note);
    }

    if (typeof window.setCellValue === "function") {
      try { window.setCellValue(); } catch (e) {}
    }
  }

  function cellsRefresh() {
    xhrGet(CELL_URL + "?t=" + new Date().getTime(), function (txt) {
      cells = parseKV(txt);
      applyCells();
    });
  }

  function cellsInit() {
    if (!document.getElementById("In4G_CELL")) return;
    cellsRefresh();
    window.setInterval(cellsRefresh, 10000);
    var box = document.getElementById("Div_StatusArea");
    if (box && typeof MutationObserver !== "undefined") {
      var t = null;
      var mo = new MutationObserver(function () {
        if (t) window.clearTimeout(t);
        t = window.setTimeout(applyCells, 60);
      });
      mo.observe(box, { childList: true, subtree: true, characterData: true });
    }
    /* The stock timer replaces the hidden inputs every 15 s; if the
       observer ever misses it, repair the values on the next tick. */
    window.setInterval(function () {
      if (!cells) return;
      var e = document.getElementById("In4G_CELL");
      if (e && cells["4G_CELL"] && cells["4G_CELL"] !== "N/A" &&
          e.value !== cells["4G_CELL"]) {
        applyCells();
      }
    }, 2000);
  }

  /* ----------------------------------------------------------------- boot */

  function run() {
    xhrGet(OP_URL + "?t=" + new Date().getTime(), function (txt) {
      var v = (txt || "").split(/\r?\n/)[0].replace(/^\s+|\s+$/g, "");
      if (!v) return;
      op = v;
      paint();
      watch();
      window.setTimeout(paint, 600);
      window.setTimeout(paint, 1800);
    });
  }

  function boot() {
    scrub();
    run();
    enableControls();
    acsInit();
    cellsInit();
    if (typeof MutationObserver !== "undefined" && document.body) {
      var mo = new MutationObserver(enableControls);
      mo.observe(document.body, { childList: true, subtree: true });
    }
    window.setTimeout(enableControls, 600);
    window.setTimeout(enableControls, 1800);
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", boot);
  } else {
    boot();
  }
})();
