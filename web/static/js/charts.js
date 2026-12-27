// Renders every <script class="chart-data"> payload into the .chart div before it.
// Safe to run repeatedly: initialised charts are tracked, charts whose DOM was
// swapped out by htmx are disposed, and one shared handler resizes the rest.
(function () {
	var worldPromise = null;
	var live = [];

	function loadWorld() {
		if (!worldPromise) {
			worldPromise = fetch('/world.json').then(function (r) { return r.json(); });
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

	function init(root) {
		sweep();
		(root || document).querySelectorAll('script.chart-data').forEach(function (script) {
			var div = script.previousElementSibling;
			if (!div || !div.classList.contains('chart') || div.dataset.ready) { return; }
			div.dataset.ready = '1';
			var payload = JSON.parse(script.textContent);
			if (payload.map_name) {
				loadWorld().then(function (geo) {
					echarts.registerMap(payload.map_name, geo);
					draw(div, payload);
				});
			} else {
				draw(div, payload);
			}
		});
	}

	window.addEventListener('resize', function () {
		live.forEach(function (entry) { entry.chart.resize(); });
	});
	// htmx:load fires for the page and for every swapped-in fragment.
	document.addEventListener('htmx:load', function (event) { init(event.target); });
	document.addEventListener('htmx:afterSwap', sweep);

	if (document.readyState === 'loading') {
		document.addEventListener('DOMContentLoaded', function () { init(document); });
	} else {
		init(document);
	}
})();
