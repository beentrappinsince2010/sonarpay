import os
from datetime import datetime, timezone
import motor.motor_asyncio
from dotenv import load_dotenv

load_dotenv()

_client = motor.motor_asyncio.AsyncIOMotorClient(os.getenv("MONGO_URI"))
_db = _client["sonarpay"]

tickets = _db["tickets"]
transactions = _db["transactions"]
guilds = _db["guilds"]
user_wallets = _db["user_wallets"]
warnings = _db["warnings"]
news_posts = _db["news_posts"]


async def news_already_posted(item_id: str) -> bool:
    return await news_posts.find_one({"_id": item_id}) is not None


async def mark_news_posted(item_id: str, title: str) -> None:
    await news_posts.update_one(
        {"_id": item_id},
        {"$setOnInsert": {"_id": item_id, "title": title, "posted_at": datetime.now(timezone.utc)}},
        upsert=True,
    )


async def create_ticket(channel_id: int, user_id: int, guild_id: int, coin: dict) -> None:
    await tickets.insert_one({
        "channel_id": channel_id,
        "user_id": user_id,
        "guild_id": guild_id,
        "coin": coin["symbol"],
        "status": "open",
        "created_at": datetime.now(timezone.utc),
    })


async def update_ticket(channel_id: int, data: dict) -> None:
    await tickets.update_one({"channel_id": channel_id}, {"$set": data})


async def get_user_wallet(user_id: int, symbol: str) -> dict | None:
    return await user_wallets.find_one({"user_id": user_id, "coin": symbol}, {"_id": 0})


async def save_user_wallet(user_id: int, symbol: str, wallet: dict) -> None:
    await user_wallets.update_one(
        {"user_id": user_id, "coin": symbol},
        {"$setOnInsert": {
            "user_id": user_id,
            "coin": symbol,
            "address": wallet["address"],
            "private_key": wallet["private_key"],
            "created_at": datetime.now(timezone.utc),
        }},
        upsert=True,
    )


async def add_warning(guild_id: int, user_id: int, mod_id: int, reason: str) -> int:
    await warnings.insert_one({
        "guild_id": guild_id,
        "user_id": user_id,
        "mod_id": mod_id,
        "reason": reason,
        "created_at": datetime.now(timezone.utc),
    })
    return await warnings.count_documents({"guild_id": guild_id, "user_id": user_id})


async def get_warnings(guild_id: int, user_id: int) -> list:
    cursor = warnings.find({"guild_id": guild_id, "user_id": user_id}).sort("created_at", 1)
    return await cursor.to_list(length=100)


async def clear_warnings(guild_id: int, user_id: int) -> int:
    result = await warnings.delete_many({"guild_id": guild_id, "user_id": user_id})
    return result.deleted_count


async def save_guild(guild_id: int, data: dict) -> None:
    await guilds.update_one(
        {"guild_id": guild_id},
        {"$set": {"guild_id": guild_id, **data}},
        upsert=True,
    )
