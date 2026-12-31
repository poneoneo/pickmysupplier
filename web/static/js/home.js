// Home demo: redraws the page when the quantity changes. The server drew it at the starting quantity.
// No pick is made here: the server worked out one state per quantity where new offers open
// (web/home_demo.py), and this file only looks up the state in force and shows it.
(function () {
	'use strict';
	const data = document.getElementById('home-demo');
	const input = document.getElementById('q');
	if (!data || !input) { return; }
	const { offers, states } = JSON.parse(data.textContent);

	const $ = (selector) => document.querySelector(selector);
	const all = (selector) => [...document.querySelectorAll(selector)];
	const units = (n) => `${n} unit${n === 1 ? '' : 's'}`;
	const money = (value, digits = 2) => '$' + value.toLocaleString('en-US', { minimumFractionDigits: digits, maximumFractionDigits: digits });
	const byOffer = (selector) => new Map(all(selector).map((node) => [Number(node.dataset.offer), node]));

	const body = $('#rows');
	const rows = byOffer('#rows tr');
	const tiles = byOffer('.tile');
	const dots = byOffer('.plot circle');
	const ticks = all('.tick');
	const meaning = Object.fromEntries(all('.legend [data-kind]').map((node) => [node.dataset.kind, node.textContent.trim()]));
	const middle = $('#mid');
	const calm = matchMedia('(prefers-reduced-motion: reduce)');

	// Red wins: an offer that is both the best buy and the cheapest shows as the best buy.
	function kindOf(offer, quantity, state) {
		if (offer.moq > quantity) { return 'closed'; }
		if (offer.id === state.best_buy) { return 'best'; }
		return offer.id === state.cheapest || offer.id === state.best_rated ? 'pick' : 'open';
	}

	const setMark = (node, kind) => node.querySelector('use').setAttribute('href', `#mark-${kind}`);

	function showPick(selector, offer, kind) {
		const card = $(selector);
		setMark(card, kind);
		card.querySelector('b').textContent = offer.supplier;
		card.querySelector('.v').textContent = money(offer.price);
		card.querySelector('.d').textContent = `Rated ${offer.rating.toFixed(1)}, ${units(offer.moq)} minimum`;
	}

	function showSaving(quantity, state, next) {
		const best = offers[state.best_buy];
		const saved = (state.middle_price - best.price) * quantity;
		const card = $('#pick-saving');
		const amount = card.querySelector('.v');
		card.querySelector('small').textContent = saved > 0 ? `You save on ${units(quantity)}` : `At ${units(quantity)}`;
		amount.classList.toggle('none', saved <= 0);
		amount.textContent = saved > 0 ? money(saved, 0) : 'No saving yet';
		card.querySelector('.why').textContent = saved > 0
			? `${best.supplier} at ${money(best.price)} each. The middle price is ${money(state.middle_price)}.`
			: (next ? `More offers open from ${next.from} units.` : '');
	}

	function showCount(quantity, next) {
		const open = offers.filter((offer) => offer.moq <= quantity).length;
		const count = document.createElement('b');
		count.textContent = `${open} of ${offers.length} offers`;
		let rest = 'Every supplier is open to you.';
		if (next) {
			const more = offers.filter((offer) => offer.moq === next.from).length;
			rest = `Order ${next.from} and ${more} more ${more === 1 ? 'opens' : 'open'} up.`;
		}
		$('#fit').replaceChildren(count, ` accept this order. ${rest}`);
	}

	// The same rows are moved, not redrawn, so the eye can follow an offer.
	function orderRows(quantity, slide) {
		const wanted = [...offers].sort((a, b) => (a.moq > quantity) - (b.moq > quantity) || a.id - b.id).map((offer) => rows.get(offer.id));
		if (wanted.every((row, i) => row === body.children[i])) { return; }
		const before = wanted.map((row) => row.getBoundingClientRect().top);
		wanted.forEach((row) => body.append(row));
		if (!slide || calm.matches) { return; }
		wanted.forEach((row, i) => {
			row.getAnimations().forEach((animation) => animation.cancel());
			const shift = before[i] - row.getBoundingClientRect().top;
			if (shift) {
				row.animate([{ transform: `translateY(${shift}px)` }, { transform: 'none' }], { duration: 420, easing: 'cubic-bezier(.2,.8,.2,1)' });
			}
		});
	}

	function showSquares(quantity, state) {
		offers.forEach((offer) => {
			const kind = kindOf(offer, quantity, state);
			const row = rows.get(offer.id);
			if (row.className === kind) { return; }
			const tile = tiles.get(offer.id);
			row.className = kind;
			tile.className = `tile ${kind}`;
			setMark(row, kind);
			setMark(tile, kind);
			row.querySelector('.meaning').textContent = meaning[kind];
			dots.get(offer.id).setAttribute('class', kind);
		});
	}

	function render(slide) {
		const quantity = Number(input.value);
		const state = states.filter((s) => s.from <= quantity).pop();
		const next = states.find((s) => s.from > quantity);
		const at = (quantity - input.min) / (input.max - input.min);
		input.style.setProperty('--filled', `calc(26px + ${at} * (100% - 52px))`);
		input.setAttribute('aria-valuetext', units(quantity));
		$('#qv').textContent = units(quantity);
		ticks.forEach((tick) => tick.classList.toggle('on', Number(tick.dataset.quantity) <= quantity));
		showCount(quantity, next);
		showSaving(quantity, state, next);
		[['#pick-cheapest', state.cheapest], ['#pick-rated', state.best_rated]].forEach(([card, id]) => {
			showPick(card, offers[id], kindOf(offers[id], quantity, state));
		});
		orderRows(quantity, slide);
		showSquares(quantity, state);
		// Same scale as plot_y in home.html
		const y = 184 - (state.middle_rating - 3) * 85;
		middle.setAttribute('y1', y);
		middle.setAttribute('y2', y);
	}

	input.addEventListener('input', () => render(true));
	input.addEventListener('change', () => { $('#fit-live').textContent = $('#fit').textContent; });
	ticks.forEach((tick) => tick.addEventListener('click', () => {
		input.value = tick.dataset.quantity;
		input.dispatchEvent(new Event('input', { bubbles: true }));
		input.dispatchEvent(new Event('change', { bubbles: true }));
	}));

	// The slider only appears once a first drawing has worked.
	render(false);
	$('#slide').hidden = false;
	// On reload or Back, the browser may put the last quantity back after this script ran.
	window.addEventListener('pageshow', () => render(false));
})();
