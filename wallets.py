import hashlib
import base58
import nacl.signing
from eth_account import Account
from cryptography.hazmat.primitives.asymmetric.ec import SECP256K1, generate_private_key
from cryptography.hazmat.backends import default_backend


def generate_eth_wallet() -> dict:
    acct = Account.create()
    return {
        "address": acct.address,
        "private_key": acct.key.hex(),
    }


def generate_ltc_wallet() -> dict:
    priv_key = generate_private_key(SECP256K1(), default_backend())
    priv_bytes = priv_key.private_numbers().private_value.to_bytes(32, "big")

    pub = priv_key.public_key().public_numbers()
    prefix = b"\x02" if pub.y % 2 == 0 else b"\x03"
    compressed = prefix + pub.x.to_bytes(32, "big")

    sha = hashlib.sha256(compressed).digest()
    rmd = hashlib.new("ripemd160", sha).digest()

    versioned = b"\x30" + rmd
    checksum = hashlib.sha256(hashlib.sha256(versioned).digest()).digest()[:4]
    address = base58.b58encode(versioned + checksum).decode()

    wif_raw = b"\xb0" + priv_bytes + b"\x01"
    wif_check = hashlib.sha256(hashlib.sha256(wif_raw).digest()).digest()[:4]
    wif = base58.b58encode(wif_raw + wif_check).decode()

    return {"address": address, "private_key": wif}


def generate_sol_wallet() -> dict:
    sk = nacl.signing.SigningKey.generate()
    vk = sk.verify_key
    address = base58.b58encode(bytes(vk)).decode()
    private_key = base58.b58encode(bytes(sk) + bytes(vk)).decode()
    return {"address": address, "private_key": private_key}


def generate_wallet(symbol: str) -> dict:
    if symbol == "ETH":
        return generate_eth_wallet()
    if symbol == "LTC":
        return generate_ltc_wallet()
    if symbol == "SOL":
        return generate_sol_wallet()
    raise ValueError(f"Unsupported coin: {symbol}")
