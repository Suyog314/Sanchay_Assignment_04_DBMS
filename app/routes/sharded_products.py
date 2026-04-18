# =============================================================================
# app/routes/sharded_products.py  –  Shard-aware Product API endpoints
# Assignment 4: Database Sharding – Campus Trading Application
#
# This blueprint wraps the existing product operations and routes each query
# to the correct shard based on seller_id (shard key = member_id % 3).
#
# INTEGRATION: Register this blueprint in app/__init__.py ALONGSIDE (not
# replacing) the existing products_bp.  It exposes new /shard/ prefixed
# routes so both can coexist without breaking anything.
#
# Query routing summary:
#   INSERT product   → shard determined by seller_id (current user)
#   LOOKUP by id     → computed from seller_id (requires shard lookup)
#   MARKETPLACE list → scatter-gather across all shards + merge
#   MY LISTINGS      → single shard (seller owns the shard)
#   UPDATE / DELETE  → routed to seller's shard
#   RANGE queries    → scatter-gather, filter, merge
# =============================================================================

from flask import Blueprint, request, session, jsonify
from sqlalchemy import text
from ..shard_router import (
    get_shard_id,
    get_shard_connection,
    get_all_shard_ids,
    scatter_gather,
)

sharded_products_bp = Blueprint("sharded_products", __name__, url_prefix="/shard")


# ─────────────────────────────────────────────────────────────────────────────
# Helper: rows → list of dicts
# ─────────────────────────────────────────────────────────────────────────────

def rows_to_dicts(result_proxy) -> list:
    """Convert a SQLAlchemy ResultProxy into a list of plain dicts."""
    keys = result_proxy.keys()
    return [dict(zip(keys, row)) for row in result_proxy.fetchall()]


# ─────────────────────────────────────────────────────────────────────────────
# INSERT  –  Add a new product on the correct shard
# POST /shard/products
# Body JSON: { seller_id, title, description, price, category, condition }
# ─────────────────────────────────────────────────────────────────────────────

@sharded_products_bp.route("/products", methods=["POST"])
def shard_insert_product():
    """
    Route a new product INSERT to the shard that owns the seller.
    The seller_id is the shard key: shard_id = seller_id % 3.
    """
    data = request.get_json(force=True)
    seller_id = data.get("seller_id") or session.get("member_id")

    if not seller_id:
        return jsonify({"error": "seller_id required"}), 400

    # ── Compute target shard ──────────────────────────────────────────────────
    shard_id = get_shard_id(int(seller_id))
    tbl = f"shard_{shard_id}_Products"

    try:
        with get_shard_connection(shard_id) as conn:
            result = conn.execute(text(f"""
                INSERT INTO `{tbl}`
                    (product_id, seller_id, title, description, price,
                     category, `condition`, is_available, image_url, created_at)
                VALUES
                    (:product_id, :seller_id, :title, :description, :price,
                     :category, :cond, 1, :image_url, NOW())
            """), {
                "product_id":  data.get("product_id"),   # supplied by caller or NULL
                "seller_id":   seller_id,
                "title":       data.get("title"),
                "description": data.get("description", ""),
                "price":       float(data.get("price", 0)),
                "category":    data.get("category", ""),
                "cond":        data.get("condition", ""),
                "image_url":   data.get("image_url", ""),
            })
            conn.commit()
            new_id = result.lastrowid
    except Exception as e:
        return jsonify({"error": str(e), "shard_id": shard_id}), 500

    return jsonify({
        "status":     "inserted",
        "product_id": new_id,
        "shard_id":   shard_id,
        "shard_table": tbl,
    }), 201


# ─────────────────────────────────────────────────────────────────────────────
# LOOKUP  –  Get a single product by product_id + seller_id
# GET /shard/products/<product_id>?seller_id=<seller_id>
# ─────────────────────────────────────────────────────────────────────────────

@sharded_products_bp.route("/products/<int:product_id>", methods=["GET"])
def shard_get_product(product_id: int):
    """
    Route a single-key lookup to the ONE shard that owns this seller.
    Requires seller_id as query param so we can skip scanning other shards.

    If seller_id is unknown (e.g., URL shortlink case), falls back to
    scatter-gather across all shards (slower, but correct).
    """
    seller_id = request.args.get("seller_id", type=int)

    if seller_id:
        # ── Fast path: single shard lookup ────────────────────────────────
        shard_id = get_shard_id(seller_id)
        tbl = f"shard_{shard_id}_Products"
        try:
            with get_shard_connection(shard_id) as conn:
                row = conn.execute(text(f"""
                    SELECT * FROM `{tbl}` WHERE product_id = :pid
                """), {"pid": product_id}).fetchone()
        except Exception as e:
            return jsonify({"error": str(e)}), 500

        if row is None:
            return jsonify({"error": "product not found"}), 404

        return jsonify({
            "product":   dict(row._mapping),
            "shard_id":  shard_id,
            "shard_table": tbl,
        })

    else:
        # ── Fallback: scatter across all shards ───────────────────────────
        def lookup_fn(shard_id, conn):
            tbl = f"shard_{shard_id}_Products"
            row = conn.execute(text(f"""
                SELECT * FROM `{tbl}` WHERE product_id = :pid
            """), {"pid": product_id}).fetchone()
            if row:
                d = dict(row._mapping)
                d["_shard_id"] = shard_id
                return [d]
            return []

        results = scatter_gather(lookup_fn)
        if not results:
            return jsonify({"error": "product not found on any shard"}), 404
        return jsonify({"product": results[0], "shard_id": results[0]["_shard_id"]})


# ─────────────────────────────────────────────────────────────────────────────
# MARKETPLACE  –  All available products (range / full scan)
# GET /shard/marketplace?category=&min_price=&max_price=&search=
# ─────────────────────────────────────────────────────────────────────────────

@sharded_products_bp.route("/marketplace", methods=["GET"])
def shard_marketplace():
    """
    Scatter-gather across ALL shards, filter, merge, and sort.
    This is a full range query: no shard key in the WHERE clause,
    so we must query every shard and merge.
    """
    category  = request.args.get("category", "")
    min_price = request.args.get("min_price", type=float)
    max_price = request.args.get("max_price", type=float)
    search    = request.args.get("search", "").strip()

    def query_shard(shard_id, conn):
        tbl = f"shard_{shard_id}_Products"

        # Build WHERE clause dynamically
        conditions = ["is_available = 1"]
        params: dict = {}

        if category:
            conditions.append("category = :category")
            params["category"] = category
        if min_price is not None:
            conditions.append("price >= :min_price")
            params["min_price"] = min_price
        if max_price is not None:
            conditions.append("price <= :max_price")
            params["max_price"] = max_price
        if search:
            conditions.append("title LIKE :search")
            params["search"] = f"%{search}%"

        where = " AND ".join(conditions)
        rows = conn.execute(text(f"""
            SELECT * FROM `{tbl}` WHERE {where}
            ORDER BY created_at DESC
        """), params).fetchall()

        return [dict(r._mapping) | {"_shard_id": shard_id} for r in rows]

    products = scatter_gather(query_shard)

    # Merge-sort by created_at descending (Python-level sort on merged list)
    products.sort(key=lambda p: p.get("created_at") or "", reverse=True)

    return jsonify({
        "total":    len(products),
        "products": products,
        "shards_queried": get_all_shard_ids(),
    })


# ─────────────────────────────────────────────────────────────────────────────
# MY LISTINGS  –  All products by a specific seller (single-shard)
# GET /shard/my-listings?seller_id=<seller_id>&status=available|sold
# ─────────────────────────────────────────────────────────────────────────────

@sharded_products_bp.route("/my-listings", methods=["GET"])
def shard_my_listings():
    """
    Single-shard lookup: we know seller_id, so we go directly to one shard.
    """
    seller_id = request.args.get("seller_id", type=int) or session.get("member_id")
    if not seller_id:
        return jsonify({"error": "seller_id required"}), 400

    status = request.args.get("status", "")
    shard_id = get_shard_id(seller_id)
    tbl = f"shard_{shard_id}_Products"

    conditions = ["seller_id = :seller_id"]
    params: dict = {"seller_id": seller_id}

    if status == "available":
        conditions.append("is_available = 1")
    elif status == "sold":
        conditions.append("is_available = 0")

    where = " AND ".join(conditions)

    try:
        with get_shard_connection(shard_id) as conn:
            rows = conn.execute(text(f"""
                SELECT * FROM `{tbl}` WHERE {where}
                ORDER BY created_at DESC
            """), params).fetchall()
    except Exception as e:
        return jsonify({"error": str(e)}), 500

    products = [dict(r._mapping) | {"_shard_id": shard_id} for r in rows]

    return jsonify({
        "seller_id": seller_id,
        "shard_id":  shard_id,
        "shard_table": tbl,
        "total":     len(products),
        "products":  products,
    })


# ─────────────────────────────────────────────────────────────────────────────
# UPDATE  –  Update a product on its shard
# PUT /shard/products/<product_id>
# Body JSON: { seller_id, title?, price?, category?, condition?, is_available? }
# ─────────────────────────────────────────────────────────────────────────────

@sharded_products_bp.route("/products/<int:product_id>", methods=["PUT"])
def shard_update_product(product_id: int):
    """
    Route UPDATE to the shard that owns the seller.
    seller_id must be provided so we can compute the shard.
    """
    data = request.get_json(force=True)
    seller_id = data.get("seller_id") or session.get("member_id")
    if not seller_id:
        return jsonify({"error": "seller_id required"}), 400

    shard_id = get_shard_id(int(seller_id))
    tbl = f"shard_{shard_id}_Products"

    # Build SET clause from provided fields only
    allowed_fields = ["title", "description", "price", "category", "condition", "is_available", "image_url"]
    set_parts = []
    params = {"product_id": product_id}

    for field in allowed_fields:
        if field in data:
            col = f"`{field}`" if field == "condition" else field
            set_parts.append(f"{col} = :{field}")
            params[field] = data[field]

    if not set_parts:
        return jsonify({"error": "no fields to update"}), 400

    set_clause = ", ".join(set_parts)

    try:
        with get_shard_connection(shard_id) as conn:
            conn.execute(text(f"""
                UPDATE `{tbl}` SET {set_clause} WHERE product_id = :product_id
            """), params)
            conn.commit()
    except Exception as e:
        return jsonify({"error": str(e)}), 500

    return jsonify({
        "status":      "updated",
        "product_id":  product_id,
        "shard_id":    shard_id,
        "shard_table": tbl,
    })


# ─────────────────────────────────────────────────────────────────────────────
# DELETE  –  Delete a product from its shard
# DELETE /shard/products/<product_id>?seller_id=<seller_id>
# ─────────────────────────────────────────────────────────────────────────────

@sharded_products_bp.route("/products/<int:product_id>", methods=["DELETE"])
def shard_delete_product(product_id: int):
    """Route DELETE to the shard that owns the seller."""
    seller_id = request.args.get("seller_id", type=int) or session.get("member_id")
    if not seller_id:
        return jsonify({"error": "seller_id required"}), 400

    shard_id = get_shard_id(int(seller_id))
    tbl = f"shard_{shard_id}_Products"

    try:
        with get_shard_connection(shard_id) as conn:
            conn.execute(text(f"""
                DELETE FROM `{tbl}` WHERE product_id = :pid
            """), {"pid": product_id})
            conn.commit()
    except Exception as e:
        return jsonify({"error": str(e)}), 500

    return jsonify({
        "status":      "deleted",
        "product_id":  product_id,
        "shard_id":    shard_id,
        "shard_table": tbl,
    })


# ─────────────────────────────────────────────────────────────────────────────
# RANGE QUERY  –  Products within a price range (spans multiple shards)
# GET /shard/products/range?min_price=&max_price=&category=
# ─────────────────────────────────────────────────────────────────────────────

@sharded_products_bp.route("/products/range", methods=["GET"])
def shard_range_query():
    """
    A range query CANNOT be confined to one shard (price is not the shard key).
    We scatter across all shards, filter, and merge results server-side.
    """
    min_price = request.args.get("min_price", type=float)
    max_price = request.args.get("max_price", type=float)
    category  = request.args.get("category", "")

    if min_price is None or max_price is None:
        return jsonify({"error": "min_price and max_price required"}), 400

    def range_fn(shard_id, conn):
        tbl = f"shard_{shard_id}_Products"
        conditions = ["is_available = 1", "price BETWEEN :min_p AND :max_p"]
        params: dict = {"min_p": min_price, "max_p": max_price}
        if category:
            conditions.append("category = :category")
            params["category"] = category
        where = " AND ".join(conditions)
        rows = conn.execute(text(f"""
            SELECT * FROM `{tbl}` WHERE {where} ORDER BY price ASC
        """), params).fetchall()
        return [dict(r._mapping) | {"_shard_id": shard_id} for r in rows]

    products = scatter_gather(range_fn)
    products.sort(key=lambda p: float(p.get("price", 0)))

    return jsonify({
        "filter":   {"min_price": min_price, "max_price": max_price, "category": category},
        "total":    len(products),
        "products": products,
        "shards_queried": get_all_shard_ids(),
    })
