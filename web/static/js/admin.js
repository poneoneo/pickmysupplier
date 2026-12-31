// Admin pages: keeps "Updated … ago" honest as the page sits open. No network call:
// the figures only change when the owner follows "Refresh" or a period link.
// Measured from page load (not from the server clock), so a skewed visitor clock
// cannot show "3 h ago" on a fresh page.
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
})();
