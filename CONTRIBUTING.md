# Contributing

Packaging and release tests require Python 3 and the [pinned Bun release](docs/releases.md).

Use a topic branch and a focused pull request against `main`. Use a Conventional
Commit title (`fix:`, `feat:`, and so on).

For a player-facing change, add `changelog/unreleased/<short-name>.txt`. Do not
edit `changelog.txt`. The release workflow assembles those fragments and stamps
the pending release date. Released sections stay as they were published.

See [the release process](docs/releases.md) for draft release PRs, the
installable GitHub ZIP, and Factorio Mod Portal publishing.

Before updating a pull request, run:

```sh
python3 tools/test_package.py
python3 tools/test_prepare_release.py
python3 tools/test_publish_mod.py
python3 tools/test_portal_page.py
git diff --check
```
