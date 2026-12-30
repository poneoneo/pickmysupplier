// Anonymous audience measurement: page views, visible time and feature steps, sent to POST /t.
// Nothing is stored except a random visit id (sessionStorage) and a "started" flag; no cookie.
// Off when the browser sends Do Not Track / Global Privacy Control, or localStorage.pms_no_track === "1".
(function () {
	'use strict';
	try {
		var PAGES = ['/', '/explore', '/search', '/help'];
		var HEADER = 'X-Visit-Id';
		var BEAT_EVERY = 15000;
		var MAX_BEAT_MS = 20000;
		var MAX_EVENTS = 20;
		var STEP_DELAY = 1000;
		// Steps worth reporting once per page load (the others, e.g. "asked", are repeatable).
		var ONCE_STEPS = { opened: 1, changed: 1, form_opened: 1 };

		function optedOut() {
			try {
				if (navigator.doNotTrack === '1' || window.doNotTrack === '1') { return true; }
				if (navigator.globalPrivacyControl === true) { return true; }
			} catch (e) { /* ignore */ }
			try {
				if (window.localStorage.getItem('pms_no_track') === '1') { return true; }
			} catch (e) { /* storage unavailable: keep measuring */ }
			return false;
		}

		var path = window.location.pathname;
		if (optedOut() || PAGES.indexOf(path) === -1) { return; }

		function randomId() {
			var bytes = new Uint8Array(16);
			window.crypto.getRandomValues(bytes);
			var out = '';
			for (var i = 0; i < bytes.length; i++) { out += (bytes[i] < 16 ? '0' : '') + bytes[i].toString(16); }
			return out;
		}

		function readStore(key) {
			try { return window.sessionStorage.getItem(key); } catch (e) { return null; }
		}
		function writeStore(key, value) {
			try { window.sessionStorage.setItem(key, value); } catch (e) { /* ignore */ }
		}

		// Without a working sessionStorage a visit could not be told apart across pages: measure nothing.
		try {
			window.sessionStorage.getItem('pms_visit');
		} catch (e) { return; }

		var visitId = readStore('pms_visit');
		if (!/^[0-9a-f]{32}$/.test(visitId || '')) {
			visitId = randomId();
			writeStore('pms_visit', visitId);
		}

		function referrer() {
			var host = '';
			try { host = new URL(document.referrer).hostname.toLowerCase(); } catch (e) { return 'direct'; }
			if (!host || host === window.location.hostname.toLowerCase()) { return 'direct'; }
			if (/(^|\.)google\./.test(host)) { return 'google'; }
			if (/(^|\.)linkedin\.com$/.test(host) || host === 'lnkd.in') { return 'linkedin'; }
			if (/(^|\.)github\.com$/.test(host)) { return 'github'; }
			return 'other';
		}

		function device() {
			var width = window.innerWidth;
			return width < 640 ? 'mobile' : (width < 1024 ? 'tablet' : 'desktop');
		}

		var queue = [];
		var flushTimer = null;

		function post(batch) {
			var body = JSON.stringify({ v: visitId, e: batch });
			try {
				if (navigator.sendBeacon && navigator.sendBeacon('/t', new Blob([body], { type: 'application/json' }))) { return; }
			} catch (e) { /* fall back to fetch */ }
			try {
				var headers = { 'Content-Type': 'application/json' };
				headers[HEADER] = visitId;
				var request = window.fetch('/t', { method: 'POST', keepalive: true, credentials: 'same-origin', headers: headers, body: body });
				if (request && request.catch) { request.catch(function () {}); }
			} catch (e) { /* measurement never breaks the page */ }
		}

		function flush() {
			if (flushTimer) { window.clearTimeout(flushTimer); flushTimer = null; }
			try {
				while (queue.length) {
					var batch = queue.splice(0, MAX_EVENTS);
					if (batch[0].t === 'start') { writeStore('pms_started', '1'); }
					post(batch);
				}
			} catch (e) { /* ignore */ }
		}

		function scheduleFlush() {
			if (!flushTimer) { flushTimer = window.setTimeout(flush, STEP_DELAY); }
		}

		function pushStep(feature, step) {
			queue.push({ t: 'step', f: feature, s: step });
			scheduleFlush();
		}

		// Visible time since the last beat.
		var visibleSince = document.visibilityState === 'visible' ? Date.now() : null;

		function pushBeat() {
			var now = Date.now();
			var ms = visibleSince === null ? 0 : now - visibleSince;
			if (visibleSince !== null) { visibleSince = now; }
			ms = Math.min(Math.round(ms), MAX_BEAT_MS);
			if (ms > 0) { queue.push({ t: 'beat', path: path, ms: ms }); }
		}

		// The first event of a visit is "start"; a later page of the same visit only sends "view".
		if (readStore('pms_started') !== '1') {
			queue.push({ t: 'start', path: path, ref: referrer(), dev: device() });
		}
		queue.push({ t: 'view', path: path });

		window.setInterval(function () { pushBeat(); flush(); }, BEAT_EVERY);

		document.addEventListener('visibilitychange', function () {
			if (document.visibilityState === 'hidden') {
				pushBeat();
				visibleSince = null;
				flush();
			} else {
				visibleSince = Date.now();
			}
		});
		window.addEventListener('pagehide', function () {
			pushBeat();
			flush();
		});

		// Interaction steps. "changed" listens to input/change events, "opened" to click/focusin,
		// submit-type steps to a validated submit (a submit blocked by native validation never fires it),
		// everything else to clicks.
		var SUBMIT_STEPS = { asked: 1, started: 1, added: 1, retried: 1 };
		var done = {};
		function record(node) {
			var feature = node.getAttribute('data-feature');
			var step = node.getAttribute('data-step');
			if (ONCE_STEPS[step]) {
				if (done[feature + ':' + step]) { return; }
				done[feature + ':' + step] = true;
			}
			pushStep(feature, step);
		}
		function onInteraction(kind) {
			return function (event) {
				try {
					var node = event.target && event.target.closest ? event.target.closest('[data-feature][data-step]') : null;
					if (!node) { return; }
					var step = node.getAttribute('data-step');
					var wanted = step === 'changed' ? (kind === 'change' || kind === 'input')
						: (step === 'opened' ? (kind === 'click' || kind === 'focusin')
						: (!SUBMIT_STEPS[step] && kind === 'click'));
					if (wanted) { record(node); }
				} catch (e) { /* ignore */ }
			};
		}
		document.addEventListener('click', onInteraction('click'));
		document.addEventListener('change', onInteraction('change'));
		document.addEventListener('input', onInteraction('input'));
		document.addEventListener('focusin', onInteraction('focusin'));
		document.addEventListener('submit', function (event) {
			try {
				var form = event.target;
				var node = event.submitter && event.submitter.closest ? event.submitter.closest('[data-feature][data-step]') : null;
				if (!node && form && form.querySelector) { node = form.querySelector('[type=submit][data-feature][data-step]'); }
				if (!node && form && form.id) { node = document.querySelector('[type=submit][form="' + form.id + '"][data-feature][data-step]'); }
				if (node && SUBMIT_STEPS[node.getAttribute('data-step')]) { record(node); }
			} catch (e) { /* ignore */ }
		});

		// Shown steps: elements marked data-feature-shown="feature:step [feature:step ...]",
		// reported once per element. Only result steps may repeat after a new result; every other
		// shown step is sent at most once per page load.
		var REPEATABLE = { 'explore_filters:cards_shown': 1, 'best_picks:shown': 1, 'nl_question:chart_shown': 1 };
		var shownDone = {};
		var seen = typeof WeakSet === 'function' ? new WeakSet() : null;
		function scanShown() {
			try {
				var nodes = document.querySelectorAll('[data-feature-shown]');
				for (var i = 0; i < nodes.length; i++) {
					if (seen) {
						if (seen.has(nodes[i])) { continue; }
						seen.add(nodes[i]);
					}
					var tokens = nodes[i].getAttribute('data-feature-shown').split(/\s+/);
					for (var j = 0; j < tokens.length; j++) {
						var parts = tokens[j].split(':');
						if (parts.length !== 2 || !parts[0] || !parts[1]) { continue; }
						if (!REPEATABLE[tokens[j]]) {
							if (shownDone[tokens[j]]) { continue; }
							shownDone[tokens[j]] = true;
						}
						pushStep(parts[0], parts[1]);
					}
				}
			} catch (e) { /* ignore */ }
		}

		function onReady() {
			scanShown();
			if (document.body) {
				document.body.addEventListener('htmx:afterSwap', scanShown);
				document.body.addEventListener('htmx:configRequest', function (event) {
					try { event.detail.headers[HEADER] = visitId; } catch (e) { /* ignore */ }
				});
			}
		}
		if (document.readyState === 'loading') {
			document.addEventListener('DOMContentLoaded', onReady);
		} else {
			onReady();
		}
		scheduleFlush();
	} catch (e) { /* measurement never breaks the page */ }
})();
