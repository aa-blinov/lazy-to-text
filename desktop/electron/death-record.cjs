'use strict';
// What the shell writes down when the engine dies.
//
// The engine's own log ends where the process ends: a crash in native code
// leaves no Python error and no entry. The shell is the one that sees the
// exit, with its code or signal and the last lines the process printed to
// stderr (a fault handler prints the stacks of a native crash there). Those
// are written to a file beside the engine's log, so the reason survives the
// session instead of living in memory until the window closes.

const fs = require('node:fs');
const path = require('node:path');

const MAX_BYTES = 256 * 1024;

/** One record: when, how the process ended, and the last lines it printed. */
function formatDeath({ at, code, signal, tail }) {
  const when = (at instanceof Date ? at : new Date(at)).toISOString();
  const lines = Array.isArray(tail) ? tail : String(tail || '').split('\n').filter(Boolean);
  const how = `code=${code ?? 'none'} signal=${signal ?? 'none'}`;
  const body = lines.length
    ? lines.map((line) => `    ${line}`).join('\n')
    : '    (nothing on stderr)';
  return `[${when}] the engine exited: ${how}\n  last lines on stderr (${lines.length}):\n${body}\n`;
}

/** Append to ``file``; past ``maxBytes`` the old file is kept once as ``.1``. */
function appendBounded(file, text, maxBytes = MAX_BYTES) {
  fs.mkdirSync(path.dirname(file), { recursive: true });
  try {
    if (fs.statSync(file).size > maxBytes) fs.renameSync(file, `${file}.1`);
  } catch {
    // no file yet
  }
  fs.appendFileSync(file, text, 'utf8');
}

module.exports = { formatDeath, appendBounded, MAX_BYTES };
