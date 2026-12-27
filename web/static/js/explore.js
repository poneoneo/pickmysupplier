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
