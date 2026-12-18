# Contributing

Use Python 3 and [Bun 1.5.0](https://github.com/oven-sh/bun/releases/tag/bun-v1.5.0)
for packaging and release tests. Python selects and validates the sources.
The Bun writer uses the experimental `node:zlib` ZIP API to preserve the
previous writer's fixed timestamps and permissions. Compression changes
the ZIP checksum. The mod itself needs neither tool.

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
