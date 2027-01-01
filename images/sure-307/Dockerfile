# Sure v2026.12.9 + backport of we-promise/sure PR #6638 (head a78729d2f5ad):
# SimpleFIN get_accounts follows the bridge's same-origin "not ready yet"
# redirects (issue #5221). Patch: patches/0001-simplefin-follow-same-origin-redirects.patch
# (upstream author AeromXundes; see the patch header for credits). AGPL-3.0.
#
# src/ holds the two files the patch produces. The build refuses to install
# them unless the base files are the patch's exact pre-image blobs and the new
# files are its exact post-image blobs (git blob ids from the diff index lines),
# so a base bump or a stray edit fails the build instead of shipping silently.
FROM ghcr.io/we-promise/sure@sha256:e0b7770bfcbeb6ea02a9508bd53b12ee20822c1c43111c7e73a204210ab99d67

LABEL org.opencontainers.image.title="Sure (SimpleFIN 307 backport)" \
      org.opencontainers.image.version="2026.12.9-pr6638" \
      org.opencontainers.image.licenses="AGPL-3.0" \
      org.opencontainers.image.source="https://github.com/we-promise/sure" \
      org.opencontainers.image.base.name="ghcr.io/we-promise/sure@sha256:e0b7770bfcbeb6ea02a9508bd53b12ee20822c1c43111c7e73a204210ab99d67" \
      cloud.endsys.backport.pr="https://github.com/we-promise/sure/pull/6638" \
      cloud.endsys.backport.head="a78729d2f5ad605ce1c45b2a7b537d3ac1d8306d"

COPY --chown=1000:1000 patches/ /rails/patches/sure-307/
COPY --chown=1000:1000 src/ /tmp/sure-307/

USER 1000:1000
WORKDIR /rails

RUN ruby -rdigest -e '\
  blob = ->(path) { data = File.binread(path); Digest::SHA1.hexdigest("blob #{data.bytesize}\0" + data) }; \
  files = { \
    "app/models/provider/simplefin.rb"  => %w[a52a1c3537e628ca2f5118c51cb39486e3a219ea 18afd003b7dbc972e9c0329007c49a1fae0878dd], \
    "config/initializers/simplefin.rb" => %w[3c5c14004e8479d36c591225fee224638a139e40 9aff38723414efc48907f63378bcddae028d1db9] \
  }; \
  files.each do |rel, (pre, post)| \
    abort "pre-image mismatch: #{rel} is #{blob.(rel)}, expected #{pre}" unless blob.(rel) == pre; \
    abort "post-image mismatch: src/#{rel} is #{blob.("/tmp/sure-307/#{rel}")}, expected #{post}" unless blob.("/tmp/sure-307/#{rel}") == post; \
    File.binwrite(rel, File.binread("/tmp/sure-307/#{rel}")); \
    puts "patched #{rel}: #{pre[0, 11]} -> #{post[0, 11]}"; \
  end' \
 && rm -rf /tmp/sure-307 \
 && ruby -wc app/models/provider/simplefin.rb \
 && ruby -wc config/initializers/simplefin.rb
