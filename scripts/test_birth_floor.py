#!/usr/bin/env python3
"""Regression tests for validate.py's birth-floor check (CURATION §6).

orrery-content#1140: the check guarded itself with `if life and born and ...`,
so an author whose birth year cannot honestly be sourced (`born: null`, as on
the Luís de Camões wing: 1524 or 1525, two competing Wikidata statements) got
the check switched off in silence - the validator never saw that the timeline
opens on a 1549 lifeEvent with no birth anchor. The check cannot run without a
date, so what must not happen is for that to be invisible.

Each case runs the real validate.py, copied beside a throwaway content tree
(ROOT is derived from the script's location), and reads its warnings.
"""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
EVENT = """\
lifeEvents:
  - id: a-first
    date: {date}
    title: T
    impact: low
"""


def warnings_for(author_yaml):
    """Run validate.py on a one-author tree: (exit code, [warning lines])."""
    with tempfile.TemporaryDirectory() as root:
        os.makedirs(os.path.join(root, "scripts"))
        shutil.copy(os.path.join(HERE, "validate.py"), os.path.join(root, "scripts"))
        for d in ("authors", "franchises", "events"):
            os.makedirs(os.path.join(root, "content", d))
        with open(os.path.join(root, "content", "authors", "a.yaml"), "w", encoding="utf-8") as f:
            f.write(author_yaml)
        run = subprocess.run(
            [sys.executable, os.path.join(root, "scripts", "validate.py")],
            capture_output=True, text=True, encoding="utf-8",
        )
        return run.returncode, [line.strip() for line in run.stdout.splitlines() if line.strip().startswith("~")]


def about_a(lines):
    return [line for line in lines if "a.yaml" in line and "birth" in line.lower()]


class BirthFloor(unittest.TestCase):
    def test_null_born_with_life_events_is_flagged_not_silent(self):
        code, lines = warnings_for("id: a\nname: A\nborn: null\n" + EVENT.format(date=1549))
        hits = about_a(lines)
        self.assertEqual(len(hits), 1, lines)
        self.assertIn("a: ", hits[0])
        self.assertIn("born is null", hits[0])
        self.assertIn("cannot run", hits[0])
        # A warning, not an error: the date may genuinely be unsourceable.
        self.assertEqual(code, 0)

    def test_missing_born_key_is_flagged_too(self):
        _, lines = warnings_for("id: a\nname: A\n" + EVENT.format(date=1549))
        self.assertEqual(len(about_a(lines)), 1, lines)

    def test_null_born_without_life_events_stays_quiet(self):
        # A co-author or contributor, not an unfinished wing.
        _, lines = warnings_for("id: a\nname: A\nborn: null\n")
        self.assertEqual(about_a(lines), [], lines)

    def test_known_born_with_a_birth_event_stays_quiet(self):
        _, lines = warnings_for("id: a\nname: A\nborn: 1549\n" + EVENT.format(date=1549))
        self.assertEqual(about_a(lines), [], lines)

    def test_known_born_without_a_birth_event_keeps_its_own_warning(self):
        _, lines = warnings_for("id: a\nname: A\nborn: 1500\n" + EVENT.format(date=1549))
        hits = about_a(lines)
        self.assertEqual(len(hits), 1, lines)
        self.assertIn("no lifeEvent dated to born (1500)", hits[0])


if __name__ == "__main__":
    unittest.main()
