<?php
/** Run with wp eval-file on the CI job's disposable installation only. */
if (!defined('WP_CLI') || !WP_CLI || getenv('AIOL_DISPOSABLE_WP') !== '1' || DB_NAME !== 'aiol_wp_ci') {
    throw new RuntimeException('A disposable CI installation is required.');
}

require_once ABSPATH . 'wp-admin/includes/plugin.php';
$check = static function ($ok, string $message): void {
    if (!$ok) {
        throw new RuntimeException($message);
    }
};
$check(AIOL_WooCommerce::is_woocommerce_active(), 'WooCommerce unavailable');
$check(has_action(AIOL_WooCommerce::CRON_HOOK), 'Deferred offer hook missing');
$credentials = new AIOL_Credentials();
$token = 'aiol_test_' . bin2hex(random_bytes(16));
$check($credentials->save('https://core.invalid/', $token) === true, 'Could not configure plugin');
$bad = $credentials->save('http://localhost.example.org', 'aiol_test_replacement');
$check(is_wp_error($bad) && $bad->get_error_code() === 'aiol_endpoint_insecure', 'Insecure URL accepted');
$check($credentials->get_token() === $token && $credentials->get_endpoint() === 'https://core.invalid', 'Rejected save changed credentials');
$check(!str_contains($credentials->masked_token(), $token), 'Token disclosed');

// Only replace the remote Core boundary. WordPress hooks, product storage,
// credential lookup, request serialization and error handling all run normally.
$offers = [];
add_filter('pre_http_request', static function ($response, $request, $url) use (&$offers, $check, $token) {
    if (!str_starts_with($url, 'https://core.invalid/')) {
        return $response;
    }
    $check($request['headers']['Authorization'] === 'Bearer ' . $token, 'Wrong installation credential');
    $check($request['method'] === 'POST', 'Expected an offer write');
    $check(str_starts_with($url, 'https://core.invalid/api/v1/adapter/commerce/mappings/'), 'Unexpected Core call');
    $offers[$url][] = json_decode($request['body'], true, 512, JSON_THROW_ON_ERROR);
    if (str_ends_with($url, '/offline/offer')) {
        return new WP_Error('http_request_failed', 'Network unavailable');
    }
    return ['response' => ['code' => 200, 'message' => 'OK'], 'body' => '{}', 'headers' => [], 'cookies' => []];
}, 10, 3);

foreach (['offline', 'available'] as $mapping) {
    $product = new WC_Product_Simple();
    $product->set_name('Merchant ' . $mapping);
    $product->set_regular_price('10.50');
    $product->set_manage_stock(true);
    $product->set_stock_quantity(3);
    $id = $product->save();
    $url = "https://core.invalid/api/v1/adapter/commerce/mappings/$mapping/offer";
    $check($id > 0 && !isset($offers[$url]), 'Unmapped product was sent to Core');
    update_post_meta($id, AIOL_WooCommerce::META_MAPPING_ID, $mapping);
    update_post_meta($id, AIOL_WooCommerce::META_SYNC_ERROR, 'old failure');
    $product->set_regular_price('12.75');
    $product->save();
    $saved = wc_get_product($id);
    $check((float) $saved->get_price() === 12.75 && $saved->get_stock_quantity() === 3, 'Local edit lost');
    $check(count($offers[$url] ?? []) === 1, 'Expected one offer per mapped product');
    $offer = $offers[$url][0];
    $check($offer['price'] === 12.75 && $offer['currency'] === get_woocommerce_currency(), 'Incorrect price');
    $check($offer['stock_quantity'] === 3 && $offer['availability'] === 'in_stock', 'Incorrect stock');
    $check(str_starts_with($offer['idempotency_key'], "woo-$id-") && count($offer) === 5, 'Offer scope changed');
    $state = get_post_meta($id, AIOL_WooCommerce::META_SYNC_STATE, true);
    $error = get_post_meta($id, AIOL_WooCommerce::META_SYNC_ERROR, true);
    if ($mapping === 'offline') {
        $check($state === 'failed' && $error !== '' && $error !== 'old failure', 'Outage not recorded');
    } else {
        $check($state === 'synced' && $error === '', 'Successful sync left stale failure');
    }
}
$check(count($offers) === 2, 'Unexpected offer target');

$cache = new AIOL_Cache();
$cache->set('offer', ['price' => 12.75], AIOL_Cache::TTL_VOLATILE);
$check($cache->get('offer') === ['price' => 12.75], 'Transient was not persisted');
set_transient('aiol_unrelated', 'keep', 600);
AIOL_WooCommerce::defer($id);
$check(wp_next_scheduled(AIOL_WooCommerce::CRON_HOOK) !== false, 'No drain scheduled');
deactivate_plugins('ai-operating-layer/ai-operating-layer.php');
$check(!is_plugin_active('ai-operating-layer/ai-operating-layer.php'), 'Plugin still active');
$check($cache->get('offer') === false && get_transient('aiol_unrelated') === 'keep', 'Cache isolation failed');
$check(wp_next_scheduled(AIOL_WooCommerce::CRON_HOOK) === false, 'Drain orphaned');
$check($credentials->get_token() === $token, 'Deactivation erased credentials');
// A concurrent request can populate the cache after deactivation.
$cache->set('late', 'private');
$check(uninstall_plugin('ai-operating-layer/ai-operating-layer.php'), 'Uninstall failed');
$check($cache->get('late') === false && get_transient('aiol_unrelated') === 'keep', 'Uninstall left cached data');
$check(!$credentials->is_configured() && $credentials->get_token() === '', 'Uninstall retained credentials');
WP_CLI::success('Verified WooCommerce offer sync, failure isolation and deactivation');
