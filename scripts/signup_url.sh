#!/usr/bin/env bash
# Prints the sign-up service's address (https://stormwatch-signup.<subdomain>.workers.dev),
# or nothing when Cloudflare isn't set up. Needs CLOUDFLARE_API_TOKEN and CLOUDFLARE_ACCOUNT_ID.
set -euo pipefail
[ -n "${CLOUDFLARE_API_TOKEN:-}" ] && [ -n "${CLOUDFLARE_ACCOUNT_ID:-}" ] || exit 0
sub=$(curl -fsS -H "Authorization: Bearer $CLOUDFLARE_API_TOKEN" \
  "https://api.cloudflare.com/client/v4/accounts/$CLOUDFLARE_ACCOUNT_ID/workers/subdomain" \
  | jq -r '.result.subdomain // empty') || exit 0
[ -n "$sub" ] && echo "https://stormwatch-signup.$sub.workers.dev"
exit 0
