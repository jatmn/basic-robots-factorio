#!/usr/bin/env python3
"""Exercise release preparation through its CLI and the real ZIP tools."""
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest
from unittest.mock import patch
import zipfile

from release_metadata import LAYOUT, SEPARATOR, finalize, require_stable_dates
from test_package import PackageSourceTests


class ReleaseTests(unittest.TestCase):
    git = PackageSourceTests.git

    def setUp(self):
        PackageSourceTests.setUp(self)
        for name in ('prepare_release.py', 'require_unchanged_draft.sh',
                     'release_metadata.py', 'changelog.py', 'release-metadata.json'):
            shutil.copy(Path(__file__).with_name(name), self.root / 'tools')
        info = json.loads((self.root / 'info.json').read_text())
        info.update(version='1.3.1', factorio_version='2.1', dependencies=['base >= 2.1.21', '(?) Krastorio2 >= 1.0.0'])
        (self.root / 'info.json').write_text(json.dumps(info))
        (self.root / '.github').mkdir()
        (self.root / '.github/.release-please-manifest.json').write_text('{".": "1.3.1"}\n')
        (self.root / '.github/version.txt').write_text('1.3.1\n')
        self.notes = 'Version: 1.3.1\nDate: 30. 10. 2026\n  Fixes:\n    - Restored graphics.\n'
        self.changelog = '-' * 99 + '\n' + self.notes + '-' * 99 + '\nVersion: 1.3.0\n  Changes:\n    - Old history.\n'
        (self.root / 'changelog.txt').write_text(self.changelog)
        self.git('add', '.')

    def prepare(self, tag='v1.3.1'):
        return subprocess.run([
            sys.executable, str(self.root / 'tools/prepare_release.py'),
            '--tag', tag, '--output', str(self.output),
        ], cwd=self.root, capture_output=True, text=True)

    def test_installable_zip_and_only_current_authored_notes(self):
        result = self.prepare()
        self.assertEqual(result.returncode, 0, result.stderr)
        with zipfile.ZipFile(self.output / 'basic-robots-f2_1.3.1.zip') as archive:
            self.assertEqual(json.loads(archive.read('basic-robots-f2_1.3.1/info.json'))['version'], '1.3.1')
            self.assertEqual(archive.read('basic-robots-f2_1.3.1/changelog.txt').decode(), self.changelog)
            self.assertFalse(any('/.github/' in name or '/tools/' in name for name in archive.namelist()))
        notes = (self.output / 'release-notes.md').read_text()
        self.assertIn(self.notes, notes)
        self.assertNotIn('Old history', notes)
        before = (self.output / 'basic-robots-f2_1.3.1.zip').read_bytes()
        self.assertEqual(self.prepare().returncode, 0)
        self.assertEqual((self.output / 'basic-robots-f2_1.3.1.zip').read_bytes(), before)

    def test_version_disagreement_and_invalid_versions_stop_before_build(self):
        for tag in ('v1.3.2', 'v1.3.1-rc.1', 'v1.3.65536', '../bad', 'v0.0.0'):
            with self.subTest(tag=tag):
                self.assertNotEqual(self.prepare(tag).returncode, 0)
                self.assertEqual(list(self.output.iterdir()), [])
        for path, content in (
            ('.github/.release-please-manifest.json', '{}'),
            ('.github/version.txt', '1.3.0'),
            ('changelog.txt', self.changelog.replace('Version: 1.3.1', 'Version: 1.3.2')),
        ):
            with self.subTest(path=path):
                original = (self.root / path).read_text()
                (self.root / path).write_text(content)
                self.assertNotEqual(self.prepare().returncode, 0)
                self.assertEqual(list(self.output.iterdir()), [])
                (self.root / path).write_text(original)

    def test_next_release_uses_new_version_and_its_authored_section(self):
        info = json.loads((self.root / 'info.json').read_text())
        info['version'] = '1.3.2'
        (self.root / 'info.json').write_text(json.dumps(info))
        (self.root / '.github/.release-please-manifest.json').write_text('{".": "1.3.2"}')
        (self.root / '.github/version.txt').write_text('1.3.2')
        (self.root / 'changelog.txt').write_text(
            '-' * 99 + '\nVersion: 1.3.2\n  Fixes:\n    - Next fix.\n' + self.changelog)
        result = self.prepare('v1.3.2')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((self.output / 'basic-robots-f2_1.3.2.zip').exists())
        self.assertEqual(
            (self.output / 'release-notes.md').read_text(),
            '```text\nVersion: 1.3.2\n  Fixes:\n    - Next fix.\n```\n',
        )

    def test_unfinalized_fragments_stop_before_build(self):
        notes = self.root / 'changelog/unreleased'
        notes.mkdir(parents=True)
        (notes / 'fix.txt').write_text('  Bugfixes:\n    - Pending.\n')
        result = self.prepare()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('fragments', result.stderr)
        self.assertEqual(list(self.output.iterdir()), [])

    def test_stable_date_must_match_the_newest_section(self):
        info_path = self.root / 'info.json'
        info = json.loads(info_path.read_text())
        info['date'] = '2026-10-08'
        info_path.write_text(json.dumps(info))
        result = self.prepare()
        self.assertNotEqual(result.returncode, 0, result.stderr)
        self.assertIn('info.json date does not match', result.stderr)
        self.assertEqual(list(self.output.iterdir()), [])
        info['date'] = '2026-12-07'
        info_path.write_text(json.dumps(info))
        (self.root / 'changelog.txt').write_text(
            self.changelog.replace('Date: 30. 10. 2026', 'Date: 2026-12-07'))
        result = self.prepare()
        self.assertEqual(result.returncode, 0, result.stderr)
        with zipfile.ZipFile(self.output / 'basic-robots-f2_1.3.1.zip') as archive:
            self.assertEqual(json.loads(archive.read('basic-robots-f2_1.3.1/info.json'))['date'],
                             '2026-12-07')

    def test_placeholder_notes_stop_before_build(self):
        for entry in ('', '   ', '\t'):
            with self.subTest(entry=entry):
                (self.root / 'changelog.txt').write_text(
                    self.changelog.replace('Restored graphics.', entry))
                result = self.prepare()
                self.assertNotEqual(result.returncode, 0)
                self.assertIn('must contain authored entries', result.stderr)
                self.assertEqual(list(self.output.iterdir()), [])

    def test_malformed_newest_section_boundaries_stop_before_build(self):
        separator = '-' * 99 + '\n'
        history = 'Version: 1.3.0\n  Changes:\n    - Old history.\n'
        for boundary in ('', '-' * 98 + '\n', '-' * 100 + '\n', '-' * 99 + ' \n'):
            for current in (self.notes, 'Version: 1.3.1\n  Fixes:\n'):
                for tail in ('', separator + 'Version: 1.2.0\n  Changes:\n    - Older.\n'):
                    with self.subTest(boundary=boundary, current=current, tail=tail):
                        (self.root / 'changelog.txt').write_text(
                            separator + current + boundary + history + tail)
                        result = self.prepare()
                        self.assertNotEqual(result.returncode, 0)
                        self.assertIn('another Version header', result.stderr)
                        self.assertEqual(list(self.output.iterdir()), [])
        (self.root / 'changelog.txt').write_text(separator + '\n' + self.notes)
        result = self.prepare()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('Newest changelog section must match', result.stderr)
        self.assertEqual(list(self.output.iterdir()), [])

    def test_separator_like_entries_and_final_section_are_preserved(self):
        separator = '-' * 99 + '\n'
        notes = self.notes + '    - A divider: ' + separator + '    - Keep this entry too.\n'
        for history in ('', separator + 'Version: 1.3.0\n  Changes:\n    - Old history.\n'):
            with self.subTest(history=history):
                changelog = separator + notes + history
                (self.root / 'changelog.txt').write_text(changelog)
                result = self.prepare()
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual((self.output / 'release-notes.md').read_text(),
                                 f'```text\n{notes}```\n')
                with zipfile.ZipFile(self.output / 'basic-robots-f2_1.3.1.zip') as archive:
                    self.assertEqual(archive.read('basic-robots-f2_1.3.1/changelog.txt').decode(),
                                     changelog)

    def test_repository_release_inputs_preserve_release_contract(self):
        root = Path(__file__).resolve().parents[1]
        config = json.loads((root / '.github/release-please-config.json').read_text())
        self.assertIs(config['draft-pull-request'], True)
        self.assertIs(config['draft'], True)
        # Exclude history through the verified previous-version boundary.
        self.assertEqual(config['bootstrap-sha'], '831ec03a1b281eee73332ef575d94c1a714f8347')
        self.assertEqual(set(config['packages']), {'.'})
        package = config['packages']['.']
        self.assertEqual(package['release-type'], 'simple')
        self.assertEqual(package['initial-version'], '0.3.1')
        self.assertIs(package['include-component-in-tag'], False)
        self.assertIs(package['skip-changelog'], True)
        self.assertNotIn('changelog-path', package)
        self.assertEqual(package['version-file'], '.github/version.txt')
        metadata = json.loads((root / 'tools/release-metadata.json').read_text())
        self.assertEqual(metadata, {'manifest': '.github/.release-please-manifest.json'})
        self.assertEqual(LAYOUT['manifest'], metadata['manifest'])
        self.assertEqual(LAYOUT['timezone'], 'America/Los_Angeles')
        self.assertTrue((root / LAYOUT['manifest']).is_file())
        self.assertIn({'type': 'json', 'path': 'info.json', 'jsonpath': '$.version'},
                      package['extra-files'])
        self.assertNotIn('release-as', config)
        self.assertNotIn('release-as', package)
        manifest = json.loads((root / '.github/.release-please-manifest.json').read_text())
        self.assertIsInstance(manifest, dict)
        self.assertIn(set(manifest), (set(), {'.'}))
        version = (root / '.github/version.txt').read_text().strip()
        self.assertEqual(version, json.loads((root / 'info.json').read_text())['version'])
        # Manifest can be empty for bootstrap, or older during abandonment.
        for value in [version, *manifest.values()]:
            self.assertRegex(value, r'^[0-9]+\.[0-9]+\.[0-9]+$')
            self.assertNotEqual(value, '0.0.0')
            self.assertTrue(all(int(part) <= 65535 for part in value.split('.')))
        if manifest:
            self.assertLessEqual(tuple(map(int, manifest['.'].split('.'))),
                                 tuple(map(int, version.split('.'))))

    def test_unpublished_draft_stops_normal_workflow_before_release_please(self):
        workflow = (Path(__file__).resolve().parents[1] /
                    '.github/workflows/release-please.yml').read_text()
        # Execute the actual preflight shell with simulated GitHub API output.
        script = textwrap.dedent(workflow.split('run: |\n', 1)[1].split('\n\n', 1)[0])
        expected_args = [
            'api', 'repos/fixture/fixture/releases', '--paginate', '--jq',
            r'.[] | select(.draft and (.tag_name | test("^v[0-9]+\\.[0-9]+\\.[0-9]+$"))) | .tag_name',
        ]
        cli = self.workspace / 'gh'
        cli.write_text(
            f'#!{sys.executable}\n'
            'import os, sys\n'
            f'if sys.argv[1:] != {expected_args!r}:\n'
            '    sys.exit("Unexpected GitHub API request: " + repr(sys.argv[1:]))\n'
            'sys.stdout.write(os.environ["PENDING_DRAFT"])\n'
            'sys.exit(int(os.environ["API_EXIT"]))\n'
        )
        cli.chmod(0o755)
        for pending, api_exit, expected in (('', 0, 0), ('v1.3.1', 0, 1), ('', 42, 42)):
            with self.subTest(pending=pending, api_exit=api_exit):
                result = subprocess.run(
                    ['bash', '-e', '-o', 'pipefail', '-c', script], capture_output=True, text=True,
                    env={**os.environ, 'PATH': str(self.workspace) + os.pathsep + os.environ['PATH'],
                         'PENDING_DRAFT': pending, 'API_EXIT': str(api_exit),
                         'GH_REPO': 'fixture/fixture'},
                )
                self.assertEqual(result.returncode, expected, result.stderr)
                if pending:
                    self.assertIn('retry_tag: v1.3.1', result.stdout)

    def workflow_step(self, name):
        workflow = (Path(__file__).resolve().parents[1] /
                    '.github/workflows/release-please.yml').read_text()
        return workflow.split('      - name: ' + name + '\n', 1)[1].split('\n      - ', 1)[0]

    def test_build_does_not_inherit_release_token(self):
        workflow = (Path(__file__).resolve().parents[1] /
                    '.github/workflows/release-please.yml').read_text()
        # Workflow/job env applies to every step; build must not receive secrets.
        for scope in (workflow.split('    steps:', 1)[0],
                      self.workflow_step('Build and validate the release')):
            self.assertNotIn('GH_TOKEN:', scope)
            self.assertNotIn('secrets.', scope)
            self.assertNotIn('github.token', scope)
        for name in ('Require unfinished publication to be resumed first',
                     'Locate the unpublished release commit',
                     'Require the unchanged draft before writing to the Mod Portal',
                     'Attach the installable mod and publish'):
            self.assertIn('          GH_TOKEN: ${{ secrets.RELEASE_PLEASE_TOKEN || github.token }}',
                          self.workflow_step(name).split('        run:', 1)[0])
        # The portal upload stays on this job and consumes the ZIP just built
        # from the committed changelog and info.json. Finalize runs later, on
        # the next release branch, and does not rebuild this package.
        portal = self.workflow_step('Publish the same package to the Mod Portal when connected')
        page = self.workflow_step('Bring the Mod Portal page in line with portal/ when connected')
        self.assertIn('FACTORIO_API_KEY: ${{ secrets.FACTORIO_API_KEY }}', portal)
        self.assertIn('python3 tools/publish_mod.py --tag "$TAG"', portal)
        self.assertIn('FACTORIO_API_KEY: ${{ secrets.FACTORIO_API_KEY }}', page)
        self.assertIn('python3 tools/portal_page.py --tag "$TAG"', page)
        build_at = workflow.index('python3 tools/prepare_release.py --tag "$TAG"')
        self.assertLess(build_at, workflow.index('python3 tools/publish_mod.py --tag "$TAG"'))
        self.assertLess(workflow.index('python3 tools/publish_mod.py --tag "$TAG"'),
                        workflow.index('python3 tools/portal_page.py --tag "$TAG"'))
        self.assertLess(workflow.index('python3 tools/portal_page.py --tag "$TAG"'),
                        workflow.index('gh release upload'))

    def test_publication_rechecks_remote_state_before_each_write(self):
        script = textwrap.dedent(self.workflow_step(
            'Attach the installable mod and publish').split('        run: |\n', 1)[1])
        sha = 'a' * 40
        draft = {'isDraft': True, 'tagName': 'v1.3.1', 'targetCommitish': sha}
        dist = self.root / 'build/dist'
        dist.mkdir(parents=True)
        for name in ('basic-robots-f2_1.3.1.zip', 'SHA256SUMS', 'release-notes.md'):
            (dist / name).touch()
        calls = self.workspace / 'calls.json'
        cli = self.workspace / 'gh'
        cli.write_text(f'#!{sys.executable}\n' + textwrap.dedent('''\
            import json, os, pathlib, sys
            log = pathlib.Path(os.environ['CALLS'])
            calls = json.loads(log.read_text())
            args = sys.argv[1:]
            if args == ['api', 'repos/fixture/fixture/git/matching-refs/tags/v1.3.1']:
                state = json.loads(os.environ['TAG_REFS'])[calls.count('refs')]
                if isinstance(state, int):
                    sys.exit(state)
                print(json.dumps(state))
                log.write_text(json.dumps(calls + ['refs']))
                sys.exit(0)
            if args == ['api', 'repos/fixture/fixture/commits/refs/tags/v1.3.1', '--jq', '.sha']:
                state = json.loads(os.environ['TAG_COMMITS'])[calls.count('commit')]
                if isinstance(state, int):
                    sys.exit(state)
                print(state)
                log.write_text(json.dumps(calls + ['commit']))
                sys.exit(0)
            expected = {
                'view': ['release', 'view', 'v1.3.1', '--json', 'isDraft,targetCommitish,tagName'],
                'upload': ['release', 'upload', 'v1.3.1', 'build/dist/basic-robots-f2_1.3.1.zip',
                           'build/dist/SHA256SUMS', '--clobber'],
                'edit': ['release', 'edit', 'v1.3.1', '--notes-file',
                         'build/dist/release-notes.md', '--draft=false'],
            }
            if len(args) < 2 or args != expected.get(args[1]):
                sys.exit('Unexpected gh request: ' + repr(args))
            if args[1] == 'view':
                state = json.loads(os.environ['STATES'])[calls.count('view')]
                if isinstance(state, int):
                    sys.exit(state)
                print(json.dumps(state))
            calls.append(args[1])
            log.write_text(json.dumps(calls))
            '''))
        cli.chmod(0o755)
        cases = [([draft, draft], ['view', 'refs', 'upload', 'view', 'refs', 'edit'], 0)]
        for changed in ({**draft, 'isDraft': False}, {**draft, 'targetCommitish': 'b' * 40},
                        {**draft, 'tagName': 'v1.3.2'}, 42):
            cases.append(([changed], [] if changed == 42 else ['view'], 42 if changed == 42 else 1))
            cases.append(([draft, changed], ['view', 'refs', 'upload'] + ([] if changed == 42 else ['view']),
                          42 if changed == 42 else 1))
        # A missing tag is normal for drafts. Prefix matches must not count.
        prefix = [{'ref': 'refs/tags/v1.3.10'}]
        matching = [{'ref': 'refs/tags/v1.3.1', 'object': {'type': 'commit', 'sha': sha}}]
        annotated = [{'ref': 'refs/tags/v1.3.1', 'object': {'type': 'tag', 'sha': 'c' * 40}}]
        tag_cases = [([prefix, prefix], [], ['view', 'refs', 'upload', 'view', 'refs', 'edit'], 0)]
        for refs in (matching, annotated):
            tag_cases.extend([
                ([refs, refs], [sha, sha], ['view', 'refs', 'commit', 'upload', 'view', 'refs', 'commit', 'edit'], 0),
                ([refs], ['b' * 40], ['view', 'refs', 'commit'], 1),
                ([[], refs], ['b' * 40], ['view', 'refs', 'upload', 'view', 'refs', 'commit'], 1),
                ([refs], [42], ['view', 'refs'], 42),
            ])
        tag_cases.extend([([42], [], ['view'], 42), ([[], 42], [], ['view', 'refs', 'upload', 'view'], 42)])
        all_cases = [(states, [[], []], [], calls, code) for states, calls, code in cases]
        all_cases += [([draft, draft], refs, commits, calls, code)
                      for refs, commits, calls, code in tag_cases]
        for states, refs, commits, expected_calls, expected_exit in all_cases:
            with self.subTest(states=states, refs=refs, commits=commits):
                calls.write_text('[]')
                result = subprocess.run(
                    ['bash', '-e', '-o', 'pipefail', '-c', script], cwd=self.root,
                    capture_output=True, text=True,
                    env={**os.environ, 'PATH': str(self.workspace) + os.pathsep + os.environ['PATH'],
                         'TAG': 'v1.3.1', 'RELEASE_SHA': sha, 'RUNNER_TEMP': str(self.workspace),
                         'CALLS': str(calls), 'STATES': json.dumps(states), 'GH_REPO': 'fixture/fixture',
                         'TAG_REFS': json.dumps(refs), 'TAG_COMMITS': json.dumps(commits)},
                )
                self.assertEqual(result.returncode, expected_exit, result.stderr)
                self.assertEqual(json.loads(calls.read_text()), expected_calls)


class ReleaseDateStamp(unittest.TestCase):
    """Refresh dates for the pending release. These fail while a hand-written date is kept."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.history = SEPARATOR + 'Version: 0.1.0\nDate: 2020-01-15\n  Info:\n    - First release.\n'
        self.write_release('0.1.1')
        self.source = self.note_source('  Bugfixes:\n    - Keep delivered cargo.\n')

    def write_release(self, version, info_date=None, indent=2):
        info = {'name': 'basic-robots-f2', 'version': version, 'title': 'Example', 'author': 'tester'}
        if info_date is not None:
            info['date'] = info_date
        (self.root / 'info.json').write_text(json.dumps(info, indent=indent) + '\n')
        github = self.root / '.github'
        github.mkdir(exist_ok=True)
        (github / 'version.txt').write_text(version + '\n')
        manifest = self.root / LAYOUT['manifest']
        manifest.parent.mkdir(parents=True, exist_ok=True)
        manifest.write_text('{ ".": "' + version + '" }\n')
        (self.root / 'changelog.txt').write_text(self.history)

    def note_source(self, fragment):
        source = self.root / 'main-notes'
        notes = source / 'changelog' / 'unreleased'
        notes.mkdir(parents=True, exist_ok=True)
        (source / 'changelog.txt').write_text(self.history)
        (notes / 'fix.txt').write_text(fragment)
        (notes / 'README.md').write_text('not a player note\n')
        return source

    def pending_and_history(self):
        text = (self.root / 'changelog.txt').read_text()
        pending, marker, older = text.partition(SEPARATOR + 'Version: 0.1.0\n')
        self.assertEqual(marker, SEPARATOR + 'Version: 0.1.0\n')
        return pending, older

    def test_later_refresh_overwrites_pending_date_in_changelog_and_info(self):
        finalize(self.root, '2026-11-04', self.source)
        finalize(self.root, '2026-11-20', self.source)
        pending, older = self.pending_and_history()
        self.assertIn('Date: 2026-11-20\n', pending)
        self.assertNotIn('Date: 2026-11-04', pending)
        self.assertIn('    - Keep delivered cargo.\n', pending)
        self.assertEqual(older, 'Date: 2020-01-15\n  Info:\n    - First release.\n')
        info = json.loads((self.root / 'info.json').read_text())
        self.assertEqual(info['date'], '2026-11-20')
        self.assertEqual(info['name'], 'basic-robots-f2')
        self.assertEqual(info['version'], '0.1.1')
        self.assertFalse((self.root / 'changelog/unreleased/fix.txt').exists())

    def test_older_sections_keep_their_dates_when_the_pending_day_changes(self):
        legacy = SEPARATOR + 'Version: 0.1.0\nDate: 30. 10. 2026\n  Info:\n    - First release.\n'
        self.history = legacy
        self.write_release('0.1.1')
        self.source = self.note_source('  Bugfixes:\n    - Keep delivered cargo.\n')
        finalize(self.root, '2026-11-04', self.source)
        before = (self.root / 'changelog.txt').read_text().split(SEPARATOR + 'Version: 0.1.0\n', 1)[1]
        finalize(self.root, '2031-02-03', self.source)
        text = (self.root / 'changelog.txt').read_text()
        pending = text.partition(SEPARATOR + 'Version: 0.1.0\n')[0]
        older = text.split(SEPARATOR + 'Version: 0.1.0\n', 1)[1]
        self.assertEqual(older, before)
        self.assertIn('Date: 2031-02-03\n', pending)
        self.assertNotIn('2031-02-03', older)
        self.assertIn('Date: 30. 10. 2026\n', older)
        self.assertEqual(json.loads((self.root / 'info.json').read_text())['date'], '2031-02-03')

    def test_refresh_keeps_existing_info_json_indentation(self):
        four = json.dumps(
            {'name': 'basic-robots-f2', 'version': '0.1.1', 'title': 'Example', 'author': 'tester'},
            indent=4,
        ) + '\n'
        (self.root / 'info.json').write_text(four)
        finalize(self.root, '2026-11-04', self.source)
        written = (self.root / 'info.json').read_text()
        self.assertIn('\n    "date": "2026-11-04"', written)
        self.assertEqual(written, json.dumps(json.loads(written), indent=4, ensure_ascii=False) + '\n')
        (self.root / 'info.json').write_text(
            '{"name": "basic-robots-f2", "version": "0.1.1", "title": "Example", "author": "tester"}\n')
        (self.root / 'changelog.txt').write_text(self.history)
        finalize(self.root, '2026-11-04', self.source)
        defaulted = (self.root / 'info.json').read_text()
        self.assertTrue(defaulted.startswith('{\n  "name"'))
        self.assertIn('\n  "date": "2026-11-04"', defaulted)
        tabbed = json.dumps(
            {'name': 'basic-robots-f2', 'version': '0.1.1', 'title': 'Example', 'author': 'tester'},
            indent='\t',
        ) + '\n'
        (self.root / 'info.json').write_text(tabbed)
        (self.root / 'changelog.txt').write_text(self.history)
        finalize(self.root, '2026-11-04', self.source)
        tabbed_out = (self.root / 'info.json').read_text()
        self.assertIn('\n\t"date": "2026-11-04"', tabbed_out)
        self.assertEqual(tabbed_out, json.dumps(json.loads(tabbed_out), indent='\t', ensure_ascii=False) + '\n')

    def test_info_json_gains_date_when_the_key_is_missing(self):
        info = json.loads((self.root / 'info.json').read_text())
        self.assertNotIn('date', info)
        finalize(self.root, '2026-11-04', self.source)
        stamped = json.loads((self.root / 'info.json').read_text())
        self.assertEqual(list(stamped), ['name', 'version', 'date', 'title', 'author'])
        self.assertEqual(stamped['date'], '2026-11-04')
        pending, older = self.pending_and_history()
        self.assertIn('Date: 2026-11-04\n', pending)
        self.assertIn('Date: 2020-01-15\n', older)

    def test_injected_clock_stamps_the_configured_pacific_day(self):
        from release_metadata import pacific_today
        winter = datetime(2026, 12, 8, 7, 30, tzinfo=timezone.utc)
        summer = datetime(2026, 7, 4, 6, 30, tzinfo=timezone.utc)
        self.assertEqual(pacific_today(winter), '2026-12-07')
        self.assertEqual(pacific_today(summer), '2026-07-03')
        finalize(self.root, source=self.source, now=winter)
        pending, older = self.pending_and_history()
        self.assertIn('Date: 2026-12-07\n', pending)
        self.assertNotIn('2026-12-08', pending)
        self.assertEqual(older, 'Date: 2020-01-15\n  Info:\n    - First release.\n')
        self.assertEqual(json.loads((self.root / 'info.json').read_text())['date'], '2026-12-07')
        layout = {**LAYOUT, 'timezone': 'Europe/Berlin'}
        finalize(self.root, source=self.source, now=winter, layout=layout)
        pending, older = self.pending_and_history()
        self.assertIn('Date: 2026-12-08\n', pending)
        self.assertEqual(older, 'Date: 2020-01-15\n  Info:\n    - First release.\n')
        self.assertEqual(json.loads((self.root / 'info.json').read_text())['date'], '2026-12-08')

    def test_atomic_replace_keeps_existing_permissions(self):
        info_path = self.root / 'info.json'
        changelog_path = self.root / 'changelog.txt'
        os.chmod(info_path, 0o600)
        os.chmod(changelog_path, 0o600)
        finalize(self.root, '2026-11-04', self.source)
        self.assertEqual(info_path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(changelog_path.stat().st_mode & 0o777, 0o600)
        replaced = []
        real_replace = os.replace

        def record(src, dst):
            replaced.append(Path(dst).name)
            real_replace(src, dst)

        with patch('release_metadata.os.replace', side_effect=record):
            finalize(self.root, '2026-11-20', self.source)
        self.assertEqual(replaced, ['changelog.txt', 'info.json'])
        before_info = info_path.read_text()
        before_changelog = changelog_path.read_text()
        with patch('release_metadata.os.replace', side_effect=OSError('disk full')):
            with self.assertRaises(OSError):
                finalize(self.root, '2026-12-01', self.source)
        self.assertEqual(info_path.read_text(), before_info)
        self.assertEqual(changelog_path.read_text(), before_changelog)
        self.assertEqual(info_path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(changelog_path.stat().st_mode & 0o777, 0o600)

    def test_prepare_job_runs_the_real_command_for_the_pacific_day(self):
        workflow = (Path(__file__).resolve().parents[1] /
                    '.github/workflows/release-please.yml').read_text()
        command = None
        for line in workflow.splitlines():
            code = line.split('#', 1)[0].strip()
            if 'release_metadata.py' not in code:
                continue
            self.assertIsNone(command)
            command = code
        self.assertEqual(command, 'python3 tools/release_metadata.py --notes-from "$source"')
        self.assertNotIn('--date', command)
        self.assertNotIn('date -u', workflow)
        self.assertNotIn('--previous-changelog', workflow)
        docs = (Path(__file__).resolve().parents[1] / 'docs/releases.md').read_text()
        self.assertIn('The release workflow does not pass a date', docs)
        clock = self.root / 'frozen-clock'
        clock.mkdir()
        (clock / 'sitecustomize.py').write_text(
            'import datetime as _datetime\n'
            '_fixed = _datetime.datetime(2026, 12, 8, 7, 30, tzinfo=_datetime.timezone.utc)\n'
            '_real_datetime = _datetime.datetime\n'
            'class _Frozen(_real_datetime):\n'
            '    @classmethod\n'
            '    def now(cls, tz=None):\n'
            '        if tz is None:\n'
            '            return _fixed.replace(tzinfo=None)\n'
            '        return _fixed.astimezone(tz)\n'
            '_datetime.datetime = _Frozen\n')
        env = os.environ.copy()
        env['source'] = str(self.source)
        env['root'] = str(self.root)
        env['PYTHONPATH'] = str(clock) + (os.pathsep + env['PYTHONPATH'] if env.get('PYTHONPATH') else '')
        repo = Path(__file__).resolve().parents[1]
        result = subprocess.run(
            ['bash', '-c', command + ' --root "$root"'], cwd=repo, env=env,
            capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        pending, older = self.pending_and_history()
        self.assertIn('Date: 2026-12-07\n', pending)
        self.assertNotIn('2026-12-08', pending)
        self.assertEqual(older, 'Date: 2020-01-15\n  Info:\n    - First release.\n')
        self.assertEqual(json.loads((self.root / 'info.json').read_text())['date'], '2026-12-07')
        step = workflow.split('          python3 tools/release_metadata.py --notes-from "$source"\n', 1)[1]
        self.assertIn('git add -u', step.split('python3 tools/prepare_release.py', 1)[0])

    def test_cli_stamps_an_injected_pacific_instant(self):
        script = Path(__file__).resolve().with_name('release_metadata.py')
        result = subprocess.run(
            [sys.executable, str(script), '--root', str(self.root), '--notes-from', str(self.source),
             '--now', '2026-12-08T07:30:00+00:00'],
            capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        pending, older = self.pending_and_history()
        self.assertIn('Date: 2026-12-07\n', pending)
        self.assertEqual(older, 'Date: 2020-01-15\n  Info:\n    - First release.\n')
        self.assertEqual(json.loads((self.root / 'info.json').read_text())['date'], '2026-12-07')

    def test_committed_history_keeps_its_dates(self):
        root = Path(__file__).resolve().parents[1]
        text = (root / 'changelog.txt').read_bytes().decode('utf-8')
        # 0.3.1 is already published. Do not pin its date or info.json's date:
        # the next release-branch refresh stamps the new pending section and
        # info.json, and leaves these older sections alone. require_stable_dates
        # is not applied to this checkout; info.json's date is stale until then.
        self.assertIn('Version: 0.3.0\nDate: 08. 10. 2026\n', text)
        self.assertIn('Version: 0.2.1\nDate: 24. 08. 2025\n', text)
        self.assertIn('Version: 0.2.0\nDate: 16. 08. 2025\n', text)
        self.assertIn('Version: 0.1.1\nDate: 03. 03. 2021\n', text)
        self.assertIn('Original release by SyncViews', text)

    def test_same_version_refresh_stamps_pending_date_and_folds_fragments(self):
        older = SEPARATOR + 'Version: 0.1.0\nDate: 30. 10. 2026\n  Info:\n    - First release.\n'
        current = (SEPARATOR + 'Version: 0.1.1\nDate: 2026-10-09\n  Changes:\n'
                   '    - Existing note.\n' + older)
        self.history = current
        self.write_release('0.1.1', info_date='2026-10-09')
        self.source = self.note_source('  Changes:\n    - Added from a fragment.\n')
        finalize(self.root, '2026-12-07', self.source)
        text = (self.root / 'changelog.txt').read_text()
        pending, marker, kept = text.partition(SEPARATOR + 'Version: 0.1.0\n')
        self.assertEqual(marker, SEPARATOR + 'Version: 0.1.0\n')
        self.assertIn('Version: 0.1.1\nDate: 2026-12-07\n', pending)
        self.assertNotIn('2026-10-09', pending)
        self.assertIn('    - Existing note.\n', pending)
        self.assertIn('    - Added from a fragment.\n', pending)
        self.assertEqual(kept, 'Date: 30. 10. 2026\n  Info:\n    - First release.\n')
        self.assertEqual(json.loads((self.root / 'info.json').read_text())['date'], '2026-12-07')
        finalize(self.root, '2026-12-08', self.source)
        again = (self.root / 'changelog.txt').read_text()
        pending, _, kept = again.partition(SEPARATOR + 'Version: 0.1.0\n')
        self.assertIn('Date: 2026-12-08\n', pending)
        self.assertNotIn('Date: 2026-12-07', pending)
        self.assertEqual(again.count('Added from a fragment.'), 1)
        self.assertEqual(kept, 'Date: 30. 10. 2026\n  Info:\n    - First release.\n')
        self.assertEqual(json.loads((self.root / 'info.json').read_text())['date'], '2026-12-08')

    def test_same_version_refresh_keeps_crlf_older_bytes(self):
        older = (SEPARATOR + 'Version: 0.1.0\nDate: 2016-10-23\n  Info:\n'
                 '    - still unfinished, but now aviable\n').replace('\n', '\r\n').encode()
        current = (SEPARATOR + 'Version: 0.1.1\nDate: 2026-10-09\n  Changes:\n'
                   '    - Existing note.\n').encode() + older
        self.write_release('0.1.1', info_date='2026-10-09')
        self.source = self.note_source('  Bugfixes:\n    - Added from a fragment.\n')
        (self.root / 'changelog.txt').write_bytes(current)
        (self.source / 'changelog.txt').write_bytes(current)
        finalize(self.root, '2026-12-07', self.source)
        written = (self.root / 'changelog.txt').read_bytes()
        self.assertTrue(written.endswith(older), written)
        pending = written[:-len(older)]
        self.assertIn(b'Version: 0.1.1\nDate: 2026-12-07\n', pending)
        self.assertIn(b'    - Existing note.\n', pending)
        self.assertIn(b'    - Added from a fragment.\n', pending)
        self.assertNotIn(b'2016-10-23', pending)

    def test_stamping_the_committed_changelog_changes_only_the_pending_date(self):
        import re
        from release_metadata import _section_slice, stamp_current_section
        # The newest section changes when the next release prepends one.
        # Published history stays in the untouched suffix. The current date
        # value is not pinned.
        original = (Path(__file__).resolve().parents[1] / 'changelog.txt').read_text()
        head, older = _section_slice(original)
        day = '2031-02-03'
        stamped = stamp_current_section(original, None, day)
        self.assertTrue(stamped.endswith(older))
        pending = stamped[:-len(older)] if older else stamped
        match = re.search(r'(?m)^Date:[^\r\n]*', head)
        self.assertIsNotNone(match)
        self.assertNotEqual(match.group(0), f'Date: {day}')
        self.assertEqual(pending, head[:match.start()] + f'Date: {day}' + head[match.end():])
        version = re.search(r'(?m)^Version:[^\r\n]*', head)
        self.assertIsNotNone(version)
        self.assertIn(version.group(0), pending)

    def test_explicit_date_overrides_a_prepared_section_without_notes(self):
        finalize(self.root, '2026-11-04', self.source)
        kept = (self.root / 'changelog.txt').read_text()
        finalize(self.root)
        self.assertEqual((self.root / 'changelog.txt').read_text(), kept)
        self.assertEqual(json.loads((self.root / 'info.json').read_text())['date'], '2026-11-04')
        finalize(self.root, '2026-12-01')
        pending, older = self.pending_and_history()
        self.assertIn('Date: 2026-12-01\n', pending)
        self.assertNotIn('Date: 2026-11-04', pending)
        self.assertEqual(older, 'Date: 2020-01-15\n  Info:\n    - First release.\n')
        self.assertEqual(json.loads((self.root / 'info.json').read_text())['date'], '2026-12-01')

    def test_separator_like_entry_is_not_a_section_boundary(self):
        from release_metadata import require_stable_dates as check_dates
        from release_metadata import stamp_current_section
        divider = '    - A divider: ' + ('-' * 99) + '\n'
        older = SEPARATOR + 'Version: 0.1.0\nDate: 2020-01-15\n  Info:\n    - First release.\n'
        current = (SEPARATOR + 'Version: 0.1.1\nDate: 2026-10-09\n  Changes:\n'
                   + divider + '    - Keep this entry too.\n' + older)
        stamped = stamp_current_section(current, '  Bugfixes:\n    - Added from a fragment.\n', '2026-12-07')
        self.assertIn(divider, stamped)
        self.assertIn('    - Keep this entry too.\n', stamped)
        self.assertIn('    - Added from a fragment.\n', stamped)
        self.assertTrue(stamped.endswith(older))
        info = {'name': 'basic-robots-f2', 'version': '0.1.1', 'date': '2026-12-07'}
        check_dates(info, stamped)
        self.history = current
        self.write_release('0.1.1', info_date='2026-10-09')
        self.source = self.note_source('  Bugfixes:\n    - Added from a fragment.\n')
        (self.root / 'changelog.txt').write_text(current)
        (self.source / 'changelog.txt').write_text(current)
        finalize(self.root, '2026-12-07', self.source)
        written = (self.root / 'changelog.txt').read_text()
        self.assertIn(divider, written)
        self.assertIn('    - Keep this entry too.\n', written)
        self.assertTrue(written.endswith(older))

    def test_shared_continuation_is_not_a_duplicate_entry(self):
        from changelog import collect
        shared = '      in the War Material Factory.\n'
        first = self.root / 'one.txt'
        second = self.root / 'two.txt'
        first.write_text('  Changes:\n    - First recipe.\n' + shared)
        second.write_text('  Changes:\n    - Second recipe.\n' + shared)
        text = collect([first, second])
        self.assertIn('    - First recipe.\n', text)
        self.assertIn('    - Second recipe.\n', text)
        self.assertEqual(text.count(shared), 2)
        first.write_text('  Changes:\n    - Same recipe.\n' + shared)
        second.write_text('  Changes:\n    - Same recipe.\n' + shared)
        with self.assertRaises(ValueError):
            collect([first, second])
        from release_metadata import stamp_current_section
        current = (SEPARATOR + 'Version: 0.1.1\nDate: 2026-10-09\n  Changes:\n'
                   '    - First recipe.\n' + shared
                   + SEPARATOR + 'Version: 0.1.0\nDate: 2020-01-15\n  Info:\n    - Old.\n')
        stamped = stamp_current_section(
            current, '  Changes:\n    - Second recipe.\n' + shared, '2026-12-07')
        self.assertEqual(stamped.count(shared), 2)
        self.assertIn('    - Second recipe.\n', stamped)

    def test_crlf_pending_section_keeps_its_line_endings(self):
        from release_metadata import stamp_current_section
        older = (SEPARATOR + 'Version: 0.1.0\nDate: 2016-10-23\n  Info:\n    - Old.\n').replace('\n', '\r\n')
        head = (SEPARATOR + 'Version: 0.1.1\nDate: 2026-10-09\n  Changes:\n'
                '    - Existing note.\n\n').replace('\n', '\r\n')
        stamped = stamp_current_section(head + older, None, '2026-12-07')
        self.assertTrue(stamped.endswith(older))
        pending = stamped[:-len(older)]
        self.assertIn('Date: 2026-12-07\r\n', pending)
        self.assertIn('    - Existing note.\r\n', pending)
        self.assertTrue(pending.endswith('\r\n\r\n'))
        folded = stamp_current_section(head + older, '  Bugfixes:\n    - Added.\n', '2026-12-07')
        self.assertTrue(folded.endswith(older))
        self.assertIn('    - Existing note.\n', folded)
        self.assertIn('    - Added.\n', folded)
        self.assertIn('\n\n' + older, folded)
        bare = head.replace('Date: 2026-10-09', 'Date:2026-10-09')
        replaced = stamp_current_section(bare + older, None, '2026-12-07')
        self.assertEqual(replaced[:-len(older)].count('Date:'), 1)
        self.assertIn('Date: 2026-12-07\r\n', replaced)

    def test_dangling_unreleased_symlink_is_rejected(self):
        from release_metadata import fragment_files
        link = self.root / 'changelog' / 'unreleased'
        link.parent.mkdir()
        link.symlink_to(self.root / 'missing-notes')
        with self.assertRaisesRegex(ValueError, 'changelog/unreleased must be a directory'):
            fragment_files(link)

    def test_stale_release_branch_skips_finalize_without_failing(self):
        workflow = (Path(__file__).resolve().parents[1] /
                    '.github/workflows/release-please.yml').read_text()
        step = workflow.split('      - name: Finalize player notes on the verified release branch\n', 1)[1]
        step = step.split('\n      - name:', 1)[0]
        self.assertIn('if ! git merge-base --is-ancestor "$GITHUB_SHA" "$head"; then', step)
        self.assertNotRegex(step, r'(?m)^          git merge-base --is-ancestor')
        docs = (Path(__file__).resolve().parents[1] / 'docs/releases.md').read_text()
        self.assertIn('branch onto that main commit', docs)
        guard = step.split('if ! git merge-base --is-ancestor "$GITHUB_SHA" "$head"; then\n', 1)[1]
        guard = 'if ! git merge-base --is-ancestor "$GITHUB_SHA" "$head"; then\n' + guard.split('\n          fi\n', 1)[0] + '\nfi\n'
        git_dir = self.root / 'bin'
        git_dir.mkdir()
        git = git_dir / 'git'
        git.write_text('#!/bin/sh\nexit "$GIT_EXIT"\n')
        git.chmod(0o755)
        env = {**os.environ, 'PATH': str(git_dir) + os.pathsep + os.environ['PATH'],
               'GITHUB_SHA': 'a' * 40, 'head': 'b' * 40, 'number': '11', 'GIT_EXIT': '1'}
        stale = subprocess.run(['bash', '-e', '-c', guard], capture_output=True, text=True, env=env)
        self.assertEqual(stale.returncode, 0, stale.stderr)
        self.assertIn('not based on this main commit', stale.stdout)
        env['GIT_EXIT'] = '0'
        fresh = subprocess.run(['bash', '-e', '-c', guard + 'echo continued\n'],
                               capture_output=True, text=True, env=env)
        self.assertEqual(fresh.returncode, 0, fresh.stderr)
        self.assertIn('continued', fresh.stdout)
        self.assertNotIn('not based on this main commit', fresh.stdout)

    def test_abandonment_rolls_version_and_date_back_with_the_section(self):
        published = SEPARATOR + 'Version: 0.5.1\nDate: 2026-10-09\n  Info:\n    - Published.\n'
        docs = (Path(__file__).resolve().parents[1] / 'docs/releases.md').read_text()
        self.assertIn('newest section that remains', docs)
        self.assertIn('does not already contain', docs)
        self.history = published
        self.write_release('0.5.2', info_date='2026-12-01')
        (self.root / 'changelog.txt').write_text(published)
        with self.assertRaisesRegex(ValueError, 'info.json date does not match the newest changelog section'):
            require_stable_dates(json.loads((self.root / 'info.json').read_text()),
                                 (self.root / 'changelog.txt').read_text())
        self.write_release('0.5.1', info_date='2026-10-09')
        require_stable_dates(json.loads((self.root / 'info.json').read_text()),
                             (self.root / 'changelog.txt').read_text())
        self.assertEqual((self.root / '.github/version.txt').read_text().strip(), '0.5.1')
        first = SEPARATOR + 'Version: 0.5.0\nDate: 2026-10-09\n  Info:\n    - First release.\n'
        self.history = first
        self.write_release('0.5.0', info_date='2026-10-09')
        (self.root / '.github/.release-please-manifest.json').write_text('{}\n')
        require_stable_dates(json.loads((self.root / 'info.json').read_text()), first)
        self.assertEqual((self.root / '.github/version.txt').read_text().strip(), '0.5.0')
        self.history = published
        source = self.note_source('  Bugfixes:\n    - Corrected note.\n')
        (source / 'info.json').write_text(json.dumps({
            'name': 'basic-robots-f2', 'version': '0.5.1', 'title': 'Example',
            'author': 'tester', 'date': '2026-10-09',
        }) + '\n')
        split = self.root / 'split-main'
        shutil.copytree(source, split)
        (split / 'info.json').write_text(json.dumps({
            'name': 'basic-robots-f2', 'version': '0.5.2', 'title': 'Example',
            'author': 'tester', 'date': '2026-12-01',
        }) + '\n')
        self.write_release('0.6.0')
        with self.assertRaisesRegex(ValueError, 'Newest changelog section must match the release version'):
            finalize(self.root, '2026-12-07', split)
        self.assertNotIn('Version: 0.6.0\n', (self.root / 'changelog.txt').read_text())
        finalize(self.root, '2026-12-07', source)
        text = (self.root / 'changelog.txt').read_text()
        self.assertTrue(text.startswith(SEPARATOR + 'Version: 0.6.0\nDate: 2026-12-07\n'))
        self.assertIn('    - Corrected note.\n', text)
        self.assertIn(published, text)
        self.assertEqual(json.loads((self.root / 'info.json').read_text())['date'], '2026-12-07')
        self.assertEqual(json.loads((self.root / 'info.json').read_text())['version'], '0.6.0')




if __name__ == '__main__':
    unittest.main()
