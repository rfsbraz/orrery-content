#!/usr/bin/env python3
"""Validate Orrery canon content.

Checks structure, stable-ID discipline, and that every reference resolves -
authorIds/withAuthorIds, order work IDs, spoiler boundaries, and inline
[[type:id|text]] links in prose. Exit non-zero on any error so CI blocks the PR.

Usage: python scripts/validate.py
"""
import bisect
import datetime
import glob
import os
import re
import sys

import yaml

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ERRORS = []
# Non-fatal: things a curator should look at but which are legitimately a
# judgement call (a posthumous or companion work may sit outside every era).
WARNINGS = []
# Set by --slug. Narrows the warning REPORT to one wing; never narrows checking.
SCOPE = None
# Set by --explain. Prints the measured numbers behind the §5c asset checks, so
# a borderline asset can be judged rather than obeyed.
EXPLAIN = False
INLINE_REF = re.compile(r"\[\[(?P<type>work|author|franchise):(?P<id>[^\]|]+)(?:\|[^\]]*)?\]\]")
ORDER_TYPES = {"chronological-inuniverse", "author-recommended", "curated", "community", "official-publication"}
IMPACTS = {"low", "med", "high"}
# Theme values the APP actually implements. A wing may name anything it likes
# here and the app will silently substitute its default - so a wing can ship a
# look nobody chose and every check stays green. Keep in sync with the orrery
# app's `lib/theme.ts` (DISPLAY_FACES and SignatureKind).
# These mirror the app's curated sets in `lib/theme.ts` (DISPLAY_FACES and
# SignatureKind) and must be updated in the same breath as that file: a theme
# naming a value the app does not implement renders as the default with no
# runtime complaint, which is what the warnings below exist to surface.
DISPLAY_FACES = {"fraunces", "spectral", "sourceSerif", "instrument-serif"}
SIGNATURES = {"beam", "thread", "rule", "filament", "none"}
SCOPES = {"author-life", "world", "culture", "industry"}
FEATURE_KEYS = {"river", "wizard", "companion", "editions"}
FEATURE_VALUES = {"auto", "on", "off", True, False}
FIT_EXPERIENCE = {"new", "returning", "completionist"}
# `format` is what the app's badge now renders (SCHEMA.md) instead of raw
# `canonTier`, so every value here needs a matching `work.format.<value>` key
# in the orrery app's `lib/i18n/messages.ts` for every locale, or a reader
# sees the untranslated enum value print literally on the page - the exact
# bug this replaced.
WORK_FORMATS = {
    "novel", "novella", "short-story", "short-story-collection", "poem",
    "poetry-collection", "essay", "essay-collection", "memoir", "nonfiction",
    "reference", "play", "screenplay", "tv-series", "graphic-novel",
    "picture-book", "anthology",
}
FIT_COMMITMENT = {"taste", "arc", "complete"}
EDITION_FORMATS = {"hardcover", "paperback", "ebook", "audiobook"}
# BCP-47-ish: "pt", "pt-PT", "en-GB". Region matters for books (pt-PT vs pt-BR).
LANG_RE = re.compile(r"^[a-z]{2}(-[A-Z]{2})?$")
# How many works a wing may mark `featured` (docs/SCHEMA.md). See the check.
FEATURED_MAX = 3
ACHIEVEMENT_TIERS = {"bronze", "silver", "gold"}
ACHIEVEMENT_CATEGORIES = {"completion", "streak", "context", "social", "discovery", "curation"}
# criteria kind -> required fields (the app implements one evaluator per kind)
CRITERIA_KINDS = {
    "read_count": {"count"},
    "franchise_complete": {"franchiseId"},
    "order_complete": {"orderId"},
    "punctual_read": {"withinYears"},
    "era_reader": {"franchiseId", "eraId", "count"},
}


# --- Layout grammar (docs/LAYOUT.md, docs/VISUAL.md §3b) --------------------
# Two orthogonal, both OPTIONAL, fields on an event/life-event: `organisation`
# (how the app lays the cell out) and `illustration_type` (what the generator
# draws). An event with neither renders as `beside` with a default
# illustration, so absence is never an error here - only a present-but-wrong
# value is. docs/LAYOUT.md is the source of truth; keep this in sync with it.
ORGANISATIONS = {
    "beside", "full-bleed-vista", "immersion", "floating-object",
    "artifact-spread", "diptych", "strip", "marginalia", "medallion",
    "split-counterpoint", "layered-stack", "mosaic", "interlude",
    "passage", "chapter-gate", "epigraph",
}

# docs/VISUAL.md §3b's catalogue of 25 illustration types.
ILLUSTRATION_TYPES = {
    "establishing-landscape", "place-portrait", "domestic-interior",
    "workplace-workshop", "aftermath-scene", "public-event-tableau",
    "journey-transit", "historical-context-tableau", "editorial-portrait",
    "relationship-tableau", "portrait-of-absence", "isolated-object",
    "symbolic-still-life", "book-object", "document-facsimile",
    "manuscript-proof", "archive-stack", "press-media-collage", "map-route",
    "process-diagram", "network-constellation", "serial-contact-sheet",
    "emblem-seal", "palimpsest-erasure", "atmospheric-motif-field",
}

# The 3 types that draw their own paper edge and skip the dissolve (VISUAL.md
# §3b's edge rule). Referenced below to encode `beside` and
# `split-counterpoint`'s Holds lists - see the comment there.
_ARTIFACT_TYPES = {"document-facsimile", "manuscript-proof", "archive-stack"}

# organisation -> the illustration types it Holds, transcribed from each
# organisation's "Holds:" line in docs/LAYOUT.md.
#
# AMBIGUOUS IN THE SOURCE: `beside` and `split-counterpoint` are the only two
# organisations LAYOUT.md does NOT give an explicit slug list for - it says
# "most scene/object illustration types" and "any two compatible scene/object
# types" respectively, unlike the other 13's concrete enumerations. Encoded
# here as every type EXCEPT the 3 artifact types above: `beside`'s own spec
# fixes its background at "transparent (dissolve)", which is structurally
# incompatible with a type that must SKIP the dissolve, so the artifact types
# are the one exclusion the prose actually supports. This also has the
# reassuring property that every one of the 25 types ends up with at least one
# legal home - 8 types (domestic-interior, workplace-workshop, aftermath-scene,
# public-event-tableau, historical-context-tableau, relationship-tableau,
# network-constellation, palimpsest-erasure) appear in no other organisation's
# Holds list at all, which matches `beside` being called "the workhorse...
# most of a wing is this". Worth a human read against LAYOUT.md if that
# organisation ever grows a real slug list.
_GENERIC_HOLDS = ILLUSTRATION_TYPES - _ARTIFACT_TYPES
HOLDS = {
    "beside": _GENERIC_HOLDS,
    "full-bleed-vista": {"establishing-landscape", "place-portrait", "map-route", "journey-transit"},
    "immersion": {"portrait-of-absence", "establishing-landscape", "symbolic-still-life", "atmospheric-motif-field"},
    "floating-object": {"isolated-object", "book-object", "emblem-seal"},
    "artifact-spread": {"document-facsimile", "manuscript-proof", "book-object"},
    "diptych": {"manuscript-proof", "place-portrait", "editorial-portrait", "book-object", "symbolic-still-life"},
    "strip": {"serial-contact-sheet", "process-diagram"},
    "marginalia": {"isolated-object", "emblem-seal"},
    "medallion": {"editorial-portrait", "emblem-seal", "portrait-of-absence", "book-object"},
    "split-counterpoint": _GENERIC_HOLDS,
    "layered-stack": {"archive-stack", "manuscript-proof", "press-media-collage"},
    "mosaic": {"press-media-collage", "symbolic-still-life"},
    "interlude": {"portrait-of-absence", "atmospheric-motif-field"},  # "or none" - absence is handled by the optional-field rule
    "passage": {"serial-contact-sheet", "journey-transit", "process-diagram", "atmospheric-motif-field"},
    "chapter-gate": {"atmospheric-motif-field", "symbolic-still-life", "establishing-landscape"},
    # `epigraph` has no artwork at all - the quotation IS the illustration - so
    # it Holds nothing. The empty set is load-bearing, not an omission: it is
    # what makes any illustration_type on an epigraph an error.
    "epigraph": set(),
}

# modifier -> compatible organisations (docs/LAYOUT.md "## Modifiers"). `branch`
# is also "the rail itself" per the doc - app-level, not a content field, so
# the only organisation an EVENT can legally pair it with is
# `split-counterpoint`.
MODIFIER_COMPAT = {
    "breakout": {"beside", "diptych", "artifact-spread", "layered-stack", "medallion"},
    "pull-focus": {"artifact-spread", "beside", "diptych", "layered-stack", "mosaic"},
    "fold-reveal": {"artifact-spread", "layered-stack", "diptych", "immersion"},
    "anchor-with-satellites": {"beside", "immersion", "chapter-gate", "mosaic"},
    "branch": {"split-counterpoint"},
}

# organisation -> the valid `images_required` counts, from each entry's
# "Images:" line. Most fix a single number; `interlude` explicitly allows 0
# ("or none"); `diptych` and `split-counterpoint` explicitly allow EITHER a
# single composed image or a per-panel pair (LAYOUT.md's "whole images, even
# for composed organisations" ruling names this a deliberate hedge against
# gpt-image's multi-panel weakness, so 1 and 2 are both legitimate, not a
# range to narrow later). `strip`'s "1 wide strip (or N unit images)" is the
# vaguest of the lot - no upper bound is given, so this caps it at the 5-12
# modular units the organisation's own render spec names, as the closest
# concrete number in the text.
EXPECTED_IMAGES = {
    "beside": {1},
    "full-bleed-vista": {1},
    "immersion": {1},
    "floating-object": {1},
    "artifact-spread": {1},
    "diptych": {1, 2},
    "strip": set(range(1, 13)),
    "marginalia": {1},
    "medallion": {1},
    "split-counterpoint": {1, 2},
    "layered-stack": {1},
    "mosaic": {1},
    "interlude": {0, 1},
    "passage": {1},
    "chapter-gate": {1},
    "epigraph": {0},
}

# The organisations whose spec allows an entry to carry no artwork at all:
# `interlude` ("0 or 1 - the emptiness is the device") and `epigraph` (0, the
# quotation is the illustration).
ARTLESS_OK = {"interlude", "epigraph"}


def check_grammar(loc, e):
    """LAYOUT.md's `organisation` axis and VISUAL.md §3b's `illustration_type`
    axis, plus `modifier` compatibility and `images_required`.

    Every field here is OPTIONAL - LAYOUT.md: "an event with none renders as
    beside" - so a missing field is never an error, only a present, invalid
    one. Most wing content predates this grammar entirely, so this must stay
    silent on an event that carries none of these fields.
    """
    eid = e.get("id", "?")

    org = e.get("organisation")
    if org is not None and org not in ORGANISATIONS:
        err(loc, f"{eid}: bad organisation '{org}' (LAYOUT.md's 16: {sorted(ORGANISATIONS)})")
        org = None  # don't cascade a Holds/images_required error off a value already rejected

    itype = e.get("illustration_type")
    if itype is not None and itype not in ILLUSTRATION_TYPES:
        err(loc, f"{eid}: bad illustration_type '{itype}' (VISUAL.md §3b's 25: {sorted(ILLUSTRATION_TYPES)})")
        itype = None

    # An organisation with an EMPTY Holds list (`epigraph`) holds no type at
    # all, and check_epigraph below says so in words that actually help. Firing
    # both would report one mistake twice, the second time as "not in []".
    if org and itype and HOLDS.get(org) and itype not in HOLDS[org]:
        err(loc, f"{eid}: illustration_type '{itype}' is not in organisation "
                 f"'{org}'s Holds list (LAYOUT.md: {sorted(HOLDS.get(org, set()))})")

    modifier = e.get("modifier")
    if modifier is not None:
        if modifier not in MODIFIER_COMPAT:
            err(loc, f"{eid}: bad modifier '{modifier}' (LAYOUT.md's 5: {sorted(MODIFIER_COMPAT)})")
        elif org and org not in MODIFIER_COMPAT[modifier]:
            err(loc, f"{eid}: modifier '{modifier}' is not compatible with organisation "
                     f"'{org}' (compatible: {sorted(MODIFIER_COMPAT[modifier])})")

    if "images_required" in e:
        n = e.get("images_required")
        if isinstance(n, bool) or not isinstance(n, int) or n < 0:
            err(loc, f"{eid}: images_required must be a positive integer, got {n!r}")
        elif n == 0 and org not in ARTLESS_OK:
            err(loc, f"{eid}: images_required 0 is only valid for organisations "
                     f"{sorted(ARTLESS_OK)} (LAYOUT.md) - got organisation '{org}'")
        elif org and n not in EXPECTED_IMAGES.get(org, {1}):
            err(loc, f"{eid}: images_required {n} does not match organisation "
                     f"'{org}'s expected count {sorted(EXPECTED_IMAGES.get(org, {1}))} (LAYOUT.md)")

    if org == "epigraph":
        check_epigraph(loc, e, eid)


def check_epigraph(loc, e, eid):
    """The one organisation with required fields of its own (LAYOUT.md).

    A quotation is the easiest fact in this repo to invent, and the most
    damaging one to get wrong: everywhere else a fabrication is an invented
    detail in a drawing, but here it is words put in a living person's mouth,
    in their own voice, under their own name. So an `epigraph` does not ship
    without the words themselves AND a source for them - `sources` is advisory
    on an ordinary event and mandatory here, deliberately.
    """
    if not str(e.get("quote") or "").strip():
        err(loc, f"{eid}: organisation 'epigraph' requires a `quote` (the words, "
                 f"verbatim) - LAYOUT.md")
    if not e.get("sources"):
        err(loc, f"{eid}: organisation 'epigraph' requires `sources` - a quotation "
                 f"we cannot source is not an epigraph, it is prose in a `beside`")
    if e.get("illustration_type") is not None:
        err(loc, f"{eid}: organisation 'epigraph' takes no illustration_type - it has "
                 f"no artwork; the quotation is the illustration (LAYOUT.md)")
    # No modifier check here on purpose: `epigraph` appears in no entry of
    # MODIFIER_COMPAT, so the generic compatibility check above already rejects
    # every modifier on it. A second message would report one mistake twice.


# `sketch` is the generated-art slot on eras, events and life events. It is
# credited like any other image, and its credit must say it was generated: a
# reader who cannot tell a sourced photograph from an illustration we made has
# been misled by omission, on a site whose whole claim is that the facts are
# checked.
IMAGE_FIELDS = {"portrait", "header", "cover", "sketch"}
GENERATED = re.compile(r"\bgenerated\b|\billustration for\b", re.I)


ASSET_MAX_BYTES = 320_000
ASSET_EXT = {".webp"}


def check_asset(loc, entity_id, value, grammar=None):
    """A sketch is a repo-relative path under assets/, and it must be there.

    Checking the file exists is a real guard, unlike checking a URL's syntax: a
    dead link validates green forever, a missing file fails the moment someone
    mistypes it or forgets to commit the binary alongside the YAML.

    webp only, and capped: a wing carries dozens of these and a repo full of
    multi-megabyte PNGs becomes a clone everybody dreads. gpt-image-1 returns
    PNG, so converting is part of filing the asset, not an optimisation to do
    later.
    """
    if value.startswith("http"):
        err(loc, f"{entity_id}: sketch is ours - commit it under assets/ rather "
                 f"than linking to '{value[:60]}'")
        return
    if value.startswith("/") or ".." in value:
        err(loc, f"{entity_id}: sketch path must be repo-relative, got '{value}'")
        return
    if not value.startswith("assets/"):
        err(loc, f"{entity_id}: sketch must live under assets/, got '{value}'")
        return
    ext = os.path.splitext(value)[1].lower()
    if ext not in ASSET_EXT:
        err(loc, f"{entity_id}: sketch must be {' or '.join(sorted(ASSET_EXT))}, got '{ext or 'no extension'}'")
        return
    path = os.path.join(ROOT, value)
    if not os.path.exists(path):
        err(loc, f"{entity_id}: sketch '{value}' is not in the repo - commit the file with the entry")
        return
    size = os.path.getsize(path)
    if size > ASSET_MAX_BYTES:
        err(loc, f"{entity_id}: sketch '{value}' is {size // 1000}KB, over the "
                 f"{ASSET_MAX_BYTES // 1000}KB cap - re-encode it")
    check_asset_pixels(loc, entity_id, value, path, grammar)


# Thresholds are set from the measured distribution across the catalogue, not
# picked in advance - see docs/VISUAL.md §5c, which records the separation each
# one achieves. A threshold nobody has held up against real data is a guess
# wearing a number.
OPAQUE_MAX = 0.98        # an asset this solid has lost its alpha
EDGE_OPAQUE_MAX = 0.15   # an edge this solid is a crop, not a dissolve
GLOBAL_OPAQUE_MAX = 0.50 # a world event must be line and texture only

_PIL_WARNED = False

# Assets that fail §5c today and are already scheduled for replacement in the
# Mãe and Palahniuk regeneration. Landing the checks as warnings instead would
# have made them decorative on day one, which is the exact failure the checks
# exist to end.
#
# This list may only shrink. An entry whose asset has started PASSING is itself
# an error (see below), so a regenerated asset forces the entry out rather than
# leaving a stale exemption nobody remembers granting.
KNOWN_BAD_ASSETS = {
    # Empty, and it should stay that way. Both wings that held exemptions -
    # Palahniuk first, then Valter Hugo Mãe - have now been redrawn against the
    # layout grammar and pass the §5c checks on their own, so the list shrank to
    # nothing exactly as intended.
}
_ALLOWED_SEEN_FAILING = set()


# §3b's strictly-opaque types: authored with no alpha at all, filed down
# `prepare_asset.py`'s `--opaque` path (no chroma, no trim, no dissolve). Kept
# in step with `scripts/art_types.py`'s OPAQUE_TYPES, which the processor and
# `issue_sync` read; duplicated here for the same reason ILLUSTRATION_TYPES is,
# so the validator imports nothing.
_OPAQUE_TYPES = {
    "establishing-landscape", "place-portrait", "domestic-interior",
    "workplace-workshop", "aftermath-scene", "public-event-tableau",
    "historical-context-tableau", "relationship-tableau", "portrait-of-absence",
}


def _edge_regime(grammar):
    """How this entry's asset is supposed to meet the page.

    The §5a rules below - "must have alpha", "must thin out on all four sides" -
    were written when every sketch was chroma-keyed and dissolved, and they are
    still right for most of the catalogue. The layout grammar then added two
    kinds of asset they are wrong for, and the first grammar-graded intake
    (Palahniuk + Mãe, 34 assets) failed 14 of them for doing exactly what the
    pipeline had just been told to do:

    - an **opaque type** (§3b) has no alpha on purpose - `prepare_asset --type`
      takes the `--opaque` path and refuses `--chroma` alongside it;
    - an **artifact type** draws its own paper edge and is forced
      `--no-dissolve`, so its edges legitimately run solid;
    - an **era plate** (`chapter-gate`) is keyed but NOT dissolved: the app
      fades it with its own plate mask, and doubling the two eats the art.

    Returns one of `keyed` (both rules), `artifact` (alpha only), `opaque`
    (inverted: it must NOT have kept alpha), `plate` (neither).
    """
    g = grammar or {}
    if g.get("era_plate") or g.get("organisation") == "chapter-gate":
        return "plate"
    itype = g.get("illustration_type")
    if itype in _OPAQUE_TYPES:
        return "opaque"
    if itype in _ARTIFACT_TYPES:
        return "artifact"
    return "keyed"


def check_asset_pixels(loc, entity_id, value, path, grammar=None):
    """The §5a invariants that can be expressed as arithmetic.

    Three rules in docs/VISUAL.md were stated clearly and then violated anyway -
    the opaque era plate, the four presentation modes, the baked paper tone -
    because nothing measured them. Prose in a doc is not a constraint; this is.

    Deliberately NOT here: any check for the mauve corona. Two detectors were
    built and measured against the five assets known to carry one, and the best
    of them caught two while ranking a deliberate grief wash as the worst
    offender in the catalogue. §5c records why that check does not ship. A
    guard with that record makes a wing look cleared when it is not.
    """
    global _PIL_WARNED
    try:
        from PIL import Image
    except ImportError:  # pragma: no cover
        if not _PIL_WARNED:
            _PIL_WARNED = True
            warn(loc, "Pillow is not installed, so no sketch was checked for "
                      "alpha or edge dissolve - `pip install pillow` to enable "
                      "the §5c checks")
        return

    try:
        im = Image.open(path).convert("RGBA")
    except Exception as exc:
        err(loc, f"{entity_id}: sketch '{value}' could not be read as an image ({exc})")
        return

    alpha = im.getchannel("A")
    w, h = im.size
    # Count via histogram rather than per-pixel Python: this runs over every
    # asset in the catalogue on every CI run.
    solid = sum(alpha.histogram()[201:])
    opaque = solid / float(w * h)

    is_global = value.startswith("assets/global/")
    allowed = value in KNOWN_BAD_ASSETS

    def report(msg):
        if allowed:
            _ALLOWED_SEEN_FAILING.add(value)
            return
        err(loc, msg)

    regime = _edge_regime(grammar)

    if is_global:
        if opaque > GLOBAL_OPAQUE_MAX:
            report(f"{entity_id}: world-event sketch '{value}' is "
                     f"{opaque:.0%} opaque (cap {GLOBAL_OPAQUE_MAX:.0%}) - a shared "
                     f"sketch is tinted through its alpha, so a filled region "
                     f"becomes a solid accent-coloured blob (VISUAL.md §4)")
    elif regime == "opaque":
        # Inverted rather than skipped: a keyed image filed against an opaque
        # type is a real defect too, and it is the only way this branch can be
        # wrong. `--opaque` produces no alpha, so anything under the cap means
        # the asset did not come down that path.
        if opaque < OPAQUE_MAX:
            report(f"{entity_id}: sketch '{value}' is only {opaque:.0%} opaque, "
                     f"but its illustration_type is authored opaque (VISUAL.md "
                     f"§3b) - file it with `prepare_asset.py --type <type>`, "
                     f"which takes the --opaque path")
    elif regime == "plate":
        pass  # keyed, never dissolved; the app's plate mask is the edge (§4)
    elif regime == "artifact":
        # Drawn edge, forced --no-dissolve, and trimmed to content by
        # prepare_asset.py - by the time this measures it, the transparent
        # margin outside the artifact's own border is already gone, so
        # reading near-100% opaque here is the correctly-filed case, not a
        # lost alpha channel. See _edge_regime's docstring: "its edges
        # legitimately run solid."
        pass
    elif opaque >= OPAQUE_MAX:
        report(f"{entity_id}: sketch '{value}' is {opaque:.0%} opaque - it has "
                 f"lost its alpha and will render as a rectangle sitting on the "
                 f"page rather than dissolving into it (VISUAL.md §5a)")

    if regime in {"opaque", "artifact", "plate"}:
        # An opaque scene fills its frame, an artifact type draws its own paper
        # edge, and a plate is masked by the app. None of the three thins out.
        return

    edges = {
        "top": im.crop((0, 0, w, 1)),
        "bottom": im.crop((0, h - 1, w, h)),
        "left": im.crop((0, 0, 1, h)),
        "right": im.crop((w - 1, 0, w, h)),
    }
    for name, strip in edges.items():
        px = strip.size[0] * strip.size[1]
        frac = sum(strip.getchannel("A").histogram()[201:]) / float(px)
        if frac > EDGE_OPAQUE_MAX:
            report(f"{entity_id}: sketch '{value}' is {frac:.0%} opaque along "
                     f"its {name} edge (cap {EDGE_OPAQUE_MAX:.0%}) - the ink and "
                     f"wash must thin out on all four sides, and an edge running "
                     f"solid is a crop (VISUAL.md §5a)")

    if EXPLAIN:
        worst = max(
            sum(s.getchannel("A").histogram()[201:]) / float(s.size[0] * s.size[1])
            for s in edges.values()
        )
        print(f"  {entity_id:44s} opaque={opaque:5.2f} worst_edge={worst:5.2f} "
              f"{'(global)' if is_global else ''}")


def check_images(loc, entity_id, images, grammar=None):
    """Third-party images are URLs; our own sketches are files in this repo.

    The "never commit binaries" rule was written for LICENSED images - a
    Wikimedia portrait or an OpenLibrary cover belongs to someone else, so we
    link to the source and keep the credit honest. A generated sketch is ours,
    small, and meaningless apart from the entry that references it, so it lives
    in `assets/` and ships with the content. A committed file also cannot rot,
    which a link can, silently.
    """
    if not images:
        return
    if not isinstance(images, dict):
        err(loc, f"{entity_id}: images must be a mapping")
        return
    for key, value in images.items():
        base = key.replace("Credit", "").replace("Source", "")
        if base not in IMAGE_FIELDS:
            err(loc, f"{entity_id}: unknown image field '{key}' (known: {sorted(IMAGE_FIELDS)})")
            continue
        if key == base:
            if base == "sketch":
                check_asset(loc, entity_id, str(value), grammar)
            elif not str(value).startswith("http"):
                err(loc, f"{entity_id}: image '{key}' must be a URL (never commit binaries)")
            # Rights discipline: an image without a credit cannot be published.
            credit = images.get(base + "Credit")
            if not credit:
                err(loc, f"{entity_id}: image '{key}' has no '{base}Credit'")
            elif base == "sketch" and not GENERATED.search(str(credit)):
                err(
                    loc,
                    f"{entity_id}: sketchCredit must say the image was generated "
                    f"(got '{credit}') - a reader has to be able to tell our "
                    f"illustration from a sourced photograph",
                )


def _lin(c):
    c /= 255
    return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4


def luminance(hex_colour):
    h = hex_colour.lstrip("#")
    if len(h) != 6:
        return None
    try:
        r, g, b = (int(h[i:i + 2], 16) for i in (0, 2, 4))
    except ValueError:
        return None
    return 0.2126 * _lin(r) + 0.7152 * _lin(g) + 0.0722 * _lin(b)


def contrast(a, b):
    la, lb = luminance(a), luminance(b)
    if la is None or lb is None:
        return None
    hi, lo = max(la, lb), min(la, lb)
    return (hi + 0.05) / (lo + 0.05)


def valid_isbn13(isbn):
    """ISBN-13 check digit (EAN-13): weights 1,3,1,3... over the first 12."""
    digits = [int(c) for c in isbn]
    total = sum(d * (1 if i % 2 == 0 else 3) for i, d in enumerate(digits[:12]))
    return (10 - (total % 10)) % 10 == digits[12]


def err(where, msg):
    ERRORS.append(f"{where}: {msg}")


def warn(where, msg):
    WARNINGS.append(f"{where}: {msg}")


def era_span(period):
    """[start, end] for an era period ("1974-1978", "2020-present", "1980s").

    Mirrors the app's eraSpan so this guard sees what the River sees.
    """
    raw = str(period or "")
    years = re.findall(r"\d{4}", raw)
    if not years:
        return None
    start = int(years[0])
    if re.search(r"present|now", raw, re.I):
        return (start, 9999)
    if len(years) > 1:
        return (start, int(years[-1]))
    if re.search(r"\d{4}s", raw):
        return (start, start + 9)
    return (start, start)


class StrictLoader(yaml.SafeLoader):
    """SafeLoader that rejects duplicate mapping keys.

    Subclasses SafeLoader deliberately: `yaml.load(f, StrictLoader)` is exactly
    as safe as `yaml.safe_load(f)` (which is itself `load(stream, SafeLoader)`)
    because no constructor for arbitrary Python types is registered. Do not
    swap the base class for `yaml.Loader`.

    PyYAML silently keeps the LAST value for a repeated key, so a file with two
    `note:` blocks loads clean here and every check goes green - while the app's
    JS parser (`yaml`) is strict, throws, and takes the whole page down. That
    exact split shipped once: two stages each appended a `note:` to the same
    work, Python was happy, and the app could not parse the wing at all.

    The validator must fail wherever the real consumer fails.
    """


def _no_duplicate_keys(loader, node, deep=False):
    mapping = {}
    for key_node, value_node in node.value:
        key = loader.construct_object(key_node, deep=deep)
        if key in mapping:
            raise yaml.constructor.ConstructorError(
                None,
                None,
                f"duplicate key '{key}' (the app's parser rejects this file)",
                key_node.start_mark,
            )
        mapping[key] = loader.construct_object(value_node, deep=deep)
    return mapping


StrictLoader.add_constructor(
    yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _no_duplicate_keys
)


def load(path):
    try:
        with open(path, encoding="utf-8") as f:
            return yaml.load(f, StrictLoader)
    except Exception as e:
        err(path, f"YAML parse error: {e}")
        return None


def rel(path):
    return os.path.relpath(path, ROOT).replace("\\", "/")


def main():
    # --- pipeline handoffs (.orrery/, branch-local, absent on main) ----------
    # Stage handoffs are how one curation agent tells the next what it did;
    # nothing else validates them, because they live outside content/. A
    # handoff that does not parse is worse than a missing one: the next stage
    # is told to read it, silently gets nothing, and its gap looks like
    # completion. This directory is deleted before the final merge, so on main
    # this check simply finds nothing.
    # They are also capped. A handoff is read by EVERY later stage, so its cost
    # is its length times the stages left to run - the last stage of the Valter
    # Hugo Mãe build read nine of them. Long-form reasoning belongs in the run
    # report, which is read once, by a human.
    HANDOFF_WORDS = 700
    for path in glob.glob(os.path.join(ROOT, ".orrery", "**", "*.yaml"), recursive=True):
        try:
            with open(path, encoding="utf-8") as f:
                raw = f.read()
            yaml.safe_load(raw)
        except Exception as e:
            err(rel(path), f"handoff does not parse: {e}")
            continue
        words = len(raw.split())
        if words > HANDOFF_WORDS:
            warn(
                rel(path),
                f"handoff is {words} words (soft cap {HANDOFF_WORDS}); every later "
                f"stage pays to read it - move the reasoning to the run report and "
                f"keep the summary, what changed, and what the next stage must know",
            )

    # --- authors (global registry) ---
    author_ids = set()
    # heteronym_ids[author_id] = set of that author's heteronyms[].id - a
    # heteronym is not a real person (SCHEMA.md), so it lives nested under the
    # real author rather than in author_ids, and a work's `heteronym:` field
    # must resolve against the specific author(s) it names in authorIds, not
    # the registry at large.
    heteronym_ids = {}
    for path in glob.glob(os.path.join(ROOT, "content", "authors", "*.yaml")):
        a = load(path)
        if not a:
            continue
        aid = a.get("id")
        if not aid:
            err(rel(path), "author missing id")
        else:
            author_ids.add(aid)
        check_images(rel(path), aid or "?", a.get("images"))
        het_ids = set()
        for h in a.get("heteronyms", []) or []:
            hid = h.get("id")
            if not hid:
                err(rel(path), f"{aid}: heteronym missing id")
                continue
            if hid in het_ids:
                err(rel(path), f"{aid}: duplicate heteronym id '{hid}'")
            het_ids.add(hid)
            if h.get("authored") is not True:
                err(rel(path), f"{aid}: heteronym '{hid}' must set authored: true "
                                f"(SCHEMA.md - marks born/died/lifeEvents as fiction, "
                                f"never biographical fact)")
        if aid:
            heteronym_ids[aid] = het_ids

    # --- works (per franchise) ---
    work_ids = set()
    # containedIn (SCHEMA.md) can name a work appearing LATER in the same
    # works.yaml (the contained, earlier-published entry usually comes first
    # in file order), so it can't resolve inline the way heteronym does -
    # collected here and resolved once every franchise's work_ids exist.
    contained_in_refs = []
    franchise_dirs = glob.glob(os.path.join(ROOT, "content", "franchises", "*"))
    franchise_slugs = {os.path.basename(d) for d in franchise_dirs if os.path.isdir(d)}
    for fdir in franchise_dirs:
        if not os.path.isdir(fdir):
            continue
        fslug = os.path.basename(fdir)
        works = load(os.path.join(fdir, "works.yaml")) or []
        seen = set()
        for w in works:
            wid = w.get("id", "")
            loc = f"{fslug}/works.yaml"
            if not wid:
                err(loc, "work missing id")
                continue
            if not wid.startswith(fslug + "/"):
                err(loc, f"work id '{wid}' must start with '{fslug}/'")
            if wid in seen:
                err(loc, f"duplicate work id '{wid}'")
            seen.add(wid)
            work_ids.add(wid)
            for aid in w.get("authorIds", []):
                if aid not in author_ids:
                    err(loc, f"{wid}: unknown authorId '{aid}'")
            for aid in w.get("withAuthorIds", []):
                if aid not in author_ids:
                    err(loc, f"{wid}: unknown withAuthorId '{aid}'")
            # heteronym: resolves against the heteronyms[] of an author this
            # work actually credits (authorIds/withAuthorIds), never the
            # registry at large - a typo here silently resolves to nothing,
            # the same inert-data failure CURATION.md §5 names elsewhere.
            het = w.get("heteronym")
            if het is not None:
                if het in w.get("authorIds", []) or het in w.get("withAuthorIds", []):
                    err(loc, f"{wid}: heteronym '{het}' must not also appear in "
                             f"authorIds/withAuthorIds - a heteronym is not a real "
                             f"person (SCHEMA.md)")
                else:
                    credited = set(w.get("authorIds", [])) | set(w.get("withAuthorIds", []))
                    if not any(het in heteronym_ids.get(aid, ()) for aid in credited):
                        err(loc, f"{wid}: unknown heteronym '{het}' (not in any "
                                 f"credited author's heteronyms[])")
            # containedIn (SCHEMA.md): this work's text is reprinted whole
            # inside the named work id. Checked immediately for the two
            # shapes that are wrong regardless of what work_ids ends up
            # holding; resolved against the full id set afterward.
            ci = w.get("containedIn")
            if ci is not None:
                if ci == wid:
                    err(loc, f"{wid}: containedIn cannot name itself")
                elif not ci.startswith(fslug + "/"):
                    err(loc, f"{wid}: containedIn '{ci}' must be a work in this "
                             f"same wing ('{fslug}/...') - a periodical or "
                             f"booklet reprinted inside another author's book "
                             f"is not this field")
                else:
                    contained_in_refs.append((loc, wid, ci))
            if w.get("canonTier") not in {"core", "extended", "apocrypha"}:
                err(loc, f"{wid}: bad canonTier '{w.get('canonTier')}'")
            # `format` defaults to "novel"; it only needs stating when a work
            # is something else a reader would want to know before picking it
            # up (SCHEMA.md).
            fmt = w.get("format", "novel")
            if fmt not in WORK_FORMATS:
                err(loc, f"{wid}: bad format '{fmt}'")
            if "featured" in w and not isinstance(w.get("featured"), bool):
                err(loc, f"{wid}: featured must be true or false, got "
                         f"{w.get('featured')!r}")
            # `translationNote` is curator prose (SCHEMA.md) about how the
            # choice of English translation itself changes the book, not
            # metadata on any one edition - the only shape check worth doing
            # is that it is actually prose, since there is nothing else to
            # validate about a sourced editorial judgement.
            tn = w.get("translationNote")
            if tn is not None and not isinstance(tn, str):
                err(loc, f"{wid}: translationNote must be a string, got "
                         f"{tn!r}")
            # `published` must be a bare year integer. A full date (1974-03-26)
            # parses as a string in the app, and every consumer of this field is
            # year arithmetic - River layers, era spans, decade rules, era-reader
            # achievements. A string loses all of those comparisons silently:
            # the work gets a layer of its own, sits outside every era, and is
            # missing from the achievement that should have counted it. Nothing
            # throws. Day precision has no consumer, so it is simply forbidden.
            pub = w.get("published")
            if isinstance(pub, bool) or not isinstance(pub, int):
                err(
                    loc,
                    f"{wid}: published must be a bare year integer, got "
                    f"{pub!r} - use the year alone (1974, not 1974-03-26)",
                )
            elif not 1000 <= pub <= 2999:
                err(loc, f"{wid}: published '{pub}' is not a 4-digit year")
            # `forthcoming` marks a work that is ANNOUNCED but not yet out.
            # `published` still carries the expected year, because every
            # consumer of it is year arithmetic (River layers, era spans,
            # decade rules, the derived default order) and a forthcoming book
            # still belongs in its year. This field says only "this has not
            # happened yet", which `published` alone cannot express: a bare
            # `published: 2026` asserts the book WAS published in 2026.
            #
            # The date is what makes this self-correcting. Once it passes, the
            # validator starts asking for confirmation, so an announced title
            # cannot quietly sit in the catalogue as though it had shipped.
            fc = w.get("forthcoming")
            if fc is not None:
                # YAML resolves an unquoted 2026-08-19 to a datetime.date, and
                # a malformed one (2026-02-31) stays a string. Accept both and
                # normalise, rather than demanding one shape - insisting on a
                # string here rejected every legitimate value, which is what
                # falsifying this check on real input turned up.
                when = None
                if isinstance(fc, datetime.date):
                    when = fc
                elif isinstance(fc, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", fc):
                    try:
                        when = datetime.date.fromisoformat(fc)
                    except ValueError:
                        err(loc, f"{wid}: forthcoming '{fc}' is not a real date")
                else:
                    err(loc, f"{wid}: forthcoming must be a YYYY-MM-DD date, got {fc!r}")
                if when is not None:
                    if isinstance(pub, int) and when.year != pub:
                        err(
                            loc,
                            f"{wid}: forthcoming {fc} disagrees with published {pub} - "
                            f"the announced date must fall in the published year",
                        )
                    if when <= datetime.date.today():
                        warn(
                            loc,
                            f"{wid}: forthcoming {fc} has passed - confirm it actually "
                            f"published and drop the field, or correct the date",
                        )
            # authorRole defaults to "author"; it only needs stating when the
            # author did not write the whole book. A contributor or editor entry
            # must never look like authorship, so the tier has to match.
            role = w.get("authorRole", "author")
            if role not in {"author", "co-author", "contributor", "editor"}:
                err(loc, f"{wid}: bad authorRole '{role}'")
            if role in {"contributor", "editor"} and w.get("canonTier") != "apocrypha":
                err(loc, f"{wid}: authorRole '{role}' must be canonTier apocrypha")
            if w.get("contributionTitle") and role == "author":
                err(loc, f"{wid}: contributionTitle set but authorRole is 'author'")
            check_images(loc, wid, w.get("images"))

        # `featured` gives a work the river's full-width `hero` treatment. It
        # only means anything while it is rare: a wing where a third of the
        # shelf is a hero has simply chosen a bigger default card and lost the
        # weighting the flag exists to express. Capped as an absolute count for
        # the same reason `immersion` and `epigraph` are - a fraction of a
        # 43-work wing would license eight of them.
        featured = [w.get("id") for w in works if w.get("featured")]
        if len(featured) > FEATURED_MAX:
            err(f"{fslug}/works.yaml",
                f"{len(featured)} works marked featured ({', '.join(featured)}) - "
                f"at most {FEATURED_MAX} per wing, or the hero treatment stops "
                f"meaning anything (docs/SCHEMA.md)")

    # containedIn resolved now that every franchise's work_ids exists - the
    # contained (earlier) entry usually sits before its container in file
    # order, so this can't be checked inline during the loop above.
    for loc, wid, ci in contained_in_refs:
        if ci not in work_ids:
            err(loc, f"{wid}: containedIn '{ci}' does not resolve to a work")

    # --- franchise.yaml: authorIds, features, startHere ---
    order_ids_by_franchise = {}
    for fdir in franchise_dirs:
        if not os.path.isdir(fdir):
            continue
        fslug = os.path.basename(fdir)
        opath = os.path.join(fdir, "orders.yaml")
        order_ids_by_franchise[fslug] = {
            o.get("id") for o in (load(opath) or []) if o.get("id")
        } if os.path.exists(opath) else set()

    for fdir in franchise_dirs:
        if not os.path.isdir(fdir):
            continue
        fslug = os.path.basename(fdir)
        loc = f"{fslug}/franchise.yaml"
        fr = load(os.path.join(fdir, "franchise.yaml")) or {}
        for aid in fr.get("authorIds", []):
            if aid not in author_ids:
                err(loc, f"unknown authorId '{aid}'")
        check_images(loc, fslug, fr.get("images"))
        for k, v in (fr.get("features") or {}).items():
            if k not in FEATURE_KEYS:
                err(loc, f"unknown feature key '{k}' (known: {sorted(FEATURE_KEYS)})")
            elif v not in FEATURE_VALUES:
                err(loc, f"feature '{k}' has bad value '{v}' (auto|on|off)")
        sh = fr.get("startHere")
        if sh is not None:
            paths = sh.get("paths") or []
            if not paths:
                err(loc, "startHere present but has no paths")
            for p in paths:
                pid = p.get("id", "?")
                has_works = bool(p.get("workIds"))
                has_order = bool(p.get("orderId"))
                if has_works == has_order:
                    err(loc, f"startHere path '{pid}': needs exactly one of workIds or orderId")
                for wid in p.get("workIds") or []:
                    if wid not in work_ids:
                        err(loc, f"startHere path '{pid}': unknown work '{wid}'")
                oid = p.get("orderId")
                if oid and oid != "default" and oid not in order_ids_by_franchise.get(fslug, set()):
                    err(loc, f"startHere path '{pid}': unknown orderId '{oid}' (use 'default' for the derived order)")
                fit = p.get("fit") or {}
                for tag in fit.get("experience") or []:
                    if tag not in FIT_EXPERIENCE:
                        err(loc, f"startHere path '{pid}': bad experience tag '{tag}'")
                for tag in fit.get("commitment") or []:
                    if tag not in FIT_COMMITMENT:
                        err(loc, f"startHere path '{pid}': bad commitment tag '{tag}'")

    # --- orders ---
    for fdir in franchise_dirs:
        if not os.path.isdir(fdir):
            continue
        fslug = os.path.basename(fdir)
        opath = os.path.join(fdir, "orders.yaml")
        if not os.path.exists(opath):
            continue
        for o in load(opath) or []:
            loc = f"{fslug}/orders.yaml"
            oid = o.get("id", "?")
            if o.get("type") not in ORDER_TYPES:
                err(loc, f"{oid}: bad order type '{o.get('type')}'")
            for wid in o.get("orderedWorkIds", []):
                if wid not in work_ids:
                    err(loc, f"{oid}: order references unknown work '{wid}'")

    # --- events: franchise, author lifeEvents, global ---
    event_ids = set()

    def check_event(loc, e, allow_scope=True):
        if e.get("id"):
            event_ids.add(e["id"])
        if e.get("impact") not in IMPACTS:
            err(loc, f"{e.get('id','?')}: bad impact '{e.get('impact')}'")
        if allow_scope and e.get("scope") and e["scope"] not in SCOPES:
            err(loc, f"{e.get('id','?')}: bad scope '{e.get('scope')}'")
        sa = e.get("spoilerAfter")
        if sa and sa not in work_ids:
            err(loc, f"{e.get('id','?')}: spoilerAfter '{sa}' is not a known work")
        # Franchise events, author lifeEvents and global events all funnel
        # through here, so one call covers every event kind's `sketch`.
        # The grammar goes with it: `illustration_type` decides whether this
        # asset is keyed, opaque or draws its own edge (see `_edge_regime`).
        check_images(loc, e.get("id", "?"), e.get("images"), e)
        check_grammar(loc, e)

    for fdir in franchise_dirs:
        if not os.path.isdir(fdir):
            continue
        fslug = os.path.basename(fdir)
        epath = os.path.join(fdir, "events.yaml")
        if os.path.exists(epath):
            for e in load(epath) or []:
                check_event(f"{fslug}/events.yaml", e)
    for path in glob.glob(os.path.join(ROOT, "content", "authors", "*.yaml")):
        a = load(path) or {}
        for e in a.get("lifeEvents", []):
            check_event(rel(path), e, allow_scope=False)
        # The river needs a floor. An author whose timeline opens mid-career
        # drops the reader on a stranger, and the layout grammar already names
        # the birthplace as `full-bleed-vista`'s first use. So a wing with any
        # lifeEvents needs one dated to the author's own birth - six wings had
        # none, because `press-archaeology` ranks press facts and a birth is
        # not one. Only warned: an author with no lifeEvents at all is a
        # co-author or a contributor, not an unfinished wing.
        life = a.get("lifeEvents") or []
        born = str(a.get("born") or "")
        if life and not born:
            # `born: null` is legitimate when the year cannot be sourced (Luis
            # de Camoes: 1524 or 1525, no register). The floor cannot run
            # without a date, and that must be visible rather than a silent
            # pass - the timeline's opening goes unchecked (orrery-content#1140).
            warn(rel(path), f"{a.get('id','?')}: born is null, so the birth-floor check "
                            "cannot run - the timeline's opening is unchecked")
        elif life and not any(str(e.get("date") or "") == born for e in life):
            warn(rel(path), f"{a.get('id','?')}: no lifeEvent dated to born ({born}) - "
                            "the timeline opens mid-life, with no birthplace")
    gpath = os.path.join(ROOT, "content", "events", "global.yaml")
    global_event_ids = set()
    if os.path.exists(gpath):
        g = load(gpath) or {}
        for e in g.get("events", []):
            check_event("events/global.yaml", e)
            if e.get("id"):
                global_event_ids.add(e["id"])
            if e.get("reach") != "global":
                err("events/global.yaml", f"{e.get('id','?')}: global events must have reach: global")

        # A franchise's globalEvents entries are ids from the shared file and
        # nothing else resolves them, so an id that matches no global event
        # renders nothing while reading like a ruling that was made. An
        # exclusion is checked too: it is the record of a judgement, and a
        # record of judging an event that does not exist is worse than silence.
        for fdir in franchise_dirs:
            if not os.path.isdir(fdir):
                continue
            floc = f"{os.path.basename(fdir)}/franchise.yaml"
            ge = (load(os.path.join(fdir, "franchise.yaml")) or {}).get("globalEvents") or {}
            for key in ("include", "exclude"):
                for eid in ge.get(key) or []:
                    if eid not in global_event_ids:
                        err(floc, f"globalEvents.{key}: unknown global event '{eid}'")
            for eid in sorted(set(ge.get("include") or []) & set(ge.get("exclude") or [])):
                err(floc, f"globalEvents: '{eid}' is both included and excluded")

    # --- editions ---
    for fdir in franchise_dirs:
        if not os.path.isdir(fdir):
            continue
        fslug = os.path.basename(fdir)
        epath = os.path.join(fdir, "editions.yaml")
        if not os.path.exists(epath):
            continue
        seen = set()
        for ed in load(epath) or []:
            loc = f"{fslug}/editions.yaml"
            eid = ed.get("id", "")
            if not eid:
                err(loc, "edition missing id")
                continue
            if eid in seen:
                err(loc, f"duplicate edition id '{eid}'")
            seen.add(eid)
            if ed.get("workId") not in work_ids:
                err(loc, f"{eid}: unknown workId '{ed.get('workId')}'")
            isbn = str(ed.get("isbn13") or "")
            if isbn:
                if len(isbn) != 13 or not isbn.isdigit():
                    err(loc, f"{eid}: isbn13 '{isbn}' is not 13 digits")
                elif not valid_isbn13(isbn):
                    # A bad check digit means the number is not a real ISBN -
                    # a transcription slip or an invented one. Either way it
                    # would send a reader to the wrong book (or nowhere).
                    err(loc, f"{eid}: isbn13 '{isbn}' fails its check digit - not a real ISBN")
            if ed.get("format") and ed["format"] not in EDITION_FORMATS:
                err(loc, f"{eid}: bad format '{ed.get('format')}'")
            lang = ed.get("language")
            if lang and not LANG_RE.match(str(lang)):
                err(loc, f"{eid}: bad language '{lang}' (use 'pt-PT', 'en', ...)")
            # A translated title without a language is unusable (we cannot know
            # which locale it belongs to); an edition in a non-original language
            # without a title is a missed opportunity but not an error.
            if ed.get("title") and not lang:
                err(loc, f"{eid}: has a published title but no language")
            # readUrl claims a complete, free, legally-hosted text - the app
            # surfaces it ahead of every store link, so a bad one sends a
            # reader nowhere with no purchase fallback to save them. Shape
            # only; SCHEMA.md's "verify it resolves to the complete work" bar
            # is a sourcing judgement no regex can make.
            read_url = ed.get("readUrl")
            if read_url and not str(read_url).startswith(("http://", "https://")):
                err(loc, f"{eid}: readUrl '{read_url}' is not a URL")

    # --- theme values the app can honour ------------------------------------
    # `displayFace` and `signature` both fall back silently in the app when it
    # does not implement the named value, so an invented one costs a wing its
    # chosen look without failing anything. Warning rather than error: the fix
    # may legitimately be to implement the value in the app rather than to
    # change the content.
    for fdir in franchise_dirs:
        if not os.path.isdir(fdir):
            continue
        fslug = os.path.basename(fdir)
        tpath = os.path.join(fdir, "theme.yaml")
        if not os.path.exists(tpath):
            continue
        theme = load(tpath) or {}
        face = theme.get("displayFace")
        if face and face not in DISPLAY_FACES:
            warn(
                f"{fslug}/theme.yaml",
                f"displayFace '{face}' is not implemented by the app - it will "
                f"silently render as 'fraunces' (implemented: {sorted(DISPLAY_FACES)})",
            )
        sig = theme.get("signature")
        if sig and sig not in SIGNATURES:
            warn(
                f"{fslug}/theme.yaml",
                f"signature '{sig}' is not implemented by the app - it will "
                f"silently render as 'thread' (implemented: {sorted(SIGNATURES)})",
            )
        # A wing with no `art:` block cannot have a single asset generated for
        # it: `asset_audit.py` refuses to list jobs, because ten drawings made
        # months apart with no shared visual law are ten unrelated pictures.
        # Seven of ten wings sat in exactly this state, which was 156 assets
        # blocked behind a decision nobody had recorded. Error, not warning:
        # the whole point is that it stops the wing rather than annotating it.
        #
        # Exception: a wing with no aura yet at all (no events.yaml, no
        # eras.yaml, and none of its authors carry lifeEvents) has nothing
        # for asset_audit.py to block in the first place - the missing `art`
        # block is a real gap, but not yet a blocked asset, so it is a
        # warning here rather than an error. This is exactly the state
        # franchise-research's own scaffold stage ships in (docs/SCHEMA.md,
        # theme.yaml: "preset only, not the art block - that's
        # visual-language's job later"): erroring on it would make the
        # documented scaffold shape unvalidatable on its own.
        art = theme.get("art") or {}
        if not art:
            epath2 = os.path.join(fdir, "events.yaml")
            erpath = os.path.join(fdir, "eras.yaml")
            has_events = os.path.exists(epath2) and bool(load(epath2) or [])
            has_eras = os.path.exists(erpath) and bool(load(erpath) or [])
            fpath = os.path.join(fdir, "franchise.yaml")
            fr = (load(fpath) if os.path.exists(fpath) else {}) or {}
            has_life_events = False
            for aid in fr.get("authorIds", []):
                apath = os.path.join(ROOT, "content", "authors", f"{aid}.yaml")
                if os.path.exists(apath) and (load(apath) or {}).get("lifeEvents"):
                    has_life_events = True
                    break
            if has_events or has_eras or has_life_events:
                err(f"{fslug}/theme.yaml",
                    "no `art:` block - the wing has no visual law, so nothing can "
                    "be drawn for it (run the visual-language stage)")
            else:
                warn(f"{fslug}/theme.yaml",
                     "no `art:` block yet - not blocking any asset today since "
                     "the wing has no aura at all (no events, eras or author "
                     "lifeEvents), but visual-language still owns setting it")
        else:
            missing = [k for k in ("emblem", "motifs", "atmosphere", "lineCharacter",
                                   "backgroundTexture", "accentUse", "avoid")
                       if not art.get(k)]
            if missing:
                err(f"{fslug}/theme.yaml",
                    f"`art:` is missing {', '.join(missing)} - a partial visual "
                    f"law reads as settled and is not")

            # The emblem is the one small object that carries this author's
            # essence, and it earns its place by being traceable: `why` must
            # say what in the works, the life or the history makes the object
            # theirs. An emblem nobody can source is decoration, and this is
            # where that gets caught rather than in review.
            em = art.get("emblem")
            if isinstance(em, dict):
                for k in ("object", "why"):
                    if not em.get(k):
                        err(f"{fslug}/theme.yaml",
                            f"`art.emblem` has no `{k}`")
            elif em is not None:
                err(f"{fslug}/theme.yaml",
                    "`art.emblem` must be a mapping with `object` and `why`")

        # CONCEPT §6 calls the readability floor non-negotiable, and nothing
        # enforced it: a wing shipped `muted` at 4.15:1 on its own surface and
        # every check stayed green, because no script had ever opened a palette.
        # WCAG AA for body text is 4.5:1.
        palette = theme.get("palette") or {}
        for fg, bg, why in (("ink", "bg", "body text"),
                            ("ink", "surface", "text on cards"),
                            ("muted", "surface", "metadata on cards"),
                            ("muted", "bg", "metadata on the page")):
            if palette.get(fg) and palette.get(bg):
                ratio = contrast(palette[fg], palette[bg])
                if ratio is not None and ratio < 4.5:
                    err(
                        f"{fslug}/theme.yaml",
                        f"{fg} {palette[fg]} on {bg} {palette[bg]} is "
                        f"{ratio:.2f}:1, under the 4.5:1 AA floor for {why}",
                    )

    # --- era coverage -------------------------------------------------------
    # Every work should sit under some era: the River renders works against era
    # plates, so an uncovered year leaves the work floating with no context.
    # Re-sourcing an era's boundaries is how this breaks - tightening a span to
    # a defensible range silently orphans whatever fell in the slack. A warning
    # rather than an error, because a posthumous release or a companion volume
    # can legitimately sit outside the creative eras.
    for fdir in franchise_dirs:
        if not os.path.isdir(fdir):
            continue
        fslug = os.path.basename(fdir)
        epath = os.path.join(fdir, "eras.yaml")
        if not os.path.exists(epath):
            continue
        for e in load(epath) or []:
            # An era plate IS the `chapter-gate` slot by construction, whether
            # or not the entry spells the field out.
            check_images(f"{fslug}/eras.yaml", e.get("id", "?"), e.get("images"),
                         {**(e if isinstance(e, dict) else {}), "era_plate": True})
        spans = [s for s in (era_span(e.get("period")) for e in (load(epath) or [])) if s]
        if not spans:
            continue
        for w in load(os.path.join(fdir, "works.yaml")) or []:
            year = w.get("published")
            if not isinstance(year, int):
                continue
            if not any(a <= year <= b for a, b in spans):
                warn(
                    f"{fslug}/works.yaml",
                    f"{w.get('id')}: published {year} falls outside every era "
                    f"(covered: {', '.join(f'{a}-{b}' for a, b in sorted(spans))})",
                )

    # --- achievements (global + per franchise) ---
    era_ids_by_franchise = {}
    for fdir in franchise_dirs:
        if not os.path.isdir(fdir):
            continue
        fslug = os.path.basename(fdir)
        epath = os.path.join(fdir, "eras.yaml")
        era_ids_by_franchise[fslug] = {
            e.get("id") for e in (load(epath) or []) if e.get("id")
        } if os.path.exists(epath) else set()

    all_order_ids = {oid for ids in order_ids_by_franchise.values() for oid in ids}
    all_era_ids = {eid for ids in era_ids_by_franchise.values() for eid in ids}
    achievement_ids = set()

    def check_achievements(loc, items, franchise_slug=None):
        for a in items or []:
            aid = a.get("id", "")
            if not aid:
                err(loc, "achievement missing id")
                continue
            if franchise_slug and not aid.startswith(franchise_slug + "/"):
                err(loc, f"achievement id '{aid}' must start with '{franchise_slug}/'")
            if aid in achievement_ids:
                err(loc, f"duplicate achievement id '{aid}'")
            achievement_ids.add(aid)
            for field in ("name", "description", "icon"):
                if not a.get(field):
                    err(loc, f"{aid}: achievement missing {field}")
            if a.get("tier") not in ACHIEVEMENT_TIERS:
                err(loc, f"{aid}: bad tier '{a.get('tier')}'")
            if a.get("category") not in ACHIEVEMENT_CATEGORIES:
                err(loc, f"{aid}: bad category '{a.get('category')}'")

            c = a.get("criteria") or {}
            kind = c.get("kind")
            if kind not in CRITERIA_KINDS:
                err(loc, f"{aid}: unknown criteria kind '{kind}' (app implements: {sorted(CRITERIA_KINDS)})")
                continue
            for field in CRITERIA_KINDS[kind]:
                if c.get(field) is None:
                    err(loc, f"{aid}: criteria '{kind}' requires '{field}'")
            # every reference in the criteria must resolve
            fid = c.get("franchiseId")
            if fid and fid not in franchise_slugs:
                err(loc, f"{aid}: criteria references unknown franchise '{fid}'")
            oid = c.get("orderId")
            if oid and oid not in all_order_ids:
                err(loc, f"{aid}: criteria references unknown order '{oid}'")
            eid = c.get("eraId")
            if eid and eid not in era_ids_by_franchise.get(fid or "", set()):
                err(loc, f"{aid}: criteria references unknown era '{eid}' for franchise '{fid}'")

    gapath = os.path.join(ROOT, "content", "achievements.yaml")
    if os.path.exists(gapath):
        check_achievements("achievements.yaml", load(gapath) or [])
    for fdir in franchise_dirs:
        if not os.path.isdir(fdir):
            continue
        fslug = os.path.basename(fdir)
        apath = os.path.join(fdir, "achievements.yaml")
        if os.path.exists(apath):
            check_achievements(f"{fslug}/achievements.yaml", load(apath) or [], fslug)

    # --- translation overlays: every id must resolve, no forbidden fields ---
    # Never translatable anywhere: identifiers, source URLs, edition facts.
    FORBIDDEN = {"id", "sources", "isbn13", "language", "workId"}
    # `title` is prose almost everywhere it appears - era titles, event titles,
    # nested lifeEvent titles, startHere path titles. The ONE exception is a
    # work/edition title, which is edition data: it must be a real published
    # title from editions.yaml, never an invention, or we send a reader after a
    # book that does not exist.
    TITLE_FORBIDDEN_IN = {"works.yaml", "editions.yaml"}
    # `name` is a proper noun (authors, franchises) EXCEPT on an
    # order, where it is a curated label a reader reads.
    NAME_ALLOWED_IN = {"orders.yaml"}
    for lpath in glob.glob(os.path.join(ROOT, "content", "i18n", "*")):
        if not os.path.isdir(lpath):
            continue
        locale = os.path.basename(lpath)
        for path in glob.glob(os.path.join(lpath, "**", "*.yaml"), recursive=True):
            loc = rel(path)
            data = load(path)
            if data is None:
                continue
            entries = data if isinstance(data, list) else [data]
            for e in entries:
                if not isinstance(e, dict):
                    err(loc, "translation entry must be a mapping")
                    continue
                eid = e.get("id")
                if not eid:
                    err(loc, "translation entry missing id")
                    continue
                known = (
                    eid in work_ids
                    or eid in author_ids
                    or eid in franchise_slugs
                    or eid in all_order_ids
                    or eid in event_ids
                    or eid in all_era_ids
                )
                if not known:
                    err(loc, f"translation for unknown id '{eid}' ({locale})")
                # Nested id-bearing lists (lifeEvents, startHere.paths) are
                # merged by id, so validate their entries too.
                for ne in e.get("lifeEvents") or []:
                    if isinstance(ne, dict) and not ne.get("id"):
                        err(loc, f"{eid}: lifeEvents entry missing id")
                sh = e.get("startHere")
                if isinstance(sh, dict):
                    for np_ in sh.get("paths") or []:
                        if isinstance(np_, dict) and not np_.get("id"):
                            err(loc, f"{eid}: startHere path missing id")

                base_name = os.path.basename(path)
                for field in e:
                    if field == "id":
                        continue
                    if field in FORBIDDEN:
                        err(loc, f"{eid}: '{field}' must never be translated")
                    elif field == "title" and base_name in TITLE_FORBIDDEN_IN:
                        err(
                            loc,
                            f"{eid}: a work's 'title' is edition data - add a published "
                            "edition instead of translating the title",
                        )
                    elif field == "name" and base_name not in NAME_ALLOWED_IN:
                        err(loc, f"{eid}: 'name' is a proper noun and is not translated here")

    # --- inline [[type:id|text]] references resolve everywhere ---
    for path in glob.glob(os.path.join(ROOT, "content", "**", "*.yaml"), recursive=True):
        with open(path, encoding="utf-8") as f:
            text = f.read()
        for m in INLINE_REF.finditer(text):
            t, rid = m.group("type"), m.group("id").strip()
            if t == "work" and rid not in work_ids:
                err(rel(path), f"inline [[work:{rid}]] does not resolve")
            elif t == "author" and rid not in author_ids:
                err(rel(path), f"inline [[author:{rid}]] does not resolve")
            elif t == "franchise" and rid not in franchise_slugs:
                err(rel(path), f"inline [[franchise:{rid}]] does not resolve")

    # --- spoilerAfter must sit somewhere the app can actually honour it ---
    #
    # The app reads spoilerAfter on events (franchise, global, author
    # lifeEvents). Nowhere else. A boundary written onto a work,
    # an order, an era or a startHere path is accepted by YAML, reads like
    # protection, and does nothing at all.
    #
    # That is the dangerous case: an agent gates a synopsis, sees a green build,
    # records the spoiler as contained, and ships it in the clear. CI ends up
    # confirming the wrong belief. So a boundary the engine cannot honour is an
    # error, not a harmless extra field. Loud beats silent when the failure mode
    # is a spoiler a reader cannot un-read.
    def scan_unhonoured(loc, node, path="", inside_event=False):
        if isinstance(node, dict):
            here = path.split(".")[-1]
            # Events are dicts carrying `impact`.
            honours = inside_event or "impact" in node
            if "spoilerAfter" in node and not honours:
                where = node.get("id") or node.get("slug") or path or "root"
                err(
                    loc,
                    f"{where}: spoilerAfter is not honoured by the app here "
                    f"(only events and author lifeEvents support it) - "
                    f"rewrite the prose instead",
                )
            for k, v in node.items():
                child_event = k in {"events", "lifeEvents"}
                scan_unhonoured(loc, v, f"{path}.{k}" if path else k, child_event)
        elif isinstance(node, list):
            for i, v in enumerate(node):
                scan_unhonoured(loc, v, f"{path}[{i}]", inside_event)

    for path in glob.glob(os.path.join(ROOT, "content", "**", "*.yaml"), recursive=True):
        data = load(path)
        base = os.path.basename(path)
        # Top-level lists in events.yaml / global.yaml are events themselves.
        top_is_event = base in {"events.yaml", "global.yaml"}
        scan_unhonoured(rel(path), data, "", top_is_event)

    # --- comment policy (docs/CURATION.md §2) --------------------------------
    # Content YAML is a data source of truth: comments carry sources and DATA
    # decision logs, never pipeline narration or coordination. Process history
    # belongs in PR bodies, handoffs and git. This is a heuristic scan of
    # comment lines for pipeline vocabulary; a hit is a question, not a
    # verdict, hence a warning.
    PROCESS_COMMENT = re.compile(
        # who is doing the work, or who is being addressed
        r"\bcurator\b|\bauditor\b|research agent|curation stage|\bthis (?:stage|agent)\b"
        r"|\bfranchise-research\b|\bcompleteness\b|\bpress-archaeology\b|\bworld-events\b"
        r"|\bevent-resonance\b|\breading-orders\b|\bspoiler-audit\b|\bvisual-metadata\b"
        r"|\bwing-audit\b|\bwhats-new\b|\bopen ?questions?\b|\bforStages\b"
        # when the work happened, or that more of it is owed
        r"|\bpipeline\b|\bhandoff\b|\b(?:first|second|another|dedicated) pass\b"
        r"|\bthis (?:pass|run)\b|\bnever ran\b|\bnot yet (?:a )?(?:finished|complete)\b"
        r"|\bhas since been\b|\bwas (?:first|originally) (?:built|written|drafted)\b"
        r"|\bstill (?:open|needs|remains)\b|\bfor (?:a )?(?:future|later) pass\b"
        r"|search budget|\bstage \d\b|\.claude|skills/|(?-i:\bTODO\b)|\bre-?run\b"
        # self-congratulation about method rather than a statement about the data
        r"|\brather than (?:papered over|guessed|invented|coined)\b"
        r"|\bflagged rather than\b|\bleft (?:to|for) the\b",
        re.IGNORECASE,
    )
    # A translation overlay narrates in its own language, not English - a pt-PT
    # comment reading "sem acesso a pesquisa na web nesta sessão" ("no web
    # search access this session") is the same leak as its English equivalent,
    # and PROCESS_COMMENT above cannot see it. Confirmed live: this exact
    # phrase sat in content/i18n/pt-PT/franchises/james-patterson/events.yaml
    # and validate ran green on it (orrery-content#1048). One arm per overlay
    # locale that exists; add the next one here when a second locale ships
    # rather than inventing a generic multi-language matcher nobody can read.
    PROCESS_COMMENT_PT = re.compile(
        r"\bcurador(?:a)?\b|\bauditor(?:a)?\b|agente de (?:pesquisa|curadoria)"
        r"|est[aá]gio de curadoria|\beste (?:est[aá]gio|agente)\b"
        r"|\bevent-resonance\b|\breading-orders\b|\bspoiler-audit\b|\bvisual-metadata\b"
        r"|\bwing-audit\b|\bwhats-new\b|\bquest(?:[oõ]es?) em aberto\b"
        r"|\bpipeline\b|\bhandoff\b|\b(?:primeira|segunda|outra|pr[oó]pria) passagem\b"
        r"|\besta (?:passagem|execu[cç][aã]o|sess[aã]o)\b|\bnunca (?:correu|executou)\b"
        r"|\bainda n[aã]o (?:finalizad[oa]|completo)\b"
        r"|\bdesde ent[aã]o (?:foi|ficou)\b"
        r"|\bfoi (?:inicialmente|originalmente) (?:constru[ií]d[oa]|escrit[oa]|redigid[oa])\b"
        r"|\bainda (?:em aberto|precisa|permanece)\b|\bpara uma (?:futura|posterior) passagem\b"
        r"|or[cç]amento de pesquisa|sem acesso a pesquisa|\best[aá]gio \d\b|\.claude|skills/"
        r"|(?-i:\bTODO\b)|\b(?:executar|correr) novamente\b"
        r"|\bem vez de (?:branquead[oa]|adivinhad[oa]|inventad[oa]|forjad[oa])\b"
        r"|\bassinalad[oa] em vez de\b|\bdeixad[oa] (?:para|ao) cargo d[oa]\b",
        re.IGNORECASE,
    )
    # Comments are not the only place this leaks: `note:` is curator-only prose
    # and collects the same "a curator should decide" addressing. Reader-facing
    # prose is NOT scanned - a Cosmere synopsis legitimately describes librarians
    # "whose curators collect souls as readily as books", and a scan that cannot
    # tell that from coordination would train everyone to ignore it.
    #
    # A banned phrase is matched across a whole wrapped comment block (or a
    # whole `note:` scalar), not line by line: a phrase that wraps ("left for a
    # future" / "pass to finish") is as much a leak as one that fits, and two
    # live instances on the Garrett wing slipped past a line-by-line scan and
    # were found by a manual read (orrery-content#1140). A block ends at a blank
    # line, a key, or any line that is not a comment, so unrelated comments
    # never join into a phrase neither of them wrote.
    def scan_block(block, is_pt, path):
        if not block:
            return
        text = " ".join(t for _, t in block)
        starts, pos = [], 0
        for _, t in block:
            starts.append(pos)
            pos += len(t) + 1
        hits = {}  # first hit per starting line, English before pt-PT
        patterns = [PROCESS_COMMENT] + ([PROCESS_COMMENT_PT] if is_pt else [])
        for pat in patterns:
            for m in pat.finditer(text):
                n = block[bisect.bisect_right(starts, m.start()) - 1][0]
                hits.setdefault(n, m.group(0))
        for n, phrase in sorted(hits.items()):
            warn(
                rel(path),
                f"line {n}: comment reads as pipeline narration "
                f"('{phrase}') - content comments carry data "
                f"decisions and sources only (docs/CURATION.md)",
            )

    for path in glob.glob(os.path.join(ROOT, "content", "**", "*.yaml"), recursive=True):
        is_pt = os.sep.join(["content", "i18n", "pt-PT"]) in path
        try:
            with open(path, encoding="utf-8") as f:
                lines = f.read().split("\n")
        except OSError:
            continue
        # A `note:` scalar runs for as long as its lines are indented deeper
        # than the key; the first line at or above the key's column ends it.
        # Tracking the column, not the look of a line, is what keeps prose such
        # as "Status: left for a future" inside the note, and a comment sitting
        # under it out of it.
        note_col, block = None, []
        for n, line in enumerate(lines, 1):
            stripped = line.strip()
            indent = len(line) - len(line.lstrip())
            if stripped and note_col is not None and indent <= note_col:
                scan_block(block, is_pt, path)
                block, note_col = [], None
            if note_col is None and re.match(r"^-?\s*\w+:", stripped):
                scan_block(block, is_pt, path)
                block = []
                m = re.match(r"^(\s*-?\s*)note:", line)
                if m:
                    note_col = len(m.group(1))
            if stripped and note_col is not None:
                block.append((n, stripped))
            elif stripped.startswith("#"):
                block.append((n, stripped.lstrip("#").strip()))
            else:
                scan_block(block, is_pt, path)
                block = []
        scan_block(block, is_pt, path)

    # An exemption that has stopped being needed is an error. Without this the
    # allowlist is a place debt goes to be forgotten: the asset gets
    # regenerated, the entry stays, and the next asset with the same filename
    # is silently exempt from a check nobody remembers waiving.
    for value, why in sorted(KNOWN_BAD_ASSETS.items()):
        if not os.path.exists(os.path.join(ROOT, value)):
            err("scripts/validate.py", f"KNOWN_BAD_ASSETS lists '{value}' ({why}) "
                f"but that file is gone - delete the entry")
        elif value not in _ALLOWED_SEEN_FAILING:
            err("scripts/validate.py", f"KNOWN_BAD_ASSETS exempts '{value}' ({why}) "
                f"but it now PASSES the §5c checks - delete the entry so the "
                f"asset is held to them like every other")

    if WARNINGS:
        # Checking is always catalogue-wide: a broken reference crosses wings,
        # so scoping the CHECK would hide real breakage. Only the REPORT
        # narrows. A stage building one wing was reading ~78 warnings belonging
        # to eight other wings, which buries its own and invites it to "fix" a
        # wing nobody asked it to touch.
        shown, hidden = WARNINGS, 0
        if SCOPE:
            # A plain substring match against the wing's own slug misses every
            # warning on an author file: authors/<id>.yaml is named after the
            # person, never the wing, so a warning there can never contain the
            # slug. Confirmed live on lars-kepler - a real CURATION §2 warning
            # sat on the wing's own author file for the whole build while
            # every --slug run reported it as "another wing's". Resolve the
            # wing's actual authorIds from its franchise.yaml and match those
            # filenames too, not just the slug.
            scope_terms = [SCOPE]
            fr = load(os.path.join(ROOT, "content", "franchises", SCOPE, "franchise.yaml")) or {}
            for aid in fr.get("authorIds", []):
                scope_terms.append(f"authors/{aid}.yaml")
            shown = [w for w in WARNINGS if any(t in w for t in scope_terms)]
            hidden = len(WARNINGS) - len(shown)
        if shown:
            print(f"{len(shown)} warning(s) - not blocking, but a curator should look:\n")
            for w in shown:
                print("  ~", w)
            print()
            # An unscoped run prints the whole catalogue's standing debt, and at
            # that length nobody reads it line by line: eight warnings saying a
            # theme names a display face the app does not implement sat in this
            # list, printed correctly on every run, and were acted on by no one.
            # A rollup adds no information - it makes the shape of the list
            # survivable, so a recurring class is visible as a class.
            if not SCOPE and len(shown) > 20:
                kinds = {}
                for w in shown:
                    msg = w.split(": ", 1)[-1]
                    # The variable part of a warning is the value it is
                    # complaining about, and that is exactly what must be
                    # dropped for two instances of one class to land in the
                    # same bucket: quoted values, line numbers, and digits.
                    msg = re.sub(r"'[^']*'", "X", msg)
                    msg = re.sub(r"^line \d+:\s*", "", msg)
                    msg = re.sub(r"\d+", "N", msg)
                    key = " ".join(msg.split()[:5]).rstrip(" -,")
                    kinds[key] = kinds.get(key, 0) + 1
                repeated = [(k, n) for k, n in kinds.items() if n > 1]
                if repeated:
                    print("by kind (most common first):")
                    for k, n in sorted(repeated, key=lambda kv: -kv[1])[:8]:
                        print(f"  {n:>3}x {k}...")
                    print()
        if hidden:
            print(f"({hidden} warning(s) on other wings hidden by --slug {SCOPE}; "
                  f"run without it to see the whole catalogue)\n")

    if ERRORS:
        print(f"FAILED - {len(ERRORS)} error(s):\n")
        for e in ERRORS:
            print("  -", e)
        sys.exit(1)
    print(f"OK - {len(work_ids)} works, {len(author_ids)} authors, {len(achievement_ids)} achievements, all references resolve.")


if __name__ == "__main__":
    # --slug <wing> reports only that wing's warnings. Errors and the catalogue
    # summary are always global, because correctness is not per-wing.
    if "--slug" in sys.argv:
        i = sys.argv.index("--slug")
        SCOPE = sys.argv[i + 1] if i + 1 < len(sys.argv) else None
        del sys.argv[i:i + 2]
    # --explain prints the measured alpha and edge numbers behind the §5c
    # checks. A check that can only say "ok" teaches nobody anything and cannot
    # be argued with when it is wrong.
    if "--explain" in sys.argv:
        EXPLAIN = True
        sys.argv.remove("--explain")
    main()
