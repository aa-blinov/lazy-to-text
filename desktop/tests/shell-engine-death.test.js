// An engine that dies on its own: started again a few times by itself, and the
// reason written down for the person who has to find it.
import { createRequire } from 'node:module';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { afterEach, describe, expect, it } from 'vitest';

const require = createRequire(import.meta.url);
const { createRestartPolicy } = require('../electron/restart-policy.cjs');
const { formatDeath, appendBounded } = require('../electron/death-record.cjs');

describe('starting a dead engine again by itself', () => {
  it('allows a few starts and then leaves it to the person', () => {
    let now = 0;
    const policy = createRestartPolicy({ limit: 3, windowMs: 1000, now: () => now });

    expect([policy.take(), policy.take(), policy.take()]).toEqual([true, true, true]);
    expect(policy.take()).toBe(false);
  });

  it('allows another start once the window has passed', () => {
    let now = 0;
    const policy = createRestartPolicy({ limit: 2, windowMs: 1000, now: () => now });
    policy.take();
    policy.take();
    expect(policy.take()).toBe(false);

    now = 1500;

    expect(policy.take()).toBe(true);
  });

  it('forgets the starts when the person restarts the engine themselves', () => {
    const policy = createRestartPolicy({ limit: 1, windowMs: 60000, now: () => 0 });
    policy.take();
    expect(policy.take()).toBe(false);

    policy.reset();

    expect(policy.take()).toBe(true);
  });

  it('is three starts in ten minutes unless told otherwise', () => {
    const policy = createRestartPolicy({ now: () => 5 });
    expect([policy.take(), policy.take(), policy.take(), policy.take()]).toEqual([true, true, true, false]);
  });
});

describe('the record of an engine that died', () => {
  const dirs = [];
  afterEach(() => {
    for (const d of dirs.splice(0)) fs.rmSync(d, { recursive: true, force: true });
  });
  const scratch = () => {
    const d = fs.mkdtempSync(path.join(os.tmpdir(), 'l2t-death-'));
    dirs.push(d);
    return d;
  };

  it('says when, how it ended and what it last printed', () => {
    const text = formatDeath({
      at: new Date('2026-12-02T19:22:44.000Z'),
      code: 3221225477,
      signal: null,
      tail: ['Windows fatal exception: access violation', '  File "audio.py", line 9 in stop'],
    });

    expect(text).toContain('[2026-12-02T19:22:44.000Z] the engine exited: code=3221225477 signal=none');
    expect(text).toContain('last lines on stderr (2):');
    expect(text).toContain('    Windows fatal exception: access violation');
  });

  it('says so when the process printed nothing', () => {
    const text = formatDeath({ at: 0, code: null, signal: 'SIGKILL', tail: [] });
    expect(text).toContain('code=none signal=SIGKILL');
    expect(text).toContain('(nothing on stderr)');
  });

  it('appends, creating the folder, and keeps one old file when it grows past the cap', () => {
    const file = path.join(scratch(), 'deep', 'engine-exits.log');

    appendBounded(file, 'first\n', 20);
    appendBounded(file, 'second record that is long\n', 20);
    appendBounded(file, 'third\n', 20);

    expect(fs.readFileSync(file, 'utf8')).toBe('third\n');
    expect(fs.readFileSync(`${file}.1`, 'utf8')).toBe('first\nsecond record that is long\n');
  });
});
