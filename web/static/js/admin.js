// Admin pages. No network call of its own:
// - keeps "Updated … ago" honest as the page sits open (the figures only change when the
//   owner follows "Refresh" or a period link). Measured from page load, not from the server
//   clock, so a skewed visitor clock cannot show "3 h ago" on a fresh page;
// - Features view: marks the row whose funnel HTMX just loaded and announces its name.
(function () {
	var loaded = Date.now();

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

})();
