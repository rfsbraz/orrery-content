#!/usr/bin/env python3
"""Keep the theme documentation in step with the theme system that is live.

orrery-content#1140: docs/SCHEMA.md had drifted from the app in three places,
found while writing Garrett's theme.yaml:

- `preset` was documented as a live theme.yaml field. It was removed from the
  app's `Theme` type in rfsbraz/orrery#183 and has no reader.
- `themePreset` was documented as a live franchise.yaml field. It is still
  typed, but nothing in the app reads it.
- the `displayFace` and `signature` lists named 3 and 4 values; the app
  implements 4 and 5.

`validate.py`'s DISPLAY_FACES and SIGNATURES already mirror the app (see the
comment above them), so they are what the prose is held to. The same schema
example is repeated in franchise-research/SKILL.md, which is what an agent
copies from, so it is held to the same facts.
"""
import os
import re
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)

import validate  # noqa: E402

SCHEMA = os.path.join(ROOT, "docs", "SCHEMA.md")
SKILL = os.path.join(ROOT, ".claude", "skills", "franchise-research", "SKILL.md")


def read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def bullet_values(text, field):
    """Backticked values in the SCHEMA.md bullet for `field` (theme.yaml section)."""
    m = re.search(rf"^- `{field}`:(.*?)(?=^- `|^\n|^###|\Z)", text, re.S | re.M)
    assert m, f"no `{field}` bullet in docs/SCHEMA.md"
    return set(re.findall(r"`([^`]+)`", m.group(1)))


def example_values(text, field):
    """Values listed in the trailing comment of the `field:` line of an example."""
    m = re.search(rf"^{field}: \S+\s+# (.*)$", text, re.M)
    assert m, f"no `{field}:` example line with a comment"
    return {v.strip() for v in m.group(1).split(" - ")[0].split("|") if v.strip()}


class ThemeDocs(unittest.TestCase):
    def test_schema_does_not_document_preset_as_a_live_field(self):
        live = re.findall(r"^(preset|themePreset):", read(SCHEMA), re.M)
        self.assertEqual(live, [], "SCHEMA.md still shows a theme preset key as live")

    def test_skill_example_does_not_document_preset_as_a_live_field(self):
        live = re.findall(r"^(preset|themePreset):", read(SKILL), re.M)
        self.assertEqual(live, [], "franchise-research SKILL.md still shows a theme preset key")

    def test_schema_display_faces_match_the_implemented_set(self):
        self.assertEqual(bullet_values(read(SCHEMA), "displayFace"), validate.DISPLAY_FACES)

    def test_schema_signatures_match_the_implemented_set(self):
        # Only the value names are backticked in the bullet; the glosses are not.
        self.assertEqual(bullet_values(read(SCHEMA), "signature"), validate.SIGNATURES)

    def test_skill_example_comments_match_the_implemented_sets(self):
        text = read(SKILL)
        self.assertEqual(example_values(text, "displayFace"), validate.DISPLAY_FACES)
        self.assertEqual(example_values(text, "signature"), validate.SIGNATURES)


if __name__ == "__main__":
    unittest.main()
