<?php
/** Verify the WordPress transient calls made by the plugin cache. */

declare(strict_types=1);

define('ABSPATH', __DIR__);

$GLOBALS['cache_transients'] = ['other_plugin_product' => ['name' => 'Other product']];
$GLOBALS['cache_options'] = [];
$GLOBALS['cache_expirations'] = [];
$GLOBALS['cache_option_writes'] = [];

function get_transient(string $key)
{
    return $GLOBALS['cache_transients'][$key] ?? false;
}

function set_transient(string $key, $value, int $expiration): bool
{
    $GLOBALS['cache_transients'][$key] = $value;
    $GLOBALS['cache_expirations'][$key] = $expiration;
    return true;
}

function delete_transient(string $key): bool
{
    unset($GLOBALS['cache_transients'][$key]);
    return true;
}

function get_option(string $key, $default)
{
    return $GLOBALS['cache_options'][$key] ?? $default;
}

function update_option(string $key, $value, bool $autoload): bool
{
    $GLOBALS['cache_options'][$key] = $value;
    $GLOBALS['cache_option_writes'][] = [$key, $autoload];
    return true;
}

function delete_option(string $key): bool
{
    unset($GLOBALS['cache_options'][$key]);
    return true;
}

require_once __DIR__ . '/bootstrap-assert.php';
require_once __DIR__ . '/../includes/class-aiol-cache.php';

$cache = new AIOL_Cache();
T::is($cache->get('product'), false, 'Missing products trigger a cache miss');
$GLOBALS['cache_options']['aiol_cache_keys'] = 'corrupt index';
$cache->set('product', ['name' => 'Saffron']);
$cache->set('offer', ['in_stock' => true], AIOL_Cache::TTL_VOLATILE);
$cache->set('offer', ['in_stock' => false], AIOL_Cache::TTL_VOLATILE);

T::is($cache->get('product'), ['name' => 'Saffron'], 'Stable identity can be reused');
T::is($cache->get('offer'), ['in_stock' => false], 'The latest offer replaces stale stock');
T::is($GLOBALS['cache_expirations'], ['aiol_product' => 3600, 'aiol_offer' => 60],
    'Purchase-facing stock expires sooner than product identity');
T::is($GLOBALS['cache_options']['aiol_cache_keys'], ['product', 'offer'],
    'Writing repairs the malformed index and keeps each key once');
T::is($GLOBALS['cache_option_writes'], [['aiol_cache_keys', false], ['aiol_cache_keys', false]],
    'Index updates are not autoloaded and rewriting existing keys leaves the index alone');

$cache->forget('offer');
T::is($cache->get('offer'), false, 'Forgetting an offer immediately invalidates it');
T::is($cache->get('product'), ['name' => 'Saffron'], 'Offer invalidation leaves product identity intact');

AIOL_Cache::flush_all();
T::is($cache->get('product'), false, 'Flushing removes indexed product data');
T::is($GLOBALS['cache_options'], [], 'Flushing clears the index option');
T::is($GLOBALS['cache_transients'], ['other_plugin_product' => ['name' => 'Other product']],
    'Flushing never removes another plugin transient');

$GLOBALS['cache_options']['aiol_cache_keys'] = 'corrupt index';
AIOL_Cache::flush_all();
T::is($GLOBALS['cache_options'], [], 'Flushing can recover from a malformed index safely');
T::is($GLOBALS['cache_transients'], ['other_plugin_product' => ['name' => 'Other product']],
    'Malformed metadata cannot broaden deletion');

// Uninstall must still see keys written after deactivation.
function plugin_dir_path(string $file): string
{
    return dirname($file) . '/';
}

define('WP_UNINSTALL_PLUGIN', 'ai-operating-layer/ai-operating-layer.php');
$cache->set('late', 'private');
$GLOBALS['cache_options']['aiol_core_token'] = 'aiol_test_example';
require __DIR__ . '/../uninstall.php';
T::is($cache->get('late'), false, 'Uninstall invalidates all indexed data');
T::is($GLOBALS['cache_options'], [], 'Uninstall clears the index and credentials');
T::is($GLOBALS['cache_transients'], ['other_plugin_product' => ['name' => 'Other product']],
    'Uninstall preserves unrelated cache data');

exit(T::report('Cache'));
