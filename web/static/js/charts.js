// Renders every <script class="chart-data"> payload into the .chart div before it.
(function () {
	var worldPromise = null;

	function loadWorld() {
		if (!worldPromise) {
			worldPromise = fetch('/world.json').then(function (r) { return r.json(); });
		}
		return worldPromise;
	}

	function draw(div, payload) {
		var chart = echarts.init(div);
		chart.setOption(payload.option);
		window.addEventListener('resize', function () { chart.resize(); });
	}

	function init() {
		document.querySelectorAll('script.chart-data').forEach(function (script) {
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

	if (document.readyState === 'loading') {
		document.addEventListener('DOMContentLoaded', init);
	} else {
		init();
	}
})();
