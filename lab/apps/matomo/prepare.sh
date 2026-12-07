#!/usr/bin/env bash
# Connected preparation of the Matomo recipe. Run inside the lab VM while it has WAN access.
# Starts from a clean state: builds the slim Matomo image, copies Matomo's code out of the
# official image into the code folder (English translations only), starts Caddy and the stack,
# installs Matomo through its own web installer with the installer's default choices, then
# creates the three sites of the experiment and an API token for the log importer.
set -euo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
repo="$(cd "$here/../../.." && pwd)"
url="http://matomo.lab:8084"
state="$repo/lab/state/apps/matomo"
official="matomo:5.14.3-fpm-alpine@sha256:9dd9e01efee9e6b3790142706404463f3dea32cbca3d3c62ea551ceaa7eab020"
# Sites start well before the simulated days: Matomo reports nothing before a site's start date.
start_date="2026-01-01"

if [[ ! -e /etc/offkeep-lab-vm ]]; then
  echo "Refusing to run: /etc/offkeep-lab-vm not found. Run this inside the lab VM." >&2
  exit 1
fi

# shellcheck source=/dev/null
source "$repo/lab/apps/accounts.env"

mkdir -p "$state"
cd "$here"
dc() { docker compose --project-directory "$here" "$@"; }
jar="$(mktemp)"
trap 'rm -f "$jar"' EXIT
step() { # action [curl args...]: one installer step; fails unless Matomo answers 200 or 302
  local action="$1"; shift
  local code
  code="$(curl -sS -b "$jar" -c "$jar" -o /dev/null -w '%{http_code}' "$@" \
    "$url/index.php?action=$action&module=Installation")"
  [[ "$code" == 200 || "$code" == 302 ]] || { echo "Installer step $action: HTTP $code" >&2; exit 1; }
}
api() { # method [curl args...]: a Matomo API call with the token, printing JSON
  curl -sS -X POST "$url/index.php" --data-urlencode module=API --data-urlencode format=json \
    --data-urlencode "token_auth=$token" --data-urlencode "method=$1" "${@:2}"
}

in_official() { # command: run in the official image with the state folder at /state
  docker run --rm --entrypoint sh -v "$state:/state" "$official" -c "$1"
}

echo "Removing any earlier state"
dc down --volumes --remove-orphans --timeout 30
docker pull --quiet "$official" >/dev/null
in_official 'rm -rf /state/html'  # owned by the container's www-data
rm -f "$state/auth.ini" "$state/import_logs.py"

echo "Pulling MariaDB and building the slim Matomo image"
dc pull --quiet --ignore-buildable
dc build --quiet

echo "Copying Matomo's code into the code folder, English translations only"
# The other languages are a large part of the code. Do not delete plugins: archiving needs them.
in_official 'cp -a /usr/src/matomo /state/html && cd /state/html \
  && find lang plugins -path "*/lang/*.json" ! -name en.json -delete \
  && chown -R www-data:www-data /state/html'

echo "Starting Caddy (it serves Matomo) and the stack"
docker compose --project-directory "$here/../caddy" up --detach --wait --force-recreate
dc up --detach --wait --wait-timeout 300

echo "Installing Matomo through its web installer (default choices)"
step welcome
step systemCheck
step databaseSetup
step databaseSetup -X POST --data-urlencode host=db --data-urlencode username=matomo \
  --data-urlencode password=lab-db-test-only --data-urlencode dbname=matomo \
  --data-urlencode tables_prefix=matomo_ --data-urlencode 'adapter=PDO\MYSQL' \
  --data-urlencode schema=Mariadb --data-urlencode 'submit=Next »'
step tablesCreation
step setupSuperUser
# The two newsletter boxes are unticked by default and stay unticked.
step setupSuperUser -X POST --data-urlencode "login=$LAB_ADMIN_USER" \
  --data-urlencode "password=$LAB_ADMIN_PASSWORD" --data-urlencode "password_bis=$LAB_ADMIN_PASSWORD" \
  --data-urlencode "email=$LAB_ADMIN_EMAIL" --data-urlencode 'submit=Next »'
step firstWebsiteSetup
step firstWebsiteSetup -X POST --data-urlencode 'siteName=Offkeep hotspot' \
  --data-urlencode url=http://kiwix.lab --data-urlencode timezone=UTC --data-urlencode ecommerce=0 \
  --data-urlencode 'submit=Next »'
site='site_idSite=1&site_name=Offkeep+hotspot'
step "trackingCode&$site"
step "finished&$site"
# The last page's two boxes are ticked by default: set up GeoIP2, and anonymise visitor IPs.
# Lean configuration: GeoIP2 is unticked. It downloads a large location database, and hotspot
# visitors have private LAN addresses that no location database can place.
step "finished&$site" -X POST --data-urlencode anonymise_ip=1 \
  --data-urlencode 'submit=Continue to Matomo »'

echo "Creating an API token for the log importer"
token="$(curl -sS -X POST "$url/index.php" --data-urlencode module=API --data-urlencode format=json \
  --data-urlencode method=UsersManager.createAppSpecificTokenAuth \
  --data-urlencode "userLogin=$LAB_ADMIN_USER" --data-urlencode "passwordConfirmation=$LAB_ADMIN_PASSWORD" \
  --data-urlencode description=offkeep-log-import | python3 -c 'import json, sys; print(json.load(sys.stdin)["value"])')"
(umask 077; printf '[auth]\ntoken_auth = %s\n' "$token" > "$state/auth.ini")

echo "Applying the documented offline setting"
dc exec -T -u www-data matomo php /var/www/html/console config:set \
  --section=General --key=enable_internet_features --value=0 >/dev/null

echo "Configuring the sites"
# Site 1 (created by the installer) receives the stock import with default settings.
api SitesManager.updateSite --data-urlencode idSite=1 --data-urlencode "startDate=$start_date" >/dev/null
# Site 2 receives the import with Matomo's documented options. Kiwix's search parameter is
# 'pattern', which is not in Matomo's default site-search parameters.
api SitesManager.addSite --data-urlencode 'siteName=Offkeep hotspot (documented options)' \
  --data-urlencode 'urls[]=http://kiwix.lab' --data-urlencode timezone=UTC \
  --data-urlencode "startDate=$start_date" --data-urlencode searchKeywordParameters=pattern >/dev/null
# Site 3: the same, for the batch-mode phase (stack stopped between scheduled imports).
api SitesManager.addSite --data-urlencode 'siteName=Offkeep hotspot (batch mode)' \
  --data-urlencode 'urls[]=http://kiwix.lab' --data-urlencode timezone=UTC \
  --data-urlencode "startDate=$start_date" --data-urlencode searchKeywordParameters=pattern >/dev/null
sites="$(api SitesManager.getSitesIdWithAdminAccess)"
[[ "$sites" == "[1,2,3]" ]] || { echo "Unexpected sites: $sites" >&2; exit 1; }

echo "Copying this Matomo version's log importer"
cp "$state/html/misc/log-analytics/import_logs.py" "$state/import_logs.py"

echo "Checking the API"
api API.getMatomoVersion
echo
echo "Matomo ready at $url"
