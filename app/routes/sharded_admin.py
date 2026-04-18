# =============================================================================
# app/routes/sharded_admin.py  –  Shard Health & Debug Endpoints
# Assignment 4: Database Sharding – Campus Trading Application
# =============================================================================

from flask import Blueprint, jsonify, session, render_template
from sqlalchemy import text
from ..shard_router import (
    check_shard_health,
    get_shard_connection,
    get_all_shard_ids,
    scatter_gather,
    get_shard_id,
    NUM_SHARDS,
)
from ..helpers import admin_required

sharded_admin_bp = Blueprint("sharded_admin", __name__, url_prefix="/shard/admin")


# ─────────────────────────────────────────────────────────────────────────────
# GET /shard/admin/health  –  Ping all shards
# ─────────────────────────────────────────────────────────────────────────────

@sharded_admin_bp.route("/health", methods=["GET"])
@admin_required
def shard_health():
    """Ping all three shard nodes and report their status."""
    health = check_shard_health()
    overall = "ok" if all(v == "up" for v in health.values()) else "degraded"
    return jsonify({
        "overall_status": overall,
        "shards": {f"shard_{k}": v for k, v in health.items()},
    })


# ─────────────────────────────────────────────────────────────────────────────
# GET /shard/admin/distribution  –  Row counts per shard per table
# ─────────────────────────────────────────────────────────────────────────────

@sharded_admin_bp.route("/distribution", methods=["GET"])
@admin_required
def shard_distribution():
    """
    Report how many rows are in each shard for each sharded table.
    Useful for verifying even distribution and absence of skew.
    """
    tables = [
        "Members",
        "Products",
        "TransactionHistory",
        "Demands",
        "Bargaining_Proposals",
    ]

    report = {}
    for base_table in tables:
        report[base_table] = {}
        total = 0
        for shard_id in get_all_shard_ids():
            tbl = f"shard_{shard_id}_{base_table}"
            try:
                with get_shard_connection(shard_id) as conn:
                    count = conn.execute(
                        text(f"SELECT COUNT(*) FROM `{tbl}`")
                    ).scalar()
                    report[base_table][f"shard_{shard_id}"] = count
                    total += count
            except Exception as e:
                report[base_table][f"shard_{shard_id}"] = f"error: {e}"
        report[base_table]["total"] = total

    return jsonify({
        "num_shards": NUM_SHARDS,
        "distribution": report,
    })


# ─────────────────────────────────────────────────────────────────────────────
# GET /shard/admin/routing-demo  –  Show shard routing for a member_id
# GET /shard/admin/routing-demo?member_id=5
# ─────────────────────────────────────────────────────────────────────────────

@sharded_admin_bp.route("/routing-demo", methods=["GET"])
@admin_required
def routing_demo():
    """
    Demonstrate the routing formula for a given member_id.
    Returns which shard each table query would go to.
    """
    member_id = int(session.get("member_id", 1))
    override  = int(session.get("member_id", member_id))

    shard_id = get_shard_id(member_id)
    return jsonify({
        "member_id":          member_id,
        "formula":            f"{member_id} % {NUM_SHARDS} = {shard_id}",
        "shard_id":           shard_id,
        "shard_tables": {
            "Members":               f"shard_{shard_id}_Members",
            "Products":              f"shard_{shard_id}_Products  (as seller)",
            "TransactionHistory":    f"shard_{shard_id}_TransactionHistory  (as buyer)",
            "Demands":               f"shard_{shard_id}_Demands",
            "Bargaining_Proposals":  f"shard_{shard_id}_Bargaining_Proposals  (as buyer)",
        },
    })


# ─────────────────────────────────────────────────────────────────────────────
# GET /shard/admin/dashboard  –  HTML dashboard (optional visual)
# ─────────────────────────────────────────────────────────────────────────────

@sharded_admin_bp.route("/dashboard", methods=["GET"])
@admin_required
def shard_dashboard():
    """Simple HTML page showing shard health + distribution."""
    health = check_shard_health()

    tables = ["Members", "Products", "TransactionHistory", "Demands", "Bargaining_Proposals"]
    dist = {}
    for base_table in tables:
        dist[base_table] = {}
        for shard_id in get_all_shard_ids():
            tbl = f"shard_{shard_id}_{base_table}"
            try:
                with get_shard_connection(shard_id) as conn:
                    dist[base_table][shard_id] = conn.execute(
                        text(f"SELECT COUNT(*) FROM `{tbl}`")
                    ).scalar()
            except Exception as e:
                dist[base_table][shard_id] = f"ERR"

    return render_template(
        "shard_dashboard.html",
        health=health,
        distribution=dist,
        tables=tables,
        num_shards=NUM_SHARDS,
    )
