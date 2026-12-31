// Admin pages: keeps "Updated … ago" honest as the page sits open. No network call:
// the figures only change when the owner follows "Refresh" or a period link.
(function () {
	function ago(seconds) {
		if (seconds < 45) { return 'just now'; }
		var minutes = Math.round(seconds / 60);
		if (minutes < 60) { return minutes + ' min ago'; }
		var hours = Math.floor(minutes / 60);
		return hours + ' h ' + String(minutes % 60).padStart(2, '0') + ' min ago';
	}

	function tick() {
		var now = Date.now() / 1000;
		document.querySelectorAll('time[data-rendered]').forEach(function (el) {
			var rendered = Number(el.dataset.rendered);
			if (rendered) { el.textContent = ago(Math.max(0, now - rendered)); }
		});
	}

	// The server clock gave the render time; measure from page load so a skewed
	// visitor clock cannot show "3 h ago" on a fresh page.
	var loaded = Date.now() / 1000;
	document.querySelectorAll('time[data-rendered]').forEach(function (el) {
		el.dataset.rendered = String(loaded);
	});
	setInterval(tick, 30000);
})();
