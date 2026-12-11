# Vendored Web Awesome build

The local pages use [Web Awesome](https://webawesome.com) (MIT, free components only) as a built file
committed to the repository, not loaded from a CDN and not installed at runtime (decision D52).
This folder is the recipe; the output is `python/src/blackbox/web/vendor/webawesome/`.

| File | What it is |
|---|---|
| `package.json`, `package-lock.json` | Pinned versions of Web Awesome and esbuild. Build tools only, not a runtime dependency |
| `entry.js` | The components the pages use. Add one here when a page needs it |
| `icons.js` | Points Web Awesome's icon libraries at the program's own icon files: the pages' CSP blocks its data: URLs, and its default library loads from a CDN |
| `build.mjs` | Bundles `entry.js` into one classic script and the library's styles into one file, writes the icons, the licenses of the bundled packages and `manifest.json` with SHA-256 |

## Rebuild

Needs Node.js 18 or later. From this folder:

```
npm ci --ignore-scripts
npm run build
```

Then run `pytest` from `python/`: `tests/test_assets.py` checks the files against the manifest, the
pinned versions against the manifest and that every icon the script asks for is served. Commit the
recipe change and the whole output folder together.

To update Web Awesome: change the version in `package.json`, run `npm install --ignore-scripts`, rebuild,
look at the pages, and note the update in `CHANGELOG.md`.

Our theme is not built here: it is `python/src/blackbox/web/theme.css`, edited by hand.
