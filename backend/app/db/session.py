"""
Async MongoDB connection using Motor (async driver for PyMongo).
"""

from motor.motor_asyncio import AsyncIOMotorClient
from app.core.config import settings

# Global client & database references (initialized on app startup)
_client: AsyncIOMotorClient | None = None
_db = None


def get_client() -> AsyncIOMotorClient:
    global _client
    if _client is None:
        _client = AsyncIOMotorClient(settings.MONGODB_URI)
    return _client


def get_database():
    """Return the default database from the connection URI."""
    global _db
    if _db is None:
        client = get_client()
        # Extract DB name from URI, or use default
        _db = client.get_default_database()
    return _db


async def get_db():
    """FastAPI dependency that provides the MongoDB database handle."""
    return get_database()


async def close_db():
    """Close the MongoDB connection (call on app shutdown)."""
    global _client, _db
    if _client is not None:
        _client.close()
        _client = None
        _db = None
