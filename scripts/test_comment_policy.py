#!/usr/bin/env python3
"""Regression tests for validate.py's comment-policy scanner (CURATION §2).

orrery-content#1140: the scanner matched each line on its own, so a banned
phrase that wraps across two lines of a YAML comment ("...left for a future" /
"pass to finish") was invisible to it. Two live instances on the Garrett wing
were caught only by a manual read.

Each case runs the real validate.py, copied beside a throwaway content tree
(ROOT is derived from the script's location), and reads what a curator would
read: the warnings it prints.
"""
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
HIT = re.compile(r"(\S+\.yaml): line (\d+): comment reads as pipeline narration \('([^']*)'\)")


def narration_hits(files):
    """{relative path: content} -> [(path, line, matched phrase)] from validate.py."""
    with tempfile.TemporaryDirectory() as root:
        os.makedirs(os.path.join(root, "scripts"))
        shutil.copy(os.path.join(HERE, "validate.py"), os.path.join(root, "scripts"))
        for d in ("authors", "franchises", "events"):
            os.makedirs(os.path.join(root, "content", d), exist_ok=True)
        for rel, text in files.items():
            path = os.path.join(root, "content", rel)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as f:
                f.write(text)
        run = subprocess.run(
            [sys.executable, os.path.join(root, "scripts", "validate.py")],
            capture_output=True, text=True, encoding="utf-8",
        )
        return [(p, int(n), m) for p, n, m in HIT.findall(run.stdout)]


def author(body):
    return {"authors/a.yaml": "id: a\nname: A\n" + body}


class WrappedComments(unittest.TestCase):
    def test_single_line_phrase_is_still_flagged(self):
        hits = narration_hits(author("# Left for a future pass to finish.\nbio: x\n"))
        self.assertEqual([(h[1], h[2]) for h in hits], [(3, "for a future pass")])

    def test_phrase_wrapped_across_two_comment_lines_is_flagged(self):
        hits = narration_hits(author(
            "# The birth year is disputed; this is left for a future\n"
            "# pass to settle.\n"
            "bio: x\n"
        ))
        self.assertEqual([(h[1], h[2]) for h in hits], [(3, "for a future pass")])

    def test_phrase_wrapped_across_three_comment_lines_is_flagged(self):
        hits = narration_hits(author(
            "# a curator\n"
            "# who ran the second\n"
            "# pass\n"
            "bio: x\n"
        ))
        self.assertEqual(
            sorted((h[1], h[2]) for h in hits),
            [(3, "curator"), (4, "second pass")],
        )

    def test_wrapped_phrase_in_an_indented_comment_block(self):
        hits = narration_hits(author(
            "lifeEvents:\n"
            "  - id: e\n"
            "    # Sourced from the 1550 register; flagged rather\n"
            "    # than guessed.\n"
            "    title: T\n"
        ))
        self.assertEqual([(h[1], h[2]) for h in hits], [(5, "flagged rather than")])

    def test_phrase_wrapped_inside_a_note_scalar_is_flagged(self):
        hits = narration_hits(author(
            "note: >\n"
            "  The date is contested and this is left for a future\n"
            "  pass to settle.\n"
            "bio: x\n"
        ))
        self.assertEqual([(h[1], h[2]) for h in hits], [(4, "for a future pass")])

    def test_pt_pt_overlay_wrapped_phrase_is_flagged(self):
        hits = narration_hits({
            "i18n/pt-PT/authors/a.yaml":
            "- id: a\n"
            "  # Fica para uma futura\n"
            "  # passagem de revisão.\n"
            "  bio: x\n"
        })
        self.assertEqual([(h[1], h[2]) for h in hits], [(2, "para uma futura passagem")])

    def test_comments_separated_by_data_are_not_joined(self):
        hits = narration_hits(author(
            "# nothing here is left for a future\n"
            "bio: x\n"
            "# pass the salt\n"
            "aka: [B]\n"
        ))
        self.assertEqual(hits, [])

    def test_a_blank_line_ends_the_block(self):
        hits = narration_hits(author(
            "# nothing here is left for a future\n"
            "\n"
            "# pass the salt\n"
            "bio: x\n"
        ))
        self.assertEqual(hits, [])

    def test_key_like_prose_inside_a_note_does_not_end_the_note(self):
        # Copilot review on #1229: "Status:" looks like a key once indentation
        # is stripped, which used to close the note before the phrase was read.
        hits = narration_hits(author(
            "note: >\n"
            "  Status: left for a future\n"
            "  pass to finish.\n"
            "bio: x\n"
        ))
        self.assertEqual([(h[1], h[2]) for h in hits], [(4, "for a future pass")])

    def test_a_comment_after_a_note_is_not_joined_to_it(self):
        # Copilot review on #1229: the note's last line and the comment under
        # it are two passages; neither contains the phrase.
        hits = narration_hits(author(
            "note: The manuscript is titled For a Future\n"
            "# Pass is the surname used in the registry.\n"
            "bio: x\n"
        ))
        self.assertEqual(hits, [])

    def test_a_comment_after_an_indented_note_scalar_is_not_joined_to_it(self):
        hits = narration_hits(author(
            "lifeEvents:\n"
            "  - id: e\n"
            "    note: >\n"
            "      Held out under the two-source bar, see For a Future\n"
            "    # Pass is the surname used in the registry.\n"
            "    title: T\n"
        ))
        self.assertEqual(hits, [])

    def test_the_next_list_item_ends_a_note(self):
        hits = narration_hits(author(
            "lifeEvents:\n"
            "  - note: >\n"
            "      For a Future\n"
            "  - id: e\n"
            "    title: Pass the salt\n"
        ))
        self.assertEqual(hits, [])

    def test_reader_facing_prose_is_not_scanned(self):
        hits = narration_hits(author(
            "bio: >\n"
            "  The librarians' curator left it for a future\n"
            "  pass of the tide.\n"
        ))
        self.assertEqual(hits, [])


if __name__ == "__main__":
    unittest.main()
