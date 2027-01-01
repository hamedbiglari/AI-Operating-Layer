#!/usr/bin/env bash
# Runs only inside the CI container against its private MySQL service.
set -euo pipefail
: "${AIOL_PHP_COVERAGE_DIR:?missing report directory}"
: "${MYSQL_PASSWORD:?missing disposable database password}"
docker-php-ext-install mysqli
apt-get update
apt-get install -y --no-install-recommends unzip
mkdir /tmp/aiol-site
cd /tmp/aiol-site
wp() {
    php -d memory_limit=512M /tmp/wp-cli.phar --allow-root "$@"
}
wp core download
wp config create --dbname=aiol_wp_ci --dbuser=aiol_ci --dbpass="$MYSQL_PASSWORD" --dbhost=mysql --skip-check
wp core install --url=http://127.0.0.1 --title=AIOL --admin_user=shopadmin \
    --admin_password="$(php -r 'echo bin2hex(random_bytes(24));')" \
    --admin_email=admin@example.org --skip-email
wp plugin install woocommerce --activate
ln -s /repo/wordpress-plugin wp-content/plugins/ai-operating-layer
wp plugin activate ai-operating-layer
wp core version
wp plugin list
AIOL_DISPOSABLE_WP=1 php -d memory_limit=512M -d auto_prepend_file=/repo/wordpress-plugin/tests/coverage-prepend.php /tmp/wp-cli.phar --allow-root eval-file /repo/wordpress-plugin/tests/woocommerce-integration.php
test -s "$(find "$AIOL_PHP_COVERAGE_DIR" -name 'wp-cli.phar-*.json' -print -quit)"
