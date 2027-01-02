// Search page: the − and + buttons of "Pages to read". Without JavaScript the number field still works.
(function () {
	function setup() {
		var field = document.getElementById('pages');
		if (!field) { return; }
		document.querySelectorAll('[data-pages-step]').forEach(function (button) {
			button.hidden = false;
		});
	}

	// One listener for the page, so it survives the htmx swaps of the search area.
	document.addEventListener('click', function (event) {
		var button = event.target.closest && event.target.closest('[data-pages-step]');
		if (!button) { return; }
		var field = document.getElementById('pages');
		if (!field) { return; }
		var now = parseInt(field.value, 10);
		var min = Number(field.min) || 1;
		var max = Number(field.max) || 50;
		var next = Math.min(max, Math.max(min, (isNaN(now) ? min : now) + Number(button.dataset.pagesStep)));
		if (String(next) === field.value) { return; }
		field.value = String(next);
		// The estimate listens for "change" on the form.
		field.dispatchEvent(new Event('change', { bubbles: true }));
	});

	if (document.readyState === 'loading') { document.addEventListener('DOMContentLoaded', setup); } else { setup(); }
})();
