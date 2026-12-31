// Admin pages. No network call of its own:
// - keeps "Updated … ago" honest as the page sits open (the figures only change when the
//   owner follows "Refresh" or a period link). Measured from page load, not from the server
//   clock, so a skewed visitor clock cannot show "3 h ago" on a fresh page;
// - "Don't count this browser": the only place in the site that writes
//   localStorage.pms_no_track, which track.js reads (exactly '1' = not measured);
// - Features view: marks the row whose funnel HTMX just loaded and announces its name.
(function () {
	var loaded = Date.now();
	var NO_TRACK = 'pms_no_track';

	function ago(seconds) {
		if (seconds < 45) { return 'just now'; }
		var minutes = Math.round(seconds / 60);
		if (minutes < 60) { return minutes + ' min ago'; }
		var hours = Math.floor(minutes / 60);
		return hours + ' h ' + String(minutes % 60).padStart(2, '0') + ' min ago';
	}

	function tick() {
		var text = ago(Math.max(0, (Date.now() - loaded) / 1000));
		document.querySelectorAll('time[data-updated]').forEach(function (el) {
			el.textContent = text;
		});
	}

	setInterval(tick, 30000);

	// true / false, or null when this browser gives no localStorage (private mode, blocked site data).
	function notCounted() {
		try {
			return window.localStorage.getItem(NO_TRACK) === '1';
		} catch (e) {
			return null;
		}
	}

	function setupNoTrack() {
		var wrap = document.querySelector('[data-no-track-wrap]');
		var button = document.querySelector('button[data-no-track]');
		var note = document.querySelector('[data-no-track-note]');
		if (!wrap || !button || !note) { return; }
		wrap.hidden = false;

		function show(off, confirmation) {
			button.setAttribute('aria-pressed', off ? 'true' : 'false');
			if (confirmation) {
				note.textContent = off ? 'Saved: this browser is no longer counted.' : 'Saved: this browser is counted again.';
			} else {
				note.textContent = off ? 'Not counted. This browser only.' : 'This browser only.';
			}
		}

		var state = notCounted();
		if (state === null) {
			button.disabled = true;
			note.textContent = 'This browser blocks local storage, so it cannot be left out.';
			return;
		}
		show(state, false);
		// Live only from now on: the state shown on load is not read out, the confirmations are.
		note.setAttribute('aria-live', 'polite');

		button.addEventListener('click', function () {
			var off = button.getAttribute('aria-pressed') !== 'true';
			try {
				if (off) {
					window.localStorage.setItem(NO_TRACK, '1');
				} else {
					window.localStorage.removeItem(NO_TRACK);
				}
			} catch (e) {
				note.textContent = 'This browser refused to save the setting.';
				return;
			}
			show(notCounted() === true, true);
		});
	}

	// An expired login answers the funnel request with the login page: go there instead of
	// showing a login form inside the panel.
	document.addEventListener('htmx:beforeSwap', function (event) {
		var xhr = event.detail && event.detail.xhr;
		if (xhr && xhr.responseURL && xhr.responseURL.indexOf('/admin/login') !== -1) {
			event.detail.shouldSwap = false;
			window.location.href = '/admin/login';
		}
	});

	// Once a funnel is in the panel (never on a failed request or a login redirect): mark its row,
	// announce its name only, and bring it into view on a narrow screen where it sits below the table.
	document.addEventListener('htmx:afterSwap', function (event) {
		var panel = event.detail && event.detail.target;
		if (!panel || panel.id !== 'funnel-panel') { return; }
		var link = event.detail.requestConfig && event.detail.requestConfig.elt;
		var row = link && link.closest ? link.closest('tr') : null;
		if (row) {
			row.parentNode.querySelectorAll('tr[aria-current]').forEach(function (other) {
				other.removeAttribute('aria-current');
			});
			row.setAttribute('aria-current', 'true');
		}
		var heading = panel.querySelector('h2');
		var status = document.getElementById('funnel-status');
		if (heading && status) { status.textContent = 'Showing the steps of ' + heading.textContent.trim() + '.'; }
		var top = panel.getBoundingClientRect().top;
		if (top < 0 || top > window.innerHeight - 80) {
			panel.scrollIntoView({ block: 'start', behavior: 'smooth' });
		}
	});

	setupNoTrack();
})();
