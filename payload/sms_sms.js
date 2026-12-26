'use strict';
'require view';
'require ui';
'require poll';

/* LuCI SMS frontend for the RIL adapter. */

function apiGet(ep) {
	return fetch(L.url('admin', 'cellular', 'api', 'sms_' + ep), { signal: AbortSignal.timeout(12000), credentials: 'same-origin' })
		.then(function (r) { return r.json(); })
		.catch(function () { return null; });
}

function apiPost(ep, obj) {
	var body = 'token=' + encodeURIComponent(L.env.token || '');
	for (var k in obj)
		body += '&' + encodeURIComponent(k) + '=' + encodeURIComponent(obj[k]);
	return fetch(L.url('admin', 'cellular', 'api', 'sms_' + ep), {
		signal: AbortSignal.timeout(45000), method: 'POST', credentials: 'same-origin',
		headers: { 'Content-Type': 'application/x-www-form-urlencoded' },
		body: body
	}).then(function (r) { return r.json(); }).catch(function () { return null; });
}

var state = {
	tab: 'messages',
	msgs: [], contacts: {}, contactList: [], settings: {},
	active: null, selected: {}
};

function esc(s) { return (s == null ? '' : String(s)); }
function isSent(m) { return /SENT|UNSENT/i.test(m.stat || ''); }
function contactName(num) { return state.contacts[num] || num; }

/* ------------------------------------------------------------- messages */

function conversations() {
	var by = Object.create(null);
	state.msgs.forEach(function (m) {
		var key = m.number || '(unknown)';
		(by[key] = by[key] || []).push(m);
	});
	var out = [];
	Object.keys(by).forEach(function (k) {
		var list = by[k].slice().sort(function (a, b) {
			return (a.ts || '').localeCompare(b.ts || '');
		});
		out.push({ number: k, list: list, last: list[list.length - 1] || {} });
	});
	out.sort(function (a, b) { return (b.last.ts || '').localeCompare(a.last.ts || ''); });
	return out;
}

function renderList(convs, filter) {
	var items = [];
	convs.forEach(function (c) {
		if (filter) {
			var hay = (contactName(c.number) + ' ' + (c.last.text || '')).toLowerCase();
			if (hay.indexOf(filter) < 0) return;
		}
		var sel = (state.active === c.number);
		items.push(E('div', {
			'class': 'sms-conv' + (sel ? ' sms-conv-active' : ''),
			'click': function () { state.active = c.number; redraw(); }
		}, [
			E('div', { 'class': 'sms-ava' }, [contactName(c.number).slice(0, 1).toUpperCase() || '+']),
			E('div', { 'class': 'sms-conv-main' }, [
				E('div', { 'class': 'sms-conv-top' }, [
					E('span', { 'class': 'sms-conv-name' }, [contactName(c.number)]),
					E('span', { 'class': 'sms-conv-time' }, [esc(c.last.ts).replace(/^\d{4}-/, '')])
				]),
				E('div', { 'class': 'sms-conv-snip' }, [esc(c.last.text).slice(0, 48)])
			])
		]));
	});
	if (!items.length)
		items.push(E('div', { 'class': 'sms-empty' }, [_('No messages in modem storage.')]));
	return items;
}

function renderChat() {
	if (!state.active)
		return [E('div', { 'class': 'sms-chat-empty' }, [_('Select a conversation, or start a new message.')])];
	var conv = conversations().filter(function (c) { return c.number === state.active; })[0];
	var rows = [];
	(conv ? conv.list : []).forEach(function (m) {
		rows.push(E('div', { 'class': 'sms-bubble-row ' + (isSent(m) ? 'sms-out' : 'sms-in') }, [
			E('label', { 'class': 'sms-pick' }, [
				E('div', { 'class': 'sms-bubble' }, [
					E('div', { 'class': 'sms-bubble-text' }, [esc(m.text)]),
					E('div', { 'class': 'sms-bubble-meta' }, [esc(m.ts) + '  #' + esc(m.index)])
				])
			])
		]));
	});
	return rows;
}

function redraw() {
	if (state.tab !== 'messages') return;
	var filter = (document.getElementById('sms-search') || {}).value || '';
	var convs = conversations();
	var left = document.getElementById('sms-list');
	var chat = document.getElementById('sms-chat');
	var head = document.getElementById('sms-chat-head');
	var count = document.getElementById('sms-count');
	if (left) { left.innerHTML = ''; renderList(convs, filter.toLowerCase()).forEach(function (n) { left.appendChild(n); }); }
	if (chat) { chat.innerHTML = ''; renderChat().forEach(function (n) { chat.appendChild(n); }); chat.scrollTop = chat.scrollHeight; }
	if (head) head.textContent = state.active ? contactName(state.active) : _('Messages');
	if (count) count.textContent = convs.length + ' ' + _('conversation(s) - refreshes every 15s');
}

function ingestContacts(arr) {
	state.contactList = Array.isArray(arr) ? arr : [];
	state.contacts = {};
	state.contactList.forEach(function (c) {
		if (c && c.number) state.contacts[c.number] = c.name || c.number;
	});
}

function reload() {
	return Promise.all([apiGet('list'), apiGet('contacts')]).then(function (res) {
                if (!Array.isArray(res[0])) return;
		state.msgs = Array.isArray(res[0]) ? res[0] : [];
		ingestContacts(res[1]);
		redraw();
	});
}

function messagesPanel(self) {
	var side = E('div', { 'class': 'sms-side' }, [
		E('div', { 'class': 'sms-toolbar' }, [
			E('button', {
				'class': 'cbi-button cbi-button-add',
				'click': ui.createHandlerFn(self, function () {
					var num = prompt(_('New message to number:'));
					if (num) { state.active = num.trim(); redraw(); }
				})
			}, ['+ ' + _('New')]),
			E('input', { 'id': 'sms-search', 'type': 'text', 'placeholder': _('Search'), 'keyup': redraw }),
			E('button', { 'class': 'cbi-button', 'click': ui.createHandlerFn(self, function () { return reload(); }) }, [_('Refresh')])
		]),
		E('div', { 'id': 'sms-list', 'class': 'sms-list' }, renderList(conversations(), '')),
		E('div', { 'id': 'sms-count', 'class': 'sms-foot' }, [''])
	]);

	var main = E('div', { 'class': 'sms-main' }, [
		E('div', { 'class': 'sms-main-head' }, [
			E('strong', { 'id': 'sms-chat-head' }, [_('Messages')]),
		]),
		E('div', { 'id': 'sms-chat', 'class': 'sms-chat' }, renderChat()),
		E('div', { 'class': 'sms-compose' }, [
			E('textarea', { 'id': 'sms-reply', 'maxlength': 160, 'placeholder': _('Plain text, up to 160 ASCII characters') }),
			E('button', {
				'class': 'cbi-button cbi-button-apply',
				'click': ui.createHandlerFn(self, function () {
					var ta = document.getElementById('sms-reply');
					var text = ta ? ta.value : '';
					var num = state.active;
					if (!num) { ui.addNotification(null, E('p', _('Pick or start a conversation first.'))); return; }
					if (ta.disabled || !text) return;
					ta.disabled = true;
					return apiPost('send', { number: num, text: text }).then(function (r) {
						ta.disabled = false;
						if (r && r.ok) { ta.value = ''; ui.addNotification(null, E('p', r.archived ? _('Submitted to modem.') : _('Submitted but could not save a copy.')), 'info'); return reload(); }
						ui.addNotification(null, E('p', (r && r.error) ? r.error : _('Delivery unknown. Check before sending again.')));
					});
				})
			}, [_('Send')])
		])
	]);

	return E('div', { 'class': 'sms-conv-wrap' }, [side, main]);
}

/* ------------------------------------------------------------- contacts */

function contactRows() {
	var box = document.getElementById('sms-contacts');
	if (!box) return;
	box.innerHTML = '';
	state.contactList.forEach(function (c, i) {
		box.appendChild(E('div', { 'style': 'display:flex;gap:8px;margin-bottom:6px' }, [
			E('input', { 'type': 'text', 'value': c.name || '', 'placeholder': _('Name'),
				'style': 'flex:1', 'change': function (ev) { state.contactList[i].name = ev.target.value; } }),
			E('input', { 'type': 'text', 'value': c.number || '', 'placeholder': _('Number'),
				'style': 'flex:1', 'change': function (ev) { state.contactList[i].number = ev.target.value; } }),
			E('button', { 'class': 'cbi-button cbi-button-remove',
				'click': function () { state.contactList.splice(i, 1); contactRows(); } }, [_('Remove')])
		]));
	});
	if (!state.contactList.length)
		box.appendChild(E('div', { 'style': 'color:#888;padding:8px' }, [_('No contacts yet.')]));
}

function contactsPanel(self) {
	return E('div', { 'class': 'sms-pad' }, [
		E('h3', {}, [_('Contact Book')]),
		E('p', {}, [_('Names here are shown instead of raw numbers in Messages.')]),
		E('div', { 'id': 'sms-contacts' }, []),
		E('div', { 'style': 'margin-top:10px;display:flex;gap:8px' }, [
			E('button', { 'class': 'cbi-button cbi-button-add',
				'click': function () { state.contactList.push({ name: '', number: '' }); contactRows(); } }, ['+ ' + _('Add Contact')]),
			E('button', { 'class': 'cbi-button cbi-button-apply',
				'click': ui.createHandlerFn(self, function () {
					var clean = state.contactList.filter(function (c) { return (c.number || '').trim() !== ''; });
					return apiPost('contacts', { save: 1, contacts: JSON.stringify(clean) }).then(function (r) {
						if (r && r.ok) { ingestContacts(clean); ui.addNotification(null, E('p', _('Contacts saved.')), 'info'); }
						else ui.addNotification(null, E('p', _('Save failed.')));
					});
				}) }, [_('Save')])
		])
	]);
}

/* ------------------------------------------------------------- settings */

function tonLabel(ton) {
	ton = parseInt(ton, 10);
	var map = { 145: 'international', 129: 'national/unknown', 161: 'national' };
	if (isNaN(ton) || ton === 0) return '-';
	return 'type-of-number ' + ton + (map[ton] ? ' (' + map[ton] + ')' : '');
}

function settingsBody(self) {
	var st = state.status || {};
	var smsc = st.smsc || '';
	var statusRows = [
		['Current SMS center', smsc || '-'],
		['Number type', tonLabel(st.ton)],
		['Inbox messages on device', (st.inbox != null ? st.inbox : '?')],
		['Sent messages archived', (st.sent != null ? st.sent : '?')],
		['Last read from modem', st.last_read || '-']
	].map(function (r) {
		return E('div', { 'class': 'sms-strow' }, [
			E('div', { 'class': 'sms-stk' }, [_(r[0])]),
			E('div', { 'class': 'sms-stv' }, [String(r[1])])
		]);
	});

	return E('div', { 'id': 'sms-settings-body' }, [
		E('div', { 'class': 'sms-card' }, [
			E('h4', {}, [_('Status')]),
			E('div', { 'class': 'sms-sttable' }, statusRows)
		]),
                E('p', { 'class': 'sms-desc' }, [_('The modem manages the SMS center. Incoming messages may take a minute to appear. Times show when messages were archived. Deletion is disabled.')])
	]);
}

function refreshSettings(self) {
	return apiGet('status').then(function (s) {
		if (s && typeof s === 'object' && !Array.isArray(s)) state.status = s;
		var host = document.getElementById('sms-settings-body');
		if (host && host.parentNode)
			host.parentNode.replaceChild(settingsBody(self || state.self), host);
	});
}

function settingsPanel(self) {
	return E('div', { 'class': 'sms-pad' }, [
		E('h3', {}, [_('SMS Settings')]),
		settingsBody(self)
	]);
}

/* ----------------------------------------------------------------- nav */

function selectTab(tab) {
	state.tab = tab;
	['messages', 'contacts', 'settings'].forEach(function (t) {
		var p = document.getElementById('sms-panel-' + t);
		if (p) p.style.display = (t === tab) ? '' : 'none';
		var b = document.getElementById('sms-navbtn-' + t);
		if (b) b.className = 'sms-navbtn' + (t === tab ? ' sms-navbtn-active' : '');
	});
	if (tab === 'messages') redraw();
	else if (tab === 'contacts') contactRows();
	else if (tab === 'settings') refreshSettings(state.self);
}

return view.extend({
	handleSave: null, handleSaveApply: null, handleReset: null,

	load: function () {
		return Promise.all([apiGet('list'), apiGet('contacts'), apiGet('status'), apiGet('settings')]);
	},

	render: function (data) {
		state.self = this;
		state.msgs = Array.isArray(data[0]) ? data[0] : [];
		ingestContacts(data[1]);
		state.status = (data[2] && typeof data[2] === 'object') ? data[2] : {};
		state.settings = (data[3] && typeof data[3] === 'object' && !Array.isArray(data[3])) ? data[3] : {};

		var css = E('style', {}, [
			'.sms-shell{display:flex;gap:0;border:1px solid var(--border-color-medium,#ddd);border-radius:8px;overflow:hidden;min-height:62vh}' +
			'.sms-nav{width:190px;flex:0 0 190px;background:var(--background-color-low,#f4f6fa);border-right:1px solid var(--border-color-medium,#ddd);display:flex;flex-direction:column;padding:10px 0}' +
			'.sms-navbtn{display:block;width:100%;text-align:left;padding:11px 16px;border:0;background:transparent;cursor:pointer;font-size:14px;color:inherit;border-left:3px solid transparent}' +
			'.sms-navbtn:hover{background:var(--background-color-high,#e8edf7)}' +
			'.sms-navbtn-active{background:var(--background-color-high,#e1e9fb);border-left-color:#2a4b8d;font-weight:600}' +
			'.sms-body{flex:1;min-width:0;display:flex;flex-direction:column}' +
			'.sms-pad{padding:16px}' +
			'.sms-conv-wrap{display:flex;flex:1;min-height:0}' +
			'.sms-side{width:300px;flex:0 0 300px;border-right:1px solid var(--border-color-medium,#ddd);display:flex;flex-direction:column;background:var(--background-color-low,#fafafa)}' +
			'.sms-toolbar{display:flex;gap:6px;padding:8px;border-bottom:1px solid var(--border-color-medium,#ddd);flex-wrap:wrap}' +
			'.sms-toolbar input{flex:1;min-width:70px}' +
			'.sms-list{flex:1;overflow:auto;max-height:52vh}' +
			'.sms-conv{display:flex;gap:8px;padding:8px 10px;cursor:pointer;border-bottom:1px solid var(--border-color-low,#eee)}' +
			'.sms-conv:hover{background:var(--background-color-high,#eef)}' +
			'.sms-conv-active{background:var(--background-color-high,#e6eefc)}' +
			'.sms-ava{width:34px;height:34px;border-radius:50%;background:#2a4b8d;color:#fff;display:flex;align-items:center;justify-content:center;font-weight:600;flex:0 0 34px}' +
			'.sms-conv-main{flex:1;min-width:0}' +
			'.sms-conv-top{display:flex;justify-content:space-between;gap:6px}' +
			'.sms-conv-name{font-weight:600;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}' +
			'.sms-conv-time{color:#888;font-size:85%;flex:0 0 auto}' +
			'.sms-conv-snip{color:#777;font-size:88%;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}' +
			'.sms-main{flex:1;display:flex;flex-direction:column;min-width:0}' +
			'.sms-main-head{display:flex;justify-content:space-between;align-items:center;gap:8px;padding:8px 12px;border-bottom:1px solid var(--border-color-medium,#ddd)}' +
			'.sms-chat{flex:1;overflow:auto;padding:12px;display:flex;flex-direction:column;gap:6px;max-height:48vh}' +
			'.sms-bubble-row{display:flex}.sms-in{justify-content:flex-start}.sms-out{justify-content:flex-end}' +
			'.sms-pick{display:flex;gap:6px;align-items:flex-start;max-width:78%}' +
			'.sms-bubble{background:var(--background-color-high,#eef);border-radius:10px;padding:7px 10px}' +
			'.sms-out .sms-bubble{background:#2a4b8d;color:#fff}' +
			'.sms-bubble-text{white-space:pre-wrap;word-break:break-word}' +
			'.sms-bubble-meta{font-size:78%;opacity:.65;margin-top:3px}' +
			'.sms-compose{display:flex;gap:6px;padding:8px;border-top:1px solid var(--border-color-medium,#ddd)}' +
			'.sms-compose textarea{flex:1;resize:vertical;min-height:38px}' +
			'.sms-empty,.sms-chat-empty{padding:18px;color:#888;text-align:center}' +
			'.sms-foot{padding:6px 10px;color:#888;font-size:85%;border-top:1px solid var(--border-color-low,#eee)}' +
			'.sms-card{border:1px solid var(--border-color-medium,#ddd);border-radius:8px;padding:14px 16px;margin:0 0 14px}' +
			'.sms-card h4{margin:0 0 8px}' +
			'.sms-desc{color:#888;font-size:88%;margin:0 0 10px;max-width:660px}' +
			'.sms-flabel{display:block;font-size:88%;color:#777;margin:0 0 4px}' +
			'.sms-sttable{display:flex;flex-direction:column}' +
			'.sms-strow{display:flex;justify-content:space-between;gap:12px;padding:8px 0;border-bottom:1px solid var(--border-color-low,#eee)}' +
			'.sms-strow:last-child{border-bottom:0}' +
			'.sms-stk{color:#777}.sms-stv{font-weight:600;text-align:right;word-break:break-all}' +
			'@media (max-width:720px){.sms-shell{flex-direction:column}.sms-nav{width:auto;flex:0 0 auto;flex-direction:row;overflow:auto}.sms-navbtn{border-left:0;border-bottom:3px solid transparent}.sms-navbtn-active{border-left:0;border-bottom-color:#2a4b8d}.sms-conv-wrap{flex-direction:column}.sms-side{width:auto;flex:0 0 auto}}'
		]);

		function navbtn(id, label) {
			return E('button', {
				'id': 'sms-navbtn-' + id,
				'class': 'sms-navbtn' + (state.tab === id ? ' sms-navbtn-active' : ''),
				'click': function () { selectTab(id); }
			}, [label]);
		}

		var nav = E('div', { 'class': 'sms-nav' }, [
			navbtn('messages', _('Messages')),
			navbtn('contacts', _('Contact Book')),
			navbtn('settings', _('SMS Settings'))
		]);

		var body = E('div', { 'class': 'sms-body' }, [
			E('div', { 'id': 'sms-panel-messages', 'style': state.tab === 'messages' ? '' : 'display:none' }, [messagesPanel(this)]),
			E('div', { 'id': 'sms-panel-contacts', 'style': state.tab === 'contacts' ? '' : 'display:none' }, [contactsPanel(this)]),
			E('div', { 'id': 'sms-panel-settings', 'style': state.tab === 'settings' ? '' : 'display:none' }, [settingsPanel(this)])
		]);

		var root = E('div', { 'id': 'sms-app' }, [
			css,
			E('h2', {}, [_('SMS')]),
			E('div', { 'class': 'sms-shell' }, [nav, body])
		]);

		poll.add(function () { if (document.getElementById('sms-list') && state.tab === 'messages') return reload(); }, 15);
		window.setTimeout(function () { contactRows(); redraw(); }, 50);
		return root;
	}
});
