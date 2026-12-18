#!/usr/bin/env python3
"""Exercise package source boundaries through the real builder and validator."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile

ROOT = Path(__file__).resolve().parents[1]


class PackageSourceTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(prefix='factorio-package-')
        self.addCleanup(self.directory.cleanup)
        self.workspace = Path(self.directory.name)
        self.root = self.workspace / 'checkout'
        self.root.mkdir()
        (self.root / 'tools').mkdir()
        for name in ('package.py', 'write-zip.mjs', 'validate_package.py'):
            shutil.copy(ROOT / 'tools' / name, self.root / 'tools' / name)
        self.sources = {
            'info.json': json.dumps({
                'name': 'basic-robots-f2', 'version': '1.2.9', 'title': 'basic-robots-f2',
                'author': 'Fixture', 'factorio_version': '2.0', 'dependencies': ['base >= 2.0.42'],
            }),
        }
        for name in ('COPYING', 'changelog.txt', 'control.lua', 'data-final-fixes.lua', 'data.lua', 'settings.lua', 'thumbnail.png'):
            self.sources[name] = 'return true\n'
        for name, content in self.sources.items():
            (self.root / name).write_text(content)
        self.git('init', '-q')
        self.git('add', '.')
        self.output = self.workspace / 'dist'
        self.output.mkdir()

    def git(self, *args):
        return subprocess.check_output(['git', *args], cwd=self.root)

    def tool(self, name):
        return subprocess.run([
            sys.executable, str(self.root / 'tools' / name), '--output', str(self.output)
        ], cwd=self.root, capture_output=True, text=True)

    def assert_source_rejected(self, file):
        built = self.tool('package.py')
        archive = self.output / 'basic-robots-f2_1.2.9.zip'
        with self.subTest(tool='builder'):
            self.assertNotEqual(built.returncode, 0, built.stdout)
            if archive.exists():
                with zipfile.ZipFile(archive) as package:
                    self.assertNotIn('basic-robots-f2_1.2.9/' + file, package.namelist())
        # Independently challenge the validator with a forged archive that
        # matches the tracked fixture and its source bytes, including the attack.
        with zipfile.ZipFile(archive, 'w') as package:
            for name in self.sources:
                package.writestr('basic-robots-f2_1.2.9/' + name, (self.root / name).read_bytes())
        checksum = hashlib.sha256(archive.read_bytes()).hexdigest()
        (self.output / 'SHA256SUMS').write_text(f'{checksum}  {archive.name}\n')
        validated = self.tool('validate_package.py')
        with self.subTest(tool='validator'):
            self.assertNotEqual(validated.returncode, 0, validated.stdout)

    def test_failed_writer_preserves_previous_package(self):
        first = self.tool('package.py')
        self.assertEqual(first.returncode, 0, first.stderr)
        previous = {file.name: file.read_bytes() for file in self.output.iterdir()}
        writer = self.root / 'tools/write-zip.mjs'
        writer.write_text('await Bun.stdin.json(); console.log("partial"); process.exit(23);')
        failed = self.tool('package.py')
        self.assertNotEqual(failed.returncode, 0)
        self.assertIn('exit status 23', failed.stderr)
        self.assertEqual(previous, {file.name: file.read_bytes() for file in self.output.iterdir()})

    def test_reproducible_zip_after_source_timestamp_changes(self):
        first = self.tool('package.py')
        self.assertEqual(first.returncode, 0, first.stderr)
        path, = self.output.glob('*.zip')
        original = path.read_bytes()
        for file in self.sources:
            os.utime(self.root / file, (946684800, 946684800))
        second = self.tool('package.py')
        self.assertEqual(second.returncode, 0, second.stderr)
        self.assertEqual(path.read_bytes(), original)
        with zipfile.ZipFile(path) as archive:
            for entry in archive.infolist():
                self.assertEqual(entry.date_time, (2026, 10, 8, 0, 0, 0))
                self.assertEqual((entry.external_attr >> 16) & 0o777, 0o644)

    def test_mod_package_round_trip(self):
        # Exercise this mod's actual entrypoints and existing notices.
        # The Mod Portal page is tracked but never ships in the mod.
        (self.root / 'portal/gallery').mkdir(parents=True)
        (self.root / 'portal/summary.txt').write_text('Portal summary\n')
        (self.root / 'portal/gallery/01.png').write_bytes(b'image')
        self.git('add', 'portal')
        built = self.tool('package.py')
        self.assertEqual(built.returncode, 0, built.stderr)
        validated = self.tool('validate_package.py')
        self.assertEqual(validated.returncode, 0, validated.stderr)
        with zipfile.ZipFile(self.output / 'basic-robots-f2_1.2.9.zip') as package:
            self.assertEqual(set(package.namelist()), {
                'basic-robots-f2_1.2.9/' + name for name in self.sources
            })
            for file, content in self.sources.items():
                self.assertEqual(package.read('basic-robots-f2_1.2.9/' + file), content.encode())

    def test_tracked_symlink_cannot_ship_runner_file(self):
        outside = self.workspace / 'runner-file'
        outside.write_text('run-owned external sentinel\n')
        file = 'runner-file.txt'
        (self.root / file).symlink_to(outside)
        self.sources[file] = ''
        self.git('add', '--', file)
        self.assert_source_rejected(file)

    def test_metadata_symlink_is_rejected_before_reading(self):
        outside = self.workspace / 'runner-info.json'
        outside.write_text(self.sources['info.json'])
        (self.root / 'info.json').unlink()
        (self.root / 'info.json').symlink_to(outside)
        self.git('add', '--', 'info.json')
        self.assert_source_rejected('info.json')

    def test_source_under_external_directory_symlink_is_rejected(self):
        directory = self.root / 'graphics'
        directory.mkdir()
        file = 'graphics/fixture.png'
        (self.root / file).write_text('fixture art\n')
        self.sources[file] = ''
        self.git('add', '--', file)
        outside = self.workspace / 'runner-directory'
        directory.rename(outside)
        directory.symlink_to(outside, target_is_directory=True)
        self.assert_source_rejected(file)

    def test_windows_traversal_filename_is_rejected(self):
        file = r'safe\..\..\outside.lua'
        (self.root / file).write_text('return true\n')
        self.sources[file] = ''
        self.git('add', '--', file)
        self.assert_source_rejected(file)

    def test_unsafe_metadata_cannot_overwrite_outside_output(self):
        cases = (
            ('name', '../escaped', 'escaped_1.2.9.zip'),
            ('version', '1/../../escaped', 'escaped.zip'),
        )
        # Make the version-derived intermediate directory exist so the old
        # builder actually reaches the escaping file, rather than a setup error.
        (self.output / 'basic-robots-f2_1').mkdir()
        for key, value, escaped_name in cases:
            with self.subTest(field=key):
                info = json.loads(self.sources['info.json'])
                info[key] = value
                (self.root / 'info.json').write_text(json.dumps(info))
                escaped = self.workspace / escaped_name
                sentinel = b'preserve preexisting outside file\n'
                escaped.write_bytes(sentinel)
                (self.output / 'SHA256SUMS').write_text('preserve existing checksum\n')
                (self.output / 'basic-robots-f2_1.2.9.zip').write_bytes(b'preserve existing package\n')
                existing = {
                    path.relative_to(self.output): path.read_bytes()
                    for path in self.output.rglob('*') if path.is_file()
                }
                result = self.tool('package.py')
                validation = self.tool('validate_package.py')
                self.assertNotEqual(validation.returncode, 0, validation.stdout)
                self.assertIn(f'info.json: invalid {key}', validation.stderr)
                self.assertTrue(escaped.read_bytes() == sentinel, 'Preexisting outside file was overwritten')
                self.assertEqual({
                    path.relative_to(self.output): path.read_bytes()
                    for path in self.output.rglob('*') if path.is_file()
                }, existing)
                self.assertNotEqual(result.returncode, 0, result.stdout)

    def test_unreleased_notes_are_not_packaged(self):
        notes = self.root / 'changelog/unreleased'
        notes.mkdir(parents=True)
        (notes / 'fix.txt').write_text('  Bugfixes:\n    - Pending.\n')
        (notes / 'README.md').write_text('instructions\n')
        self.git('add', 'changelog')
        built = self.tool('package.py')
        self.assertEqual(built.returncode, 0, built.stderr)
        validated = self.tool('validate_package.py')
        self.assertEqual(validated.returncode, 0, validated.stderr)
        with zipfile.ZipFile(self.output / 'basic-robots-f2_1.2.9.zip') as package:
            self.assertFalse(any('unreleased' in name for name in package.namelist()))
            self.assertIn('basic-robots-f2_1.2.9/changelog.txt', package.namelist())


if __name__ == '__main__':
    unittest.main()
