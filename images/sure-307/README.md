# sure-307: Sure v2026.12.9 + SimpleFIN 307 redirect backport

Local derived image. It fixes `Failed to fetch accounts: 307 Temporary Redirect`
(we-promise/sure issue #5221) by backporting we-promise/sure PR #6638
(head `a78729d2f5ad605ce1c45b2a7b537d3ac1d8306d`, by @AeromXundes; full credits
are in the patch header). Only two files change: `app/models/provider/simplefin.rb`
and `config/initializers/simplefin.rb`. Both come verbatim from the GitHub API diff,
because the base image already carries the PR's exact pre-image blobs.

- `Dockerfile`: `FROM` is pinned by digest. The build installs `src/` only after
  checking the base files against the pre-image git blob ids and `src/` against the
  post-image ids. Any mismatch fails the build. User, workdir, entrypoint and cmd
  are unchanged (1000:1000, `/rails`).
- `patches/0001-simplefin-follow-same-origin-redirects.patch`: the narrowed upstream
  diff. It is also shipped in the image at `/rails/patches/sure-307/`.
- `src/`: the two files that patch produces.
- `test.rb`: an offline behavior test of the real `get_accounts`. It uses synthetic
  data and a loopback server or a stubbed transport, with no database.

Behavior: same-origin redirects only, meaning the scheme, host and port must all match.
Every hop is re-checked against the SSRF address rules and pinned again. The item's own
credentials are always used. The redirect cap is `SIMPLEFIN_MAX_REDIRECTS` (default 10;
0 turns following off) and the time budget is `SIMPLEFIN_REDIRECT_TIME_BUDGET` (default
360 s, counted from the first redirect). The cap and the budget are shared across
5xx/network retries.

```sh
docker build -t sure-307:local .
for image in ghcr.io/we-promise/sure@sha256:e0b7770bfcbeb6ea02a9508bd53b12ee20822c1c43111c7e73a204210ab99d67 sure-307:local; do
  docker run --rm -i --network none --entrypoint bundle "$image" exec ruby - < test.rb
done
```

Expected results: the base image exits 1 (4 passed / 14 failed). The 4 passes are
guard controls that hold on both images. `sure-307:local` exits 0 (18/18).

Drop this image once upstream ships PR #6638 in a release.
