# =============================================================================
# app/config.py  –  Application Configuration (MODIFIED for Assignment 4)
#
# CHANGES: Added SHARD_* environment variable support.
#          All existing config keys are unchanged.
# =============================================================================

import os


class Config:
    SECRET_KEY = os.getenv('SECRET_KEY', 'dev-secret-key-change-in-production')
    SQLALCHEMY_DATABASE_URI = os.getenv('DATABASE_URL', 'sqlite:///campus_trading.db')
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    DEBUG = True

    # ── Shard Node Configuration (Assignment 4) ───────────────────────────────
    # These values are read by app/shard_router.py.
    # Override via environment variables for Docker deployment.
    SHARD_0_HOST     = os.getenv("SHARD_0_HOST",     "localhost")
    SHARD_0_PORT     = int(os.getenv("SHARD_0_PORT", "8081"))
    SHARD_0_USER     = os.getenv("SHARD_0_USER",     "root")
    SHARD_0_PASSWORD = os.getenv("SHARD_0_PASSWORD", "root")
    SHARD_0_DB       = os.getenv("SHARD_0_DB",       "campus_trading_shard_0")

    SHARD_1_HOST     = os.getenv("SHARD_1_HOST",     "localhost")
    SHARD_1_PORT     = int(os.getenv("SHARD_1_PORT", "8082"))
    SHARD_1_USER     = os.getenv("SHARD_1_USER",     "root")
    SHARD_1_PASSWORD = os.getenv("SHARD_1_PASSWORD", "root")
    SHARD_1_DB       = os.getenv("SHARD_1_DB",       "campus_trading_shard_1")

    SHARD_2_HOST     = os.getenv("SHARD_2_HOST",     "localhost")
    SHARD_2_PORT     = int(os.getenv("SHARD_2_PORT", "8083"))
    SHARD_2_USER     = os.getenv("SHARD_2_USER",     "root")
    SHARD_2_PASSWORD = os.getenv("SHARD_2_PASSWORD", "root")
    SHARD_2_DB       = os.getenv("SHARD_2_DB",       "campus_trading_shard_2")


# =============================================================================
# Module B – Test Configuration (unchanged from Assignment 3)
# =============================================================================

BASE_URL = os.getenv("BASE_URL", "http://localhost:5000")

USER_A = {
    "email":    "usera@example.com",
    "password": "password123",
    "name":     "User A (Seller)",
}

USER_B = {
    "email":    "userb@example.com",
    "password": "password123",
    "name":     "User B (Buyer 1)",
}

USER_C = {
    "email":    "userc@example.com",
    "password": "password123",
    "name":     "User C (Buyer 2)",
}

ALL_USERS = [USER_A, USER_B, USER_C]

STRESS_USERS        = 50
STRESS_SPAWN_RATE   = 10
STRESS_DURATION_SEC = 60
RACE_THREAD_COUNT   = 10
RACE_ITERATIONS     = 5
REQUEST_TIMEOUT     = 15
