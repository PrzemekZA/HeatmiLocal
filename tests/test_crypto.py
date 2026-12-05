
"""Tests for Tuya cryptographic functions."""

import pytest

from cryptography.exceptions import InvalidTag

from custom_components.heatmi_local.heatmi.crypto import TuyaCrypto


TEST_KEY = b"0123456789abcdef"
TEST_NONCE = bytes(12)


def test_random_bytes_length():
    result = TuyaCrypto.random_bytes(16)

    assert isinstance(result, bytes)
    assert len(result) == 16


def test_random_bytes_empty():
    assert TuyaCrypto.random_bytes(0) == b""


def test_hmac_sha256():
    key = bytes.fromhex("0b" * 20)
    data = b"Hi There"

    expected = bytes.fromhex(
        "b0344c61d8db38535ca8afceaf0bf12b"
        "881dc200c9833da726e9376c2e32cff7"
    )

    assert TuyaCrypto.hmac_sha256(key, data) == expected


def test_xor():
    first = bytes.fromhex("12345678")
    second = bytes.fromhex("FFFFFFFF")

    expected = bytes.fromhex("EDCBA987")

    assert TuyaCrypto.xor(first, second) == expected


def test_xor_empty():
    assert TuyaCrypto.xor(b"", b"") == b""


def test_xor_invalid_length():
    with pytest.raises(ValueError):
        TuyaCrypto.xor(b"\x01", b"\x01\x02")


@pytest.mark.parametrize("data", [
    b"",
    b"test",
    bytes(15),
    bytes(16),
    bytes(17),
    bytes(range(256)),
])
def test_ecb_roundtrip(data):
    encrypted = TuyaCrypto.encrypt_ecb(TEST_KEY, data)
    decrypted = TuyaCrypto.decrypt_ecb(TEST_KEY, encrypted)

    assert decrypted == data
    assert len(encrypted) % 16 == 0
    assert len(encrypted) > len(data)


def test_ecb_known_vector():
    key = bytes.fromhex("000102030405060708090a0b0c0d0e0f")
    data = bytes.fromhex("00112233445566778899aabbccddeeff")

    expected_first_block = bytes.fromhex(
        "69c4e0d86a7b0430d8cdb78070b4c55a"
    )

    encrypted = TuyaCrypto.encrypt_ecb(key, data)

    assert encrypted[:16] == expected_first_block
    assert len(encrypted) == 32
    assert TuyaCrypto.decrypt_ecb(key, encrypted) == data


def test_ecb_invalid_key():
    with pytest.raises(ValueError):
        TuyaCrypto.encrypt_ecb(b"short", b"test")


def test_ecb_invalid_ciphertext():
    with pytest.raises(ValueError):
        TuyaCrypto.decrypt_ecb(TEST_KEY, b"\x01\x02\x03")


def test_gcm_roundtrip():
    data = b"Tuya protocol test"

    encrypted = TuyaCrypto.encrypt_gcm(TEST_KEY, TEST_NONCE, data)
    decrypted = TuyaCrypto.decrypt_gcm(TEST_KEY, TEST_NONCE, encrypted)

    assert decrypted == data
    assert len(encrypted) == len(data) + 16


def test_gcm_with_aad():
    data = b"Tuya protocol test"
    aad = b"Additional authenticated data"

    encrypted = TuyaCrypto.encrypt_gcm(TEST_KEY, TEST_NONCE, data, aad)
    decrypted = TuyaCrypto.decrypt_gcm(TEST_KEY, TEST_NONCE, encrypted, aad)

    assert decrypted == data


def test_gcm_known_vector():
    key = bytes(16)
    nonce = bytes(12)
    data = bytes(16)

    expected = bytes.fromhex(
        "0388dace60b6a392f328c2b971b2fe78"
        "ab6e47d42cec13bdf53a67b21257bddf"
    )

    encrypted = TuyaCrypto.encrypt_gcm(key, nonce, data)

    assert encrypted == expected
    assert TuyaCrypto.decrypt_gcm(key, nonce, encrypted) == data


def test_gcm_invalid_tag():
    encrypted = bytearray(
        TuyaCrypto.encrypt_gcm(TEST_KEY, TEST_NONCE, b"test")
    )

    encrypted[-1] ^= 0xFF

    with pytest.raises(InvalidTag):
        TuyaCrypto.decrypt_gcm(TEST_KEY, TEST_NONCE, bytes(encrypted))


def test_gcm_invalid_aad():
    encrypted = TuyaCrypto.encrypt_gcm(
        TEST_KEY, TEST_NONCE, b"test", b"correct"
    )

    with pytest.raises(InvalidTag):
        TuyaCrypto.decrypt_gcm(
            TEST_KEY, TEST_NONCE, encrypted, b"incorrect"
        )


def test_crc32_known_vector():
    assert TuyaCrypto.crc32(b"123456789") == 0xCBF43926


def test_crc32_empty():
    assert TuyaCrypto.crc32(b"") == 0


def test_crc32_offset_and_length():
    data = b"ABC123456789XYZ"

    assert TuyaCrypto.crc32(data, 3, 9) == 0xCBF43926


def test_crc32_offset_only():
    data = b"ABC123456789"

    assert TuyaCrypto.crc32(data, 3) == 0xCBF43926


@pytest.mark.parametrize("offset,length", [
    (-1, 1),
    (0, -1),
    (0, 100),
    (100, 1),
])
def test_crc32_invalid_range(offset, length):
    with pytest.raises(ValueError):
        TuyaCrypto.crc32(b"test", offset, length)
