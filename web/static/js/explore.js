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
// What is already set up is remembered here, not in the page: htmx restores a page
// from its history cache (Back button) as HTML, without any of our listeners.
(function () {
	var DELAY = 250;
	var ready = new WeakSet();

	function units(n) {
		return n === null ? 'Any quantity' : n.toLocaleString('en-US') + (n === 1 ? ' unit' : ' units');
	}

	function setupQuantity(box) {
		if (!box || ready.has(box)) { return; }
		var ticks = JSON.parse(box.dataset.ticks || '[]');
		var slider = box.querySelector('[data-quantity-slider]');
		var stops = box.querySelector('[data-qty-ticks]');
		var field = box.querySelector('input[name="quantity"]');
		var out = box.querySelector('.qty-value');
		if (!slider || !stops || !field || !out) { return; }
		ready.add(box);
		var timer = null;
		var last = Number(slider.max) > 0 ? Number(slider.max) : 1;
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

		function typed() {
			var text = field.value.trim();
			return /^\d+$/.test(text) && Number(text) > 0 ? Number(text) : null;
		}

		// A page restored by the Back button keeps its results but loses what was typed:
		// the address always matches the results shown, so it wins.
		var fromUrl = new URLSearchParams(window.location.search).get('quantity');
		if (fromUrl !== null) { field.value = fromUrl; }
		slider.hidden = false;
		stops.hidden = false;
		show(indexFor(typed()), typed());
		slider.addEventListener('input', function () { choose(Number(slider.value), DELAY); });
		// The slider has no name: its own "change" must not reach the form a second time.
		slider.addEventListener('change', function (event) { event.stopPropagation(); });
		buttons.forEach(function (b) {
			b.addEventListener('click', function () { choose(Number(b.dataset.index), 0); });
		});
		// Typing an exact quantity moves the handle to the nearest stop below it.
		field.addEventListener('input', function () { show(indexFor(typed()), typed()); });
	}

	// Rows after the first 20 are folded until "Show all"; without JavaScript, all show.
	function foldTable() {
		var more = document.querySelector('[data-show-all]');
		if (!more) { return; }
		var open = more.getAttribute('aria-expanded') === 'true';
		document.querySelectorAll('.ex-table tr[data-extra]').forEach(function (r) { r.classList.toggle('folded', !open); });
		more.textContent = open ? more.dataset.labelFew : more.dataset.labelAll;
		more.hidden = false;
	}

	// One listener for the whole page: it survives every swap and history restore.
	document.addEventListener('click', function (event) {
		var more = event.target.closest && event.target.closest('[data-show-all]');
		if (!more) { return; }
		more.setAttribute('aria-expanded', more.getAttribute('aria-expanded') === 'true' ? 'false' : 'true');
		foldTable();
	});

	function setup() {
		setupQuantity(document.querySelector('.qty'));
		foldTable();
	}

	if (document.readyState === 'loading') { document.addEventListener('DOMContentLoaded', setup); } else { setup(); }
	document.addEventListener('htmx:afterSettle', setup);
	document.addEventListener('htmx:oobAfterSwap', foldTable);
	document.addEventListener('htmx:historyRestore', setup);
})();
