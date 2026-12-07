#!/usr/bin/env python3
"""Regression tests for scripts/i18n_coverage.py.

orrery-content#1140: `components/about-the-author.tsx` renders
`author.pseudonyms[].note`, and a pt-PT overlay's own `pseudonyms` array is the
only translation path for it (the app merges it by `name`). The coverage walk
never looked at the field, so an author file reported "complete" while every
pseudonym note still shipped in English; 35 of the 36 author files that carry
pseudonyms had no translated overlay for them.

These run the real `main()` against a throwaway content tree, and fail on the
unfixed script.
"""
import contextlib
import io
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import i18n_coverage  # noqa: E402

BASE = """\
id: stephen-king
name: Stephen King
bio: >
  A short bio.
pseudonyms:
  - name: Richard Bachman
    note: Used 1977-1985; retired when identified.
  - name: John Swithen
    note: A second, little-used byline.
"""

BIO_ONLY = """\
- id: stephen-king
  bio: >
    Uma biografia curta.
"""

WITH_ONE_NOTE = BIO_ONLY + """\
  pseudonyms:
    - name: Richard Bachman
      note: Usado entre 1977 e 1985.
"""

WITH_BOTH_NOTES = WITH_ONE_NOTE + """\
    - name: John Swithen
      note: Uma segunda assinatura pouco usada.
"""

# A translator may reorder the list; the app merges by `name`, not position.
WITH_BOTH_REORDERED = BIO_ONLY + """\
  pseudonyms:
    - name: John Swithen
      note: Uma segunda assinatura pouco usada.
    - name: Richard Bachman
      note: Usado entre 1977 e 1985.
"""


def report(overlay):
    """The real report for a one-author tree with the given pt-PT overlay."""
    with tempfile.TemporaryDirectory() as root:
        authors = os.path.join(root, "content", "authors")
        os.makedirs(authors)
        with open(os.path.join(authors, "stephen-king.yaml"), "w", encoding="utf-8") as f:
            f.write(BASE)
        ov = os.path.join(root, "content", "i18n", "pt-PT", "authors")
        os.makedirs(ov)
        with open(os.path.join(ov, "stephen-king.yaml"), "w", encoding="utf-8") as f:
            f.write(overlay)
        old_root, old_argv = i18n_coverage.ROOT, sys.argv
        i18n_coverage.ROOT, sys.argv = root, ["i18n_coverage.py", "--json"]
        out = io.StringIO()
        try:
            with contextlib.redirect_stdout(out):
                i18n_coverage.main()
        finally:
            i18n_coverage.ROOT, sys.argv = old_root, old_argv
        return out.getvalue()


class PseudonymNotes(unittest.TestCase):
    def test_each_pseudonym_note_is_a_slot(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "stephen-king.yaml")
            with open(p, "w", encoding="utf-8") as f:
                f.write(BASE)
            got = i18n_coverage.slots(p, ["bio"])
        self.assertIn(("stephen-king/pseudonyms/Richard Bachman", "note"), got)
        self.assertIn(("stephen-king/pseudonyms/John Swithen", "note"), got)

    def test_bio_only_overlay_is_partial_and_names_the_field(self):
        out = report(BIO_ONLY)
        self.assertIn('"pt-PT/authors/stephen-king.yaml": "partial"', out)
        self.assertIn("authors/stephen-king.yaml 1/3 (missing: note)", out)

    def test_one_of_two_notes_is_still_partial(self):
        out = report(WITH_ONE_NOTE)
        self.assertIn('"pt-PT/authors/stephen-king.yaml": "partial"', out)
        self.assertIn("authors/stephen-king.yaml 2/3", out)

    def test_every_note_translated_is_complete(self):
        out = report(WITH_BOTH_NOTES)
        self.assertIn('"pt-PT/authors/stephen-king.yaml": "complete"', out)

    def test_matched_by_name_not_position(self):
        out = report(WITH_BOTH_REORDERED)
        self.assertIn('"pt-PT/authors/stephen-king.yaml": "complete"', out)

    def test_author_without_pseudonyms_is_unchanged(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "a.yaml")
            with open(p, "w", encoding="utf-8") as f:
                f.write("id: a\nbio: Hi\n")
            self.assertEqual(i18n_coverage.slots(p, ["bio"]), {("a", "bio")})


if __name__ == "__main__":
    unittest.main()
