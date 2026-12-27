// Renders every <script class="chart-data"> payload into the .chart div before it.
// Safe to run repeatedly: initialised charts are tracked, charts whose DOM was
// swapped out by htmx are disposed, and one shared handler resizes the rest.
(function () {
	var worldPromise = null;
	var live = [];

	function loadWorld() {
		if (!worldPromise) {
			worldPromise = fetch('/world.json')
				.then(function (r) {
					if (!r.ok) { throw new Error('world map unavailable'); }
					return r.json();
				})
				.catch(function (error) {
					worldPromise = null; // do not cache a failure
					throw error;
				});
		}
		return worldPromise;
	}

	function sweep() {
		live = live.filter(function (entry) {
			if (document.body.contains(entry.div)) { return true; }
			entry.chart.dispose();
			return false;
		});
	}

	function draw(div, payload) {
		if (!document.body.contains(div)) { return; }
		var chart = echarts.init(div);
		chart.setOption(payload.option);
		live.push({ div: div, chart: chart });
	}

	function init() {
		sweep();
		document.querySelectorAll('script.chart-data').forEach(function (script) {
			var div = script.previousElementSibling;
			if (!div || !div.classList.contains('chart') || div.dataset.ready) { return; }
			div.dataset.ready = '1';
			var payload = JSON.parse(script.textContent);
			if (payload.map_name) {
				loadWorld().then(function (geo) {
					echarts.registerMap(payload.map_name, geo);
					draw(div, payload);
				}).catch(function () {
					div.textContent = 'The map could not be loaded. Reload the page to try again.';
					div.classList.add('chart-failed');
				});
			} else {
				draw(div, payload);
			}
		});
	}

	window.addEventListener('resize', function () {
		live.forEach(function (entry) { entry.chart.resize(); });
	});
	// htmx:load fires once per top-level node of a swapped fragment (here the .chart
	// div and the <script> are two such siblings), so looking for scripts *inside*
	// event.target finds nothing. Scan the whole document instead; the data-ready
	// guard makes it cheap and idempotent.
	document.addEventListener('htmx:load', init);
	document.addEventListener('htmx:afterSwap', init);

	if (document.readyState === 'loading') {
		document.addEventListener('DOMContentLoaded', init);
	} else {
		init();
	}
})();
