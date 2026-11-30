#!/bin/bash
set -euo pipefail

# The hosted image adds this unrelated feed, whose HTTP 403 responses block APT.
# All DynLex dependencies come from the Ubuntu and LLVM package repositories.
sudo rm -f /etc/apt/sources.list.d/microsoft-prod.list
