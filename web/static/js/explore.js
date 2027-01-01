// Explore page: example questions fill the form; error fragments (e.g. rate limit) are shown.
(function () {
	document.addEventListener('click', function (event) {
		var button = event.target.closest('.example-q');
		if (!button) { return; }
		var form = document.querySelector('.ask-form');
		if (!form) { return; }
		form.elements.question.value = button.dataset.question;
		form.elements.chart.value = button.dataset.chart || 'auto';
		form.elements.question.focus();
	});

	// htmx drops 4xx responses by default; the rate-limit answer is a fragment to display.
	document.addEventListener('htmx:beforeSwap', function (event) {
		if (event.detail.xhr.status === 429) {
			event.detail.shouldSwap = true;
			event.detail.isError = false;
		}
	});

	// A failed request (e.g. an expired CSRF token) is dropped by htmx: say so.
	document.addEventListener('htmx:responseError', function (event) {
		var area = document.getElementById('nl-result');
		if (area && event.detail.elt && event.detail.elt.closest('.ask-form')) {
			area.textContent = 'Something went wrong — reload the page and try again.';
		}
	});
	document.addEventListener('htmx:sendError', function () {
		var area = document.getElementById('nl-result');
		if (area) { area.textContent = 'Something went wrong — reload the page and try again.'; }
	});
})();

// Quantity slider: it only fills the "Exact quantity" field, whose change makes
// htmx reload the results. The server computes every pick; nothing is ranked here.
(function () {
	var DELAY = 250;

	function units(n) {
		return n === null ? 'Any quantity' : n.toLocaleString('en-US') + (n === 1 ? ' unit' : ' units');
	}

	function setupQuantity(box) {
		if (!box || box.dataset.ready) { return; }
		box.dataset.ready = '1';
		var ticks = JSON.parse(box.dataset.ticks || '[]');
		var slider = box.querySelector('[data-quantity-slider]');
		var stops = box.querySelector('[data-qty-ticks]');
		var field = box.querySelector('input[name="quantity"]');
		var out = box.querySelector('.qty-value');
		if (!slider || !stops || !field || !out) { return; }
		var timer = null;
		var last = slider.max > 0 ? Number(slider.max) : 1;
		var buttons = Array.prototype.slice.call(stops.querySelectorAll('button'));
		buttons.forEach(function (b) { b.style.setProperty('--at', (Number(b.dataset.index) / last * 100) + '%'); });

		function valueAt(index) { return index <= 0 ? null : ticks[index - 1]; }

		function show(index, quantity) {
			slider.value = index;
			slider.style.setProperty('--filled', (index / last * 100) + '%');
			out.textContent = units(quantity);
			slider.setAttribute('aria-valuetext', units(quantity));
			buttons.forEach(function (b) { b.classList.toggle('on', Number(b.dataset.index) === index); });
		}

		function choose(index, wait) {
			var quantity = valueAt(index);
			show(index, quantity);
			field.value = quantity === null ? '' : String(quantity);
			clearTimeout(timer);
			timer = setTimeout(function () {
				field.dispatchEvent(new Event('change', { bubbles: true }));
			}, wait);
		}

		function indexFor(quantity) {
			if (quantity === null) { return 0; }
			var index = 0;
			ticks.forEach(function (t, i) { if (t <= quantity) { index = i + 1; } });
			return index;
		}

		slider.hidden = false;
		stops.hidden = false;
		var start = /^\d+$/.test(field.value) ? Number(field.value) : null;
		show(indexFor(start), start);
		slider.addEventListener('input', function () { choose(Number(slider.value), DELAY); });
		buttons.forEach(function (b) {
			b.addEventListener('click', function () { choose(Number(b.dataset.index), 0); });
		});
		// Typing an exact quantity moves the handle to the nearest stop below it.
		field.addEventListener('input', function () {
			var quantity = /^\d+$/.test(field.value) && Number(field.value) > 0 ? Number(field.value) : null;
			show(indexFor(quantity), quantity);
		});
	}

	function setupTable() {
		var more = document.querySelector('[data-show-all]');
		if (!more || more.dataset.ready) { return; }
		more.dataset.ready = '1';
		var rows = document.querySelectorAll('.ex-table tr[data-extra]');
		rows.forEach(function (r) { r.classList.add('folded'); });
		more.hidden = false;
		more.addEventListener('click', function () {
			var folded = more.getAttribute('aria-expanded') !== 'true';
			rows.forEach(function (r) { r.classList.toggle('folded', !folded); });
			more.setAttribute('aria-expanded', folded ? 'true' : 'false');
			more.textContent = folded ? more.dataset.labelFew : more.dataset.labelAll;
		});
	}

	function setup() {
		setupQuantity(document.querySelector('.qty'));
		setupTable();
	}

	if (document.readyState === 'loading') { document.addEventListener('DOMContentLoaded', setup); } else { setup(); }
	// After a swap (new results, a new dataset), set up whatever is new.
	document.addEventListener('htmx:afterSettle', setup);
	document.addEventListener('htmx:oobAfterSwap', setupTable);
})();
