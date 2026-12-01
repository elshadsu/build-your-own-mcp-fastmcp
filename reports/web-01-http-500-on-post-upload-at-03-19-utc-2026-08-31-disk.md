# web-01 HTTP 500 on POST /upload at 03:19 UTC 2026-08-31: disk full

- Severity: high
- Saved: 2026-12-01T06:36:29Z

The customer's error page was an HTTP 500 from POST /upload. PHP-FPM's upload.php (line 14) failed in file_put_contents() with errno=28 'No space left on device', so the web-01 filesystem was full. The logs show no earlier warning and don't say which volume filled or what filled it.

## Evidence

- `vms/web-01/archive/nginx-access-2026-08-31.log.gz` line 1: POST /upload from 172.18.0.12 returned 500 at 03:19:12
- `vms/web-01/archive/nginx-error-2026-08-31.log.gz` line 1: FastCGI stderr: write of 4096 bytes failed, errno=28 No space left on device, upload.php line 14
- `vms/web-01/archive/php-fpm-2026-08-31.log.gz` line 6: php-fpm child 32 logged the same ENOSPC write failure at 03:19:12
