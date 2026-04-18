#!/usr/bin/env python3
# =============================================================================
# app/shard_router_sqlite.py – Shard Router for SQLite
# Assignment 4: Database Sharding – Campus Trading Application
#
# SIMPLIFIED for SQLite (all shards in same DB file)
# Routes queries to correct shard table: shard_X_<table>
#
# SHARD KEY: member_id (or seller_id/buyer_id depending on table)
# STRATEGY : Hash-based (key % 3)
# NUM SHARDS: 3
# =============================================================================

from sqlalchemy import create_engine, text
import os

NUM_SHARDS = 3

# Single SQLite database containing all shard tables
DB_PATH = os.getenv("CAMPUS_DB_PATH", "instance/campus_trading.db")
DB_URI = f"sqlite:///{DB_PATH}"

# Global engine (shared, all shards in same DB)
_engine = None


def get_engine():
    """Get or create the SQLite engine."""
    global _engine
    if _engine is None:
        _engine = create_engine(DB_URI, echo=False)
    return _engine


def get_shard_id(member_id: int) -> int:
    """
    Compute the shard that owns records for a given member_id.
    
    Formula: shard_id = member_id % NUM_SHARDS
    
    Examples:
        member_id=1  → 1 % 3 = 1  → shard_1
        member_id=3  → 3 % 3 = 0  → shard_0
        member_id=5  → 5 % 3 = 2  → shard_2
    """
    if member_id is None:
        raise ValueError("member_id must not be None for shard routing")
    return int(member_id) % NUM_SHARDS


def get_shard_table(shard_id: int, base_table: str) -> str:
    """
    Return the physical shard table name.
    
    Example:
        get_shard_table(0, 'Products') → 'shard_0_Products'
    """
    return f"shard_{shard_id}_{base_table}"


def get_shard_connection():
    """
    Return a SQLAlchemy Connection to the shared SQLite database.
    Use as context manager: with get_shard_connection() as conn: ...
    """
    return get_engine().connect()


def get_all_shard_ids() -> list:
    """Return list of all shard IDs."""
    return list(range(NUM_SHARDS))


def scatter_gather(query_fn, merge_fn=None):
    """
    Execute query_fn(shard_id, table_name) against ALL shards and merge results.
    
    Parameters:
        query_fn: callable(shard_id, table_name) -> list
        merge_fn: optional callable for custom merge
    
    Returns:
        List of merged results from all shards.
    """
    all_results = []
    errors = []
    
    for shard_id in get_all_shard_ids():
        try:
            table_name = None  # caller will determine this
            with get_engine().connect() as conn:
                rows = query_fn(shard_id, conn)
                if rows:
                    all_results.extend(rows)
        except Exception as e:
            errors.append({"shard_id": shard_id, "error": str(e)})
    
    if errors:
        print(f"[ShardRouter] Scatter-gather errors: {errors}")
    
    if merge_fn:
        return merge_fn(all_results)
    return all_results


def check_shard_health() -> dict:
    """
    Verify shard tables exist and are accessible.
    Returns dict: { shard_id: 'up' | 'down: <reason>' }
    """
    status = {}
    with get_engine().connect() as conn:
        for shard_id in get_all_shard_ids():
            try:
                # Check if at least one shard table exists
                tbl = get_shard_table(shard_id, "Members")
                conn.execute(text(f"SELECT 1 FROM `{tbl}` LIMIT 1"))
                status[shard_id] = "up"
            except Exception as e:
                status[shard_id] = f"down: {str(e)[:50]}"
    return status
