<?php
/** Collect raw Xdebug counters from the standalone suite and WordPress integration. */

$coverageDirectory = getenv('AIOL_PHP_COVERAGE_DIR');
if ($coverageDirectory === false || !is_dir($coverageDirectory)) {
    throw new RuntimeException('AIOL_PHP_COVERAGE_DIR must be an existing directory.');
}
if (!function_exists('xdebug_start_code_coverage') || !in_array('coverage', xdebug_info('mode'), true)) {
    throw new RuntimeException('Xdebug coverage mode must be enabled.');
}

if (getenv('AIOL_DISPOSABLE_WP') === '1') {
    // Do not load WordPress and WooCommerce internals into the plugin report.
    xdebug_set_filter(XDEBUG_FILTER_CODE_COVERAGE, XDEBUG_PATH_INCLUDE, [dirname(__DIR__) . '/']);
}
xdebug_start_code_coverage(XDEBUG_CC_UNUSED | XDEBUG_CC_DEAD_CODE | XDEBUG_CC_BRANCH_CHECK);
register_shutdown_function(static function () use ($coverageDirectory): void {
    $path = $coverageDirectory . '/' . basename($_SERVER['SCRIPT_FILENAME']) . '-' . getmypid() . '.json';
    $coverage = json_encode(xdebug_get_code_coverage(), JSON_THROW_ON_ERROR);
    if (file_put_contents($path, $coverage . PHP_EOL) === false) {
        throw new RuntimeException('Unable to write the Xdebug coverage artifact.');
    }
});
