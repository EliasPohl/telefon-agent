# oasis rofl build scheitert unter Windows ('\src' kein absoluter Pfad). Umweg: Linux-CLI im
# rofl-dev-Container, Docker-Socket des Hosts, Projekt unter dem Pfad, den Docker Desktop selbst sieht.
# Braucht C:\Brain\oasis-linux (Linux-Oasis-CLI 0.25.0 + statisches docker-Binary). Kein Wallet noetig.
$ErrorActionPreference = 'Stop'
$p = '/run/desktop/mnt/host/c/Brain/telefon-agent'
docker run --platform linux/amd64 --rm `
  -v //var/run/docker.sock:/var/run/docker.sock `
  -v "C:\Brain\telefon-agent:$p" -v 'C:\Brain\oasis-linux:/opt/w' -w $p `
  --entrypoint sh ghcr.io/oasisprotocol/rofl-dev:main `
  -c 'export PATH=/opt/w:$PATH; /opt/w/oasis_cli_0.25.0_linux_amd64/oasis rofl build'
if ($LASTEXITCODE -ne 0) { throw "rofl build fehlgeschlagen ($LASTEXITCODE)" }
