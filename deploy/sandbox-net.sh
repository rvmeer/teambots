#!/bin/sh
# Isolates the project containers (network tb-sandbox, bridge br-tbsandbox). Idempotent; runs at boot
# after Docker (teambots-net.service) and on every deploy.
#  - no traffic between project containers (enable_icc=false)
#  - no Azure instance metadata (managed identity) and no Azure WireServer except DNS
#  - no traffic to the app network (tb-app), the VNet, or the VM itself, except the app's bridge for coding
#    agents (tcp/8091, published on the gateway 172.30.0.1 and forwarded to the app)
# On a separate sandbox host (docker-compose.sandbox-host.yml) the app and its bridge live elsewhere:
#  - TB_BRIDGE_HOST: private IP of the app host; only tcp/8091 there is allowed
#  - TB_SANDBOX_DENY_NETS: extra networks to block, space separated (e.g. the WireGuard subnet, Hetzner's private
#    network); the bridge exception above still applies
set -eu
NET=tb-sandbox
BR=br-tbsandbox
docker network inspect "$NET" >/dev/null 2>&1 || docker network create --driver bridge \
  -o com.docker.network.bridge.name="$BR" -o com.docker.network.bridge.enable_icc=false \
  --subnet 172.30.0.0/16 "$NET"

rule() { iptables -C "$@" 2>/dev/null || iptables -I "$@"; }
# Inserted at the top in reverse order, so the DNS exception ends up before the drops.
rule DOCKER-USER -i "$BR" -d 169.254.169.254 -j DROP
rule DOCKER-USER -i "$BR" -d 172.31.0.0/16 -j DROP
rule DOCKER-USER -i "$BR" -d 172.31.0.0/16 -p tcp --dport 8091 -j ACCEPT
rule DOCKER-USER -o "$BR" -m conntrack --ctstate RELATED,ESTABLISHED -j ACCEPT
rule DOCKER-USER -i "$BR" -d 10.60.0.0/16 -j DROP
for net in ${TB_SANDBOX_DENY_NETS:-}; do
  rule DOCKER-USER -i "$BR" -d "$net" -j DROP
done
if [ -n "${TB_BRIDGE_HOST:-}" ]; then
  rule DOCKER-USER -i "$BR" -d "$TB_BRIDGE_HOST" -p tcp --dport 8091 -j ACCEPT
fi
rule DOCKER-USER -i "$BR" -d 168.63.129.16 -j DROP
rule DOCKER-USER -i "$BR" -d 168.63.129.16 -p udp --dport 53 -j ACCEPT
rule DOCKER-USER -i "$BR" -d 168.63.129.16 -p tcp --dport 53 -j ACCEPT
rule INPUT -i "$BR" -j DROP
echo "tb-sandbox isolated"
