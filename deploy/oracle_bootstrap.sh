#!/usr/bin/env bash
# Run ONCE on the new Oracle VM (Ubuntu 24.04 ARM64), as the default user with sudo:
#   bash oracle_bootstrap.sh
# Installs Docker, makes /srv/imgsearch (code, filled by the GitHub deploy) and /srv/imgsearch-data (data, filled by
# push_data.sh from the offline machine), and writes deploy/oracle.env with fresh passwords (mode 600).
# The Cloudflare tunnel token is the one value to paste by hand afterwards.
set -euo pipefail
sudo apt-get update -y
sudo apt-get install -y ca-certificates curl rsync
if ! command -v docker >/dev/null; then
  curl -fsSL https://get.docker.com | sudo sh
  sudo usermod -aG docker "$USER"
fi
sudo mkdir -p /srv/imgsearch/deploy /srv/imgsearch-data
sudo chown -R "$USER":"$USER" /srv/imgsearch /srv/imgsearch-data
env=/srv/imgsearch/deploy/oracle.env
if [ ! -f "$env" ]; then
  pw() { head -c 24 /dev/urandom | base64 | tr -d '/+=' ; }
  neo=$(pw)
  umask 077
  cat > "$env" <<EOF
NEO4J_PASSWORD=$neo
IMGSEARCH_NEO4J_PASSWORD=$neo
POSTGRES_PASSWORD=$(pw)
IMGSEARCH_SERVICE_TOKEN=$(pw)
# Cloudflare Zero Trust -> Networks -> Tunnels -> create tunnel (cloudflared) -> copy the token; public hostname -> http://api:8100
CLOUDFLARE_TUNNEL_TOKEN=
EOF
  echo "wrote $env; paste the Cloudflare tunnel token into it"
fi
echo "done. Log out and in once so the docker group applies."
