"""The published command list (docs/commands/catalog.json and catalog.md) matches the code (architecture audit F6,
17 Nov 2026: the file listed 136 commands while the code had about 204).

When this test fails, write the list again:
    .\\.venv\\Scripts\\python.exe -c "import command_catalog; command_catalog.write_catalog('docs/commands')"
"""

import json
import unittest
from pathlib import Path

import command_catalog

DOCS = Path(__file__).resolve().parent.parent / "docs" / "commands"
FIX = "Write it again: python -c \"import command_catalog; command_catalog.write_catalog('docs/commands')\""


class CommandDocsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.published = json.loads((DOCS / "catalog.json").read_text(encoding="utf-8"))
        cls.current = json.loads(json.dumps(command_catalog.full_catalog()))  # As the file holds it (no tuples).
        # Only Cutroom's own commands: an extension a test loaded earlier in this process may add more.
        own = {entry["id"] for entry in command_catalog.ENTRIES}
        cls.current_commands = [command for command in cls.current["commands"] if command["id"] in own]

    def test_every_command_is_listed_as_the_code_describes_it(self):
        published = {command["id"]: command for command in self.published["commands"]}
        current = {command["id"]: command for command in self.current_commands}
        self.assertEqual(sorted(set(current) - set(published)), [], f"commands missing from the docs. {FIX}")
        self.assertEqual(sorted(set(published) - set(current)), [], f"the docs list removed commands. {FIX}")
        changed = sorted(ident for ident in current if current[ident] != published[ident])
        self.assertEqual(changed, [], f"these commands changed since the docs were written. {FIX}")

    def test_every_menu_command_is_listed(self):
        self.assertEqual(self.published["ui_commands"], self.current["ui_commands"], FIX)

    def test_the_markdown_page_matches_the_json(self):
        self.assertEqual((DOCS / "catalog.md").read_text(encoding="utf-8"),
                         command_catalog.catalog_markdown(self.published), FIX)


if __name__ == "__main__":
    unittest.main()
