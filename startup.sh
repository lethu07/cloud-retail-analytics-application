#!/bin/sh
set -eu
# Configure App Service's startup command to: bash startup.sh
# No migrations, data replacement, package installation or downloads at startup.
exec gunicorn --bind 0.0.0.0:8000 --workers 1 --threads 2 --timeout 180 src.app:app
