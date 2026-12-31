import ipaddress

import pytest

from app.ingestion.url_source import UrlRejected, _is_forbidden_ip, validate_url


@pytest.mark.parametrize(
    ('address', 'reason'),
    [
        ('169.254.169.254', 'cloud metadata endpoint'),
        ('fd00:ec2::254', 'cloud metadata endpoint'),
        ('100.100.100.200', 'cloud metadata endpoint'),
        ('192.0.0.192', 'cloud metadata endpoint'),
        ('0.0.0.0', 'unspecified address'),
        ('::', 'unspecified address'),
        ('127.1.2.3', 'loopback address'),
        ('::1', 'loopback address'),
        ('169.254.1.1', 'link-local address'),
        ('fe80::1', 'link-local address'),
        ('224.0.0.0', 'multicast address'),
        ('ff02::1', 'multicast address'),
        ('::ffff:127.0.0.1', 'IPv4-mapped loopback address'),
        ('10.0.0.1', 'private network address'),
        ('172.16.0.1', 'private network address'),
        ('192.168.1.1', 'private network address'),
        ('fd00::1', 'private network address'),
        ('4000::1', 'reserved address'),
        ('fec0::1', 'site-local address'),
        ('93.184.216.34', None),
        ('2606:2800:220:1:248:1893:25c8:1946', None),
    ],
)
def test_ip_classification_reports_the_policy_reason(address, reason):
    assert _is_forbidden_ip(ipaddress.ip_address(address)) == reason


@pytest.mark.parametrize(
    ('address', 'reason'),
    [
        ('100.63.255.255', None),
        ('100.64.0.0', 'carrier-grade NAT address'),
        ('100.127.255.255', 'carrier-grade NAT address'),
        ('100.128.0.0', None),
    ],
)
def test_carrier_grade_nat_range_is_inclusive(address, reason):
    assert _is_forbidden_ip(ipaddress.IPv4Address(address)) == reason


def test_mapped_public_ipv4_falls_through_to_ipv6_policy():
    address = ipaddress.IPv6Address('::ffff:93.184.216.34')
    assert _is_forbidden_ip(address.ipv4_mapped) is None
    # The runtime's IPv6 reserved classification determines the final result.
    expected = 'reserved address' if address.is_reserved else None
    assert _is_forbidden_ip(address) == expected


@pytest.mark.parametrize(
    ('url', 'expected'),
    [
        ('http://example.test', ('example.test', 80, 'http')),
        ('HTTPS://EXAMPLE.TEST/path?q=value#part', ('example.test', 443, 'https')),
        ('https://example.test:80/', ('example.test', 80, 'https')),
        ('http://example.test:443/', ('example.test', 443, 'http')),
        ('http://example.test:8080/', ('example.test', 8080, 'http')),
        ('https://[2001:DB8::1]:8443/', ('2001:db8::1', 8443, 'https')),
    ],
)
def test_validate_url_returns_normalized_connection_fields(url, expected):
    assert validate_url(url) == expected


@pytest.mark.parametrize(
    ('url', 'reason'),
    [
        ('', 'URL is empty or exceeds 2048 characters'),
        ('http:///path', 'URL has no hostname'),
        ('https://:443/path', 'URL has no hostname'),
        ('https://example.test:abc/', 'URL is malformed'),
        ('https://example.test:65536/', 'URL is malformed'),
        ('https://example.test:-1/', 'URL is malformed'),
        ('https://[2001:db8::1/', 'URL is malformed'),
        ('https://[not-an-ip]/', 'URL is malformed'),
        ('file:///example', "Scheme 'file' is not permitted; only http and https are fetched"),
        ('ftp://example.test/', "Scheme 'ftp' is not permitted; only http and https are fetched"),
        ('gopher://example.test/', "Scheme 'gopher' is not permitted; only http and https are fetched"),
        ('http://sample-user@example.test/', 'URLs containing credentials are not accepted'),
        ('http://:sample-password@example.test/', 'URLs containing credentials are not accepted'),
        ('http://sample-user:sample-password@example.test/', 'URLs containing credentials are not accepted'),
        ('http://example.test:22/', 'Port 22 is not permitted'),
        ('https://example.test:65535/', 'Port 65535 is not permitted'),
    ],
)
def test_validate_url_rejects_bad_structure_or_policy(url, reason):
    with pytest.raises(UrlRejected) as caught:
        validate_url(url)

    error = caught.value
    assert str(error) == reason
    assert error.state == 'blocked'
    assert error.retryable is False
    assert error.status_code is None
    if reason == 'URL is malformed':
        assert error.__suppress_context__ is True


def test_validate_url_enforces_inclusive_length_limit():
    prefix = 'https://example.test/'
    at_limit = prefix + 'a' * (2048 - len(prefix))
    assert validate_url(at_limit) == ('example.test', 443, 'https')

    with pytest.raises(UrlRejected, match='^URL is empty or exceeds 2048 characters$'):
        validate_url(at_limit + 'a')
