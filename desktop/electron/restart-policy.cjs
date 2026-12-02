'use strict';
// How often a dead engine is started again by itself.
//
// An engine that dies on its own (a native crash in an audio or inference
// library, say) leaves dictation off until someone presses Restart, which can
// be hours. Starting it again is the right answer, but not without limit: an
// engine that dies at once, every time, would be started in a loop. So the
// shell may start it again a few times in a window of time and then leaves the
// decision to the person at the dialog.

const DEFAULT_LIMIT = 3;
const DEFAULT_WINDOW_MS = 10 * 60 * 1000;

function createRestartPolicy({ limit = DEFAULT_LIMIT, windowMs = DEFAULT_WINDOW_MS, now = Date.now } = {}) {
  let starts = [];
  return {
    /** Whether another automatic start is allowed now; counts it when it is. */
    take() {
      const at = now();
      starts = starts.filter((t) => at - t < windowMs);
      if (starts.length >= limit) return false;
      starts.push(at);
      return true;
    },
    /** Forget the starts so far (the person restarted the engine themselves). */
    reset() {
      starts = [];
    },
  };
}

module.exports = { createRestartPolicy, DEFAULT_LIMIT, DEFAULT_WINDOW_MS };
