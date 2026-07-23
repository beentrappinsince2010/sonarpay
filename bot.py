import asyncio
import html
import json
import os
import re
import struct
import xml.etree.ElementTree as ET
import aiohttp
import discord
import base58
import nacl.signing
from base64 import b64encode
from email.utils import parsedate_to_datetime
from discord import app_commands
from dotenv import load_dotenv
from db import (
    create_ticket, update_ticket, save_guild, get_user_wallet, save_user_wallet,
    tickets, user_wallets, guilds, add_warning, get_warnings, clear_warnings,
    news_posts, news_already_posted, mark_news_posted,
)
from wallets import generate_wallet

load_dotenv()

TOKEN               = os.getenv("DISCORD_TOKEN")
MASTER_SOL_ADDRESS  = os.getenv("MASTER_SOL_ADDRESS")
MASTER_SOL_PRIVKEY  = os.getenv("MASTER_SOL_PRIVATE_KEY")
MASTER_LTC_ADDRESS  = os.getenv("MASTER_LTC_ADDRESS")
MASTER_LTC_PRIVKEY  = os.getenv("MASTER_LTC_PRIVATE_KEY")
MASTER_ETH_ADDRESS  = os.getenv("MASTER_ETH_ADDRESS")
MASTER_ETH_PRIVKEY  = os.getenv("MASTER_ETH_PRIVATE_KEY")
SOL_RPC             = "https://api.mainnet-beta.solana.com"
LAMPORTS_PER_SOL    = 1_000_000_000
BANNER_PATH = os.path.join(os.path.dirname(__file__), "images", "banner.png")

COIN_MAP = {
    "hfhfADNU3A": {"name": "Litecoin", "symbol": "LTC", "coingecko_id": "litecoin"},
    "N5uB7nKgqH": {"name": "Solana",   "symbol": "SOL", "coingecko_id": "solana"},
    "3FfhfkBzdZ": {"name": "Ethereum", "symbol": "ETH", "coingecko_id": "ethereum"},
}

# Admin role allowed to run moderation + ticket management commands.
ADMIN_ROLE_ID = 1518441004104028302

# Auto-posted crypto news drops here.
NEWS_CHANNEL_ID   = 1529726982844055622
NEWS_POLL_SECONDS = 300
NEWS_FEEDS = [
    ("CoinDesk",      "https://www.coindesk.com/arc/outboundfeeds/rss/"),
    ("Cointelegraph", "https://cointelegraph.com/rss"),
    ("Decrypt",       "https://decrypt.co/feed"),
]

# Custom emojis, keyed by coin symbol. Full tag used in message content;
# split id/name used in interactive component options.
COIN_EMOJIS = {
    "ETH": "<:eth:1529721514096722020>",
    "SOL": "<:sol:1529721438037213184>",
    "LTC": "<:ltc:1529721381640732913>",
}
COIN_EMOJI_PARTS = {
    "ETH": {"id": "1529721514096722020", "name": "eth"},
    "SOL": {"id": "1529721438037213184", "name": "sol"},
    "LTC": {"id": "1529721381640732913", "name": "ltc"},
}

# Map coingecko id -> symbol so any price lookup can render the right emoji.
CG_TO_SYMBOL = {c["coingecko_id"]: c["symbol"] for c in COIN_MAP.values()}


def coin_tag(symbol: str) -> str:
    """`<:eth:...> ETH` — emoji + symbol, gracefully degrades if no emoji."""
    emoji = COIN_EMOJIS.get(symbol, "")
    return f"{emoji} {symbol}".strip()

ORDER_PAYLOAD = {
    "flags": 32768,
    "components": [
        {
            "type": 17,
            "components": [
                {
                    "type": 12,
                    "items": [{"media": {"url": "attachment://banner.png"}}]
                },
                {
                    "type": 10,
                    "content": "\n*Purchase crypto with no KYC.*\n\n**Available:**\n• <:ltc:1529721381640732913> Litecoin (LTC)\n• <:sol:1529721438037213184> Solana (SOL)\n• <:eth:1529721514096722020> Ethereum (ETH)\n\n-# 7% Fee • $1 Minimum Purchase"
                },
                {
                    "type": 1,
                    "components": [
                        {
                            "type": 3,
                            "custom_id": "p_315765539706245123",
                            "options": [
                                {"label": "Litecoin", "value": "hfhfADNU3A", "description": "7% Fee",
                                 "emoji": {"id": "1529721381640732913", "name": "ltc"}},
                                {"label": "Solana",   "value": "N5uB7nKgqH", "description": "7% Fee",
                                 "emoji": {"id": "1529721438037213184", "name": "sol"}},
                                {"label": "Ethereum", "value": "3FfhfkBzdZ", "description": "7% Fee",
                                 "emoji": {"id": "1529721514096722020", "name": "eth"}},
                            ],
                            "placeholder": "Choose your crypto",
                            "min_values": 1,
                            "max_values": 1,
                        }
                    ]
                }
            ]
        }
    ]
}

def build_ticket_payload(coin_symbol: str) -> dict:
    return {
        "flags": 32768,
        "components": [
            {
                "type": 17,
                "components": [
                    {
                        "type": 12,
                        "items": [{"media": {"url": "attachment://banner.png"}}]
                    }
                ]
            },
            {
                "type": 10,
                "content": (
                    "## Continue with your purchase.\n"
                    "*Enter the amount you'd like to purchase.*\n\n"
                    f"-# USD (e.g. `39.23` or `$20`) or an exact {coin_symbol} amount (e.g. `0.28372`)."
                )
            }
        ]
    }

LOGO_PATH = os.path.join(os.path.dirname(__file__), "images", "transparent_logo.png")
ZELLE_EMAIL = os.getenv("ZELLE_EMAIL")

WALLET_MENU_PAYLOAD = {
    "flags": 32768,
    "components": [
        {
            "type": 17,
            "components": [
                {
                    "type": 9,
                    "components": [
                        {
                            "type": 10,
                            "content": (
                                "-# SonarPay\n"
                                "# SonarWallet\n"
                                "*Please use the dropdown below to continue.*\n\n"
                                "**If you don't have a wallet yet, simply complete a transaction and one will be automatically assigned to you.**\n\n"
                                "**Need help? [Reach out](https://discord.gg/sonarpay)**"
                            ),
                        }
                    ],
                    "accessory": {
                        "type": 11,
                        "media": {"url": "attachment://transparent_logo.png"},
                    },
                },
                {
                    "type": 1,
                    "components": [
                        {
                            "type": 3,
                            "custom_id": "p_316152184037183489",
                            "min_values": 1,
                            "max_values": 1,
                            "options": [{"label": "View Wallets", "value": "iqQCvpNCME"}],
                        }
                    ],
                },
            ],
        }
    ],
}


def build_wallet_view_payload(sol_addr, ltc_addr, eth_addr) -> dict:
    def fmt(addr): return f"`{addr}`" if addr else "`Not assigned`"

    coin_options = []
    if sol_addr:
        coin_options.append({
            "label": "Solana",
            "value": "oDprKBgqgz",
            "description": "View your Solana balance and transaction history.",
        })
    if ltc_addr:
        coin_options.append({
            "label": "Litecoin",
            "value": "oDprKBgqgzLTC",
            "description": "View your Litecoin balance and transaction history.",
        })
    if eth_addr:
        coin_options.append({
            "label": "Ethereum",
            "value": "oDprKBgqgzETH",
            "description": "View your Ethereum balance and transaction history.",
        })

    components = [
        {
            "type": 9,
            "components": [
                {
                    "type": 10,
                    "content": (
                        "-# SonarPay\n"
                        "# SonarWallet\n\n"
                        f"Solana: {fmt(sol_addr)}\n"
                        f"Litecoin: {fmt(ltc_addr)}\n"
                        f"Ethereum: {fmt(eth_addr)}\n\n"
                        "-# <a:warning:1518557231682162828> If anyone claiming to be a representative of SonarPay asks you to send crypto or reveal sensitive information, it is **not** us.\n"
                        "-# <a:warning:1518557231682162828> We will never ask you to transfer your crypto or share your private keys, passwords, or personal data. Stay safe and protect your assets."
                    ),
                }
            ],
            "accessory": {
                "type": 11,
                "media": {"url": "attachment://transparent_logo.png"},
            },
        },
    ]

    if coin_options:
        components.append({"type": 14, "divider": False})
        components.append({
            "type": 1,
            "components": [
                {
                    "type": 3,
                    "custom_id": "p_316152184037183489",
                    "placeholder": "Select your coin.",
                    "min_values": 1,
                    "max_values": 1,
                    "options": coin_options,
                }
            ],
        })

    return {
        "flags": 32768,
        "components": [{"type": 17, "components": components}],
    }

async def fetch_coin_info(symbol: str, address: str):
    """Returns (balance_crypto, price_usd, change_24h_pct, tx_count)."""
    async with aiohttp.ClientSession() as session:
        if symbol == "SOL":
            async with session.post(SOL_RPC, json={
                "jsonrpc": "2.0", "id": 1, "method": "getBalance", "params": [address]
            }) as r:
                rpc_data = await r.json()
            if "error" in rpc_data:
                raise RuntimeError(f"SOL RPC error: {rpc_data['error']['message']}")
            bal = rpc_data["result"]["value"] / LAMPORTS_PER_SOL

            async with session.post(SOL_RPC, json={
                "jsonrpc": "2.0", "id": 1, "method": "getSignaturesForAddress",
                "params": [address, {"limit": 1000}]
            }) as r:
                sig_data = await r.json()
            tx_count = len(sig_data.get("result", []))
            cg_id = "solana"

        elif symbol == "LTC":
            async with session.get(
                f"https://api.blockcypher.com/v1/ltc/main/addrs/{address}/balance"
            ) as r:
                data = await r.json()
            if "error" in data:
                raise RuntimeError(f"LTC API error: {data['error']}")
            bal      = data.get("balance", 0) / 1e8
            tx_count = data.get("n_tx", 0)
            cg_id    = "litecoin"

        elif symbol == "ETH":
            async with session.post(
                "https://ethereum.publicnode.com",
                json={"jsonrpc": "2.0", "id": 1, "method": "eth_getBalance",
                      "params": [address, "latest"]},
                headers={"Content-Type": "application/json"},
            ) as r:
                eth_bal_data = await r.json()
            if "error" in eth_bal_data:
                raise RuntimeError(f"ETH RPC error: {eth_bal_data['error']['message']}")
            bal = int(eth_bal_data["result"], 16) / 1e18

            async with session.post(
                "https://ethereum.publicnode.com",
                json={"jsonrpc": "2.0", "id": 1, "method": "eth_getTransactionCount",
                      "params": [address, "latest"]},
                headers={"Content-Type": "application/json"},
            ) as r:
                eth_tx_data = await r.json()
            tx_count = int(eth_tx_data.get("result", "0x0"), 16)
            cg_id = "ethereum"
        else:
            return 0, 0, 0, 0

        async with session.get(
            f"https://api.coingecko.com/api/v3/simple/price"
            f"?ids={cg_id}&vs_currencies=usd&include_24hr_change=true"
        ) as r:
            cg_raw = await r.json()
        if cg_id not in cg_raw:
            raise RuntimeError(f"CoinGecko did not return data for {cg_id} (possible rate limit)")
        cg         = cg_raw[cg_id]
        price      = cg["usd"]
        change_24h = cg.get("usd_24h_change", 0)

    return bal, price, change_24h, tx_count


async def fetch_transactions(symbol: str, address: str, limit: int = 10) -> list:
    from datetime import datetime, timezone as tz
    txs = []
    async with aiohttp.ClientSession() as session:
        if symbol == "SOL":
            async with session.post(SOL_RPC, json={
                "jsonrpc": "2.0", "id": 1,
                "method": "getSignaturesForAddress",
                "params": [address, {"limit": limit}],
            }) as r:
                data = await r.json()
            for s in data.get("result", []):
                ts = (datetime.fromtimestamp(s["blockTime"], tz=tz.utc).strftime("%m/%d %H:%M")
                      if s.get("blockTime") else "—")
                txs.append({
                    "date": ts,
                    "short": s["signature"][:22] + "…",
                    "url": f"https://solscan.io/tx/{s['signature']}",
                    "ok": s.get("err") is None,
                })

        elif symbol == "LTC":
            async with session.get(
                f"https://api.blockcypher.com/v1/ltc/main/addrs/{address}/full?limit={limit}"
            ) as r:
                data = await r.json()
            for tx in data.get("txs", []):
                received = tx.get("received", "")
                ts = (datetime.fromisoformat(received.replace("Z", "+00:00")).strftime("%m/%d %H:%M")
                      if received else "—")
                txs.append({
                    "date": ts,
                    "short": tx["hash"][:22] + "…",
                    "url": f"https://live.blockcypher.com/ltc/tx/{tx['hash']}/",
                    "ok": tx.get("confirmations", 0) > 0,
                })

        elif symbol == "ETH":
            async with session.get(
                f"https://api.blockcypher.com/v1/eth/main/addrs/{address}/full?limit={limit}"
            ) as r:
                data = await r.json()
            for tx in data.get("txs", []):
                received = tx.get("received", "")
                ts = (datetime.fromisoformat(received.replace("Z", "+00:00")).strftime("%m/%d %H:%M")
                      if received else "—")
                txs.append({
                    "date": ts,
                    "short": tx["hash"][:22] + "…",
                    "url": f"https://etherscan.io/tx/{tx['hash']}",
                    "ok": tx.get("confirmations", 0) > 0,
                })

    return txs


COIN_NAMES = {"SOL": "Solana", "LTC": "Litecoin", "ETH": "Ethereum"}
WALLET_VALUE_MAP = {
    "oDprKBgqgz":    "SOL",
    "oDprKBgqgzLTC": "LTC",
    "oDprKBgqgzETH": "ETH",
}


def build_coin_detail_payload(symbol: str, address: str, balance: float,
                               price: float, change_24h: float, tx_count: int) -> dict:
    name       = COIN_NAMES.get(symbol, symbol)
    usd_val    = balance * price
    decimals   = 9 if symbol == "SOL" else (8 if symbol == "LTC" else 6)
    change_str = f"+{change_24h:.2f}%" if change_24h >= 0 else f"{change_24h:.2f}%"
    return {
        "flags": 32768,
        "components": [
            {
                "type": 17,
                "components": [
                    {
                        "type": 9,
                        "components": [
                            {
                                "type": 10,
                                "content": (
                                    f"-# SonarPay\n"
                                    f"# SonarWallet — {name}\n"
                                    f"Address — `{address}`\n"
                                    f"Balance — `{balance:.{decimals}f}` *( **${usd_val:.2f}** )*\n"
                                    f"-# 24h Change: {change_str}\n"
                                    f"Transactions — `{tx_count}`\n\n"
                                    f"*Use the dropdown below to continue.*"
                                ),
                            }
                        ],
                        "accessory": {
                            "type": 11,
                            "media": {"url": "attachment://transparent_logo.png"},
                        },
                    },
                    {"type": 14, "divider": False},
                    {
                        "type": 1,
                        "components": [
                            {
                                "type": 3,
                                "custom_id": "p_316152184037183489",
                                "placeholder": "Select your action",
                                "min_values": 1,
                                "max_values": 1,
                                "options": [
                                    {
                                        "label": "Send Crypto",
                                        "value": f"send_crypto_{symbol}",
                                        "description": "Send cryptocurrency directly to another wallet address.",
                                    },
                                    {
                                        "label": "Exchange",
                                        "value": "wallet_exchange",
                                        "description": "Convert supported crypto instantly within your wallet.",
                                    },
                                    {
                                        "label": "View Transactions",
                                        "value": f"view_tx_{symbol}",
                                        "description": "Review your complete deposit, withdrawal, and transfer history.",
                                    },
                                ],
                            }
                        ],
                    },
                ],
            }
        ],
    }


def build_transactions_payload(symbol: str, address: str, txs: list) -> dict:
    name = COIN_NAMES.get(symbol, symbol)
    if txs:
        lines = [
            f"`{tx['date']}` {'✓' if tx['ok'] else '✗'} [{tx['short']}]({tx['url']})"
            for tx in txs
        ]
        tx_block = "\n".join(lines)
        footer = f"-# Showing last {len(txs)} transaction(s)"
    else:
        tx_block = "*No transactions found.*"
        footer = ""

    return {
        "flags": 32768,
        "components": [
            {
                "type": 17,
                "components": [
                    {
                        "type": 9,
                        "components": [
                            {
                                "type": 10,
                                "content": (
                                    f"-# SonarPay\n"
                                    f"# SonarWallet — {name}\n"
                                    f"Address — `{address}`\n\n"
                                    f"### Recent Transactions\n"
                                    f"{tx_block}\n\n"
                                    f"{footer}"
                                ),
                            }
                        ],
                        "accessory": {
                            "type": 11,
                            "media": {"url": "attachment://transparent_logo.png"},
                        },
                    },
                    {"type": 14, "divider": False},
                    {
                        "type": 1,
                        "components": [
                            {
                                "type": 2,
                                "style": 2,
                                "label": "Go Back",
                                "custom_id": f"back_to_coin_{symbol}",
                            }
                        ],
                    },
                ],
            }
        ],
    }


# ── TX lookup helpers ────────────────────────────────────────────────────────

def detect_chain(txid: str) -> str:
    if txid.startswith("0x") and len(txid) == 66:
        return "ETH"
    if len(txid) == 64 and all(c in "0123456789abcdefABCDEF" for c in txid):
        return "LTC"
    return "SOL"

def shorten_addr(addr: str) -> str:
    if not addr or len(addr) <= 16:
        return addr or "Unknown"
    return f"{addr[:10]}...{addr[-6:]}"

async def fetch_tx_details(chain: str, txid: str):
    """Returns (sender, destination, amount_str, confirmations, is_confirmed)."""
    async with aiohttp.ClientSession() as session:
        if chain == "SOL":
            async with session.post(SOL_RPC, json={
                "jsonrpc": "2.0", "id": 1, "method": "getTransaction",
                "params": [txid, {"encoding": "json", "maxSupportedTransactionVersion": 0}],
            }) as r:
                tx_data = (await r.json()).get("result")

            async with session.post(SOL_RPC, json={
                "jsonrpc": "2.0", "id": 1, "method": "getSignatureStatuses",
                "params": [[txid], {"searchTransactionHistory": True}],
            }) as r:
                sig_status = (await r.json())["result"]["value"][0]

            async with session.get(
                "https://api.coingecko.com/api/v3/simple/price?ids=solana&vs_currencies=usd"
            ) as r:
                price = (await r.json())["solana"]["usd"]

            if not tx_data:
                return None, None, None, 0, False

            keys = tx_data["transaction"]["message"]["accountKeys"]
            pre  = tx_data["meta"]["preBalances"]
            post = tx_data["meta"]["postBalances"]
            sender = keys[0]
            destination, amount_lamports = "Unknown", 0
            for i in range(len(keys)):
                delta = post[i] - pre[i]
                if delta > amount_lamports and i != 0:
                    amount_lamports, destination = delta, keys[i]
            sol_amt  = amount_lamports / LAMPORTS_PER_SOL
            amount_str = f"`{sol_amt:.6f} SOL` (${sol_amt * price:,.2f})"

            confs        = sig_status.get("confirmations") or 0 if sig_status else 0
            is_confirmed = (sig_status or {}).get("confirmationStatus") == "finalized"

        elif chain == "ETH":
            h   = {"Content-Type": "application/json"}
            rpc = "https://ethereum.publicnode.com"
            async with session.post(rpc, json={"jsonrpc":"2.0","id":1,"method":"eth_getTransactionByHash","params":[txid]}, headers=h) as r:
                tx = (await r.json()).get("result")
            async with session.post(rpc, json={"jsonrpc":"2.0","id":1,"method":"eth_getTransactionReceipt","params":[txid]}, headers=h) as r:
                receipt = (await r.json()).get("result")
            async with session.post(rpc, json={"jsonrpc":"2.0","id":1,"method":"eth_blockNumber","params":[]}, headers=h) as r:
                current_block = int((await r.json())["result"], 16)
            async with session.get("https://api.coingecko.com/api/v3/simple/price?ids=ethereum&vs_currencies=usd") as r:
                price = (await r.json())["ethereum"]["usd"]

            if not tx:
                return None, None, None, 0, False
            sender      = tx.get("from", "Unknown")
            destination = tx.get("to", "Unknown")
            eth_amt     = int(tx.get("value", "0x0"), 16) / 1e18
            amount_str  = f"`{eth_amt:.6f} ETH` (${eth_amt * price:,.2f})"
            if receipt and receipt.get("blockNumber"):
                confs        = current_block - int(receipt["blockNumber"], 16) + 1
                is_confirmed = confs >= 12
            else:
                confs, is_confirmed = 0, False

        elif chain == "LTC":
            async with session.get(f"https://api.blockcypher.com/v1/ltc/main/txs/{txid}") as r:
                tx = await r.json()
            async with session.get("https://api.coingecko.com/api/v3/simple/price?ids=litecoin&vs_currencies=usd") as r:
                price = (await r.json())["litecoin"]["usd"]

            if "error" in tx:
                return None, None, None, 0, False
            sender      = (tx.get("inputs", [{}])[0].get("addresses") or ["Unknown"])[0]
            destination, ltc_amt = "Unknown", 0
            for out in tx.get("outputs", []):
                addrs = out.get("addresses") or []
                if addrs and addrs[0] != sender:
                    destination = addrs[0]
                    ltc_amt     = out["value"] / 1e8
                    break
            amount_str   = f"`{ltc_amt:.8f} LTC` (${ltc_amt * price:,.2f})"
            confs        = tx.get("confirmations", 0)
            is_confirmed = confs >= 6
        else:
            return None, None, None, 0, False

    return sender, destination, amount_str, confs, is_confirmed


CONF_THRESHOLDS = {"SOL": 32, "ETH": 12, "LTC": 6}
CHAIN_NAMES     = {"SOL": "Solana", "LTC": "Litecoin", "ETH": "Ethereum"}


def build_txid_payload(chain, txid, sender, destination, amount_str, confs, is_confirmed) -> dict:
    threshold  = CONF_THRESHOLDS.get(chain, 1)
    chain_name = CHAIN_NAMES.get(chain, chain)
    short_tx   = f"{txid[:14]}...{txid[-10:]}"
    if is_confirmed:
        status_line = "Status — `✅ Confirmed`"
    elif confs > 0:
        status_line = f"Status — `⏳ Pending` ({confs}/{threshold} confirmations)"
    else:
        status_line = "Status — `🔄 Processing`"
    content = (
        f"-# SonarPay\n"
        f"# Transaction Lookup\n\n"
        f"Network — `{chain_name}`\n"
        f"TX ID — `{short_tx}`\n"
        f"{status_line}\n\n"
        f"Sender — `{shorten_addr(sender)}`\n"
        f"Destination — `{shorten_addr(destination)}`\n"
        f"Amount — {amount_str}"
    )
    return {
        "flags": 32768,
        "components": [{
            "type": 17,
            "components": [{
                "type": 9,
                "components": [{"type": 10, "content": content}],
                "accessory": {
                    "type": 11,
                    "media": {"url": "attachment://transparent_logo.png"},
                },
            }],
        }],
    }


async def edit_interaction_response(app_id: int, token: str, payload: dict) -> None:
    import io
    url     = f"https://discord.com/api/v10/webhooks/{app_id}/{token}/messages/@original"
    headers = {"Authorization": f"Bot {TOKEN}"}
    with open(LOGO_PATH, "rb") as f:
        file_data = f.read()
    p = dict(payload)
    p["attachments"] = [{"id": 0, "filename": "transparent_logo.png"}]
    form = aiohttp.FormData()
    form.add_field("payload_json", json.dumps(p), content_type="application/json")
    form.add_field("files[0]", io.BytesIO(file_data), filename="transparent_logo.png", content_type="image/png")
    async with aiohttp.ClientSession() as session:
        async with session.patch(url, data=form, headers=headers) as resp:
            if resp.status not in (200, 201, 204):
                print(f"edit_interaction_response failed: {resp.status} {await resp.text()}")


async def poll_tx_confirmations(chain, txid, app_id, token, sender, destination, amount_str) -> None:
    for _ in range(110):   # ~15 min at 8 s intervals
        await asyncio.sleep(8)
        try:
            _, _, new_amount, confs, is_confirmed = await fetch_tx_details(chain, txid)
            payload = build_txid_payload(chain, txid, sender, destination,
                                         new_amount or amount_str, confs, is_confirmed)
            await edit_interaction_response(app_id, token, payload)
            if is_confirmed:
                break
        except Exception as e:
            print(f"poll_tx error: {e}")
            break


async def edit_channel_message(channel_id: int, message_id: int, payload: dict) -> None:
    import io
    url     = f"https://discord.com/api/v10/channels/{channel_id}/messages/{message_id}"
    headers = {"Authorization": f"Bot {TOKEN}"}
    with open(LOGO_PATH, "rb") as f:
        file_data = f.read()
    p = dict(payload)
    p["attachments"] = [{"id": 0, "filename": "transparent_logo.png"}]
    form = aiohttp.FormData()
    form.add_field("payload_json", json.dumps(p), content_type="application/json")
    form.add_field("files[0]", io.BytesIO(file_data), filename="transparent_logo.png", content_type="image/png")
    async with aiohttp.ClientSession() as session:
        async with session.patch(url, data=form, headers=headers) as resp:
            if resp.status not in (200, 201, 204):
                print(f"edit_channel_message failed: {resp.status} {await resp.text()}")


async def poll_tx_confirmations_channel(chain, txid, channel_id, message_id, sender, destination, amount_str) -> None:
    for _ in range(110):
        await asyncio.sleep(8)
        try:
            _, _, new_amount, confs, is_confirmed = await fetch_tx_details(chain, txid)
            payload = build_txid_payload(chain, txid, sender, destination,
                                         new_amount or amount_str, confs, is_confirmed)
            await edit_channel_message(channel_id, message_id, payload)
            if is_confirmed:
                break
        except Exception as e:
            print(f"poll_tx_channel error: {e}")
            break


deleted_messages: dict = {}   # channel_id → discord.Message


def build_snipe_payload(author: str, avatar_url: str, content: str, sent_at: str) -> dict:
    return {
        "flags": 32768,
        "components": [{
            "type": 17,
            "components": [{
                "type": 9,
                "components": [{
                    "type": 10,
                    "content": (
                        f"-# SonarPay\n"
                        f"# Sniped Message\n\n"
                        f"Author — `{author}`\n"
                        f"Sent — {sent_at}\n\n"
                        f"{content}\n\n"
                        f"-# This message was recently deleted from this channel."
                    ),
                }],
                "accessory": {
                    "type": 11,
                    "media": {"url": "attachment://transparent_logo.png"},
                },
            }],
        }],
    }


# ── Crypto news ──────────────────────────────────────────────────────────────

def _clean_html(raw: str) -> str:
    text = re.sub(r"<[^>]+>", "", raw or "")
    return re.sub(r"\s+", " ", html.unescape(text)).strip()


def _parse_rss(xml_text: str, source: str) -> list:
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return []
    out = []
    for item in root.iter("item"):
        title = _clean_html(item.findtext("title") or "")
        if not title:
            continue
        link = (item.findtext("link") or "").strip()
        guid = (item.findtext("guid") or "").strip()
        pub  = (item.findtext("pubDate") or "").strip()
        ts   = None
        if pub:
            try:
                ts = int(parsedate_to_datetime(pub).timestamp())
            except (TypeError, ValueError):
                ts = None
        out.append({
            "id":          guid or link or title,
            "title":       title,
            "link":        link,
            "description": _clean_html(item.findtext("description") or ""),
            "source":      source,
            "ts":          ts,
        })
    return out


async def fetch_news_items() -> list:
    """Pull recent items from every configured RSS feed. Best-effort per feed."""
    items = []
    headers = {"User-Agent": "Mozilla/5.0 (SonarPay news bot)"}
    async with aiohttp.ClientSession(headers=headers) as session:
        for source, url in NEWS_FEEDS:
            try:
                async with session.get(url, timeout=aiohttp.ClientTimeout(total=15)) as r:
                    if r.status != 200:
                        continue
                    text = await r.text()
            except Exception as e:
                print(f"[news] fetch {source} failed: {e}")
                continue
            items.extend(_parse_rss(text, source))
    return items


def build_news_payload(item: dict) -> dict:
    title = item["title"][:240]
    desc  = item.get("description", "")
    if len(desc) > 300:
        desc = desc[:300].rstrip() + "…"
    link    = item.get("link", "")
    ts      = item.get("ts")
    date_ln = f"Published — <t:{ts}:R>\n" if ts else ""
    content = (
        f"-# SonarPay News\n"
        f"# {title}\n\n"
        + (f"{desc}\n\n" if desc else "")
        + f"Source — `{item.get('source', 'Crypto')}`\n"
        + date_ln
        + (f"[Read the full article]({link})" if link else "")
    )
    return {
        "flags": 32768,
        "components": [{
            "type": 17,
            "components": [{
                "type": 9,
                "components": [{"type": 10, "content": content}],
                "accessory": {"type": 11, "media": {"url": "attachment://transparent_logo.png"}},
            }],
        }],
    }


def build_news_list_payload(items: list, query: str = None) -> dict:
    heading = f"# Latest Crypto News" + (f" — `{query}`" if query else "")
    lines   = []
    for it in items[:5]:
        title = it["title"][:110]
        link  = it.get("link", "")
        head  = f"[{title}]({link})" if link else title
        ts    = it.get("ts")
        meta  = it.get("source", "") + (f" • <t:{ts}:R>" if ts else "")
        lines.append(f"**{head}**\n-# {meta}")
    content = f"-# SonarPay News\n{heading}\n\n" + "\n\n".join(lines)
    return {
        "flags": 32768,
        "components": [{
            "type": 17,
            "components": [{
                "type": 9,
                "components": [{"type": 10, "content": content}],
                "accessory": {"type": 11, "media": {"url": "attachment://transparent_logo.png"}},
            }],
        }],
    }


async def news_poller() -> None:
    """Poll feeds forever; post anything new to the news channel.

    First run seeds the backlog silently so we don't dump 50 headlines at once.
    """
    await client.wait_until_ready()
    first_run = (await news_posts.count_documents({})) == 0
    while not client.is_closed():
        try:
            items = await fetch_news_items()
            for it in reversed(items):   # oldest -> newest, so the channel reads top-down
                if await news_already_posted(it["id"]):
                    continue
                await mark_news_posted(it["id"], it["title"])
                if not first_run:
                    await send_raw_embed(
                        NEWS_CHANNEL_ID, build_news_payload(it),
                        file_path=LOGO_PATH, filename="transparent_logo.png",
                    )
                    await asyncio.sleep(1)   # be gentle with rate limits
            first_run = False
        except Exception as e:
            print(f"[news] poll error: {e}")
        await asyncio.sleep(NEWS_POLL_SECONDS)


MOD_ID = 1520474163071025153


def is_mod(member: discord.Member) -> bool:
    return member.guild_permissions.administrator or member.id == MOD_ID


def is_admin(member: discord.Member) -> bool:
    """True for the configured admin role, guild administrators, or the owner."""
    if member.guild_permissions.administrator or member.id == MOD_ID:
        return True
    return any(r.id == ADMIN_ROLE_ID for r in getattr(member, "roles", []))


# ── end TX lookup helpers ─────────────────────────────────────────────────────

async def reset_order_message(channel_id: int, message_id: int) -> None:
    url = f"https://discord.com/api/v10/channels/{channel_id}/messages/{message_id}"
    headers = {"Authorization": f"Bot {TOKEN}"}
    payload = {"flags": 32768, "components": ORDER_PAYLOAD["components"]}
    async with aiohttp.ClientSession() as session:
        async with session.patch(url, json=payload, headers=headers) as resp:
            if resp.status != 200:
                print(f"Reset order message failed: {resp.status} {await resp.text()}")

def _walk_components(components):
    """Yield every component in a (possibly nested) component tree."""
    for c in components:
        yield c
        if c.get("components"):
            yield from _walk_components(c["components"])


def _has_order_select(components) -> bool:
    """True if this component tree contains the order coin-picker select."""
    return any(
        c.get("type") == 3 and str(c.get("custom_id", "")).startswith("p_")
        for c in _walk_components(components)
    )


def _order_signature(components):
    """Meaningful fingerprint of the order embed — text + select options.

    Ignores the `id` fields Discord injects into v2 components, so a message
    that already matches won't be needlessly re-edited on every restart.
    """
    contents, options = [], []
    for c in _walk_components(components):
        if c.get("type") == 10:
            contents.append(c.get("content", ""))
        if c.get("type") == 3:
            for o in c.get("options", []):
                emoji = o.get("emoji") or {}
                options.append((
                    o.get("label"), o.get("value"),
                    o.get("description"), str(emoji.get("id")),
                ))
    return (tuple(contents), tuple(options))


async def reconcile_order_message(guild_id: int, channel_id: int, message_id: int = None) -> None:
    """Ensure the order embed exists and matches ORDER_PAYLOAD.

    Missing  -> resend.   Present but stale -> patch.   Matches -> leave alone.
    """
    headers = {"Authorization": f"Bot {TOKEN}"}
    base    = f"https://discord.com/api/v10/channels/{channel_id}/messages"
    async with aiohttp.ClientSession() as session:
        msg = None
        if message_id:
            async with session.get(f"{base}/{message_id}", headers=headers) as r:
                if r.status == 200:
                    msg = await r.json()
                elif r.status != 404:
                    print(f"[order] fetch {message_id} failed: {r.status}")
        if msg is None:
            async with session.get(f"{base}?limit=50", headers=headers) as r:
                if r.status != 200:
                    print(f"[order] cannot access channel {channel_id}: {r.status}")
                    return
                for m in await r.json():
                    if _has_order_select(m.get("components", [])):
                        msg, message_id = m, int(m["id"])
                        break

    if msg is None:
        new_id = await send_raw_embed(channel_id, ORDER_PAYLOAD)
        if new_id:
            await save_guild(guild_id, {"order_message_id": new_id})
            print(f"[order] embed missing — resent in channel {channel_id}")
        return

    if _order_signature(ORDER_PAYLOAD["components"]) != _order_signature(msg.get("components", [])):
        await reset_order_message(channel_id, message_id)
        print(f"[order] embed changed — updated in channel {channel_id}")

    await save_guild(guild_id, {"order_message_id": message_id})


async def send_raw_embed(channel_id: int, payload: dict, file_path: str = None, filename: str = None) -> None:
    url = f"https://discord.com/api/v10/channels/{channel_id}/messages"
    headers = {"Authorization": f"Bot {TOKEN}"}
    form = aiohttp.FormData()
    form.add_field("payload_json", json.dumps(payload), content_type="application/json")
    path = file_path or BANNER_PATH
    name = filename or "banner.png"
    with open(path, "rb") as f:
        form.add_field("files[0]", f, filename=name, content_type="image/png")
        async with aiohttp.ClientSession() as session:
            async with session.post(url, data=form, headers=headers) as resp:
                if resp.status not in (200, 201):
                    print(f"Embed send failed: {resp.status} {await resp.text()}")
                    return None
                data = await resp.json()
                return int(data["id"])

async def _interaction_callback(interaction_id: int, token: str, callback: dict, file_path: str = None, filename: str = None) -> None:
    import io
    url = f"https://discord.com/api/v10/interactions/{interaction_id}/{token}/callback"
    headers = {"Authorization": f"Bot {TOKEN}"}
    if file_path:
        with open(file_path, "rb") as f:
            file_data = f.read()
        if "data" in callback:
            callback["data"]["attachments"] = [{"id": 0, "filename": filename}]
        form = aiohttp.FormData()
        form.add_field("payload_json", json.dumps(callback), content_type="application/json")
        form.add_field("files[0]", io.BytesIO(file_data), filename=filename, content_type="image/png")
        async with aiohttp.ClientSession() as session:
            async with session.post(url, data=form, headers=headers) as resp:
                if resp.status not in (200, 201, 204):
                    print(f"Interaction callback failed: {resp.status} {await resp.text()}")
    else:
        async with aiohttp.ClientSession() as session:
            async with session.post(url, json=callback, headers={"Authorization": f"Bot {TOKEN}", "Content-Type": "application/json"}) as resp:
                if resp.status not in (200, 201, 204):
                    print(f"Interaction callback failed: {resp.status} {await resp.text()}")


async def respond_interaction(interaction_id: int, token: str, payload: dict, file_path: str = None, filename: str = None) -> None:
    await _interaction_callback(interaction_id, token, {"type": 4, "data": payload}, file_path, filename)


async def update_interaction_msg(interaction_id: int, token: str, payload: dict, file_path: str = None, filename: str = None) -> None:
    await _interaction_callback(interaction_id, token, {"type": 7, "data": payload}, file_path, filename)


def build_payment_payload(amount_usd: float, crypto_amount: float, decimals: int, coin: dict, order_ref: str) -> dict:
    zelle_amount = amount_usd * 1.07
    return {
        "flags": 32768,
        "components": [
            {
                "type": 17,
                "components": [
                    {
                        "type": 9,
                        "components": [
                            {
                                "type": 10,
                                "content": (
                                    f"# Complete your purchase\n\n"
                                    f"Send the **exact amount shown below** to complete your order.\n\n"
                                    f"### Zelle Details\n"
                                    f"Email: `{ZELLE_EMAIL}`  \n"
                                    f"Amount: `${zelle_amount:.2f}`  \n"
                                    f"Note: `{order_ref}`\n\n"
                                    f"After payment is confirmed, you will receive:\n"
                                    f"`{crypto_amount:.{decimals}f} {coin['symbol']}` (${amount_usd:.2f})"
                                )
                            }
                        ],
                        "accessory": {
                            "type": 11,
                            "media": {
                                "url": "attachment://transparent_logo.png"
                            }
                        }
                    }
                ]
            }
        ]
    }

WALLET_PATTERNS = {
    "LTC": [
        re.compile(r"^[LM][1-9A-HJ-NP-Za-km-z]{25,33}$"),
        re.compile(r"^ltc1[qpzry9x8gf2tvdw0s3jn54khce6mua7l]{6,87}$"),
    ],
    "SOL": [
        re.compile(r"^[1-9A-HJ-NP-Za-km-z]{32,44}$"),
    ],
    "ETH": [
        re.compile(r"^0x[0-9a-fA-F]{40}$"),
    ],
}

def validate_wallet(address: str, symbol: str) -> bool:
    return any(p.match(address.strip()) for p in WALLET_PATTERNS.get(symbol, []))


def detect_address_chain(address: str) -> str | None:
    """Guess which chain an address belongs to. ETH/LTC checked before SOL
    since the SOL base58 pattern is the loosest and would swallow LTC."""
    address = address.strip()
    for symbol in ("ETH", "LTC", "SOL"):
        if validate_wallet(address, symbol):
            return symbol
    return None

async def get_crypto_price(coin_id: str) -> float:
    url = f"https://api.coingecko.com/api/v3/simple/price?ids={coin_id}&vs_currencies=usd"
    async with aiohttp.ClientSession() as session:
        async with session.get(url) as resp:
            data = await resp.json()
            return float(data[coin_id]["usd"])

def _cu16(n: int) -> bytes:
    out = []
    while True:
        b = n & 0x7F
        n >>= 7
        if n:
            b |= 0x80
        out.append(b)
        if not n:
            break
    return bytes(out)

async def send_sol_onchain(to_address: str, lamports: int, privkey: str = None) -> str:
    priv = base58.b58decode(privkey or MASTER_SOL_PRIVKEY)
    from_pub = priv[32:]
    to_pub   = base58.b58decode(to_address)
    sys_prog = bytes(32)

    async with aiohttp.ClientSession() as session:
        async with session.post(SOL_RPC, json={
            "jsonrpc": "2.0", "id": 1,
            "method": "getLatestBlockhash",
            "params": [{"commitment": "finalized"}],
        }) as r:
            bh_data = await r.json()
        blockhash = base58.b58decode(bh_data["result"]["value"]["blockhash"])

        ix_data = struct.pack("<IQ", 2, lamports)
        msg = (
            bytes([1, 0, 1])
            + _cu16(3)
            + from_pub + to_pub + sys_prog
            + blockhash
            + _cu16(1)
            + bytes([2])
            + _cu16(2) + bytes([0, 1])
            + _cu16(len(ix_data)) + ix_data
        )
        sig = nacl.signing.SigningKey(priv[:32]).sign(msg).signature
        tx_b64 = b64encode(_cu16(1) + sig + msg).decode()

        async with session.post(SOL_RPC, json={
            "jsonrpc": "2.0", "id": 1,
            "method": "sendTransaction",
            "params": [tx_b64, {"encoding": "base64", "preflightCommitment": "finalized"}],
        }) as r:
            result = await r.json()

    if "error" in result:
        raise RuntimeError(result["error"]["message"])
    return result["result"]  # tx signature


def _send_eth_sync(to_address: str, amount_eth: float, privkey: str = None) -> str:
    from web3 import Web3
    from eth_account import Account

    key   = privkey or MASTER_ETH_PRIVKEY
    w3    = Web3(Web3.HTTPProvider("https://ethereum.publicnode.com"))
    acct  = Account.from_key(key if key.startswith("0x") else "0x" + key)
    nonce = w3.eth.get_transaction_count(acct.address, "pending")
    tx    = {
        "nonce":    nonce,
        "to":       Web3.to_checksum_address(to_address),
        "value":    w3.to_wei(amount_eth, "ether"),
        "gas":      21000,
        "gasPrice": w3.eth.gas_price,
        "chainId":  1,
    }
    signed   = acct.sign_transaction(tx)
    tx_hash  = w3.eth.send_raw_transaction(signed.raw_transaction)
    return "0x" + tx_hash.hex()


async def send_ltc_onchain(to_address: str, amount_ltc: float, from_address: str = None, privkey: str = None) -> str:
    from cryptography.hazmat.primitives.asymmetric.ec import SECP256K1, ECDSA, derive_private_key
    from cryptography.hazmat.primitives import hashes as crypto_hashes
    from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
    from cryptography.hazmat.backends import default_backend

    satoshis = int(round(amount_ltc * 1e8))
    src_addr = from_address or MASTER_LTC_ADDRESS

    raw      = base58.b58decode(privkey or MASTER_LTC_PRIVKEY)  # version(1) + key(32) + flag(1) + checksum(4)
    priv_int = int.from_bytes(raw[1:33], "big")
    priv_key = derive_private_key(priv_int, SECP256K1(), default_backend())
    pub_hex  = priv_key.public_key().public_bytes(Encoding.X962, PublicFormat.CompressedPoint).hex()

    bc_url = "https://api.blockcypher.com/v1/ltc/main"

    async with aiohttp.ClientSession() as session:
        async with session.post(f"{bc_url}/txs/new", json={
            "inputs":  [{"addresses": [src_addr]}],
            "outputs": [{"addresses": [to_address], "value": satoshis}],
        }) as r:
            new_tx = await r.json()

        if "errors" in new_tx:
            raise RuntimeError(str(new_tx["errors"]))

        signatures = []
        for tosign_hex in new_tx["tosign"]:
            sig_der = priv_key.sign(bytes.fromhex(tosign_hex), ECDSA(crypto_hashes.Prehashed()))
            signatures.append(sig_der.hex())

        new_tx["signatures"] = signatures
        new_tx["pubkeys"]    = [pub_hex] * len(signatures)

        async with session.post(f"{bc_url}/txs/send", json=new_tx) as r:
            sent = await r.json()

    if "errors" in sent:
        raise RuntimeError(str(sent["errors"]))
    return sent["tx"]["hash"]


async def patch_message(channel_id: int, message_id: int, payload: dict, file_path: str = None, filename: str = None) -> None:
    import io
    url = f"https://discord.com/api/v10/channels/{channel_id}/messages/{message_id}"
    headers = {"Authorization": f"Bot {TOKEN}"}
    if file_path:
        with open(file_path, "rb") as f:
            file_data = f.read()
        payload = {**payload, "attachments": [{"id": 0, "filename": filename}]}
        form = aiohttp.FormData()
        form.add_field("payload_json", json.dumps(payload), content_type="application/json")
        form.add_field("files[0]", io.BytesIO(file_data), filename=filename, content_type="image/png")
        async with aiohttp.ClientSession() as session:
            async with session.patch(url, data=form, headers=headers) as resp:
                if resp.status not in (200, 201):
                    print(f"patch_message failed: {resp.status} {await resp.text()}")
    else:
        async with aiohttp.ClientSession() as session:
            async with session.patch(url, json=payload, headers=headers) as resp:
                if resp.status not in (200, 201):
                    print(f"patch_message failed: {resp.status} {await resp.text()}")


def _send_step_payload(content: str, back_symbol: str = None) -> dict:
    inner = [
        {
            "type": 9,
            "components": [{"type": 10, "content": content}],
            "accessory": {
                "type": 11,
                "media": {"url": "attachment://transparent_logo.png"},
            },
        }
    ]
    if back_symbol:
        inner.append({"type": 14, "divider": False})
        inner.append({
            "type": 1,
            "components": [
                {"type": 2, "style": 2, "label": "Go Back", "custom_id": f"back_to_coin_{back_symbol}"}
            ],
        })
    return {"flags": 32768, "components": [{"type": 17, "components": inner}]}


async def handle_send_crypto(channel_id: int, message_id: int, user: discord.User, symbol: str) -> None:
    name     = COIN_NAMES.get(symbol, symbol)
    decimals = 9 if symbol == "SOL" else (8 if symbol == "LTC" else 6)

    def check(m: discord.Message) -> bool:
        return m.channel.id == channel_id and m.author.id == user.id and not m.author.bot

    async def _patch(content: str, back: bool = False) -> None:
        await patch_message(
            channel_id, message_id,
            _send_step_payload(content, back_symbol=symbol if back else None),
            file_path=LOGO_PATH, filename="transparent_logo.png",
        )

    async def _back_to_detail() -> None:
        try:
            w = await get_user_wallet(user.id, symbol)
            addr = w["address"] if w else None
            b, p, ch, tx = await fetch_coin_info(symbol, addr)
            await patch_message(channel_id, message_id,
                                build_coin_detail_payload(symbol, addr, b, p, ch, tx),
                                file_path=LOGO_PATH, filename="transparent_logo.png")
        except Exception:
            pass

    # ── Step 1: address ──────────────────────────────────────────────────────
    await _patch(
        f"-# SonarPay\n"
        f"# SonarWallet — Send {name}\n\n"
        f"*Type the destination **{symbol}** address below.*\n\n"
        f"-# Type `cancel` to abort."
    )

    while True:
        try:
            msg = await client.wait_for("message", timeout=300.0, check=check)
        except asyncio.TimeoutError:
            await _patch(
                f"-# SonarPay\n# SonarWallet — Send {name}\n\n"
                f"**Your session timed out.**\n"
                f"*Use the dropdown to start a new transaction.*", back=True
            )
            return

        if msg.content.strip().lower() == "cancel":
            await _back_to_detail()
            return

        to_address = msg.content.strip()
        if not validate_wallet(to_address, symbol):
            await _patch(
                f"-# SonarPay\n"
                f"# SonarWallet — Send {name}\n\n"
                f"*Type the destination **{symbol}** address below.*\n\n"
                f"**That doesn't look like a valid {symbol} address.**\n"
                f"Double-check it and try again.\n\n"
                f"-# Type `cancel` to abort."
            )
            continue
        break

    # ── Step 2: amount ───────────────────────────────────────────────────────
    wallet = await get_user_wallet(user.id, symbol)
    from_address = wallet["address"] if wallet else None
    from_privkey = wallet["private_key"] if wallet else None
    try:
        bal, price, _, _ = await fetch_coin_info(symbol, from_address)
    except Exception:
        bal, price = 0.0, 0.0

    def _amount_prompt(extra: str = "") -> str:
        return (
            f"-# SonarPay\n"
            f"# SonarWallet — Send {name}\n\n"
            f"Sending to: `{to_address}`\n\n"
            f"*How much would you like to send?*\n"
            f"Balance: `{bal:.{decimals}f} {symbol}` (${bal * price:.2f})\n\n"
            f"-# Enter a {symbol} amount (e.g. `0.5`), a USD amount (e.g. `$20`), or type `all` to send your full balance.  Type `cancel` to abort."
            + (f"\n\n**{extra}**" if extra else "")
        )

    await _patch(_amount_prompt())

    while True:
        try:
            msg = await client.wait_for("message", timeout=300.0, check=check)
        except asyncio.TimeoutError:
            await _patch(
                f"-# SonarPay\n# SonarWallet — Send {name}\n\n"
                f"**Your session timed out.**\n"
                f"*Use the dropdown to start a new transaction.*", back=True
            )
            return

        if msg.content.strip().lower() == "cancel":
            await _back_to_detail()
            return

        raw = msg.content.strip().replace(",", "")

        # "all" / "max" → drain to exactly zero after the fee is paid
        if raw.lower() in ("all", "max"):
            if symbol == "SOL":
                # Work in lamports to avoid float precision issues
                bal_lamports = round(bal * LAMPORTS_PER_SOL)
                amount = max(bal_lamports - 5000, 0) / LAMPORTS_PER_SOL
            else:
                amount = bal
            break

        is_usd = raw.startswith("$")
        try:
            parsed = float(raw.lstrip("$"))
        except ValueError:
            await _patch(_amount_prompt(
                "That's not a valid amount. Try something like `0.5`, `$20`, or type `all` to send everything."
            ))
            continue

        amount = (parsed / price) if is_usd else parsed

        if amount <= 0:
            await _patch(_amount_prompt("Please enter an amount greater than 0."))
            continue

        if symbol == "SOL":
            TX_FEE     = 0.000010
            RENT_MIN   = 0.00089088
            remaining  = bal - amount - TX_FEE
            if remaining < 0:
                max_send = bal - TX_FEE
                await _patch(_amount_prompt(
                    f"Not enough to cover the network fee.\n"
                    f"Max you can send: `{max(max_send, 0):.{decimals}f} SOL` — or type `all`."
                ))
                continue
            if 0 < remaining < RENT_MIN:
                # Can't leave a partial balance below rent-exempt; must go to 0 or stay above minimum
                max_drain = bal - TX_FEE
                safe_max  = bal - RENT_MIN - TX_FEE
                await _patch(_amount_prompt(
                    f"That amount would leave a tiny balance that Solana doesn't allow.\n"
                    f"Either send `all` (`{max_drain:.{decimals}f} SOL`) or keep it under `{max(safe_max, 0):.{decimals}f} SOL`."
                ))
                continue
        else:
            if amount > bal:
                await _patch(_amount_prompt(
                    f"You don't have enough {symbol} for that.\n"
                    f"Your available balance is `{bal:.{decimals}f} {symbol}`."
                ))
                continue
        break

    # ── Step 3: confirmation ─────────────────────────────────────────────────
    usd_send = amount * price

    await _patch(
        f"-# SonarPay\n"
        f"# SonarWallet — Send {name}\n\n"
        f"### Review Your Transaction\n\n"
        f"To: `{to_address}`\n"
        f"Amount: `{amount:.{decimals}f} {symbol}` (~${usd_send:.2f})\n\n"
        f"*Type **yes** to confirm or **cancel** to abort.*\n\n"
        f"-# This action cannot be undone."
    )

    while True:
        try:
            msg = await client.wait_for("message", timeout=300.0, check=check)
        except asyncio.TimeoutError:
            await _patch(
                f"-# SonarPay\n# SonarWallet — Send {name}\n\n"
                f"**Your session timed out.**\n"
                f"*Use the dropdown to start a new transaction.*", back=True
            )
            return

        reply = msg.content.strip().lower()
        if reply == "cancel":
            await _back_to_detail()
            return
        if reply == "yes":
            break

    # ── Step 4: send ─────────────────────────────────────────────────────────
    await _patch(
        f"-# SonarPay\n# SonarWallet — Send {name}\n\n"
        f"*Broadcasting transaction...*"
    )

    try:
        if symbol == "SOL":
            lamports    = round(amount * LAMPORTS_PER_SOL)
            tx_sig      = await send_sol_onchain(to_address, lamports, privkey=from_privkey)
            explorer    = f"https://solscan.io/tx/{tx_sig}"
        elif symbol == "ETH":
            loop        = asyncio.get_event_loop()
            tx_sig      = await loop.run_in_executor(None, _send_eth_sync, to_address, amount, from_privkey)
            explorer    = f"https://etherscan.io/tx/{tx_sig}"
        elif symbol == "LTC":
            tx_sig      = await send_ltc_onchain(to_address, amount, from_address=from_address, privkey=from_privkey)
            explorer    = f"https://live.blockcypher.com/ltc/tx/{tx_sig}"
        else:
            raise RuntimeError("Unsupported coin.")

        await _patch(
            f"-# SonarPay\n"
            f"# SonarWallet — Send {name}\n\n"
            f"### Transaction Sent\n\n"
            f"Sent `{amount:.{decimals}f} {symbol}` to `{to_address[:20]}…`\n\n"
            f"[View Transaction]({explorer})",
            back=True,
        )

    except Exception as e:
        err = str(e).lower()
        if "insufficient funds" in err or "0x1" in err:
            friendly = "Your wallet doesn't have enough funds to cover this transaction."
        elif "rent" in err:
            friendly = "Your balance is too low — a small amount must remain in your wallet to keep it active."
        elif "blockhash" in err or "expired" in err:
            friendly = "The transaction took too long and expired. Please try again."
        elif "invalid" in err and "address" in err:
            friendly = "The destination address was rejected by the network. Double-check it and try again."
        else:
            friendly = "Something went wrong while sending. Please try again or contact support."
        await _patch(
            f"-# SonarPay\n"
            f"# SonarWallet — Send {name}\n\n"
            f"### Transaction Failed\n\n"
            f"{friendly}",
            back=True,
        )


CG_IDS = {"SOL": "solana", "LTC": "litecoin", "ETH": "ethereum"}


class DepositMonitor:
    """
    One persistent WebSocket per chain — no polling.
    SOL  → Solana RPC accountSubscribe
    LTC/ETH → BlockCypher socket.blockcypher.com unconfirmed-tx

    New wallets created at runtime are queued and subscribed immediately if the
    connection is up, or on the next reconnect if it isn't. Reconnects always
    re-query MongoDB so no wallet is ever permanently missed.
    """

    def __init__(self):
        self._req_id      = 0
        # SOL subscription tracking
        self._sol_pending  = {}   # req_id  -> (address, user_id)
        self._sol_subs     = {}   # sub_id  -> (user_id, last_lamports | None)
        self._sol_watching = set()# addresses subscribed in the current session
        self._sol_queue    = []   # (address, user_id) — waiting for WS to be ready
        # LTC / ETH address → user_id maps (persist across reconnects)
        self._ltc_users    = {}
        self._eth_users    = {}
        # Live WebSocket handles
        self._sol_ws = None
        self._ltc_ws = None
        self._eth_ws = None

    def _nid(self) -> int:
        self._req_id += 1
        return self._req_id

    # ── DM helper ────────────────────────────────────────────────────────────

    async def _dm(self, user_id: int, symbol: str, amount: float) -> None:
        decimals = 9 if symbol == "SOL" else (8 if symbol == "LTC" else 6)
        name = COIN_NAMES.get(symbol, symbol)
        try:
            price = await get_crypto_price(CG_IDS[symbol])
            usd_str = f" (~${amount * price:.2f})"
        except Exception:
            usd_str = ""
        try:
            user = await client.fetch_user(user_id)
            await user.send(
                f"**Deposit Received — {name}**\n"
                f"Your SonarWallet received `{amount:.{decimals}f} {symbol}`{usd_str}.\n"
                f"-# Use `/wallet` to view your balance."
            )
        except Exception as e:
            print(f"Deposit DM failed for {user_id}: {e}")

    # ── Public API ────────────────────────────────────────────────────────────

    async def add_wallet(self, symbol: str, address: str, user_id: int) -> None:
        """
        Register a newly created wallet for live monitoring.
        Safe to call whether or not the WebSocket is currently connected.
        """
        if symbol == "SOL":
            if address not in self._sol_watching:
                self._sol_queue.append((address, user_id))
                if self._sol_ws and not self._sol_ws.closed:
                    await self._flush_sol_queue()
                    print(f"SOL: live-subscribed new wallet {address[:16]}…")
                else:
                    print(f"SOL: queued new wallet {address[:16]}… (will subscribe on reconnect)")
        elif symbol == "LTC":
            self._ltc_users[address] = user_id
            if self._ltc_ws and not self._ltc_ws.closed:
                await self._ltc_ws.send_json({"event": "unconfirmed-tx", "address": address})
                print(f"LTC: live-subscribed new wallet {address[:16]}…")
            else:
                print(f"LTC: queued new wallet {address[:16]}… (will subscribe on reconnect)")
        elif symbol == "ETH":
            self._eth_users[address] = user_id
            if self._eth_ws and not self._eth_ws.closed:
                await self._eth_ws.send_json({"event": "unconfirmed-tx", "address": address})
                print(f"ETH: live-subscribed new wallet {address[:16]}…")
            else:
                print(f"ETH: queued new wallet {address[:16]}… (will subscribe on reconnect)")

    # ── SOL internal ──────────────────────────────────────────────────────────

    async def _flush_sol_queue(self) -> None:
        """Send accountSubscribe for every queued SOL address. Called on connect and on add_wallet."""
        while self._sol_queue:
            address, user_id = self._sol_queue.pop(0)
            if address in self._sol_watching:
                continue
            self._sol_watching.add(address)
            rid = self._nid()
            self._sol_pending[rid] = (address, user_id)
            await self._sol_ws.send_json({
                "jsonrpc": "2.0", "id": rid, "method": "accountSubscribe",
                "params": [address, {"encoding": "base64", "commitment": "finalized"}],
            })

    async def _run_sol(self) -> None:
        while True:
            self._sol_subs.clear()
            self._sol_pending.clear()
            self._sol_watching.clear()
            try:
                async with aiohttp.ClientSession() as session:
                    async with session.ws_connect("wss://api.mainnet-beta.solana.com") as ws:
                        self._sol_ws = ws

                        # Load all wallets from DB and add any not already queued
                        all_w = await user_wallets.find(
                            {"coin": "SOL"}, {"_id": 0, "address": 1, "user_id": 1}
                        ).to_list(None)
                        queued = {a for a, _ in self._sol_queue}
                        for w in all_w:
                            if w["address"] not in queued:
                                self._sol_queue.append((w["address"], w["user_id"]))

                        await self._flush_sol_queue()
                        print(f"SOL deposit monitor connected — watching {len(self._sol_watching)} wallet(s).")

                        async for msg in ws:
                            if msg.type != aiohttp.WSMsgType.TEXT:
                                continue
                            data = json.loads(msg.data)

                            # Subscription confirmed
                            if isinstance(data.get("result"), int) and "id" in data:
                                rid = data["id"]
                                if rid in self._sol_pending:
                                    _, uid = self._sol_pending.pop(rid)
                                    # None sentinel = baseline not yet recorded
                                    self._sol_subs[data["result"]] = (uid, None)

                            # Balance changed
                            elif data.get("method") == "accountNotification":
                                sub_id = data["params"]["subscription"]
                                if sub_id not in self._sol_subs:
                                    continue
                                uid, last = self._sol_subs[sub_id]
                                value = data["params"]["result"]["value"]
                                if value is None:
                                    continue  # account not yet funded
                                new_lamps = value["lamports"]
                                if last is None:
                                    self._sol_subs[sub_id] = (uid, new_lamps)
                                elif new_lamps > last:
                                    dep = (new_lamps - last) / LAMPORTS_PER_SOL
                                    asyncio.create_task(self._dm(uid, "SOL", dep))
                                    self._sol_subs[sub_id] = (uid, new_lamps)
                                else:
                                    self._sol_subs[sub_id] = (uid, new_lamps)

            except Exception as e:
                print(f"SOL deposit monitor disconnected: {e}")
            finally:
                self._sol_ws = None
            await asyncio.sleep(5)

    # ── BlockCypher (LTC / ETH) internal ─────────────────────────────────────

    async def _run_blockcypher(self, symbol: str) -> None:
        chain = "ltc" if symbol == "LTC" else "eth"
        users = self._ltc_users if symbol == "LTC" else self._eth_users
        div   = 1e18 if symbol == "ETH" else 1e8

        while True:
            try:
                async with aiohttp.ClientSession() as session:
                    async with session.ws_connect(
                        f"wss://socket.blockcypher.com/v1/{chain}/main"
                    ) as ws:
                        if symbol == "LTC":
                            self._ltc_ws = ws
                        else:
                            self._eth_ws = ws

                        # Merge DB wallets into the persistent users dict,
                        # then subscribe everything in the dict (catches wallets
                        # added via add_wallet while the connection was down).
                        all_w = await user_wallets.find(
                            {"coin": symbol}, {"_id": 0, "address": 1, "user_id": 1}
                        ).to_list(None)
                        for w in all_w:
                            users[w["address"]] = w["user_id"]

                        for address in users:
                            await ws.send_json({"event": "unconfirmed-tx", "address": address})

                        print(f"{symbol} deposit monitor connected — watching {len(users)} wallet(s).")

                        async for msg in ws:
                            if msg.type == aiohttp.WSMsgType.ERROR:
                                print(f"{symbol} WS error: {msg.data}")
                                break
                            if msg.type != aiohttp.WSMsgType.TEXT:
                                continue
                            data = json.loads(msg.data)
                            for out in data.get("outputs", []):
                                for addr in out.get("addresses", []):
                                    if addr in users:
                                        amount = out.get("value", 0) / div
                                        asyncio.create_task(self._dm(users[addr], symbol, amount))

            except Exception as e:
                print(f"{symbol} deposit monitor disconnected: {e}")
            finally:
                if symbol == "LTC":
                    self._ltc_ws = None
                else:
                    self._eth_ws = None
            await asyncio.sleep(5)

    async def start(self) -> None:
        asyncio.create_task(self._run_sol())
        asyncio.create_task(self._run_blockcypher("LTC"))
        asyncio.create_task(self._run_blockcypher("ETH"))


deposit_monitor: DepositMonitor | None = None


def parse_purchase_amount(raw: str, symbol: str) -> tuple[float, bool] | None:
    """Parse a user's amount input and decide what unit they meant.

    Returns (value, is_usd):
      * value  — the number they typed
      * is_usd — True if it's a USD amount, False if it's a native crypto amount

    Detection order:
      1. Explicit '$' or 'usd'         -> USD    (e.g. "$39.23", "39 usd")
      2. Explicit coin symbol          -> crypto (e.g. "0.28 eth", "eth 0.28")
      3. Value below the $1 USD floor  -> crypto ("0.28372" can't be a $-purchase)
      4. More than 2 decimal places    -> crypto (USD stops at cents)
      5. Otherwise                     -> USD
    Returns None if no number can be parsed.
    """
    s = raw.strip().lower().replace(",", "")

    usd_marker    = "$" in s or "usd" in s
    crypto_marker = symbol.lower() in s

    match = re.search(r"\d*\.?\d+", s)
    if not match:
        return None
    token = match.group()
    try:
        value = float(token)
    except ValueError:
        return None
    if value <= 0:
        return None

    if usd_marker and not crypto_marker:
        return value, True
    if crypto_marker and not usd_marker:
        return value, False

    # no explicit marker — infer from the number itself
    decimals = len(token.split(".")[1]) if "." in token else 0
    if value < 1 or decimals > 2:
        return value, False   # crypto
    return value, True        # USD


# ── Shared command bodies (used by both .prefix and /slash) ──────────────────

async def build_price_text(symbol: str | None) -> str:
    if symbol:
        coin = next((c for c in COIN_MAP.values() if c["symbol"] == symbol), None)
        if not coin:
            return "Unknown coin. Try `LTC`, `SOL`, or `ETH`."
        try:
            price = await get_crypto_price(coin["coingecko_id"])
        except Exception:
            return "Failed to fetch price. Try again in a moment."
        return f"{coin_tag(symbol)} — **${price:,.2f}**"
    lines = []
    for c in COIN_MAP.values():
        try:
            price = await get_crypto_price(c["coingecko_id"])
            lines.append(f"{coin_tag(c['symbol'])} — **${price:,.2f}**")
        except Exception:
            lines.append(f"{coin_tag(c['symbol'])} — price unavailable")
    return "**Live Prices**\n" + "\n".join(lines)


async def build_convert_text(raw_amount: str, symbol: str) -> str:
    coin = next((c for c in COIN_MAP.values() if c["symbol"] == symbol), None)
    if not coin:
        return "Unknown coin. Try `LTC`, `SOL`, or `ETH`."
    parsed = parse_purchase_amount(raw_amount, symbol)
    if parsed is None:
        return "Couldn't read that amount. Try `39.23` or `0.28372`."
    value, is_usd = parsed
    try:
        price = await get_crypto_price(coin["coingecko_id"])
    except Exception:
        return "Failed to fetch price. Try again in a moment."
    decimals = 6 if symbol in ("LTC", "ETH") else 4
    if is_usd:
        crypto = value / price
        return (f"**${value:,.2f}** = `{crypto:.{decimals}f}` {coin_tag(symbol)}\n"
                f"-# @ ${price:,.2f}/{symbol}")
    usd = value * price
    return (f"`{value:.{decimals}f}` {coin_tag(symbol)} = **${usd:,.2f}**\n"
            f"-# @ ${price:,.2f}/{symbol}")


async def build_balance_text(address: str) -> str:
    sym = detect_address_chain(address)
    if not sym:
        return "That doesn't look like a valid LTC, SOL, or ETH address."
    try:
        bal, price, change_24h, tx_count = await fetch_coin_info(sym, address)
    except Exception:
        return "Failed to fetch balance. Try again in a moment."
    usd   = bal * price
    arrow = "▲" if change_24h >= 0 else "▼"
    return (f"{coin_tag(sym)} `{address[:16]}…`\n"
            f"Balance — `{bal:.6f} {sym}` (${usd:,.2f})\n"
            f"Txs — `{tx_count}`  •  24h {arrow} {abs(change_24h):.2f}%")


async def build_tickets_text(guild_id: int) -> str:
    open_ts = await tickets.find(
        {"guild_id": guild_id, "status": {"$nin": ["closed", "expired"]}}
    ).to_list(length=100)
    if not open_ts:
        return "No open tickets."
    lines = []
    for t in open_ts[:25]:
        usd = t.get("amount_usd")
        amt = f"${usd:.2f}" if usd else "—"
        lines.append(
            f"<#{t['channel_id']}> • {coin_tag(t.get('coin', '?'))} • {amt} • "
            f"`{t.get('status', '?')}` • <@{t['user_id']}>"
        )
    return f"**Open Tickets ({len(open_ts)})**\n" + "\n".join(lines)


async def build_stats_text(guild_id: int) -> str:
    paid = await tickets.find({"guild_id": guild_id, "status": "paid"}).to_list(length=10000)
    total_usd = sum(t.get("amount_usd", 0) for t in paid)
    by_coin = {}
    for t in paid:
        c = t.get("coin", "?")
        by_coin[c] = by_coin.get(c, 0) + t.get("amount_usd", 0)
    breakdown = "\n".join(
        f"{coin_tag(s)} — ${v:,.2f}"
        for s, v in sorted(by_coin.items(), key=lambda x: -x[1])
    )
    return (f"**SonarPay Stats**\n"
            f"Paid orders — `{len(paid)}`\n"
            f"Total volume — **${total_usd:,.2f}**\n" + breakdown)


async def build_warnings_text(guild_id: int, target_id: int, target_display: str) -> str:
    warns = await get_warnings(guild_id, target_id)
    if not warns:
        return f"<@{target_id}> has no warnings."
    lines = []
    for i, w in enumerate(warns[:15], 1):
        ts = discord.utils.format_dt(w["created_at"], style="R") if w.get("created_at") else "—"
        lines.append(f"`{i}.` {w.get('reason', '—')} — <@{w.get('mod_id')}> {ts}")
    return f"**Warnings for {target_display}** ({len(warns)})\n" + "\n".join(lines)


async def run_admin_command(message: discord.Message, cmd: str, parts: list) -> None:
    """Admin-gated moderation + ticket management. Caller has already checked is_admin."""
    channel = message.channel
    guild   = message.guild

    # ── Moderation ─────────────────────────────────────────────────────────
    if cmd == ".unmute":
        if not message.mentions:
            await channel.send("Mention a user to unmute.")
            return
        target = guild.get_member(message.mentions[0].id)
        if target:
            await target.timeout(None, reason=f"Unmuted by {message.author}")
            await channel.send("👍")
        return

    if cmd == ".unban":
        if len(parts) < 2:
            await channel.send("Usage: `.unban <user_id>`")
            return
        try:
            uid = int(parts[1].strip("<@!>"))
        except ValueError:
            await channel.send("Provide the user's numeric ID.")
            return
        try:
            await guild.unban(discord.Object(id=uid))
            await channel.send("👍")
        except discord.NotFound:
            await channel.send("That user isn't banned.")
        return

    if cmd == ".warn":
        if not message.mentions:
            await channel.send("Mention a user to warn.")
            return
        target = message.mentions[0]
        reason = " ".join(parts[2:]) if len(parts) > 2 else "No reason provided."
        count  = await add_warning(guild.id, target.id, message.author.id, reason)
        await channel.send(f"Warned {target.mention} — **{count}** warning(s) total.\nReason: {reason}")
        try:
            await target.send(f"You were warned in **{guild.name}**.\nReason: {reason}")
        except (discord.Forbidden, discord.HTTPException):
            pass
        return

    if cmd == ".warnings":
        target = message.mentions[0] if message.mentions else message.author
        await channel.send(await build_warnings_text(guild.id, target.id, target.display_name))
        return

    if cmd == ".unwarn":
        if not message.mentions:
            await channel.send("Mention a user to clear warnings for.")
            return
        n = await clear_warnings(guild.id, message.mentions[0].id)
        await channel.send(f"Cleared **{n}** warning(s) for {message.mentions[0].mention}.")
        return

    if cmd in (".lock", ".unlock"):
        everyone  = guild.default_role
        overwrite = channel.overwrites_for(everyone)
        overwrite.send_messages = False if cmd == ".lock" else None
        await channel.set_permissions(everyone, overwrite=overwrite)
        await channel.send("🔒 Channel locked." if cmd == ".lock" else "🔓 Channel unlocked.")
        return

    if cmd == ".slowmode":
        if len(parts) < 2 or not parts[1].isdigit():
            await channel.send("Usage: `.slowmode <seconds>` (0 to disable)")
            return
        secs = min(int(parts[1]), 21600)
        await channel.edit(slowmode_delay=secs)
        await channel.send(f"Slowmode set to **{secs}s**." if secs else "Slowmode disabled.")
        return

    # ── Ticket management ──────────────────────────────────────────────────
    if cmd == ".tickets":
        await channel.send(await build_tickets_text(guild.id))
        return

    if cmd in (".add", ".remove"):
        if not getattr(channel, "category", None) or channel.category.name != "Tickets":
            await channel.send("This isn't a ticket channel.")
            return
        if not message.mentions:
            verb = "add to" if cmd == ".add" else "remove from"
            await channel.send(f"Mention a user to {verb} this ticket.")
            return
        target = message.mentions[0]
        if cmd == ".add":
            await channel.set_permissions(target, view_channel=True, send_messages=True)
            await channel.send(f"Added {target.mention} to the ticket.")
        else:
            await channel.set_permissions(target, overwrite=None)
            await channel.send(f"Removed {target.mention} from the ticket.")
        return

    if cmd == ".rename":
        if len(parts) < 2:
            await channel.send("Usage: `.rename <new-name>`")
            return
        new_name = "-".join(parts[1:])[:90]
        await channel.edit(name=new_name)
        await channel.send(f"Renamed to `{new_name}`.")
        return

    if cmd == ".transcript":
        import io
        lines = []
        async for m in channel.history(limit=500, oldest_first=True):
            ts = m.created_at.strftime("%Y-%m-%d %H:%M")
            lines.append(f"[{ts}] {m.author.display_name}: {m.content}")
        data = ("\n".join(lines) or "No messages.").encode("utf-8")
        file = discord.File(io.BytesIO(data), filename=f"transcript-{channel.id}.txt")
        await channel.send(f"Transcript — {len(lines)} messages.", file=file)
        return

    if cmd == ".stats":
        await channel.send(await build_stats_text(guild.id))
        return

    if cmd == ".reopen":
        result = await tickets.update_one(
            {"channel_id": channel.id, "status": {"$in": ["closing", "closed"]}},
            {"$set": {"status": "open"}},
        )
        if result.modified_count:
            await channel.send("Ticket reopened. Pending close cancelled.")
        else:
            await channel.send("No closing ticket to reopen here.")
        return


async def handle_ticket(channel: discord.TextChannel, user: discord.Member, coin: dict) -> None:
    await send_raw_embed(channel.id, build_ticket_payload(coin["symbol"]))

    def check(m: discord.Message) -> bool:
        return m.channel.id == channel.id and m.author.id == user.id and not m.author.bot

    # — Amount —
    while True:
        try:
            msg = await client.wait_for("message", timeout=600.0, check=check)
        except asyncio.TimeoutError:
            await channel.send("This ticket has expired due to inactivity.")
            await update_ticket(channel.id, {"status": "expired"})
            return

        parsed = parse_purchase_amount(msg.content, coin["symbol"])
        if parsed is None:
            await channel.send(
                f"Please send a valid amount — a USD amount (e.g. `33` or `$12.99`) "
                f"or a {coin['symbol']} amount (e.g. `0.28372`)."
            )
            continue
        value, is_usd = parsed

        try:
            price = await get_crypto_price(coin["coingecko_id"])
        except Exception:
            await channel.send("Failed to fetch live price. Please try again.")
            continue

        decimals = 6 if coin["symbol"] in ("LTC", "ETH") else 4

        if is_usd:
            amount = value
            crypto_amount = amount / price
        else:
            crypto_amount = value
            amount = crypto_amount * price

        if amount < 1:
            await channel.send("Minimum purchase is **$1.00**. Please enter a valid amount.")
            continue

        if amount > 250:
            await channel.send("Maximum purchase is **$250.00**. Please enter a valid amount.")
            continue

        await update_ticket(channel.id, {
            "amount_usd": amount,
            "amount_crypto": round(crypto_amount, decimals),
            "price_at_purchase": price,
            "status": "awaiting_wallet",
        })

        await channel.send(
            f"**${amount:.2f}** ({crypto_amount:.{decimals}f} {coin_tag(coin['symbol'])})\n\n"
            f"Where would you like to receive your crypto?\n\n"
            f"1. Use my own wallet\n"
            f"2. Use SonarPay wallet\n\n"
            f"Respond with **1** or **2**."
        )
        break

    # — Wallet choice —
    while True:
        try:
            reply = await client.wait_for("message", timeout=600.0, check=check)
        except asyncio.TimeoutError:
            await channel.send("This ticket has expired due to inactivity.")
            await update_ticket(channel.id, {"status": "expired"})
            return

        choice = reply.content.strip()

        if choice == "1":
            await channel.send("Please send your wallet address.")
            while True:
                try:
                    wallet_msg = await client.wait_for("message", timeout=600.0, check=check)
                except asyncio.TimeoutError:
                    await channel.send("This ticket has expired due to inactivity.")
                    await update_ticket(channel.id, {"status": "expired"})
                    return

                address = wallet_msg.content.strip()
                if validate_wallet(address, coin["symbol"]):
                    order_ref = f"SP-{channel.id % 100000:05d}"
                    await update_ticket(channel.id, {
                        "wallet_type": "own",
                        "wallet_address": address,
                        "order_ref": order_ref,
                        "status": "awaiting_payment",
                    })
                    payload = build_payment_payload(amount, crypto_amount, decimals, coin, order_ref)
                    await send_raw_embed(channel.id, payload, file_path=LOGO_PATH, filename="transparent_logo.png")
                    break
                else:
                    await channel.send(
                        f"That doesn't look like a valid {coin['name']} ({coin['symbol']}) address. Please try again."
                    )
            break

        elif choice == "2":
            existing = await get_user_wallet(user.id, coin["symbol"])
            if existing:
                wallet_address = existing["address"]
            else:
                wallet = generate_wallet(coin["symbol"])
                await save_user_wallet(user.id, coin["symbol"], wallet)
                wallet_address = wallet["address"]
                if deposit_monitor:
                    await deposit_monitor.add_wallet(coin["symbol"], wallet_address, user.id)

            order_ref = f"SP-{channel.id % 100000:05d}"

            await update_ticket(channel.id, {
                "wallet_type": "sonarpay",
                "wallet_address": wallet_address,
                "order_ref": order_ref,
                "status": "awaiting_payment",
            })

            payload = build_payment_payload(amount, crypto_amount, decimals, coin, order_ref)
            await send_raw_embed(channel.id, payload, file_path=LOGO_PATH, filename="transparent_logo.png")
            break

        else:
            await channel.send("Please respond with **1** or **2**.")


intents = discord.Intents.default()
intents.message_content = True


class SonarPayBot(discord.Client):
    def __init__(self):
        super().__init__(intents=intents)
        self.tree = app_commands.CommandTree(self)

    async def on_ready(self):
        print(f"Logged in as {self.user} (ID: {self.user.id})")
        await self.tree.sync()
        print("Slash commands synced.")
        global deposit_monitor
        deposit_monitor = DepositMonitor()
        await deposit_monitor.start()
        print("Deposit monitor started.")

        # Make sure every configured order embed is present and current.
        try:
            async for g in guilds.find({"order_channel_id": {"$exists": True}}):
                await reconcile_order_message(
                    g["guild_id"], g["order_channel_id"], g.get("order_message_id")
                )
        except Exception as e:
            print(f"[order] reconcile failed: {e}")

        # Start the crypto news feed poller.
        asyncio.create_task(news_poller())
        print("News poller started.")

    async def on_message_delete(self, message: discord.Message):
        if not message.author.bot and message.content:
            deleted_messages[message.channel.id] = message

    async def on_message(self, message: discord.Message):
        if message.author.bot:
            return

        parts   = message.content.strip().split()
        if not parts:
            return
        cmd     = parts[0].lower()
        channel = message.channel

        # ── Public utility: .price ─────────────────────────────────────────────
        if cmd == ".price":
            sym = parts[1].upper() if len(parts) >= 2 else None
            await channel.send(await build_price_text(sym))
            return

        # ── Public utility: .convert / .calc ───────────────────────────────────
        if cmd in (".convert", ".calc"):
            sym = next(
                (p.upper() for p in parts[1:]
                 if any(c["symbol"] == p.upper() for c in COIN_MAP.values())),
                None,
            )
            if not sym:
                await channel.send(
                    "Usage: `.convert <amount> <coin>` — e.g. `.convert 39.23 eth` or `.convert 0.28 eth`."
                )
                return
            arg = " ".join(p for p in parts[1:] if p.upper() != sym)
            await channel.send(await build_convert_text(arg, sym))
            return

        # ── Public utility: .balance / .bal ────────────────────────────────────
        if cmd in (".balance", ".bal"):
            if len(parts) < 2:
                await channel.send("Usage: `.balance <address>`")
                return
            await channel.send(await build_balance_text(parts[1].strip()))
            return

        # ── Public utility: .news ──────────────────────────────────────────────
        if cmd == ".news":
            items = await fetch_news_items()
            query = " ".join(parts[1:]).strip().lower()
            if query:
                items = [it for it in items
                         if query in it["title"].lower() or query in it["description"].lower()]
            if not items:
                await channel.send("No news found right now. Try again in a bit.")
                return
            await send_raw_embed(
                channel.id, build_news_list_payload(items, query or None),
                file_path=LOGO_PATH, filename="transparent_logo.png",
            )
            return

        # ── Admin: moderation + ticket management ──────────────────────────────
        if cmd in (
            ".unmute", ".unban", ".warn", ".warnings", ".unwarn",
            ".lock", ".unlock", ".slowmode",
            ".tickets", ".add", ".remove", ".rename", ".transcript", ".stats", ".reopen",
        ):
            if not message.guild:
                return
            if not is_admin(message.author):
                await channel.send("You don't have permission to use this command.")
                return
            await run_admin_command(message, cmd, parts)
            return

        # ── Moderation commands ───────────────────────────────────────────────
        if cmd in (".ban", ".kick", ".mute", ".purge"):
            if not is_mod(message.author):
                return

            if cmd == ".ban":
                if not message.mentions:
                    await channel.send("Mention a user to ban.")
                    return
                target = message.mentions[0]
                reason = " ".join(parts[2:]) if len(parts) > 2 else "No reason provided."
                await message.guild.ban(target, reason=reason, delete_message_days=0)
                await channel.send("👍")

            elif cmd == ".kick":
                if not message.mentions:
                    await channel.send("Mention a user to kick.")
                    return
                target = message.guild.get_member(message.mentions[0].id)
                reason = " ".join(parts[2:]) if len(parts) > 2 else "No reason provided."
                await target.kick(reason=reason)
                await channel.send("👍")

            elif cmd == ".mute":
                if not message.mentions:
                    await channel.send("Mention a user to mute.")
                    return
                import datetime
                target = message.guild.get_member(message.mentions[0].id)
                await target.timeout(datetime.timedelta(hours=1), reason="Muted by moderator.")
                await channel.send("👍")

            elif cmd == ".purge":
                if len(parts) < 2 or not parts[1].isdigit():
                    await channel.send("Usage: `.purge <amount>`")
                    return
                amount = min(int(parts[1]), 1000)
                await channel.purge(limit=amount + 1)
                confirm = await channel.send("👍")
                await asyncio.sleep(3)
                try:
                    await confirm.delete()
                except discord.NotFound:
                    pass
            return

        # ── .snipe ───────────────────────────────────────────────────────────
        if cmd == ".snipe":
            deleted = deleted_messages.get(channel.id)
            if not deleted:
                await channel.send("No recently deleted messages found.")
                return
            sent_at  = discord.utils.format_dt(deleted.created_at, style="R")
            content  = deleted.content or "*[no text content]*"
            payload  = build_snipe_payload(
                deleted.author.display_name,
                str(deleted.author.display_avatar.url),
                content,
                sent_at,
            )
            await send_raw_embed(channel.id, payload, file_path=LOGO_PATH, filename="transparent_logo.png")
            return

        # ── .txid ────────────────────────────────────────────────────────────
        if cmd == ".txid":
            if len(parts) < 2:
                await channel.send("Usage: `.txid <transaction_id>`")
                return
            txid  = parts[1].strip()
            chain = detect_chain(txid)
            sender, destination, amount_str, confs, is_confirmed = await fetch_tx_details(chain, txid)
            if sender is None:
                await channel.send("Transaction not found. Please check the ID and try again.")
                return
            payload = build_txid_payload(chain, txid, sender, destination, amount_str, confs, is_confirmed)
            sent_msg = await send_raw_embed(channel.id, payload, file_path=LOGO_PATH, filename="transparent_logo.png")
            if not is_confirmed and sent_msg:
                asyncio.create_task(poll_tx_confirmations_channel(
                    chain, txid, channel.id, sent_msg, sender, destination, amount_str
                ))
            return

        # ── Ticket commands (.paid / .close) ─────────────────────────────────
        if cmd not in (".close", ".paid"):
            return

        if not hasattr(channel, "category") or not channel.category or channel.category.name != "Tickets":
            return

        ticket = await tickets.find_one({"channel_id": channel.id})
        author_is_admin = message.author.guild_permissions.administrator
        is_creator = ticket and ticket["user_id"] == message.author.id

        if not (author_is_admin or is_creator):
            await channel.send("Only the ticket creator or an admin can close this ticket.")
            return

        if cmd == ".paid":
            if message.author.id != 1501009971364499508:
                await channel.send("You don't have permission to use this command.")
                return

            if not ticket:
                await channel.send("No ticket found for this channel.")
                return

            amount_usd = ticket.get("amount_usd", 0)
            amount_crypto = ticket.get("amount_crypto", 0)
            coin_symbol = ticket.get("coin", "")
            wallet_type = ticket.get("wallet_type", "own")

            result = await tickets.update_one(
                {"channel_id": channel.id, "status": {"$ne": "paid"}},
                {"$set": {"status": "paid"}}
            )
            if result.modified_count == 0:
                return

            wallet_address = ticket.get("wallet_address", "")

            # — 1. Payment Confirmed in ticket —
            if wallet_type == "sonarpay":
                confirmed_msg = (
                    f"**Payment Confirmed**\n"
                    f"Your payment of **${amount_usd:.2f}** has been successfully processed "
                    f"and your cryptocurrency will be credited to your wallet shortly."
                )
            else:
                confirmed_msg = (
                    f"**Payment Confirmed**\n"
                    f"Your payment of **${amount_usd:.2f}** has been successfully processed. "
                    f"Your **{amount_crypto} {coin_tag(coin_symbol)}** will be sent to your wallet shortly."
                )
            await channel.send(confirmed_msg)

            # — 2. Send on-chain then DM the tx link —
            if wallet_address:
                try:
                    if coin_symbol == "SOL":
                        lamports     = int(float(amount_crypto) * LAMPORTS_PER_SOL)
                        tx_sig       = await send_sol_onchain(wallet_address, lamports)
                        explorer_url = f"https://solscan.io/tx/{tx_sig}"
                    elif coin_symbol == "ETH":
                        loop         = asyncio.get_event_loop()
                        tx_sig       = await loop.run_in_executor(None, _send_eth_sync, wallet_address, float(amount_crypto))
                        explorer_url = f"https://etherscan.io/tx/{tx_sig}"
                    elif coin_symbol == "LTC":
                        tx_sig       = await send_ltc_onchain(wallet_address, float(amount_crypto))
                        explorer_url = f"https://live.blockcypher.com/ltc/tx/{tx_sig}"
                    else:
                        tx_sig, explorer_url = None, None

                    if tx_sig:
                        try:
                            user_obj = await channel.guild.fetch_member(ticket["user_id"])
                            await user_obj.send(
                                f"Your **{amount_crypto} {coin_tag(coin_symbol)}** has been sent to your wallet.\n\n"
                                f"[View Transaction]({explorer_url})"
                            )
                        except (discord.NotFound, discord.Forbidden):
                            pass
                except Exception as e:
                    await channel.send(f"Failed to send {coin_symbol}: {e}")
            return

        if cmd == ".close":
            result = await tickets.update_one(
                {"channel_id": channel.id, "status": {"$nin": ["closing", "closed"]}},
                {"$set": {"status": "closing"}}
            )
            if result.modified_count == 0:
                return

            await channel.send("Ticket closing in 5 seconds...")
            await asyncio.sleep(5)
            current = await tickets.find_one({"channel_id": channel.id})
            if not current or current.get("status") != "closing":
                return  # reopened during the countdown
            await tickets.update_one({"channel_id": channel.id}, {"$set": {"status": "closed"}})
            await channel.delete(reason=f"Ticket closed by {message.author}")

    async def on_interaction(self, interaction: discord.Interaction):
        if interaction.type != discord.InteractionType.component:
            return

        custom_id = interaction.data.get("custom_id")

        # — Wallet dropdown —
        if custom_id == "p_316152184037183489":
            value = interaction.data["values"][0]
            if value == "iqQCvpNCME":  # View Wallets
                user = interaction.user
                sol_w = await get_user_wallet(user.id, "SOL")
                ltc_w = await get_user_wallet(user.id, "LTC")
                eth_w = await get_user_wallet(user.id, "ETH")
                payload = build_wallet_view_payload(
                    sol_w["address"] if sol_w else None,
                    ltc_w["address"] if ltc_w else None,
                    eth_w["address"] if eth_w else None,
                )
                await update_interaction_msg(
                    interaction.id, interaction.token, payload,
                    file_path=LOGO_PATH, filename="transparent_logo.png"
                )

            elif value in WALLET_VALUE_MAP:  # Coin selected → show detail
                symbol  = WALLET_VALUE_MAP[value]
                user    = interaction.user
                wallet  = await get_user_wallet(user.id, symbol)
                address = wallet["address"] if wallet else None
                if not address:
                    await _interaction_callback(interaction.id, interaction.token, {"type": 6})
                    return
                try:
                    bal, price, change_24h, tx_count = await fetch_coin_info(symbol, address)
                except Exception as e:
                    print(f"fetch_coin_info failed for {symbol} {address}: {e}")
                    await _interaction_callback(
                        interaction.id, interaction.token,
                        {"type": 4, "data": {"content": "Failed to fetch wallet data. Please try again in a moment.", "flags": 64}}
                    )
                    return
                payload = build_coin_detail_payload(symbol, address, bal, price, change_24h, tx_count)
                await update_interaction_msg(
                    interaction.id, interaction.token, payload,
                    file_path=LOGO_PATH, filename="transparent_logo.png"
                )

            elif value.startswith("send_crypto_"):
                symbol  = value[len("send_crypto_"):]
                user    = interaction.user
                wallet  = await get_user_wallet(user.id, symbol)
                if not wallet:
                    await _interaction_callback(
                        interaction.id, interaction.token,
                        {"type": 4, "data": {"content": "No wallet found for this coin.", "flags": 64}}
                    )
                    return
                await update_interaction_msg(
                    interaction.id, interaction.token,
                    _send_step_payload(
                        f"-# SonarPay\n"
                        f"# SonarWallet — Send {COIN_NAMES.get(symbol, symbol)}\n\n"
                        f"*Type the destination **{symbol}** address below.*\n\n"
                        f"-# Type `cancel` to abort."
                    ),
                    file_path=LOGO_PATH, filename="transparent_logo.png",
                )
                asyncio.create_task(
                    handle_send_crypto(interaction.channel_id, interaction.message.id, user, symbol)
                )

            elif value.startswith("view_tx_"):
                symbol  = value[len("view_tx_"):]
                user    = interaction.user
                wallet  = await get_user_wallet(user.id, symbol)
                address = wallet["address"] if wallet else None
                if not address:
                    await _interaction_callback(interaction.id, interaction.token, {"type": 6})
                    return
                try:
                    txs = await fetch_transactions(symbol, address)
                except Exception as e:
                    print(f"fetch_transactions failed for {symbol} {address}: {e}")
                    await _interaction_callback(
                        interaction.id, interaction.token,
                        {"type": 4, "data": {"content": "Failed to fetch transactions. Please try again.", "flags": 64}}
                    )
                    return
                payload = build_transactions_payload(symbol, address, txs)
                await update_interaction_msg(
                    interaction.id, interaction.token, payload,
                    file_path=LOGO_PATH, filename="transparent_logo.png"
                )

            else:
                await _interaction_callback(interaction.id, interaction.token, {"type": 6})
            return

        if custom_id.startswith("back_to_coin_"):
            symbol  = custom_id[len("back_to_coin_"):]
            user    = interaction.user
            wallet  = await get_user_wallet(user.id, symbol)
            address = wallet["address"] if wallet else None
            if not address:
                await _interaction_callback(interaction.id, interaction.token, {"type": 6})
                return
            try:
                bal, price, change_24h, tx_count = await fetch_coin_info(symbol, address)
            except Exception as e:
                print(f"fetch_coin_info failed on back_to_coin for {symbol}: {e}")
                await _interaction_callback(
                    interaction.id, interaction.token,
                    {"type": 4, "data": {"content": "Failed to fetch wallet data. Please try again.", "flags": 64}}
                )
                return
            payload = build_coin_detail_payload(symbol, address, bal, price, change_24h, tx_count)
            await update_interaction_msg(
                interaction.id, interaction.token, payload,
                file_path=LOGO_PATH, filename="transparent_logo.png"
            )
            return

        if custom_id != "p_315765539706245123":
            return

        value = interaction.data["values"][0]
        coin = COIN_MAP.get(value)
        if not coin:
            return

        guild = interaction.guild
        user = interaction.user
        order_message_id = interaction.message.id
        order_channel_id = interaction.channel_id

        try:
            await interaction.response.defer(ephemeral=True)
        except (discord.NotFound, discord.HTTPException):
            return

        # Enforce 1 open ticket per user
        existing_ticket = await tickets.find_one({
            "user_id": user.id,
            "guild_id": guild.id,
            "status": {"$nin": ["closed", "expired"]},
        })
        if existing_ticket:
            existing_channel = guild.get_channel(existing_ticket["channel_id"])
            if existing_channel:
                await interaction.followup.send(
                    f"You already have an open ticket: {existing_channel.mention}", ephemeral=True
                )
                asyncio.create_task(reset_order_message(order_channel_id, order_message_id))
                return
            else:
                await update_ticket(existing_ticket["channel_id"], {"status": "closed"})

        tickets_cat = discord.utils.get(guild.categories, name="Tickets")
        if not tickets_cat:
            await interaction.followup.send(
                "Tickets category not found. Please run `/setup` first.", ephemeral=True
            )
            return

        safe_name = re.sub(r"[^a-z0-9]", "-", user.display_name.lower())[:20].strip("-") or "user"
        channel_name = f"{coin['symbol'].lower()}-{safe_name}"

        overwrites = {
            guild.default_role: discord.PermissionOverwrite(view_channel=False),
            user: discord.PermissionOverwrite(
                view_channel=True, send_messages=True, read_message_history=True
            ),
        }
        for role in guild.roles:
            if role.permissions.administrator:
                overwrites[role] = discord.PermissionOverwrite(
                    view_channel=True, send_messages=True, read_message_history=True
                )

        channel = await guild.create_text_channel(
            channel_name, category=tickets_cat, overwrites=overwrites
        )

        await create_ticket(channel.id, user.id, guild.id, coin)

        await interaction.followup.send(
            f"Ticket created: {channel.mention}", ephemeral=True
        )

        asyncio.create_task(handle_ticket(channel, user, coin))
        asyncio.create_task(reset_order_message(order_channel_id, order_message_id))


client = SonarPayBot()


@client.tree.command(name="setup", description="Set up SonarPay categories and channels")
@app_commands.checks.has_permissions(administrator=True)
async def setup(interaction: discord.Interaction):
    guild = interaction.guild

    if discord.utils.get(guild.categories, name="SonarPay"):
        await interaction.response.send_message("SonarPay is already set up.", ephemeral=True)
        return

    await interaction.response.defer(ephemeral=True)

    everyone = guild.default_role

    category = await guild.create_category("SonarPay")
    order_channel = await guild.create_text_channel("order", category=category)
    await guild.create_text_channel("transactions", category=category)

    adminlogs_overwrites = {
        everyone: discord.PermissionOverwrite(view_channel=False),
    }
    for role in guild.roles:
        if role.permissions.administrator:
            adminlogs_overwrites[role] = discord.PermissionOverwrite(
                view_channel=True, send_messages=True
            )
    await guild.create_text_channel("adminlogs", category=category, overwrites=adminlogs_overwrites)

    await guild.create_category("Tickets")

    await save_guild(guild.id, {
        "order_channel_id": order_channel.id,
        "setup_at": __import__("datetime").datetime.now(__import__("datetime").timezone.utc),
    })

    order_message_id = await send_raw_embed(order_channel.id, ORDER_PAYLOAD)
    if order_message_id:
        await save_guild(guild.id, {"order_message_id": order_message_id})

    await interaction.followup.send("SonarPay setup complete. Channels created.", ephemeral=True)


@setup.error
async def setup_error(interaction: discord.Interaction, error: app_commands.AppCommandError):
    if isinstance(error, app_commands.MissingPermissions):
        await interaction.response.send_message(
            "You need Administrator permission to run this.", ephemeral=True
        )


@client.tree.command(name="sync", description="Sync slash commands (owner only)")
@app_commands.checks.has_permissions(administrator=True)
async def sync(interaction: discord.Interaction):
    await interaction.response.defer(ephemeral=True)
    await client.tree.sync()
    await interaction.followup.send("Commands synced.", ephemeral=True)


@client.tree.command(name="txid", description="Look up a transaction and track its confirmations")
@app_commands.describe(txid="Transaction ID (Solana, Litecoin, or Ethereum)")
async def txid_cmd(interaction: discord.Interaction, txid: str):
    chain = detect_chain(txid.strip())
    sender, destination, amount_str, confs, is_confirmed = await fetch_tx_details(chain, txid.strip())

    if sender is None:
        await respond_interaction(interaction.id, interaction.token, {
            "flags": 64, "content": "Transaction not found. Please double-check the ID and try again.",
        })
        return

    payload = build_txid_payload(chain, txid, sender, destination, amount_str, confs, is_confirmed)
    await respond_interaction(interaction.id, interaction.token, payload,
                              file_path=LOGO_PATH, filename="transparent_logo.png")

    if not is_confirmed:
        asyncio.create_task(poll_tx_confirmations(
            chain, txid, interaction.application_id, interaction.token,
            sender, destination, amount_str,
        ))


@client.tree.command(name="wallet", description="View your SonarPay wallet (DMs only)")
async def wallet_cmd(interaction: discord.Interaction):
    if interaction.guild is not None:
        await interaction.response.send_message(
            "This command can only be used in DMs. Message the bot directly to use it.",
            ephemeral=True,
        )
        return
    await respond_interaction(interaction.id, interaction.token, WALLET_MENU_PAYLOAD, file_path=LOGO_PATH, filename="transparent_logo.png")


# ── Public slash commands (usable in servers AND DMs) ────────────────────────

_COIN_CHOICES = [
    app_commands.Choice(name="Litecoin (LTC)", value="LTC"),
    app_commands.Choice(name="Solana (SOL)",   value="SOL"),
    app_commands.Choice(name="Ethereum (ETH)", value="ETH"),
]


@client.tree.command(name="price", description="Check live crypto prices")
@app_commands.describe(coin="Coin to check — leave empty for all three")
@app_commands.choices(coin=_COIN_CHOICES)
async def price_slash(interaction: discord.Interaction, coin: app_commands.Choice[str] | None = None):
    await interaction.response.defer()
    await interaction.followup.send(await build_price_text(coin.value if coin else None))


@client.tree.command(name="convert", description="Convert between USD and crypto")
@app_commands.describe(
    amount="A USD amount like 39.23 or a crypto amount like 0.28372",
    coin="Which coin to convert against",
)
@app_commands.choices(coin=_COIN_CHOICES)
async def convert_slash(interaction: discord.Interaction, amount: str, coin: app_commands.Choice[str]):
    await interaction.response.defer()
    await interaction.followup.send(await build_convert_text(amount, coin.value))


@client.tree.command(name="balance", description="Check the balance of any wallet address")
@app_commands.describe(address="An LTC, SOL, or ETH address")
async def balance_slash(interaction: discord.Interaction, address: str):
    await interaction.response.defer()
    await interaction.followup.send(await build_balance_text(address.strip()))


@client.tree.command(name="news", description="Get the latest crypto news")
@app_commands.describe(query="Filter by keyword or coin (optional)")
async def news_slash(interaction: discord.Interaction, query: str = None):
    await interaction.response.defer()
    items = await fetch_news_items()
    if query:
        q = query.strip().lower()
        items = [it for it in items
                 if q in it["title"].lower() or q in it["description"].lower()]
    if not items:
        await interaction.followup.send("No news found right now. Try again in a bit.")
        return
    await edit_interaction_response(
        interaction.application_id, interaction.token,
        build_news_list_payload(items, query),
    )


# ── Admin slash commands (hidden from non-admins by default) ─────────────────
# default_permissions(administrator=True) hides these in the client for anyone
# without Administrator. The is_admin() check also honours the ADMIN_ROLE_ID.

async def _deny_if_not_admin(interaction: discord.Interaction) -> bool:
    if not is_admin(interaction.user):
        await interaction.response.send_message(
            "You don't have permission to use this command.", ephemeral=True
        )
        return True
    return False


@client.tree.command(name="unmute", description="Remove a user's timeout")
@app_commands.guild_only()
@app_commands.default_permissions(administrator=True)
@app_commands.describe(user="User to unmute")
async def unmute_slash(interaction: discord.Interaction, user: discord.Member):
    if await _deny_if_not_admin(interaction):
        return
    await user.timeout(None, reason=f"Unmuted by {interaction.user}")
    await interaction.response.send_message(f"Unmuted {user.mention}.", ephemeral=True)


@client.tree.command(name="unban", description="Unban a user by ID")
@app_commands.guild_only()
@app_commands.default_permissions(administrator=True)
@app_commands.describe(user_id="Numeric ID of the user to unban")
async def unban_slash(interaction: discord.Interaction, user_id: str):
    if await _deny_if_not_admin(interaction):
        return
    try:
        uid = int(user_id.strip("<@!>"))
    except ValueError:
        await interaction.response.send_message("Provide the user's numeric ID.", ephemeral=True)
        return
    try:
        await interaction.guild.unban(discord.Object(id=uid))
        await interaction.response.send_message("Unbanned.", ephemeral=True)
    except discord.NotFound:
        await interaction.response.send_message("That user isn't banned.", ephemeral=True)


@client.tree.command(name="warn", description="Warn a user")
@app_commands.guild_only()
@app_commands.default_permissions(administrator=True)
@app_commands.describe(user="User to warn", reason="Reason for the warning")
async def warn_slash(interaction: discord.Interaction, user: discord.Member, reason: str = "No reason provided."):
    if await _deny_if_not_admin(interaction):
        return
    count = await add_warning(interaction.guild.id, user.id, interaction.user.id, reason)
    await interaction.response.send_message(
        f"Warned {user.mention} — **{count}** warning(s) total.\nReason: {reason}"
    )
    try:
        await user.send(f"You were warned in **{interaction.guild.name}**.\nReason: {reason}")
    except (discord.Forbidden, discord.HTTPException):
        pass


@client.tree.command(name="warnings", description="View a user's warnings")
@app_commands.guild_only()
@app_commands.default_permissions(administrator=True)
@app_commands.describe(user="User to check")
async def warnings_slash(interaction: discord.Interaction, user: discord.Member):
    if await _deny_if_not_admin(interaction):
        return
    await interaction.response.send_message(
        await build_warnings_text(interaction.guild.id, user.id, user.display_name),
        ephemeral=True,
    )


@client.tree.command(name="unwarn", description="Clear all of a user's warnings")
@app_commands.guild_only()
@app_commands.default_permissions(administrator=True)
@app_commands.describe(user="User to clear warnings for")
async def unwarn_slash(interaction: discord.Interaction, user: discord.Member):
    if await _deny_if_not_admin(interaction):
        return
    n = await clear_warnings(interaction.guild.id, user.id)
    await interaction.response.send_message(f"Cleared **{n}** warning(s) for {user.mention}.", ephemeral=True)


@client.tree.command(name="lock", description="Lock this channel")
@app_commands.guild_only()
@app_commands.default_permissions(administrator=True)
async def lock_slash(interaction: discord.Interaction):
    if await _deny_if_not_admin(interaction):
        return
    everyone  = interaction.guild.default_role
    overwrite = interaction.channel.overwrites_for(everyone)
    overwrite.send_messages = False
    await interaction.channel.set_permissions(everyone, overwrite=overwrite)
    await interaction.response.send_message("🔒 Channel locked.")


@client.tree.command(name="unlock", description="Unlock this channel")
@app_commands.guild_only()
@app_commands.default_permissions(administrator=True)
async def unlock_slash(interaction: discord.Interaction):
    if await _deny_if_not_admin(interaction):
        return
    everyone  = interaction.guild.default_role
    overwrite = interaction.channel.overwrites_for(everyone)
    overwrite.send_messages = None
    await interaction.channel.set_permissions(everyone, overwrite=overwrite)
    await interaction.response.send_message("🔓 Channel unlocked.")


@client.tree.command(name="slowmode", description="Set channel slowmode")
@app_commands.guild_only()
@app_commands.default_permissions(administrator=True)
@app_commands.describe(seconds="Delay in seconds (0 to disable)")
async def slowmode_slash(interaction: discord.Interaction, seconds: int):
    if await _deny_if_not_admin(interaction):
        return
    secs = max(0, min(seconds, 21600))
    await interaction.channel.edit(slowmode_delay=secs)
    await interaction.response.send_message(
        f"Slowmode set to **{secs}s**." if secs else "Slowmode disabled."
    )


@client.tree.command(name="tickets", description="List open tickets")
@app_commands.guild_only()
@app_commands.default_permissions(administrator=True)
async def tickets_slash(interaction: discord.Interaction):
    if await _deny_if_not_admin(interaction):
        return
    await interaction.response.send_message(await build_tickets_text(interaction.guild.id), ephemeral=True)


@client.tree.command(name="stats", description="Show SonarPay sales stats")
@app_commands.guild_only()
@app_commands.default_permissions(administrator=True)
async def stats_slash(interaction: discord.Interaction):
    if await _deny_if_not_admin(interaction):
        return
    await interaction.response.send_message(await build_stats_text(interaction.guild.id), ephemeral=True)


@client.tree.command(name="add", description="Add a user to this ticket")
@app_commands.guild_only()
@app_commands.default_permissions(administrator=True)
@app_commands.describe(user="User to add")
async def add_slash(interaction: discord.Interaction, user: discord.Member):
    if await _deny_if_not_admin(interaction):
        return
    ch = interaction.channel
    if not getattr(ch, "category", None) or ch.category.name != "Tickets":
        await interaction.response.send_message("This isn't a ticket channel.", ephemeral=True)
        return
    await ch.set_permissions(user, view_channel=True, send_messages=True)
    await interaction.response.send_message(f"Added {user.mention} to the ticket.")


@client.tree.command(name="remove", description="Remove a user from this ticket")
@app_commands.guild_only()
@app_commands.default_permissions(administrator=True)
@app_commands.describe(user="User to remove")
async def remove_slash(interaction: discord.Interaction, user: discord.Member):
    if await _deny_if_not_admin(interaction):
        return
    ch = interaction.channel
    if not getattr(ch, "category", None) or ch.category.name != "Tickets":
        await interaction.response.send_message("This isn't a ticket channel.", ephemeral=True)
        return
    await ch.set_permissions(user, overwrite=None)
    await interaction.response.send_message(f"Removed {user.mention} from the ticket.")


@client.tree.command(name="rename", description="Rename this channel")
@app_commands.guild_only()
@app_commands.default_permissions(administrator=True)
@app_commands.describe(name="New channel name")
async def rename_slash(interaction: discord.Interaction, name: str):
    if await _deny_if_not_admin(interaction):
        return
    new_name = name.replace(" ", "-")[:90]
    await interaction.channel.edit(name=new_name)
    await interaction.response.send_message(f"Renamed to `{new_name}`.", ephemeral=True)


@client.tree.command(name="transcript", description="Export this channel's transcript")
@app_commands.guild_only()
@app_commands.default_permissions(administrator=True)
async def transcript_slash(interaction: discord.Interaction):
    if await _deny_if_not_admin(interaction):
        return
    import io
    await interaction.response.defer(ephemeral=True)
    lines = []
    async for m in interaction.channel.history(limit=500, oldest_first=True):
        ts = m.created_at.strftime("%Y-%m-%d %H:%M")
        lines.append(f"[{ts}] {m.author.display_name}: {m.content}")
    data = ("\n".join(lines) or "No messages.").encode("utf-8")
    file = discord.File(io.BytesIO(data), filename=f"transcript-{interaction.channel.id}.txt")
    await interaction.followup.send(f"Transcript — {len(lines)} messages.", file=file, ephemeral=True)


@client.tree.command(name="reopen", description="Cancel a pending ticket close")
@app_commands.guild_only()
@app_commands.default_permissions(administrator=True)
async def reopen_slash(interaction: discord.Interaction):
    if await _deny_if_not_admin(interaction):
        return
    result = await tickets.update_one(
        {"channel_id": interaction.channel.id, "status": {"$in": ["closing", "closed"]}},
        {"$set": {"status": "open"}},
    )
    if result.modified_count:
        await interaction.response.send_message("Ticket reopened. Pending close cancelled.")
    else:
        await interaction.response.send_message("No closing ticket to reopen here.", ephemeral=True)


client.run(TOKEN)
