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
})();
