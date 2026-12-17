'use strict';
// The user's look (palette and light / dark / system) as the shell needs it
// BEFORE the renderer has loaded: the start-up window and the ground of every
// window are painted by the shell, and the renderer only tells it the choice
// once it is up. So the choice is kept in a small file next to the window
// state and read at start, and the colours come from this table.
//
// The table is the kit's own (@monos/ui src/themes.js), cut to the roles the
// shell paints; tests/shell-look.test.js holds it equal to the kit's, so a
// palette change there cannot leave the start-up window behind.

const fs = require('node:fs');

const PALETTES = {
  gruvbox: {
    light: { bg: '#fbf1c7', surface: '#ebdbb2', ink: '#3c3836', inkSoft: '#5c5249', line: '#c6b696', accent: '#458588', danger: '#cc241d' },
    dark: { bg: '#282828', surface: '#3c3836', ink: '#e5d5ad', inkSoft: '#c2b49c', line: '#5b524c', accent: '#83a598', danger: '#fb4934' },
  },
  github: {
    light: { bg: '#ffffff', surface: '#eef1f5', ink: '#1f2328', inkSoft: '#4f5762', line: '#c4ccd6', accent: '#0969da', danger: '#cf222e' },
    dark: { bg: '#11161d', surface: '#1a202a', ink: '#d2dae2', inkSoft: '#a2adb9', line: '#353e4b', accent: '#58a6ff', danger: '#f85149' },
  },
  dracula: {
    light: { bg: '#faf6e8', surface: '#eaeae5', ink: '#2c2c34', inkSoft: '#4c4939', line: '#c0c0ce', accent: '#036a96', danger: '#cb3a2a' },
    dark: { bg: '#282a36', surface: '#343746', ink: '#e6e6de', inkSoft: '#c0c6da', line: '#4f5369', accent: '#8be9fd', danger: '#ff5555' },
  },
  nord: {
    light: { bg: '#eceff4', surface: '#dce2ec', ink: '#2e3440', inkSoft: '#434c5e', line: '#b8c3d4', accent: '#5e81ac', danger: '#bf616a' },
    dark: { bg: '#2e3440', surface: '#3b4252', ink: '#dfe5ee', inkSoft: '#c1c7d4', line: '#535e73', accent: '#81a1c1', danger: '#bf616a' },
  },
  solarized: {
    light: { bg: '#fdf6e3', surface: '#eee8d5', ink: '#31444a', inkSoft: '#455960', line: '#cac0a7', accent: '#268bd2', danger: '#dc322f' },
    dark: { bg: '#002b36', surface: '#073642', ink: '#c8d6d8', inkSoft: '#a3b6b9', line: '#1b5563', accent: '#268bd2', danger: '#dc322f' },
  },
  catppuccin: {
    light: { bg: '#eff1f5', surface: '#e1e5ed', ink: '#383b52', inkSoft: '#51546b', line: '#bac1d1', accent: '#1e66f5', danger: '#d20f39' },
    dark: { bg: '#1e1e2e', surface: '#28283d', ink: '#c5ceec', inkSoft: '#adb3cb', line: '#444663', accent: '#89b4fa', danger: '#f38ba8' },
  },
};

const DEFAULT = { theme: 'system', palette: 'gruvbox' };

function normalise(look) {
  const theme = look && ['light', 'dark'].includes(look.theme) ? look.theme : 'system';
  const palette = look && Object.prototype.hasOwnProperty.call(PALETTES, look.palette) ? look.palette : DEFAULT.palette;
  return { theme, palette };
}

function load(file) {
  try {
    return normalise(JSON.parse(fs.readFileSync(file, 'utf8')));
  } catch {
    return { ...DEFAULT };
  }
}

function save(file, look) {
  try {
    fs.writeFileSync(file, JSON.stringify(normalise(look)));
  } catch {
    // Unwritable: the next start opens in the defaults and the renderer corrects it.
  }
}

/** The colours of a look; `systemDark` is what the OS reports, used only for `system`. */
function colours(look, systemDark) {
  const { theme, palette } = normalise(look);
  const dark = theme === 'system' ? Boolean(systemDark) : theme === 'dark';
  return { dark, ...PALETTES[palette][dark ? 'dark' : 'light'] };
}

module.exports = { PALETTES, DEFAULT, normalise, load, save, colours };
