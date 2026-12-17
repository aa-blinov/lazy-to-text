"""Tests for the ONNX-only model registry."""

import re
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[1]


# ---- The measurement --------------------------------------------------------
#
# It lives in ``app.model_mapping`` now, and the tests import it rather
# than keeping their own copy. It used to sit here, and that was the
# right call for a while: this module was the only place the numbers
# were written down, so every surface that quoted them — the cards, the
# README, the landing page — could be held to one copy.
#
# But holding a copy that the product cannot reach is only half a
# contract. The app had no access to its own WER and RTF, so the cards
# carried them as prose inside ``description`` — the reader's decision
# input sat at the start of a sentence in the same weight as the rest of
# it — while size, which the registry *did* hold as a field,
# got a laid-out line of their own. The number was documented and the
# product could not show it.
#
# So the number moved to the registry, and the enforcement stayed here.
# Everything below still fails when a card, the README or the landing
# page drifts out of step with it.
from app.model_mapping import MEASURED  # noqa: F401  (re-exported for the tests below)


# ---- ModelInfo dataclass ----------------------------------------------------


def test_model_info_exposes_required_fields():
    from app.model_mapping import ModelInfo

    info = ModelInfo(
        alias="whisper-large-v3",
        canonical="onnx-community/whisper-large-v3",
        display_name="Whisper Large v3",
        size_mb=3000,
        speed="slow",
        quality="excellent",
        languages="multilingual",
        description="Highest-quality multilingual Whisper.",
    )
    assert info.alias == "whisper-large-v3"
    assert info.canonical == "onnx-community/whisper-large-v3"
    assert info.display_name == "Whisper Large v3"
    assert info.size_mb == 3000
    assert info.speed == "slow"
    assert info.quality == "excellent"
    assert info.languages == "multilingual"
    assert info.description
    # Defaults
    assert info.backend_kind == "onnx_asr"
    assert info.onnx_family == "whisper"


def test_model_info_rejects_invalid_speed():
    from app.model_mapping import ModelInfo

    with pytest.raises(ValueError):
        ModelInfo(
            alias="x",
            canonical="x",
            display_name="X",
            size_mb=1,
            speed="warp",  # invalid
            quality="good",
            languages="multilingual",
            description="",
        )


def test_model_info_rejects_invalid_quality():
    from app.model_mapping import ModelInfo

    with pytest.raises(ValueError):
        ModelInfo(
            alias="x",
            canonical="x",
            display_name="X",
            size_mb=1,
            speed="fast",
            quality="perfect",  # invalid
            languages="multilingual",
            description="",
        )


def test_model_info_onnx_load_id_defaults_to_canonical():
    """When the registry entry doesn't specify a separate load id (the
    common case — most onnx-asr models accept their HF repo path
    directly), ``onnx_load_id`` mirrors ``canonical``."""
    from app.model_mapping import ModelInfo

    info = ModelInfo(
        alias="x",
        canonical="onnx-community/whisper-large-v3",
        display_name="X",
        size_mb=1,
        speed="fast", quality="good",
        languages="multilingual", description="",
    )
    assert info.onnx_load_id == "onnx-community/whisper-large-v3"


def test_model_info_onnx_load_id_can_differ_from_canonical():
    """T-One's repo is at ``t-tech/T-one`` (capital T) on HF, but
    ``onnx_asr.load_model`` only accepts the lowercase identifier
    ``t-tech/t-one``.  ``onnx_load_id`` decouples the two so we can
    cache by HF path while loading by the canonical onnx-asr id."""
    from app.model_mapping import ModelInfo

    info = ModelInfo(
        alias="x",
        canonical="t-tech/T-one",
        display_name="X",
        size_mb=1,
        speed="fast", quality="good",
        languages="Russian (only)", description="",
        family="T-One",
        onnx_family="gigaam",
        onnx_load_id="t-tech/t-one",
    )
    assert info.canonical == "t-tech/T-one"
    assert info.onnx_load_id == "t-tech/t-one"


def test_model_info_rejects_invalid_onnx_family():
    from app.model_mapping import ModelInfo

    with pytest.raises(ValueError):
        ModelInfo(
            alias="x",
            canonical="x",
            display_name="X",
            size_mb=1,
            speed="fast",
            quality="good",
            languages="multilingual",
            description="",
            onnx_family="bogus",
        )


def test_model_info_is_frozen():
    from app.model_mapping import ModelInfo

    info = ModelInfo(
        alias="x",
        canonical="x",
        display_name="X",
        size_mb=1,
        speed="fast",
        quality="good",
        languages="multilingual",
        description="",
    )
    with pytest.raises((AttributeError, Exception)):
        info.alias = "y"  # type: ignore[misc]


# ---- Registry ---------------------------------------------------------------


def test_registry_contains_core_models():
    """The post-ONNX-only lineup: a Whisper turbo, a small Whisper for
    CPU users, GigaAM for Russian, Parakeet for multilingual."""
    from app.model_mapping import MODELS, aliases

    expected = {
        "whisper-large-v3-turbo",
        "vosk-ru-small",
        "gigaam-v3-rnnt",
        "parakeet-tdt-v3",
    }
    assert expected.issubset(set(aliases()))
    assert len(MODELS) == len(aliases())


def test_every_registry_entry_uses_onnx_asr_backend():
    """The single-engine invariant: every model goes through onnx_asr."""
    from app.model_mapping import MODELS

    for info in MODELS:
        assert info.backend_kind == "onnx_asr", (
            f"{info.alias} should use onnx_asr backend, got {info.backend_kind!r}"
        )


def test_every_registry_entry_has_a_valid_onnx_family():
    from app.model_mapping import MODELS, ONNX_FAMILIES

    for info in MODELS:
        assert info.onnx_family in ONNX_FAMILIES, (
            f"{info.alias} has invalid onnx_family {info.onnx_family!r}"
        )


#: Cards whose ONNX graph CoreML rejects at session-init on Apple
#: Silicon, so the registry steers them straight to CPU instead of
#: spending a failed compile first.
#:
#: Re-measure by running ``OnnxAsrBackend`` for one alias twice —
#: ``prefer_cpu_provider=False`` and ``True`` — and comparing the final
#: status and the EP actually bound. Add the alias here only if the
#: accelerated load fails; the CPU setting must still reach ``ready``,
#: otherwise the flag would hide a model that is broken for real.
COREML_REJECTED: frozenset[str] = frozenset({
    "canary-1b-v2",
    "fastconformer-ru",
    "parakeet-tdt-v3",
    "t-one",
    "vosk-ru",
    "vosk-ru-small",
})


def test_known_coreml_incompatible_models_prefer_cpu_provider():
    """A graph CoreML rejects must not be handed to CoreML first."""
    from app.model_mapping import get_model

    for alias in sorted(COREML_REJECTED):
        assert get_model(alias).prefer_cpu_provider is True, (
            f"{alias} is recorded as CoreML-rejected but would still be "
            f"sent through the accelerator"
        )


def test_registry_preserves_order_between_models_and_aliases():
    from app.model_mapping import MODELS, aliases

    assert [m.alias for m in MODELS] == aliases()


def test_get_model_returns_info_by_alias():
    from app.model_mapping import ModelInfo, get_model

    info = get_model("whisper-large-v3-turbo")
    assert isinstance(info, ModelInfo)
    assert info.alias == "whisper-large-v3-turbo"
    assert info.canonical == "onnx-community/whisper-large-v3-turbo"


def test_get_model_raises_on_unknown_alias():
    from app.model_mapping import get_model

    with pytest.raises(KeyError):
        get_model("not-a-model")


# ---- Backward compatibility -------------------------------------------------


def test_alias_to_model_derived_from_registry():
    from app.model_mapping import ALIAS_TO_MODEL, MODELS

    for m in MODELS:
        assert ALIAS_TO_MODEL[m.alias] == m.canonical


def test_canonical_for_returns_canonical_for_known_alias():
    from app.model_mapping import canonical_for

    assert canonical_for("whisper-large-v3-turbo") == (
        "onnx-community/whisper-large-v3-turbo"
    )


def test_canonical_for_passes_through_unknown_names():
    from app.model_mapping import canonical_for

    assert canonical_for("custom/model-id") == "custom/model-id"


def test_alias_for_returns_alias_for_known_canonical():
    from app.model_mapping import alias_for

    assert alias_for("onnx-community/whisper-large-v3-turbo") == (
        "whisper-large-v3-turbo"
    )


def test_alias_for_passes_through_unknown_canonicals():
    from app.model_mapping import alias_for

    assert alias_for("unknown/model") == "unknown/model"


def test_every_registry_entry_carries_a_known_family():
    from app.model_mapping import FAMILIES, MODELS

    for info in MODELS:
        assert info.family in FAMILIES, (
            f"{info.alias} has unknown family {info.family!r}"
        )


def test_gigaam_v4_cards_are_registered():
    """Both v4 heads and their quantized variants load from the public store."""
    from app.model_mapping import get_model

    for alias, load_id, precision in (
        ("gigaam-v4-e2e-ctc", "gigaam-v4-e2e-ctc", "float16"),
        ("gigaam-v4-e2e-ctc-int8", "gigaam-v4-e2e-ctc", "int8"),
        ("gigaam-v4-e2e-ctc-fp16", "gigaam-v4-e2e-ctc", "fp16"),
        ("gigaam-v4-e2e-rnnt", "gigaam-v4-e2e-rnnt", "float16"),
        ("gigaam-v4-e2e-rnnt-int8", "gigaam-v4-e2e-rnnt", "int8"),
        ("gigaam-v4-e2e-rnnt-fp16", "gigaam-v4-e2e-rnnt", "fp16"),
    ):
        info = get_model(alias)
        assert info.canonical == "istupakov/gigaam-v4-onnx"
        assert info.onnx_load_id == load_id
        assert info.compute_type == precision
        assert info.family == "GigaAM"
        assert info.onnx_family == "gigaam"
        assert "Russian" in info.languages and "English" in info.languages


def test_gigaam_multilingual_v2_cards_are_registered():
    from app.model_mapping import get_model

    for alias, precision in (
        ("gigaam-multilingual-v2-int8", "int8"),
        ("gigaam-multilingual-v2-fp16", "fp16"),
    ):
        info = get_model(alias)
        assert info.canonical == "istupakov/gigaam-multilingual-v2-onnx"
        assert info.onnx_load_id == "gigaam-multilingual-v2-e2e-rnnt"
        assert info.compute_type == precision
        assert info.family == "GigaAM"
        assert info.onnx_family == "gigaam"


def test_gigaam_multilingual_is_registered():
    """The reason the onnx-asr floor is 0.12.0, stated as a test.

    0.12.0 is the release that added these weights; 0.11.0 answers
    ``Invalid model type 'gigaam-multilingual-ctc' in config.json``,
    which reads like a broken export rather than a missing feature and
    is exactly the kind of thing that gets "fixed" by deleting the card.
    """
    from app.model_mapping import get_model

    info = get_model("gigaam-multilingual-ctc")
    assert info.canonical == "istupakov/gigaam-multilingual-ctc-onnx"
    assert info.family == "GigaAM"
    assert info.onnx_family == "gigaam"
    # Measured: CoreML 99 ms vs 85 ms on CPU for the same clip.
    assert info.prefer_cpu_provider is True
    for lang in ("Russian", "Kazakh", "Kyrgyz", "Uzbek"):
        assert lang in info.languages


def test_every_card_states_its_own_measured_wer():
    """The whole class of bug this project keeps hitting, as a test.

    Six cards in a row were found quoting a number nobody had checked: a
    vendor's figure from another corpus, a superlative instead of a
    measurement, "207 s to load" that was really a download. The cause was
    always the same — figures accumulated across sessions and were never
    re-checked against the run that produced them.

    So the measurement is written down once, at the top of this module,
    and every surface that quotes a number has to carry its own figure
    from it. Re-measuring is a deliberate act: edit ``MEASURED`` in the
    same commit as the re-run, and a card that drifts out of step with
    it fails.
    """
    from app.model_mapping import MODELS, get_model

    assert set(MEASURED) == {m.alias for m in MODELS}, (
        "a card was added or removed — re-measure it and update MEASURED"
    )

    missing, wrong = [], []
    for alias, (wer, _rtf) in MEASURED.items():
        description = get_model(alias).description
        if f"{wer}%" not in description:
            missing.append(alias)
    assert not missing, (
        f"cards not stating their measured WER: {missing} — a card that "
        f"gives no number is a card asserting something unverified"
    )
    assert not wrong, wrong


def test_cards_do_not_promise_punctuation_they_do_not_produce():
    """These strings are shown to the user in the model picker.

    T-One's card claimed "Built-in KenLM beam search yields strong
    punctuation" — measured, it returns lowercase text with no marks at
    all. A card description is a promise, and this one was false.
    """
    from app.model_mapping import get_model

    t_one = get_model("t-one").description.lower()
    assert "kenlm" not in t_one
    assert "punctuation" not in t_one.replace("unpunctuated", "")

    # The multilingual card is a plain CTC head — it must say so too, or
    # it reads as a GigaAM v3 replacement it is not. ``display_name`` is
    # the heading the picker shows, so it counts too: a card can promise
    # punctuation in its description and contradict it in its title.
    multi = get_model("gigaam-multilingual-ctc")
    assert "unpunctuated" in multi.description.lower()
    assert "punctuation" in multi.display_name.lower()

    # And the punctuated GigaAM cards may still say it.
    assert "punctuation" in get_model("gigaam-v3-ctc").description.lower()


def test_model_url_points_at_public_b2_catalog():
    from app.model_mapping import get_model, model_url

    info = get_model("whisper-large-v3-turbo")
    assert model_url(info) == (
        "https://f003.backblazeb2.com/file/lazy-to-text-models/"
        "lazy-to-text/catalog/onnx-community--whisper-large-v3-turbo.html"
    )

    gigaam = get_model("gigaam-v3-rnnt")
    assert model_url(gigaam) == (
        "https://f003.backblazeb2.com/file/lazy-to-text-models/"
        "lazy-to-text/catalog/istupakov--gigaam-v3-onnx.html"
    )

    parakeet = get_model("parakeet-tdt-v3")
    assert model_url(parakeet) == (
        "https://f003.backblazeb2.com/file/lazy-to-text-models/"
        "lazy-to-text/catalog/istupakov--parakeet-tdt-0.6b-v3-onnx.html"
    )


# ---- The landing page -------------------------------------------------------


def _landing_page() -> str:
    return (_ROOT / "docs" / "index.html").read_text(encoding="utf-8")


def test_landing_page_lists_exactly_the_models_that_ship():
    """The site advertised nine models while the app shipped eleven —
    and one of the nine had been withdrawn from the app entirely.

    That is the same disease the model cards had, one layer out: a list
    of models maintained by hand in a second place, which nobody
    re-checked against the registry that actually decides what the user
    can download. ``whisper-large-v3`` was the worst case — the page
    still told visitors to pick "best raw quality" from a card the app
    had stopped offering.

    So the page is held to the registry: every alias in the catalog
    appears, and nothing appears that is not in the catalog. Adding a
    model without updating the page fails here, and so does leaving a
    withdrawn one on it.
    """

    from app.model_mapping import MODELS

    page = _landing_page()
    # Only the model table, so a passing alias elsewhere on the page
    # (a code sample, a sentence) cannot stand in for a table row.
    table = page.split('class="model-table"')[1].split("</table>")[0]
    listed = set(re.findall(r"<code>([a-z0-9][a-z0-9.-]*)</code>", table))
    # The HF repo column is also <code>-wrapped, so drop anything that
    # looks like an org/repo path rather than an alias.
    listed = {name for name in listed if "/" not in name}

    shipped = {m.alias for m in MODELS}
    assert shipped - listed == set(), (
        f"the landing page is missing shipped models: "
        f"{sorted(shipped - listed)}"
    )
    assert listed - shipped == set(), (
        f"the landing page advertises models the app does not ship: "
        f"{sorted(listed - shipped)}"
    )


def test_landing_page_quotes_the_measured_wer_and_rtf():
    """The table carries the numbers in ``MEASURED``, and nothing else.

    The landing page is the second public copy of these figures, and it
    had already drifted once — it named nine models where the app
    shipped eleven. Each alias's row has to name its own measured WER
    and real-time factor, which is the same contract
    ``test_every_card_states_its_own_measured_wer`` enforces in the app.

    RTF is compared as the exact string the page prints, not as a float:
    0.020 and 0.03 are the same number, but a table that mixed one with
    the other cannot be diffed against the README by eye.
    """
    from app.model_mapping import MODELS

    assert set(MEASURED) == {m.alias for m in MODELS}

    page = _landing_page()
    table = page.split('class="model-table"')[1].split("</table>")[0]
    # Capture the whole row, not just the alias: the numbers live in the
    # cells after it, and the default card carries an <em> marker
    # between the alias and the rest of the row.
    row_re = re.compile(r"<tr><td><code>([a-z0-9][a-z0-9.-]*)</code>(.*?)</tr>", re.S)
    rows = {m.group(1): m.group(2) for m in row_re.finditer(table)}
    wrong = []
    for alias, (wer, rtf) in MEASURED.items():
        row = rows.get(alias, "")
        if f"{wer}%" not in row or f">{rtf}<" not in row:
            wrong.append(f"{alias} (want {wer}% / {rtf})")
    assert not wrong, f"landing-page rows missing their measurement: {wrong}"


def test_the_configured_default_model_is_the_one_the_docs_call_default():
    """``DEFAULT_CONFIG`` and the two tables must name the same model.

    They did not. The app's first run loaded ``whisper-large-v3-turbo``
    while the card, the README and the landing page all called
    ``gigaam-v3-ctc`` "the default" — and the measurements are not
    close: 7.1% WER and RTF 0.018 against 16.2% and 0.457. A fresh
    install was getting a model 2.3x less accurate and 25x slower than
    the one documented, and nothing anywhere objected.

    The invariant is agreement, not a literal: whichever model is
    chosen, the three surfaces have to say the same one.
    """
    from app.config_manager import DEFAULT_CONFIG

    configured = DEFAULT_CONFIG["whisper"]["model"]

    readme = (_ROOT / "README.md").read_text(encoding="utf-8")
    readme_default = re.search(
        r"^\|\s*`([a-z0-9][a-z0-9.-]*)`\s*\*\(default\)\*", readme, re.M
    )
    page = _landing_page()
    page_default = re.search(
        r"<td><code>([a-z0-9][a-z0-9.-]*)</code>\s*<em>\(default\)</em>", page
    )

    marked = {
        "DEFAULT_CONFIG": configured,
        "README.md": readme_default.group(1) if readme_default else None,
        "docs/index.html": page_default.group(1) if page_default else None,
    }
    assert len(set(marked.values())) == 1, (
        f"the surfaces disagree about which model is the default: "
        f"{marked}. Either the app loads the wrong model on first run or "
        f"the docs advertise one it does not use — and the two are not "
        f"equally accurate."
    )


def test_readme_table_carries_the_same_numbers():
    """The README is the third public copy, and it was pinned by nothing.

    The model cards are held to ``MEASURED``, the landing page is held
    to it, and the README sat between them with the same eleven rows and
    no test at all — so it could drift on its own and nobody would find
    out until a reader spotted two different figures for the same model.
    The size column is checked against the registry, because that is
    where size actually lives.
    """
    from app.model_mapping import MODELS

    assert set(MEASURED) == {m.alias for m in MODELS}

    readme = (_ROOT / "README.md").read_text(encoding="utf-8")
    # Only the model table. Widening the alias pattern to accept a dot —
    # parakeet-ctc-0.6b needs one — also lets `config.yaml` and
    # `app.log` in the configuration table match, which is how they were
    # excluded before: by accident, not by design. Scoping to the section
    # is the fix that stays true either way.
    section = readme.split("\n## Models", 1)
    section = section[1].split("\n## ", 1)[0] if len(section) > 1 else ""
    rows = {
        m.group(1): m.group(0)
        # ``[^|]*`` after the alias absorbs the default marker
        # (``*(default)*``), the same way the landing-page row regex
        # absorbs its ``<em>`` — without it the default model simply
        # has no row, which reads as "the README is missing the model
        # the app ships as default".
        for m in re.finditer(
            r"^\|\s*`([a-z0-9][a-z0-9.-]*)`[^|]*\|.*$", section, re.M
        )
    }
    assert section, "the README lost its ## Models section"
    assert set(rows) == set(MEASURED), (
        f"README table is missing {sorted(set(MEASURED) - set(rows))} or "
        f"carries rows the app does not ship "
        f"{sorted(set(rows) - set(MEASURED))}"
    )

    wrong = []
    for alias, (wer, rtf) in MEASURED.items():
        row = rows[alias]
        if f"{wer}%" not in row:
            wrong.append(f"{alias}: WER {wer}%")
        if f"| {rtf} |" not in row:
            wrong.append(f"{alias}: RTF {rtf}")
        info = next(m for m in MODELS if m.alias == alias)
        want = (
            f"{info.size_mb / 1024:.1f} GB"
            if info.size_mb >= 1024
            else f"{info.size_mb} MB"
        )
        if f"| {want} |" not in row:
            wrong.append(f"{alias}: size {want}")
    assert not wrong, f"README rows disagree with the measurement: {wrong}"

def test_landing_page_states_where_the_numbers_came_from():
    """A WER with no corpus behind it is a number, not a measurement.

    The page now leads with Russian accuracy, so it owes the reader the
    same caveats the cards do: which split, how many words, and the
    fact that a sub-2-point gap is inside the noise. A site that quotes
    4.5% next to 4.7% and calls the second one worse is making a claim
    the sample cannot support.
    """
    page = _landing_page().lower()
    for phrase in (
        "golos",
        "1554",
        "confidence interval",
        "tie",
    ):
        assert phrase in page, f"the landing page never says '{phrase}'"



def test_no_model_card_copy_carries_markdown_emphasis():
    """Card copy is rendered in a plain QLabel, so markdown is literal.

    ``*and*`` reached the Models page as ``*and*`` — asterisks and all —
    because nothing in a Qt label knows what emphasis is. The sentence
    read "the most accurate *and* the fastest card in this catalogue",
    with the emphasis the author wanted rendered as punctuation noise.

    Asserted across every card rather than the one string that had it,
    because a model description is the one piece of prose this app shows
    to a first-time user before they have chosen anything, and it is all
    authored by hand in one file.
    """
    import re

    from app.model_mapping import MODELS

    emphasis = re.compile(r"\*[^*\n]+\*|_[^_\n]+_")
    offenders = {
        m.display_name: found
        for m in MODELS
        for text in (m.description or "", m.pitch or "")
        if (found := emphasis.search(text))
    }
    assert not offenders, (
        "model card copy carries markdown emphasis, which a plain QLabel "
        f"renders literally: {offenders}"
    )


def test_no_model_card_copy_carries_an_em_dash():
    """House style: no em dash in the copy a user reads.

    Every one of the sixteen descriptions used one, typically to set an
    aside off the model name ("Sber GigaAM v3 with CTC decoder, the
    default") or to attach a clause mid-sentence ("the most accurate
    card here and the fastest, from a download smaller than a
    screenshot"). A comma appositive, a colon or a full stop carries the
    same meaning and costs the line nothing.

    Held across the whole catalogue rather than the string that prompted
    it, for the reason the markdown test above gives: this is the only
    prose a first-time user reads before choosing anything, and it is
    all hand-written in one file, so the next card added is as likely
    to reintroduce the habit as any.

    The surrounding punctuation conventions are deliberately *not*
    asserted. The copy uses two spaces after a full stop throughout, and
    that is a separate decision this test must not quietly lock in.
    """
    from app.model_mapping import MODELS

    offenders = {
        m.display_name: text
        for m in MODELS
        for text in (m.description or "", m.pitch or "")
        if "—" in text
    }
    assert not offenders, f"model card copy uses an em dash: {offenders}"
