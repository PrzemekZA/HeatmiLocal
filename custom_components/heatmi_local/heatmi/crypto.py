
"""Cryptographic functions for Tuya protocols."""

import hashlib
import hmac
import secrets
import zlib

from cryptography.hazmat.primitives import padding
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM


class TuyaCrypto:
    """Cryptographic operations used by Tuya devices."""

    @staticmethod
    def random_bytes(length: int) -> bytes:
        """Generate cryptographically secure random bytes."""

        return secrets.token_bytes(length)

    @staticmethod
    def hmac_sha256(key: bytes, data: bytes) -> bytes:
        """Calculate HMAC-SHA256."""

        return hmac.digest(key, data, hashlib.sha256)

    @staticmethod
    def xor(first: bytes, second: bytes) -> bytes:
        """Perform XOR on two equally sized byte sequences."""

        if len(first) != len(second):
            raise ValueError("Byte sequences must have the same length.")

        return bytes(a ^ b for a, b in zip(first, second, strict=True))

    @staticmethod
    def encrypt_gcm(key: bytes, nonce: bytes, data: bytes, aad: bytes | None = None) -> bytes:
        """Encrypt data using AES-GCM with a 128-bit authentication tag."""

        return AESGCM(key).encrypt(nonce, data, aad)

    @staticmethod
    def decrypt_gcm(key: bytes, nonce: bytes, data: bytes, aad: bytes | None = None) -> bytes:
        """Decrypt and authenticate AES-GCM data."""

        return AESGCM(key).decrypt(nonce, data, aad)

    @staticmethod
    def encrypt_ecb(key: bytes, data: bytes) -> bytes:
        """Encrypt data using AES-ECB with PKCS7 padding."""

        padder = padding.PKCS7(128).padder()
        padded_data = padder.update(data) + padder.finalize()

        cipher = Cipher(algorithms.AES(key), modes.ECB())
        encryptor = cipher.encryptor()

        return encryptor.update(padded_data) + encryptor.finalize()

    @staticmethod
    def decrypt_ecb(key: bytes, data: bytes) -> bytes:
        """Decrypt AES-ECB data and remove PKCS7 padding."""

        cipher = Cipher(algorithms.AES(key), modes.ECB())
        decryptor = cipher.decryptor()

        padded_data = decryptor.update(data) + decryptor.finalize()

        unpadder = padding.PKCS7(128).unpadder()

        return unpadder.update(padded_data) + unpadder.finalize()

    @staticmethod
    def crc32(data: bytes, offset: int = 0, length: int | None = None) -> int:
        """Calculate standard CRC32 for a selected byte range."""

        if length is None:
            length = len(data) - offset

        if offset < 0 or length < 0 or offset + length > len(data):
            raise ValueError("Invalid CRC32 data range.")

        return zlib.crc32(data[offset:offset + length]) & 0xFFFFFFFF
