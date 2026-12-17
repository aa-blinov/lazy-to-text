import { defineConfig } from 'vitest/config';
import { svelte } from '@sveltejs/vite-plugin-svelte';

export default defineConfig({
  plugins: [svelte({ hot: false })],
  resolve: { conditions: ['browser'], dedupe: ['svelte'] },
  test: {
    environment: 'jsdom',
    include: ['tests/**/*.test.js'],
    server: { deps: { inline: ['svelte', '@testing-library/svelte', '@testing-library/svelte-core'] } },
    setupFiles: ['tests/setup.js'],
    // The kit's barrel imports every component, so the first render in a file
    // takes longer than the default 5 s under parallel test load.
    testTimeout: 15000,
    globals: true,
  },
});
