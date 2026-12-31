// "Don't count this browser" switch, on the Help page (visitors) and in the admin bar (owner).
// The only place in the site that writes localStorage.pms_no_track, which track.js reads
// (exactly '1' = not measured). Does nothing on a page without the switch.
(function () {
	var NO_TRACK = 'pms_no_track';

	// true / false, or null when this browser gives no localStorage (private mode, blocked site data).
	function notCounted() {
		try {
			return window.localStorage.getItem(NO_TRACK) === '1';
		} catch (e) {
			return null;
		}
	}

	function setupNoTrack() {
		var wrap = document.querySelector('[data-no-track-wrap]');
		var button = document.querySelector('button[data-no-track]');
		var note = document.querySelector('[data-no-track-note]');
		if (!wrap || !button || !note) { return; }
		wrap.hidden = false;

		function show(off, confirmation) {
			button.setAttribute('aria-pressed', off ? 'true' : 'false');
			if (confirmation) {
				note.textContent = off ? 'Saved: this browser is no longer counted.' : 'Saved: this browser is counted again.';
			} else {
				note.textContent = off ? 'Not counted. This browser only.' : 'This browser only.';
			}
		}

		var state = notCounted();
		if (state === null) {
			button.disabled = true;
			note.textContent = 'This browser blocks local storage, so it cannot be left out.';
			return;
		}
		show(state, false);
		// Live only from now on: the state shown on load is not read out, the confirmations are.
		note.setAttribute('aria-live', 'polite');

		button.addEventListener('click', function () {
			var off = button.getAttribute('aria-pressed') !== 'true';
			try {
				if (off) {
					window.localStorage.setItem(NO_TRACK, '1');
				} else {
					window.localStorage.removeItem(NO_TRACK);
				}
			} catch (e) {
				note.textContent = 'This browser refused to save the setting.';
				return;
			}
			show(notCounted() === true, true);
		});
	}

	setupNoTrack();
})();
