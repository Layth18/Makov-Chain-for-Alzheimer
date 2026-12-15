#!/usr/bin/env bash
# =============================================================================
# Mock Fabric network for the clinic station (development and demonstration only)
# =============================================================================
# Starts fabric-samples/test-network with certificate authorities (one CA per
# organisation, so doctors can be enrolled with their own identity) and deploys
# the TransitionContract chaincode. Run it on Linux or in WSL, with Docker running:
#
#   ./clinic-network.sh up       fresh network + chaincode (deletes the previous ledger)
#   ./clinic-network.sh down     stop and remove everything
#
# Then, from the clinic machine:
#   node gateway-client/clinic.js init-ledger           # Org1 doctors may write
#   python -m clinic.setup_dev                          # mock doctors + mock patients
#
# A real clinic does not use this script: it joins (or runs) a production Fabric
# network with its own CA, and sets the variables listed in gateway-client/fabric.js.
#
#   FABRIC_BIN   folder holding peer, configtxgen, fabric-ca-client ... (Linux builds)
#                default: ~/fabric-samples/bin, then fabric-samples/bin next to this script
# =============================================================================
set -euo pipefail

HERE=$(cd "$(dirname "$0")" && pwd)
TEST_NETWORK="$HERE/fabric-samples/test-network"
CC_NAME=${CC_NAME:-transitioncc}
CC_VERSION=${CC_VERSION:-3.0}

for dir in "${FABRIC_BIN:-}" "$HOME/fabric-samples/bin" "$HERE/fabric-samples/bin"; do
    if [ -n "$dir" ] && [ -x "$dir/fabric-ca-client" ] && [ -x "$dir/peer" ]; then
        export PATH="$dir:$PATH"
        break
    fi
done
for tool in peer configtxgen fabric-ca-client docker; do
    command -v "$tool" >/dev/null || { echo "missing $tool: set FABRIC_BIN (Fabric 2.5 + Fabric CA 1.5 binaries)" >&2; exit 1; }
done
docker info >/dev/null 2>&1 || { echo "Docker is not running" >&2; exit 1; }

cd "$TEST_NETWORK"

case "${1:-up}" in
    up)
        ./network.sh down
        ./network.sh up createChannel -ca -c mychannel

        # Package a clean copy: the local node_modules and tests are not chaincode.
        pkg=$(mktemp -d)
        trap 'rm -rf "$pkg"' EXIT
        cp -r "$HERE/chaincode/transitionContract/index.js" "$HERE/chaincode/transitionContract/lib" \
              "$HERE/chaincode/transitionContract/package.json" "$pkg/"
        ./network.sh deployCC -c mychannel -ccn "$CC_NAME" -ccp "$pkg" -ccl javascript -ccv "$CC_VERSION" -ccs 1

        # Docker Desktop's VM clock can step backwards during the deployment. Gossip
        # orders a peer's status messages by wall-clock time, so the other organisation
        # then ignores the "chaincode installed" news and the gateway reports
        # "required chaincodes are not installed on sufficient peers". A restart gives
        # each peer a fresh gossip incarnation (ledgers are kept in Docker volumes).
        docker restart peer0.org1.example.com peer0.org2.example.com >/dev/null
        sleep 15

        echo
        echo "Network up. Next: node gateway-client/clinic.js init-ledger"
        ;;
    down)
        ./network.sh down
        ;;
    *)
        echo "usage: $0 up|down" >&2
        exit 1
        ;;
esac
