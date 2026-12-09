import tomllib
import unittest

import tests
from gongyu import roles


class RoleTests(unittest.TestCase):
    def test_parse_tech_lead_source_valid_scalars_and_crlf(self) -> None:
        cases = [
            ("---\r\nname: tech-lead\r\ndescription: Plain description here.\r\n---\r\n\r\n# Body\r\n",
             ("tech-lead", "Plain description here.", "# Body\n")),
            ('---\nname: "tech-lead"\ndescription: "Quoted: value # ok"\n---\n# Body\n',
             ('"tech-lead"', '"Quoted: value # ok"', "# Body\n")),
            ('---\nname: "tech-lead"\ndescription: "Literal \\\\uD83D escape"\n---\n# Body\n',
             ('"tech-lead"', '"Literal \\\\uD83D escape"', "# Body\n")),
            ("---\nname: 'tech-lead'\ndescription: 'Owner''s Tech Lead'\n---\n# Body\n",
             ("'tech-lead'", "'Owner''s Tech Lead'", "# Body\n")),
        ]
        for raw, expected in cases:
            self.assertEqual(roles.parse_tech_lead_source(raw), expected)

    def test_parse_tech_lead_source_rejects_unsupported_frontmatter(self) -> None:
        bad_cases = [
            b"\xef\xbb\xbf---\nname: tech-lead\ndescription: ok\n---\n# Body\n",
            b"name: tech-lead\n---\n# Body\n",
            b"---\nname: tech-lead\ndescription: ok\n# Body\n",
            b"---\nname: tech-lead\n---\n# Body\n",
            b"---\nname: tech-lead\ndescription: ok\nextra: bad\n---\n# Body\n",
            b"---\nname: tech-lead\nname: tech-lead\ndescription: ok\n---\n# Body\n",
            b"---\nname:tech-lead\ndescription: ok\n---\n# Body\n",
            b"---\nname: true\ndescription: ok\n---\n# Body\n",
            b"---\nname: 2026-12-08\ndescription: ok\n---\n# Body\n",
            b"---\nname: tech-lead\ndescription: 1:30\n---\n# Body\n",
            b"---\nname: tech-lead\ndescription: foo: bar\n---\n# Body\n",
            b"---\nname: tech-lead\ndescription: foo # comment\n---\n# Body\n",
            b'---\nname: tech-lead\ndescription: "\\uD800"\n---\n# Body\n',
            b'---\nname: tech-lead\ndescription: "\\uD83D\\uDE00"\n---\n# Body\n',
            b"---\nname: tech-lead\ndescription: ''\n---\n# Body\n",
            b"---\nname: tech-lead\ndescription: ok\x07\n---\n# Body\n",
        ]
        for idx, raw in enumerate(bad_cases):
            with self.assertRaises(ValueError, msg=f"case {idx} should fail"):
                roles.parse_tech_lead_source(raw.decode())

    def test_renderers_and_codex_toml_roundtrip(self) -> None:
        body = '# Title\nTriple quotes """ and backslash \\ and tab\tand control\x01\r\n'
        claude = roles.render_claude("tech-lead", "Desc", body)
        self.assertNotIn("\ntools:", claude)
        self.assertIn(roles.MARKER, claude)

        agy = roles.render_agy("tech-lead", "Desc", body)
        self.assertIn("mainAgent: true\nsubagent: false\ntools:\n", agy)
        for tool in roles.AGY_TOOLS:
            self.assertIn(f"  - {tool}\n", agy)
        for excluded in ("define_subagent", "invoke_subagent", "manage_subagents", "send_message", "run_workflow", "swarm"):
            self.assertNotIn(excluded, agy)

        copilot = roles.render_copilot("tech-lead", "Desc", body)
        self.assertIn("disable-model-invocation: true\n", copilot)
        self.assertNotIn("\ntools:", copilot)

        codex = roles.render_codex(body)
        parsed = tomllib.loads(codex)
        self.assertEqual(parsed, {"developer_instructions": body})
