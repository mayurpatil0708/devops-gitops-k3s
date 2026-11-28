"""FastAPI microservice application, lifespan readiness, and JSON request middleware."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
import logging
import time
import uuid
import socket
from typing import Optional
from datetime import datetime
from decimal import Decimal
import json

from fastapi import FastAPI, Request, HTTPException, status, Query
from fastapi.responses import JSONResponse, PlainTextResponse, FileResponse
from fastapi.staticfiles import StaticFiles
from starlette.datastructures import Headers, MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from src.config import Settings, load_settings
from src.logging_config import configure_logging, request_id_var
from src.database import init_db, get_db
from src.models import (
    ProductResponse,
    ProductListResponse,
    PromoValidateRequest,
    PromoValidateResponse,
    OrderCreateRequest,
    OrderResponse,
    OrderListResponse,
    OrderItemResponse,
    InfoResponse,
    ReviewResponse,
    ReviewCreateRequest,
    PROMO_CODES,
    TAX_RATE,
)
from src.rate_limiter import RateLimiter

app_logger = logging.getLogger("app.main")
request_logger = logging.getLogger("app.request")


class SecurityHeadersMiddleware:
    """ASGI middleware that injects security response headers."""

    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def send_wrapper(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                # Set security headers
                headers["X-Content-Type-Options"] = "nosniff"
                headers["X-Frame-Options"] = "DENY"
                headers["X-XSS-Protection"] = "1; mode=block"
                headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
                headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
                headers["Content-Security-Policy"] = "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; img-src 'self' data:;"
            await send(message)

        await self.app(scope, receive, send_wrapper)


class RateLimitMiddleware:
    """Rate limiter middleware with per-endpoint rate limits."""

    def __init__(self, app: ASGIApp, requests_per_minute: int = 60):
        self.app = app
        self.default_limiter = RateLimiter(requests_per_minute, 60)
        self.orders_limiter = RateLimiter(10, 60)  # 10 orders per IP per minute
        self.reviews_limiter = RateLimiter(3, 3600)  # 3 reviews per IP per hour
        self.orders_limit = requests_per_minute
        self.reviews_limit = 3
        self.reviews_window = 3600

    def _get_client_ip(self, scope: Scope) -> str:
        """Extract client IP from X-Forwarded-For header or client address."""
        headers = Headers(scope=scope)
        forwarded_for = headers.get("x-forwarded-for")
        if forwarded_for:
            return forwarded_for.split(",")[0].strip()
        client = scope.get("client")
        return client[0] if client else "unknown"

    def _get_retry_after(self, allowed: tuple[bool, int]) -> tuple[bool, int]:
        """Get allowed status and retry_after from RateLimiter."""
        is_allowed, retry_after = allowed
        return is_allowed, retry_after

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        # Apply rate limiting to write methods
        method = scope.get("method", "")
        if method in ("POST", "PUT", "PATCH", "DELETE"):
            client_ip = self._get_client_ip(scope)
            path = scope.get("path", "")
            
            # Determine which limiter to use based on endpoint
            if path.startswith("/api/orders") and method == "POST":
                allowed, retry_after = self.orders_limiter.is_allowed(f"{client_ip}:{path}")
            elif path.startswith("/api/products/") and "/reviews" in path and method == "POST":
                allowed, retry_after = self.reviews_limiter.is_allowed(f"{client_ip}:{path}")
            else:
                allowed, retry_after = self.default_limiter.is_allowed(f"{client_ip}:{path}")

            if not allowed:
                retry_after_header = str(retry_after)
                body = json.dumps({"error": "Rate limit exceeded", "retry_after": retry_after_header})
                await send({
                    "type": "http.response.start",
                    "status": 429,
                    "headers": [
                        [b"content-type", b"application/json"],
                        [b"retry-after", retry_after_header.encode()],
                    ],
                })
                await send({
                    "type": "http.response.body",
                    "body": body.encode(),
                })
                return

        await self.app(scope, receive, send)


class RequestLoggingMiddleware:
    """Pure ASGI middleware logging every HTTP request as single-line JSON to stdout."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        start_time = time.perf_counter()
        headers = Headers(scope=scope)
        request_id = headers.get("x-request-id") or str(uuid.uuid4())

        # Set context variable for logging
        token = request_id_var.set(request_id)

        status_code = 500

        async def send_wrapper(message: Message) -> None:
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = int(message["status"])
                resp_headers = MutableHeaders(scope=message)
                resp_headers["X-Request-ID"] = request_id
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        finally:
            duration_ms = round((time.perf_counter() - start_time) * 1000, 2)
            client = scope.get("client")
            client_ip = client[0] if client else None

            request_logger.info(
                "HTTP request completed",
                extra={
                    "request_id": request_id,
                    "method": scope.get("method", ""),
                    "path": scope.get("path", ""),
                    "status_code": status_code,
                    "duration_ms": duration_ms,
                    "client_ip": client_ip,
                },
            )
            request_id_var.reset(token)


def create_app(settings: Settings | None = None) -> FastAPI:
    """Application factory creating a configured FastAPI instance."""
    active_settings = settings or load_settings()

    configure_logging(
        service=active_settings.app_name,
        environment=active_settings.app_env,
        log_level=active_settings.log_level,
    )

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        init_db()
        application.state.ready = True
        application.state.start_time = time.time()
        app_logger.info(
            "Service started",
            extra={"event": "startup", "port": active_settings.port},
        )
        try:
            yield
        finally:
            application.state.ready = False
            app_logger.info(
                "Service shutting down",
                extra={"event": "shutdown"},
            )

    application = FastAPI(
        title=active_settings.app_name,
        version=active_settings.app_version,
        lifespan=lifespan,
    )
    application.state.settings = active_settings

    # Add middlewares in correct order (SecurityHeaders first, then RequestLogging, then RateLimit)
    application.add_middleware(SecurityHeadersMiddleware)
    application.add_middleware(RequestLoggingMiddleware)
    if not active_settings.disable_rate_limit:
        application.add_middleware(RateLimitMiddleware, requests_per_minute=active_settings.rate_limit_orders_per_minute)

    # Static files
    application.mount("/static", StaticFiles(directory="src/static"), name="static")

    @application.exception_handler(Exception)
    async def unhandled_exception_handler(
        request: Request, exc: Exception
    ) -> JSONResponse:
        request_id = request_id_var.get() or str(uuid.uuid4())
        app_logger.error(
            "Unhandled internal server error",
            exc_info=exc,
            extra={
                "request_id": request_id,
                "method": request.method,
                "path": request.url.path,
                "status_code": 500,
                "error_type": type(exc).__name__,
                "detail": "Internal server error",
            },
        )
        return JSONResponse(
            status_code=500,
            content={"status": "error", "detail": "Internal server error", "request_id": request_id},
        )

    @application.get("/", include_in_schema=False)
    async def index():
        return FileResponse("src/static/index.html")

    @application.get("/metrics")
    async def metrics() -> PlainTextResponse:
        """Prometheus metrics endpoint."""
        with get_db() as conn:
            product_count = conn.execute("SELECT COUNT(*) FROM products").fetchone()[0]
            order_count = conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0]

        # Generate Prometheus metrics
        metrics = f"""# HELP novashop_products_total Total number of products
# TYPE novashop_products_total gauge
novashop_products_total {product_count}

# HELP novashop_orders_total Total number of orders
# TYPE novashop_orders_total gauge
novashop_orders_total {order_count}

# HELP novashop_up Total uptime in seconds
# TYPE novashop_up gauge
novashop_up 1
"""
        return PlainTextResponse(metrics, media_type="text/plain")

    @application.get("/health", status_code=200)
    async def health() -> dict[str, str]:
        return {"status": "healthy"}

    @application.get("/ready")
    async def ready(request: Request) -> JSONResponse:
        try:
            with get_db() as conn:
                conn.execute("SELECT 1")
            if getattr(request.app.state, "ready", False):
                return JSONResponse(status_code=200, content={"status": "ready"})
        except Exception:
            pass
        return JSONResponse(status_code=503, content={"status": "not_ready"})

    @application.get("/error-test")
    async def error_test(request: Request) -> JSONResponse:
        request_id = request_id_var.get()
        app_logger.error("Simulated error", extra={"request_id": request_id})
        return JSONResponse(status_code=500, content={"status": "error", "detail": "Simulated error for testing", "request_id": request_id})

    @application.get("/api/info")
    async def info(request: Request) -> InfoResponse:
        cfg = request.app.state.settings
        start_time = time.perf_counter()
        
        with get_db() as conn:
            product_count = conn.execute("SELECT COUNT(*) FROM products").fetchone()[0]
            order_count = conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0]
            
            # Calculate stock status counts
            out_of_stock_count = conn.execute("SELECT COUNT(*) FROM products WHERE stock <= 0").fetchone()[0]
            low_stock_count = conn.execute("SELECT COUNT(*) FROM products WHERE stock > 0 AND stock <= 3").fetchone()[0]
            
            # Simulate db_latency_ms measurement (time to execute a simple query)
            db_start = time.perf_counter()
            conn.execute("SELECT 1")
            db_latency_ms = (time.perf_counter() - db_start) * 1000

        return InfoResponse(
            service=cfg.app_name,
            version=cfg.app_version,
            environment=cfg.app_env,
            pod_hostname=socket.gethostname(),
            uptime_seconds=int(time.time() - request.app.state.start_time),
            product_count=product_count,
            order_count=order_count,
            out_of_stock_count=out_of_stock_count,
            low_stock_count=low_stock_count,
            db_latency_ms=round(db_latency_ms, 2),
        )

    @application.get("/api/products", response_model=ProductListResponse)
    async def list_products(
        request: Request,
        search: Optional[str] = Query(None, description="Search by product name"),
        category: Optional[str] = Query(None, description="Filter by category"),
        in_stock: Optional[bool] = Query(None, description="Filter to in-stock only"),
        min_price: Optional[int] = Query(None, ge=0, description="Minimum price in cents"),
        max_price: Optional[int] = Query(None, ge=0, description="Maximum price in cents"),
        page: int = Query(1, ge=1, description="Page number (1-indexed)"),
        limit: int = Query(12, ge=1, le=50, description="Items per page"),
        sort_by: Optional[str] = Query(None, description="Sort field (name, price_cents, rating, created_at)"),
        sort_dir: Optional[str] = Query("asc", pattern="^(asc|desc)$", description="Sort direction"),
    ) -> ProductListResponse:
        # Build query with optional filters
        base_query = """
            SELECT id, sku, name, category, description, full_description,
                   price_cents, original_price_cents, stock, rating, review_count,
                   image_svg, image_url, specs, created_at, updated_at
            FROM products
        """
        params: list = []
        conditions = []

        # Text search (fuzzy on name)
        if search:
            conditions.append("name LIKE ?")
            params.append(f"%{search}%")

        # Category filter
        if category:
            conditions.append("category = ?")
            params.append(category)

        # In stock filter
        if in_stock:
            conditions.append("stock > 0")

        # Price range filters
        if min_price is not None:
            conditions.append("price_cents >= ?")
            params.append(min_price)

        if max_price is not None:
            conditions.append("price_cents <= ?")
            params.append(max_price)

        if conditions:
            base_query += " WHERE " + " AND ".join(conditions)

        # Count total before pagination
        count_query = base_query.replace("SELECT id, sku, name, category, description, full_description,\n                   price_cents, original_price_cents, stock, rating, review_count,\n                   image_svg, image_url, specs, created_at, updated_at", "SELECT COUNT(*)")
        with get_db() as conn:
            total = conn.execute(count_query, params).fetchone()[0]

        # Validate sort_by
        valid_sort_fields = ["name", "price_cents", "rating", "created_at", "id"]
        if sort_by is None:
            sort_by = "created_at"
            sort_dir = "desc"
        elif sort_by not in valid_sort_fields:
            raise HTTPException(status_code=400, detail=f"Invalid sort field. Must be one of: {valid_sort_fields}")

        sort_clause = f"ORDER BY {sort_by} {sort_dir.upper()}"

        # Apply pagination
        offset = (page - 1) * limit
        base_query += f" {sort_clause} LIMIT ? OFFSET ?"
        params.extend([limit, offset])

        with get_db() as conn:
            cursor = conn.execute(base_query, params)
            rows = cursor.fetchall()

        products = []
        for row in rows:
            d = dict(row)
            d["stock_status"] = ProductResponse.compute_stock_status(d["stock"])
            products.append(ProductResponse.model_validate(d))

        total_pages = max(1, (total + limit - 1) // limit) if total > 0 else 1
        return ProductListResponse(products=products, total=total, page=page, limit=limit, total_pages=total_pages)

    @application.get("/api/categories")
    async def list_categories() -> dict[str, list[str]]:
        with get_db() as conn:
            cursor = conn.execute("SELECT DISTINCT category FROM products ORDER BY category")
            categories = [row[0] for row in cursor.fetchall()]
        return {"categories": categories}

    @application.get("/api/products/{product_id}", response_model=ProductResponse)
    async def get_product(product_id: int) -> ProductResponse:
        with get_db() as conn:
            cursor = conn.execute(
                """
                SELECT id, sku, name, category, description, full_description,
                       price_cents, original_price_cents, stock, rating, review_count,
                       image_svg, image_url, specs, created_at, updated_at
                FROM products
                WHERE id = ?
                """,
                (product_id,),
            )
            row = cursor.fetchone()

        if row is None:
            raise HTTPException(status_code=404, detail="Product not found")

        d = dict(row)
        d["stock_status"] = ProductResponse.compute_stock_status(d["stock"])
        return ProductResponse.model_validate(d)

    @application.post("/api/promo/validate", response_model=PromoValidateResponse)
    async def validate_promo(request: PromoValidateRequest) -> PromoValidateResponse:
        code = request.code.strip().upper()
        promo = PROMO_CODES.get(code)

        if promo:
            return PromoValidateResponse(
                valid=True,
                code=code,
                discount_percent=promo["discount_percent"],
                message=promo["description"],
            )
        else:
            return PromoValidateResponse(
                valid=False,
                code=code,
                discount_percent=0,
                message="Invalid or expired promo code",
            )

    @application.post("/api/orders", response_model=OrderResponse, status_code=201)
    async def create_order(order_request: OrderCreateRequest) -> OrderResponse:
        with get_db() as conn:
            # Start atomic transaction
            conn.execute("BEGIN IMMEDIATE")

            try:
                # Validate products and calculate subtotal
                items_data = []
                subtotal_cents = 0

                for item in order_request.items:
                    cursor = conn.execute(
                        "SELECT id, name, sku, price_cents, stock FROM products WHERE id = ?",
                        (item.product_id,),
                    )
                    product = cursor.fetchone()

                    if product is None:
                        raise HTTPException(
                            status_code=400,
                            detail=f"Product {item.product_id} not found",
                        )

                    if product["stock"] < item.quantity:
                        raise HTTPException(
                            status_code=400,
                            detail=f"Insufficient stock for {product['name']} (available: {product['stock']})",
                        )

                    unit_price = product["price_cents"]
                    total_price = unit_price * item.quantity
                    subtotal_cents += total_price

                    items_data.append(
                        {
                            "product_id": product["id"],
                            "product_name": product["name"],
                            "product_sku": product["sku"],
                            "quantity": item.quantity,
                            "unit_price_cents": unit_price,
                            "total_price_cents": total_price,
                        }
                    )

                # Validate and apply promo code
                discount_cents = 0
                applied_promo = None

                if order_request.promo_code:
                    code = order_request.promo_code.strip().upper()
                    promo = PROMO_CODES.get(code)

                    if promo:
                        # Check WELCOME20 minimum order requirement
                        if code == "WELCOME20" and subtotal_cents < 10000:
                            raise HTTPException(
                                status_code=400,
                                detail="WELCOME20 requires minimum order of $100",
                            )

                        discount_cents = (subtotal_cents * promo["discount_percent"]) // 100
                        applied_promo = code

                # Calculate tax on discounted subtotal
                discounted_subtotal = subtotal_cents - discount_cents
                tax_cents = int(Decimal(discounted_subtotal) * TAX_RATE)
                total_cents = discounted_subtotal + tax_cents

                # Generate order ID
                order_id = f"NS-{datetime.now().strftime('%Y%m%d')}-{uuid.uuid4().hex[:4].upper()}"

                # Insert order
                cursor = conn.execute(
                    """
                    INSERT INTO orders (order_id, customer_name, customer_email, shipping_address,
                                        promo_code, discount_cents, tax_cents, subtotal_cents, total_cents, items_json)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        order_id,
                        order_request.customer_name.strip(),
                        order_request.customer_email.strip().lower(),
                        order_request.shipping_address.strip(),
                        applied_promo,
                        discount_cents,
                        tax_cents,
                        subtotal_cents,
                        total_cents,
                        json.dumps(items_data),
                    ),
                )

                order_db_id = cursor.lastrowid

                # Insert order items and update stock
                for item in items_data:
                    conn.execute(
                        """
                        INSERT INTO order_items (order_id, product_id, quantity, unit_price_cents, total_price_cents)
                        VALUES (?, ?, ?, ?, ?)
                        """,
                        (
                            order_db_id,
                            item["product_id"],
                            item["quantity"],
                            item["unit_price_cents"],
                            item["total_price_cents"],
                        ),
                    )

                    conn.execute(
                        "UPDATE products SET stock = stock - ? WHERE id = ?",
                        (item["quantity"], item["product_id"]),
                    )

                conn.commit()

                # Return created order
                return OrderResponse(
                    order_id=order_id,
                    customer_name=order_request.customer_name.strip(),
                    customer_email=order_request.customer_email.strip().lower(),
                    shipping_address=order_request.shipping_address.strip(),
                    promo_code=applied_promo,
                    discount_cents=discount_cents,
                    tax_cents=tax_cents,
                    subtotal_cents=subtotal_cents,
                    total_cents=total_cents,
                    items=[OrderItemResponse(**item) for item in items_data],
                    created_at=datetime.now().isoformat(),
                )

            except HTTPException:
                conn.rollback()
                raise
            except Exception as e:
                conn.rollback()
                raise HTTPException(status_code=500, detail="Order processing failed") from e

    @application.get("/api/orders", response_model=OrderListResponse)
    async def list_orders(request: Request) -> OrderListResponse:
        with get_db() as conn:
            cursor = conn.execute(
                """
                SELECT id, order_id, customer_name, customer_email, shipping_address,
                       promo_code, discount_cents, tax_cents, subtotal_cents, total_cents,
                       items_json, status, created_at
                FROM orders
                ORDER BY created_at DESC
                """
            )
            rows = cursor.fetchall()

        orders = []
        for row in rows:
            items_data = json.loads(row["items_json"])
            orders.append(
                OrderResponse(
                    order_id=row["order_id"],
                    customer_name=row["customer_name"],
                    customer_email=row["customer_email"],
                    shipping_address=row["shipping_address"],
                    promo_code=row["promo_code"],
                    discount_cents=row["discount_cents"],
                    tax_cents=row["tax_cents"],
                    subtotal_cents=row["subtotal_cents"],
                    total_cents=row["total_cents"],
                    items=[OrderItemResponse(**item) for item in items_data],
                    created_at=row["created_at"],
                    status=row["status"],
                )
            )

        return OrderListResponse(orders=orders)

    @application.get("/api/orders/{order_id}", response_model=OrderResponse)
    async def get_order(order_id: str) -> OrderResponse:
        with get_db() as conn:
            cursor = conn.execute(
                """
                SELECT id, order_id, customer_name, customer_email, shipping_address,
                       promo_code, discount_cents, tax_cents, subtotal_cents, total_cents,
                       items_json, status, created_at
                FROM orders
                WHERE order_id = ?
                """,
                (order_id,),
            )
            row = cursor.fetchone()

        if row is None:
            raise HTTPException(status_code=404, detail="Order not found")

        items_data = json.loads(row["items_json"])
        return OrderResponse(
            order_id=row["order_id"],
            customer_name=row["customer_name"],
            customer_email=row["customer_email"],
            shipping_address=row["shipping_address"],
            promo_code=row["promo_code"],
            discount_cents=row["discount_cents"],
            tax_cents=row["tax_cents"],
            subtotal_cents=row["subtotal_cents"],
            total_cents=row["total_cents"],
            items=[OrderItemResponse(**item) for item in items_data],
            created_at=row["created_at"],
            status=row["status"],
        )

    @application.post("/api/products/{product_id}/reviews", response_model=ReviewResponse, status_code=201)
    async def create_review(product_id: int, review: ReviewCreateRequest) -> ReviewResponse:
        # Verify product exists
        with get_db() as conn:
            cursor = conn.execute("SELECT id FROM products WHERE id = ?", (product_id,))
            if cursor.fetchone() is None:
                raise HTTPException(status_code=404, detail="Product not found")

            cursor = conn.execute(
                """
                INSERT INTO reviews (product_id, rating, comment, created_at)
                VALUES (?, ?, ?, ?)
                """,
                (product_id, review.rating, review.comment, datetime.now().isoformat()),
            )
            review_id = cursor.lastrowid

            # Update product rating and review count
            conn.execute(
                """
                UPDATE products SET 
                    rating = (SELECT AVG(rating) FROM reviews WHERE product_id = ?),
                    review_count = (SELECT COUNT(*) FROM reviews WHERE product_id = ?)
                WHERE id = ?
                """,
                (product_id, product_id, product_id),
            )

        return ReviewResponse(
            id=review_id,
            product_id=product_id,
            rating=review.rating,
            comment=review.comment,
            created_at=datetime.now().isoformat(),
        )

    @application.get("/api/products/{product_id}/reviews")
    async def list_product_reviews(product_id: int, limit: int = Query(10, ge=1, le=100)) -> list[ReviewResponse]:
        with get_db() as conn:
            # Verify product exists
            cursor = conn.execute("SELECT id FROM products WHERE id = ?", (product_id,))
            if cursor.fetchone() is None:
                raise HTTPException(status_code=404, detail="Product not found")

            cursor = conn.execute(
                """
                SELECT id, product_id, rating, comment, created_at
                FROM reviews
                WHERE product_id = ?
                ORDER BY created_at DESC
                LIMIT ?
                """,
                (product_id, limit),
            )
            rows = cursor.fetchall()

        return [ReviewResponse(**dict(row)) for row in rows]

    @application.patch("/api/orders/{order_id}/cancel")
    async def cancel_order(order_id: str) -> OrderResponse:
        with get_db() as conn:
            cursor = conn.execute(
                """
                SELECT id, order_id, customer_name, customer_email, shipping_address,
                       promo_code, discount_cents, tax_cents, subtotal_cents, total_cents,
                       items_json, created_at, status
                FROM orders
                WHERE order_id = ?
                """,
                (order_id,),
            )
            row = cursor.fetchone()

        if row is None:
            raise HTTPException(status_code=404, detail="Order not found")

        if row["status"] != "pending":
            raise HTTPException(status_code=400, detail=f"Order cannot be cancelled (status: {row['status']})")

        with get_db() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                # Update order status
                conn.execute(
                    "UPDATE orders SET status = ? WHERE order_id = ?",
                    ("cancelled", order_id),
                )

                # Restore stock
                items_data = json.loads(row["items_json"])
                for item in items_data:
                    conn.execute(
                        "UPDATE products SET stock = stock + ? WHERE id = ?",
                        (item["quantity"], item["product_id"]),
                    )

                conn.commit()
            except Exception as e:
                conn.rollback()
                raise HTTPException(status_code=500, detail="Failed to cancel order") from e

        items_data = json.loads(row["items_json"])
        # Update row with new status
        return OrderResponse(
            order_id=row["order_id"],
            customer_name=row["customer_name"],
            customer_email=row["customer_email"],
            shipping_address=row["shipping_address"],
            promo_code=row["promo_code"],
            discount_cents=row["discount_cents"],
            tax_cents=row["tax_cents"],
            subtotal_cents=row["subtotal_cents"],
            total_cents=row["total_cents"],
            items=[OrderItemResponse(**item) for item in items_data],
            created_at=row["created_at"],
            status="cancelled",
        )

    return application


app: FastAPI = create_app()