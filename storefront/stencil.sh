#!/bin/sh
# Runs the Stencil tool on the theme. Use preview.sh or publish.sh instead of calling this directly.
# Usage: stencil.sh preview | publish
set -eu
cd "$(dirname "$0")"
value() { sed -n "s/^$1=//p" ../.env | tail -1 | tr -d '\r'; }
hash=$(value BIGCOMMERCE_STORE_HASH)
BIGCOMMERCE_ACCESS_TOKEN=$(value BIGCOMMERCE_ACCESS_TOKEN)
export BIGCOMMERCE_ACCESS_TOKEN
export STORE_URL="https://store-$hash.mybigcommerce.com"

docker build --quiet --tag store-scrape-stencil . >/dev/null
docker run --rm --volume "$PWD/theme:/theme" --volume store-scrape-theme-modules:/theme/node_modules \
  node:24-trixie-slim sh -c \
  'cd /theme && { cmp -s package-lock.json node_modules/.installed-lock || { npm ci --no-audit --no-fund --ignore-scripts && cp package-lock.json node_modules/.installed-lock; }; }'

# IPv6 is off because the two halves of the tool otherwise disagree on what "localhost" means.
# The token stays in the container's memory and is not written to the theme folder.
case "${1:-}" in
  preview)
    set -- --name store-scrape-preview --publish 127.0.0.1:3002:3002
    STENCIL_COMMAND="start --channelUrl $STORE_URL --no-cache" ;;
  publish)
    # Channel 1 is the storefront, and Light is the variation shown in the preview.
    set --
    STENCIL_COMMAND="push --activate Light --channel_ids 1" ;;
  *) echo "Usage: $0 preview | publish" >&2; exit 2 ;;
esac
export STENCIL_COMMAND

exec docker run --rm --init "$@" --tmpfs /run/stencil \
  --sysctl net.ipv6.conf.all.disable_ipv6=1 \
  --volume "$PWD/theme:/theme" --volume store-scrape-theme-modules:/theme/node_modules \
  --env BIGCOMMERCE_ACCESS_TOKEN --env STORE_URL --env STENCIL_COMMAND \
  store-scrape-stencil sh -c '
    node -e "
      const fs = require(\"fs\"), e = process.env;
      fs.writeFileSync(\"/run/stencil/secrets.json\", JSON.stringify({ accessToken: e.BIGCOMMERCE_ACCESS_TOKEN }), { mode: 0o600 });
      fs.writeFileSync(\"config.stencil.json\", JSON.stringify({
        normalStoreUrl: e.STORE_URL, port: 3002, packageManager: \"npm\",
        secretsFileName: \"../run/stencil/secrets.json\",
        customLayouts: { brand: {}, category: {}, page: {}, product: {} },
      }, null, 2));
    "
    unset BIGCOMMERCE_ACCESS_TOKEN
    exec stencil $STENCIL_COMMAND'
