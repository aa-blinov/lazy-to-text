// jsdom paints no frames, so a Svelte transition would wait for its end
// forever and leave its element in the document. Here motion finishes at
// once, the way it does for a person who prefers reduced motion. A test that
// checks an overlay is gone waits for that, as a person would.
if (typeof Element !== 'undefined' && typeof Element.prototype.animate !== 'function') {
  Element.prototype.animate = function animate() {
    const animation = {
      currentTime: 0,
      playState: 'running',
      effect: null,
      onfinish: null,
      cancel() {
        animation.playState = 'idle';
      },
      finish() {
        if (animation.playState !== 'running') return;
        animation.playState = 'finished';
        animation.onfinish?.();
      },
    };
    animation.finished = Promise.resolve().then(() => {
      animation.finish();
      return animation;
    });
    return animation;
  };
  // The kit's Toaster asks for running animations before it moves a toast.
  Element.prototype.getAnimations ??= () => [];
}

// Svelte 5 measures `bind:clientWidth` and its kin with a ResizeObserver, and
// the kit's Table observes its frame the same way; jsdom lays nothing out, so
// an observer that never fires is honest.
globalThis.ResizeObserver ??= class ResizeObserver {
  observe() {}
  unobserve() {}
  disconnect() {}
};
