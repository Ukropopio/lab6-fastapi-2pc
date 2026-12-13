#!/bin/bash

SHOP="http://localhost:8080"
WAREHOUSE="http://172.31.44.205:8081"
BANK="http://172.31.40.114:8082"

check() {
    echo "Checking $1..."
    curl -fsS --connect-timeout 5 "$2/health" || {
        echo "$1 FAILED"
        return 1
    }
    echo ""
    echo "$1 OK"
    echo "----------------------"
}

check SHOP "$SHOP" &&
check WAREHOUSE "$WAREHOUSE" &&
check BANK "$BANK"