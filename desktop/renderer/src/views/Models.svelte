<script>
  import { onMount } from 'svelte';
  import {
    PageHeader, SearchField, Select, Notice, Button, EmptyState, Skeleton, Grid,
    Card, Badge, AlertDialog, Drawer
  } from '@monos/ui';
  import { toast } from '../lib/toast.js';
  import { call } from '../lib/rpc.js';
  import { t } from '../lib/i18n.js';
  import { state as appState, progress, engine, snapshot, patchConfig } from '../lib/backend.js';
  import {
    catalogue, languages, modelState, loaded, loadError, loadModels, wire, fmt, formatBytes,
    formatSize, selectModel, downloadModel, cancelLoad, saveInference, downloadFigures,
    diarizationProgress, DIARIZATION,
  } from '../components/models/store.js';
  import {
    LANGUAGE_FILTERS, SORTS, ALL, visibleCards, familiesOf,
  } from '../components/models/filter.js';
  import { isFindShortcut } from '../lib/shortcut.js';
  import ModelCard from '../components/models/ModelCard.svelte';
  import DownloadProgress from '../components/models/DownloadProgress.svelte';
  import StorageCard from '../components/models/StorageCard.svelte';
  import InferenceSettings from '../components/models/InferenceSettings.svelte';

  let query = '';
  let language = '';
  let family = ALL;
  let sort = 'name';
  let searchInput = null;
  let drawer = false;
  let pending = null; // the delete confirmation: {alias, name, size, shared}
  let deleteBusy = false;
  let settingsAlias = null;
  $: settingsCard = $catalogue.find((c) => c.alias === settingsAlias) ?? null;

  onMount(() => {
    wire();
    loadModels();
  });

  $: translate = (s) => $t(s);
  $: shown = visibleCards($catalogue, { query, language, family, sort }, translate);
  $: families = familiesOf($catalogue);
  // Models on disk come first, set apart from those still to download. With
  // only one kind on screen a heading would label nothing.
  $: installed = shown.filter((c) => $modelState.cached[c.alias]);
  $: available = shown.filter((c) => !$modelState.cached[c.alias]);
  $: groups = installed.length && available.length
    ? [
        { key: 'installed', title: $t('Installed'), cards: installed },
        { key: 'available', title: $t('Not installed'), cards: available },
      ]
    : [{ key: 'all', title: '', cards: shown }];
  $: filtering = Boolean(query.trim() || language || family !== ALL);
  $: locked = $appState !== 'idle';
  $: loading = $appState === 'model_loading';
  $: lockReason = {
    recording: $t('Recording is in progress. Models unlock when it ends.'),
    processing: $t('A dictation is being transcribed. Models unlock when it finishes.'),
    model_loading: '',
  }[$appState] ?? '';

  $: loadingAlias = $progress.alias || $modelState.loading_alias;
  $: loadingCard = $catalogue.find((c) => c.alias === loadingAlias) ?? null;
  $: active = $catalogue.find((c) => c.alias === $modelState.active) ?? null;
  // On disk and named as the active model, yet the engine runs nothing: a
  // restored folder, a drive that mounted late. Select answers "already
  // active" for it, so the card gets an action of its own.
  $: unloaded = Boolean($modelState.active) && $appState === 'idle' && !$engine.provider;
  $: figures = downloadFigures($progress, loadingCard ?? active);
  $: phase = figures.current > 0 ? 'download' : $modelState.cached[loadingCard?.alias ?? active?.alias] ? 'load' : 'start';

  // What the selected card's pill says while it loads; the card shows the percentage
  // (or bytes) there and keeps the elapsed seconds for the top bar.
  $: activeBadge = !loading
    ? null
    : figures.current > 0
      ? {
          tone: 'warning',
          label:
            figures.fraction === null
              ? fmt($t('Loading %1'), formatBytes(figures.current))
              : fmt($t('Loading %1%'), figures.percent),
        }
      : { tone: 'warning', label: $t('Loading…') };

  $: languageOptions = LANGUAGE_FILTERS.map((o) => ({ value: o.value, label: $t(o.label) }));
  $: sortOptions = SORTS.map((o) => ({ value: o.value, label: $t(o.label) }));
  $: familyOptions = [{ value: ALL, label: $t('All families') }, ...families.map((f) => ({ value: f, label: f }))];

  function clearFilters() {
    query = '';
    language = '';
    family = ALL;
  }

  function choose(card) {
    // Choosing while another model loads replaces that load.
    const replace = loading && card.alias !== DIARIZATION;
    return $modelState.cached[card.alias] ? selectModel(card.alias, { replace }) : downloadModel(card.alias, { replace });
  }

  async function askDelete(card) {
    try {
      const info = await call('models.delete_info', { alias: card.alias });
      pending = {
        alias: card.alias,
        name: $t(card.display_name),
        // The measured size when there is one, the catalogue's otherwise.
        size: info.size_bytes || card.size_mb * 1024 * 1024,
        shared: info.shared_with,
      };
    } catch (err) {
      pending = null;
      toast({ title: $t('Delete failed'), description: err?.message || '', tone: 'danger' });
    }
  }

  $: vadModels = $modelState.vad_models ?? [];

  async function chooseVad(vad) {
    try {
      await call('settings.set', { key: 'audio.vad_model', value: vad.id });
      patchConfig('audio', 'vad_model', vad.id);
      if (!$snapshot?.config?.audio?.vad_enabled) {
        await call('settings.set', { key: 'audio.vad_enabled', value: true });
        patchConfig('audio', 'vad_enabled', true);
      }
    } catch (err) {
      toast({ title: $t('The VAD model could not be switched'), description: err?.message || '', tone: 'danger' });
    }
  }

  async function confirmDelete() {
    const alias = pending.alias;
    deleteBusy = true;
    try {
      await call('models.delete', { alias });
    } catch (err) {
      toast({ title: $t('Delete failed'), description: err.message, tone: 'danger' });
    } finally {
      deleteBusy = false;
      pending = null;
    }
  }

  function onKeydown(event) {
    if (isFindShortcut(event)) {
      event.preventDefault();
      searchInput?.focus();
    }
  }
</script>

<svelte:window on:keydown={onKeydown} />

<div class="mx-auto w-full max-w-6xl flex min-h-full flex-col gap-4 p-6">
  <PageHeader
    title={$t('Models')}
    description={$t("Pick what the app listens with. Bigger is more accurate and slower to load.")}
  />

  {#if ($appState === 'model_loading' || $progress.alias) && (loadingCard || active)}
    <div
      class="flex flex-col gap-3 rounded-ui border border-line bg-surface p-4 shadow-rest"
      data-testid="load-banner"
    >
      <div class="flex flex-wrap items-center justify-between gap-3">
        <p class="text-sm font-bold">
          {fmt($t(phase === 'download' || phase === 'start' ? 'Downloading %1' : 'Loading: %1'), $t((loadingCard ?? active).display_name))}
        </p>
        <Button variant="danger" size="sm" on:click={cancelLoad}>{$t('Cancel')}</Button>
      </div>
      <DownloadProgress {figures} {phase} elapsed={$progress.elapsed} />
      <p class="text-xs text-ink-faint">{$t('Pick another model to replace this one.')}</p>
    </div>
  {:else if locked && lockReason}
    <Notice tone="info">{lockReason}</Notice>
  {/if}

  <div class="flex flex-col gap-3" role="search">
    <SearchField
      bind:value={query}
      bind:inputEl={searchInput}
      label={$t('Search models')}
      placeholder={$t('Search models by name, alias, language…')}
      clearLabel={$t('Clear')}
    />
    <div class="flex flex-wrap items-end gap-3">
      <Select label={$t('Filter by language')} options={languageOptions} bind:value={language} />
      <Select label={$t('Filter by family')} options={familyOptions} bind:value={family} />
      <Select class="w-72 max-w-full" label={$t('Sort models')} options={sortOptions} bind:value={sort} />
      <span class="ml-auto">
        <Button variant="secondary" size="sm" on:click={() => (drawer = true)}>{$t('Storage')}</Button>
      </span>
    </div>
  </div>

  {#if $loaded && vadModels.length}
    <section class="flex flex-col gap-3" data-testid="vad-models">
      <div class="flex items-center gap-3">
        <h2 class="text-xs uppercase tracking-widest text-ink-soft">{$t('VAD models')} ({vadModels.length})</h2>
        <span class="h-px flex-1 bg-line" aria-hidden="true"></span>
      </div>
      <p class="text-xs text-ink-faint">{$t('Cuts silence before transcription. Selecting one turns silence skipping on; it downloads on first use.')}</p>
      <Grid min="min(17rem, 100%)" gap="lg">
        {#each vadModels as vad (vad.id)}
          <Card class="flex h-full flex-col gap-2" data-testid="vad-card" data-vad={vad.id}>
            <div class="flex items-center gap-2">
              <h3 class="min-w-0 flex-1 truncate text-base font-bold" title={$t(vad.label)}>{$t(vad.label)}</h3>
              {#if vad.selected}
                <Badge tone="success" dot>{$t('Active')}</Badge>
              {:else if vad.cached}
                <Badge tone="success" dot>{$t('Downloaded')}</Badge>
              {/if}
            </div>
            <p class="text-xs text-ink-soft">{formatSize(vad.size_mb)}</p>
            <p class="line-clamp-3 text-sm text-ink-soft" title={$t(vad.description)}>{$t(vad.description)}</p>
            <div class="mt-auto flex items-center gap-3 pt-1">
              <a
                href={vad.url}
                target="_blank"
                rel="noopener noreferrer"
                class="mr-auto text-xs text-accent-text underline underline-offset-2"
                title={vad.canonical}
              >{$t('Public model files')}</a>
              {#if !vad.selected}
                <Button
                  size="sm"
                  aria-label={$t('Use') + ' ' + $t(vad.label)}
                  on:click={() => chooseVad(vad)}
                >{$t('Use')}</Button>
              {/if}
            </div>
          </Card>
        {/each}
      </Grid>
    </section>
  {/if}

  {#if $loadError}
    <Notice tone="danger" title={$t('The catalogue could not be loaded')}>
      {$loadError}
      <Button variant="text" size="sm" on:click={loadModels}>{$t('Try again')}</Button>
    </Notice>
  {:else if !$loaded}
    <div class="flex flex-col gap-4" aria-busy="true">
      {#each [0, 1, 2] as n (n)}
        <Skeleton height="9rem" />
      {/each}
    </div>
  {:else if shown.length === 0}
    <EmptyState
      title={$t('No models match your filters')}
      description={$t('Clear the search box or pick a different family chip.')}
    >
      <svelte:fragment slot="actions">
        <Button variant="secondary" on:click={clearFilters}>{$t('Clear filters')}</Button>
      </svelte:fragment>
    </EmptyState>
  {:else}
    <p class="text-xs text-ink-faint" aria-live="polite">
      {fmt($t('Showing %1 of %2 models'), shown.length, $catalogue.length)}
    </p>
    {#each groups as group (group.key)}
      <section class="flex flex-col gap-4" data-testid="group-{group.key}">
        {#if group.title}
          <div class="flex items-center gap-3 pt-2">
            <h2 class="text-xs uppercase tracking-widest text-ink-soft">{group.title} ({group.cards.length})</h2>
            <span class="h-px flex-1 bg-line" aria-hidden="true"></span>
          </div>
        {/if}
        <!-- min() keeps one column from being wider than the window at a large text size. -->
        <Grid min="min(26rem, 100%)" gap="lg">
        {#each group.cards as card (card.alias)}
          <ModelCard
            model={card}
            languages={$languages}
            active={$modelState.active === card.alias || ($progress.alias === card.alias && !$modelState.cached[card.alias])}
            cached={Boolean($modelState.cached[card.alias])}
            badge={$modelState.active === card.alias || ($progress.alias === card.alias && !$modelState.cached[card.alias]) ? activeBadge : null}
            unloaded={unloaded && $modelState.active === card.alias && Boolean($modelState.cached[card.alias])}
            {locked}
            switchable={loading && !$modelState.diarization_downloading && card.alias !== (loadingCard?.alias ?? active?.alias)}
            deleting={$modelState.deleting.includes(card.alias)}
            downloading={card.alias === DIARIZATION && Boolean($modelState.diarization_downloading)}
            figures={card.alias === DIARIZATION ? downloadFigures($diarizationProgress, card) : undefined}
            on:select={() => choose(card)}
            on:cancel={cancelLoad}
            on:load={() => selectModel(card.alias, { expectLoad: true })}
            on:delete={() => askDelete(card)}
            on:settings={() => (settingsAlias = card.alias)}
            on:inference={(e) => saveInference(card.alias, e.detail)}
          />
        {/each}
        </Grid>
      </section>
    {/each}
  {/if}
</div>

<Drawer
  open={drawer}
  title={$t('Storage')}
  closeLabel={$t('Close')}
  class="l2t-drawer"
  on:close={() => (drawer = false)}
>
  <div class="flex flex-col gap-6">
    <StorageCard />
  </div>
</Drawer>

<Drawer
  open={settingsCard !== null}
  title={settingsCard ? $t(settingsCard.display_name) : ''}
  closeLabel={$t('Close')}
  class="l2t-drawer"
  on:close={() => (settingsAlias = null)}
>
  {#if settingsCard}
    <InferenceSettings
      model={settingsCard}
      languages={$languages}
      on:change={(e) => saveInference(settingsCard.alias, e.detail)}
    />
  {/if}
</Drawer>

<AlertDialog
  open={pending !== null}
  title={$t('Delete cached model?')}
  confirmLabel={$t('Delete')}
  cancelLabel={$t('Cancel')}
  loading={deleteBusy}
  closeOnConfirm={false}
  on:confirm={confirmDelete}
  on:cancel={() => (pending = null)}
>
  {#if pending}
    <p>{fmt($t('Remove the downloaded weights for %1 (%2)?'), pending.name, formatBytes(pending.size))}</p>
    <p class="mt-2">{$t("You'll need to download them again the next time this model is selected.")}</p>
    {#if pending.shared.length}
      <p class="mt-2">
        {fmt($t("This cache is shared with other variants and they will also flip to 'Download' after deletion: %1."), pending.shared.join(', '))}
      </p>
    {/if}
  {/if}
</AlertDialog>
