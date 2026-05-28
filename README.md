# Sortly Daily CSV Export for Railway

This pulls Sortly inventory, creates a daily CSV, and uploads it to FTP/FTPS.

## Railway start command

python export_sortly_to_ftp.py

## Required Railway variables

SORTLY_SECRET_KEY=your_sortly_secret_key

FTP_ENABLED=true
FTP_PROTOCOL=ftps
FTP_HOST=ftp.yoursite.com
FTP_PORT=21
FTP_USERNAME=your_username
FTP_PASSWORD=your_password
FTP_REMOTE_DIR=/inventory

## Optional variables

SORTLY_API_BASE=https://api.sortly.co
SORTLY_PER_PAGE=100
SORTLY_INCLUDE=custom_attributes,photos,options
CSV_PREFIX=sortly-inventory
FTP_UPLOAD_LATEST=true

## Railway cron

Use Railway Cron/Scheduled Deployments to run daily.

Recommended:
Daily around 1:00 AM America/Chicago.

If Railway asks for cron syntax:
0 1 * * *

## Output files

sortly-inventory-YYYY-MM-DD.csv
sortly-inventory-latest.csv

## Notes

Sortly API access is Enterprise-only. If Sortly returns 401/403, confirm your account has Public API access and that you used the Secret Key, not the Public Key.
