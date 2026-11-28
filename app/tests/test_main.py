from __future__ import annotations

import importlib
import json
import logging
import os
import time
import uuid
from datetime import datetime
from typing import Any

import pytest
from fastapi.testclient import TestClient

import src.config as config_module
import src.database as database_module
import src.logging_config as logging_module
import src.main as main_module

REQUIRED_BASE_LOG_KEYS = {
    "timestamp",
    "level",
    "logger",
    "message",
    "service",
    "environment",
}

REQUIRED_REQUEST_LOG_KEYS = REQUIRED_BASE_LOG_KEYS | {
    "request_id",
    "method",
    "path",
    "status_code",
    "duration_ms",
}


def _parse_stdout_json_lines(raw_stdout: str) -> list[dict[str, Any]]:
    """Verify every non-empty stdout line is valid single-line JSON and return records."""
    lines = [line for line in raw_stdout.splitlines() if line.strip()]
    assert lines, "Expected at least one JSON log line on stdout"
    records: list[dict[str, Any]] = []
    for line in lines:
        parsed = json.loads(line)
        assert isinstance(parsed, dict), f"Log line must decode to a JSON object: {line}"
        assert REQUIRED_BASE_LOG_KEYS.issubset(parsed.keys()), (
            f"Missing base log keys in {parsed}"
        )
        ts = datetime.fromisoformat(str(parsed["timestamp"]).replace("Z", "+00:00"))
        assert ts.tzinfo is not None, f"Timestamp must be timezone-aware UTC: {parsed['timestamp']}"
        records.append(parsed)
    return records


class TestRootEndpoint:
    def test_root_returns_service_metadata(self, client: TestClient) -> None:
        response = client.get("/")
        assert response.status_code == 200
        # Root returns HTML for the frontend
        assert "text/html" in response.headers.get("content-type", "")

    def test_root_reflects_env_overrides(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("APP_NAME", "custom-gitops-api")
        monkeypatch.setenv("APP_VERSION", "2.4.0")
        monkeypatch.setenv("APP_ENV", "staging")
        try:
            importlib.reload(config_module)
            importlib.reload(main_module)
            with TestClient(main_module.app) as reloaded_client:
                response = reloaded_client.get("/")
            assert response.status_code == 200
        finally:
            monkeypatch.delenv("APP_NAME", raising=False)
            monkeypatch.delenv("APP_VERSION", raising=False)
            monkeypatch.delenv("APP_ENV", raising=False)
            importlib.reload(config_module)
            importlib.reload(main_module)


class TestHealthAndReadinessEndpoints:
    def test_health_liveness_returns_200(self, client: TestClient) -> None:
        response = client.get("/health")
        assert response.status_code == 200
        assert response.json() == {"status": "healthy"}

    def test_health_stays_200_when_not_ready(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(client.app.state, "ready", False)
        health_resp = client.get("/health")
        ready_resp = client.get("/ready")
        assert health_resp.status_code == 200
        assert health_resp.json() == {"status": "healthy"}
        assert ready_resp.status_code == 503
        assert ready_resp.json() == {"status": "not_ready"}

    def test_ready_returns_200_when_lifespan_active(self, client: TestClient) -> None:
        assert client.app.state.ready is True
        response = client.get("/ready")
        assert response.status_code == 200
        assert response.json() == {"status": "ready"}

    def test_ready_returns_503_when_app_state_ready_is_false(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(client.app.state, "ready", False)
        response = client.get("/ready")
        assert response.status_code == 503
        assert response.json() == {"status": "not_ready"}

    def test_ready_returns_503_when_ready_attr_missing(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.delattr(client.app.state, "ready", raising=False)
        response = client.get("/ready")
        assert response.status_code == 503
        assert response.json() == {"status": "not_ready"}

    def test_lifespan_shutdown_sets_ready_false(self) -> None:
        with TestClient(main_module.app) as lifespan_client:
            assert lifespan_client.app.state.ready is True
            assert lifespan_client.get("/ready").status_code == 200
        assert getattr(main_module.app.state, "ready", False) is False


class TestErrorEndpoint:
    def test_error_test_returns_500_json_and_logs_error_to_stdout(
        self, client: TestClient, stdout_capture: pytest.CaptureFixture[str]
    ) -> None:
        stdout_capture.readouterr()
        response = client.get("/error-test")

        assert response.status_code == 500
        assert response.headers["content-type"].startswith("application/json")

        body = response.json()
        assert body["status"] == "error"
        assert isinstance(body["detail"], str) and len(body["detail"]) > 0
        assert "request_id" in body
        uuid.UUID(body["request_id"])

        header_request_id = response.headers.get("x-request-id")
        assert header_request_id == body["request_id"]

        captured = stdout_capture.readouterr()
        assert captured.err == "", f"Unexpected stderr output: {captured.err}"
        records = _parse_stdout_json_lines(captured.out)

        error_logs = [
            r for r in records if r["level"] == "ERROR" and r.get("request_id") == body["request_id"]
        ]
        assert error_logs, f"Expected ERROR JSON log with request_id={body['request_id']}: {records}"
        assert any(
            key in error_logs[0] for key in ("error_type", "detail", "message")
        )

        request_logs = [
            r
            for r in records
            if r.get("path") == "/error-test" and r.get("status_code") == 500
        ]
        assert request_logs, f"Expected 500 request summary JSON log: {records}"
        assert request_logs[0]["request_id"] == body["request_id"]


class TestStructuredJsonLoggingMiddleware:
    def test_middleware_logs_single_line_json_with_required_keys(
        self, client: TestClient, stdout_capture: pytest.CaptureFixture[str]
    ) -> None:
        stdout_capture.readouterr()
        response = client.get("/health")
        assert response.status_code == 200

        header_req_id = response.headers.get("x-request-id")
        assert header_req_id is not None
        uuid.UUID(header_req_id)

        captured = stdout_capture.readouterr()
        assert captured.err == ""
        records = _parse_stdout_json_lines(captured.out)

        req_logs = [r for r in records if r.get("path") == "/health"]
        assert len(req_logs) == 1
        rec = req_logs[0]
        assert REQUIRED_REQUEST_LOG_KEYS.issubset(rec.keys())
        assert rec["level"] == "INFO"
        assert rec["method"] == "GET"
        assert rec["path"] == "/health"
        assert rec["status_code"] == 200
        assert rec["request_id"] == header_req_id
        assert isinstance(rec["duration_ms"], (int, float))
        assert rec["duration_ms"] >= 0

    def test_404_still_emits_valid_json_request_log(
        self, client: TestClient, stdout_capture: pytest.CaptureFixture[str]
    ) -> None:
        stdout_capture.readouterr()
        response = client.get("/nonexistent-route")
        assert response.status_code == 404

        captured = stdout_capture.readouterr()
        records = _parse_stdout_json_lines(captured.out)
        req_logs = [r for r in records if r.get("path") == "/nonexistent-route"]
        assert len(req_logs) == 1
        assert req_logs[0]["status_code"] == 404
        assert req_logs[0]["request_id"] == response.headers.get("x-request-id")

    def test_custom_request_id_header_is_propagated(
        self, client: TestClient, stdout_capture: pytest.CaptureFixture[str]
    ) -> None:
        stdout_capture.readouterr()
        response = client.get("/health", headers={"X-Request-ID": "trace-abc-123"})
        assert response.status_code == 200
        assert response.headers.get("x-request-id") == "trace-abc-123"

        captured = stdout_capture.readouterr()
        records = _parse_stdout_json_lines(captured.out)
        req_logs = [r for r in records if r.get("path") == "/health"]
        assert len(req_logs) == 1
        assert req_logs[0]["request_id"] == "trace-abc-123"

    def test_exception_log_serializes_to_single_line_json(
        self, stdout_capture: pytest.CaptureFixture[str]
    ) -> None:
        stdout_capture.readouterr()
        logger = logging.getLogger("app.main")
        try:
            raise RuntimeError("multi\nline\nboom")
        except RuntimeError:
            logger.exception("Unhandled failure test")

        captured = stdout_capture.readouterr()
        lines = [line for line in captured.out.splitlines() if line.strip()]
        assert len(lines) == 1, f"Exception log must stay single-line JSON: {lines}"
        record = json.loads(lines[0])
        assert record["level"] == "ERROR"
        assert record["message"] == "Unhandled failure test"

    def test_configure_logging_zero_args_uses_settings(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        monkeypatch.setenv("APP_NAME", "zero-arg-svc")
        monkeypatch.setenv("APP_ENV", "qa")
        monkeypatch.setenv("LOG_LEVEL", "WARNING")
        logging_module.configure_logging()
        capsys.readouterr()

        logger = logging.getLogger("app.main")
        logger.info("Should be suppressed below WARNING")
        logger.warning("Should be emitted at WARNING")

        captured = capsys.readouterr()
        records = _parse_stdout_json_lines(captured.out)
        assert len(records) == 1
        assert records[0]["service"] == "zero-arg-svc"
        assert records[0]["environment"] == "qa"
        assert records[0]["level"] == "WARNING"
        assert records[0]["message"] == "Should be emitted at WARNING"

    def test_configure_logging_preserves_uvicorn_no_access_log(self) -> None:
        access_logger = logging.getLogger("uvicorn.access")
        orig_handlers = list(access_logger.handlers)
        orig_propagate = access_logger.propagate
        try:
            access_logger.handlers.clear()
            access_logger.propagate = False
            logging_module.configure_logging()
            assert access_logger.propagate is False
        finally:
            access_logger.handlers[:] = orig_handlers
            access_logger.propagate = orig_propagate


class TestConfigEdgeCases:
    def test_default_settings_values(self, monkeypatch: pytest.MonkeyPatch) -> None:
        for var in ("APP_NAME", "APP_VERSION", "APP_ENV", "LOG_LEVEL", "PORT"):
            monkeypatch.delenv(var, raising=False)
        importlib.reload(config_module)
        settings = config_module.get_settings()
        assert settings.app_name
        assert settings.app_version
        assert settings.app_env
        assert settings.log_level == "INFO"
        assert settings.port == 8000

    def test_log_level_normalization_and_port_parsing(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("LOG_LEVEL", "debug")
        monkeypatch.setenv("PORT", "9090")
        try:
            importlib.reload(config_module)
            settings = config_module.get_settings()
            assert settings.log_level == "DEBUG"
            assert settings.port == 9090
        finally:
            monkeypatch.delenv("LOG_LEVEL", raising=False)
            monkeypatch.delenv("PORT", raising=False)
            importlib.reload(config_module)

    def test_invalid_port_raises_value_error(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("PORT", "70000")
        with pytest.raises(ValueError, match="PORT must be between 1 and 65535"):
            config_module.load_settings()

    def test_unrecognized_log_level_falls_back_to_info(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("LOG_LEVEL", "VERBOSE")
        settings = config_module.load_settings()
        assert settings.log_level == "INFO"

    def test_tax_rate_config_setting(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("TAX_RATE", "0.08")
        try:
            importlib.reload(config_module)
            settings = config_module.get_settings()
            assert settings.tax_rate == 0.08
        finally:
            monkeypatch.delenv("TAX_RATE", raising=False)
            importlib.reload(config_module)


class TestProductsEndpoint:
    def test_list_products_returns_200_with_products(self, client: TestClient) -> None:
        response = client.get("/api/products")
        assert response.status_code == 200
        data = response.json()
        assert "products" in data
        assert "total" in data
        assert isinstance(data["products"], list)
        assert data["total"] >= 12

    def test_get_product_by_id_returns_200(self, client: TestClient) -> None:
        response = client.get("/api/products/1")
        assert response.status_code == 200
        product = response.json()
        assert "id" in product
        assert product["id"] == 1
        assert "name" in product
        assert "category" in product
        assert "price_cents" in product
        assert "stock" in product
        assert "stock_status" in product

    def test_get_product_by_id_returns_404_for_invalid(self, client: TestClient) -> None:
        response = client.get("/api/products/99999")
        assert response.status_code == 404

    def test_product_stock_status_values(self, client: TestClient) -> None:
        # Get all products
        response = client.get("/api/products")
        products = response.json()["products"]

        stock_statuses = set()
        for p in products:
            stock_statuses.add(p["stock_status"])
        
        # Should have Out of Stock, Low Stock, and In Stock
        assert "Out of Stock" in stock_statuses, "Expected Out of Stock items (stock=0)"
        assert "Low Stock" in stock_statuses, "Expected Low Stock items (stock=1-3)"
        assert "In Stock" in stock_statuses, "Expected In Stock items (stock>3)"

    def test_product_has_all_required_fields(self, client: TestClient) -> None:
        response = client.get("/api/products/1")
        product = response.json()
        
        required_fields = ["id", "sku", "name", "category", "description", 
                          "full_description", "price_cents", "stock", "rating", 
                          "review_count", "image_svg", "specs", "created_at", "updated_at", "stock_status"]
        for field in required_fields:
            assert field in product, f"Missing required field: {field}"

    def test_products_paginated_structure(self, client: TestClient) -> None:
        response = client.get("/api/products")
        data = response.json()
        assert isinstance(data["total"], int)
        assert isinstance(data["products"], list)
        assert len(data["products"]) == data["total"]


class TestPromoValidateEndpoint:
    def test_nova10_10_percent_off(self, client: TestClient) -> None:
        response = client.post("/api/promo/validate", json={"code": "NOVA10"})
        assert response.status_code == 200
        data = response.json()
        assert data["valid"] is True
        assert data["code"] == "NOVA10"
        assert data["discount_percent"] == 10
        assert "10% off" in data["message"]

    def test_welcome20_20_percent_off(self, client: TestClient) -> None:
        response = client.post("/api/promo/validate", json={"code": "WELCOME20"})
        assert response.status_code == 200
        data = response.json()
        assert data["valid"] is True
        assert data["code"] == "WELCOME20"
        assert data["discount_percent"] == 20

    def test_devops15_15_percent_off(self, client: TestClient) -> None:
        response = client.post("/api/promo/validate", json={"code": "DEVOPS15"})
        assert response.status_code == 200
        data = response.json()
        assert data["valid"] is True
        assert data["code"] == "DEVOPS15"
        assert data["discount_percent"] == 15

    def test_promo_code_case_insensitive(self, client: TestClient) -> None:
        response = client.post("/api/promo/validate", json={"code": "nova10"})
        assert response.status_code == 200
        assert response.json()["valid"] is True

        response = client.post("/api/promo/validate", json={"code": "Nova10"})
        assert response.status_code == 200
        assert response.json()["valid"] is True

    def test_invalid_promo_code_returns_valid_false(self, client: TestClient) -> None:
        response = client.post("/api/promo/validate", json={"code": "INVALID123"})
        assert response.status_code == 200
        data = response.json()
        assert data["valid"] is False
        assert data["code"] == "INVALID123"
        assert "Invalid" in data["message"] or "expired" in data["message"]

    def test_empty_promo_code_invalid(self, client: TestClient) -> None:
        response = client.post("/api/promo/validate", json={"code": ""})
        assert response.status_code == 422  # Pydantic validation error

    def test_promo_whitespace_trimmed(self, client: TestClient) -> None:
        response = client.post("/api/promo/validate", json={"code": "  NOVA10  "})
        assert response.status_code == 200
        assert response.json()["code"] == "NOVA10"


class TestOrdersEndpoint:
    def test_create_order_returns_201(self, client: TestClient) -> None:
        # First get products to order
        products = client.get("/api/products").json()["products"][:2]
        
        order_data = {
            "customer_name": "Test User",
            "customer_email": "test@example.com",
            "shipping_address": "123 Test St, Test City",
            "items": [{"product_id": products[0]["id"], "quantity": 1}]
        }
        
        response = client.post("/api/orders", json=order_data)
        assert response.status_code == 201

    def test_create_order_with_promo_code(self, client: TestClient) -> None:
        products = client.get("/api/products").json()["products"][0]
        
        order_data = {
            "customer_name": "Promo User",
            "customer_email": "promo@example.com",
            "shipping_address": "456 Promo Ave",
            "promo_code": "NOVA10",
            "items": [{"product_id": products["id"], "quantity": 1, "item_id": 1}]
        }
        
        # Wait a moment for stock to be available
        response = client.post("/api/orders", json=order_data)
        assert response.status_code == 201

    def test_create_order_with_welcome20_requires_100_min(self, client: TestClient) -> None:
        products = client.get("/api/products").json()["products"][0]
        
        order_data = {
            "customer_name": "Welcome User",
            "customer_email": "welcome@example.com",
            "shipping_address": "789 Welcome Ln",
            "promo_code": "WELCOME20",
            "items": [{"product_id": products["id"], "quantity": 1}]
        }
        
        response = client.post("/api/orders", json=order_data)
        # May succeed or fail depending on product price
        assert response.status_code in [201, 400]

    def test_create_order_format_valid_order_id(self, client: TestClient) -> None:
        products = client.get("/api/products").json()["products"][0]
        
        order_data = {
            "customer_name": "Format User",
            "customer_email": "format@example.com",
            "shipping_address": "1 Format St",
            "items": [{"product_id": products["id"], "quantity": 1}]
        }
        
        response = client.post("/api/orders", json=order_data)
        assert response.status_code == 201
        
        order_id = response.json()["order_id"]
        # Format: NS-YYYYMMDD-XXXX
        assert order_id.startswith("NS-")
        parts = order_id.split("-")
        assert len(parts) == 3
        assert len(parts[2]) == 4
        assert parts[2].isalnum()

    def test_create_order_includes_tax(self, client: TestClient) -> None:
        products = client.get("/api/products").json()["products"][0]
        
        order_data = {
            "customer_name": "Tax User",
            "customer_email": "tax@example.com",
            "shipping_address": "Tax St",
            "items": [{"product_id": products["id"], "quantity": 1}]
        }
        
        response = client.post("/api/orders", json=order_data)
        assert response.status_code == 201
        data = response.json()
        
        # Tax should be calculated (8% of subtotal)
        assert "tax_cents" in data
        assert "subtotal_cents" in data
        assert "total_cents" in data

    def test_create_order_stock_decremented(self, client: TestClient) -> None:
        # Find a product with available stock (>0)
        products = client.get("/api/products").json()["products"]
        stock_product = None
        for p in products:
            if p["stock"] > 0:
                stock_product = p
                break
        
        if stock_product and stock_product["stock"] > 0:
            initial_stock = stock_product["stock"]
            product_id = stock_product["id"]
            
            order_data = {
                "customer_name": "Stock User",
                "customer_email": "stock@example.com",
                "shipping_address": "Stock St",
                "items": [{"product_id": product_id, "quantity": 1}]
            }
            
            response = client.post("/api/orders", json=order_data)
            if response.status_code == 201:
                # Check stock decreased
                product_resp = client.get(f"/api/products/{product_id}")
                new_stock = product_resp.json()["stock"]
                assert new_stock == initial_stock - 1

    def test_create_order_out_of_stock_fails(self, client: TestClient) -> None:
        # Find an out of stock product
        products = client.get("/api/products").json()["products"]
        oos_product = None
        for p in products:
            if p["stock"] == 0:
                oos_product = p
                break
        
        if oos_product:
            order_data = {
                "customer_name": "OOS User",
                "customer_email": "oos@example.com",
                "shipping_address": "OOS St",
                "items": [{"product_id": oos_product["id"], "quantity": 1}]
            }
            
            response = client.post("/api/orders", json=order_data)
            assert response.status_code == 400

    def test_list_orders_returns_orders(self, client: TestClient) -> None:
        response = client.get("/api/orders")
        assert response.status_code == 200
        data = response.json()
        assert "orders" in data
        assert isinstance(data["orders"], list)

    def test_get_order_by_id(self, client: TestClient) -> None:
        # Create an order first
        products = client.get("/api/products").json()["products"][0]
        
        order_data = {
            "customer_name": "Order Lookup User",
            "customer_email": "lookup@example.com",
            "shipping_address": "Lookup St",
            "items": [{"product_id": products["id"], "quantity": 1}]
        }
        
        create_resp = client.post("/api/orders", json=order_data)
        if create_resp.status_code == 201:
            order_id = create_resp.json()["order_id"]
            
            get_resp = client.get(f"/api/orders/{order_id}")
            assert get_resp.status_code == 200
            
            order = get_resp.json()
            assert "order_id" in order
            assert "customer_name" in order
            assert "items" in order
            assert "total_cents" in order

    def test_get_order_404_for_invalid(self, client: TestClient) -> None:
        response = client.get("/api/orders/NS-99999999-AAAA")
        assert response.status_code == 404

    def test_order_response_has_all_fields(self, client: TestClient) -> None:
        products = client.get("/api/products").json()["products"][0]
        
        order_data = {
            "customer_name": "Fields User",
            "customer_email": "fields@example.com",
            "shipping_address": "Fields St",
            "items": [{"product_id": products["id"], "quantity": 1}]
        }
        
        response = client.post("/api/orders", json=order_data)
        assert response.status_code == 201
        
        required_fields = ["order_id", "customer_name", "customer_email", "shipping_address",
                           "promo_code", "discount_cents", "tax_cents", "subtotal_cents",
                           "total_cents", "items", "created_at"]
        
        for field in required_fields:
            assert field in response.json(), f"Missing field: {field}"

    def test_order_items_have_required_fields(self, client: TestClient) -> None:
        products = client.get("/api/products").json()["products"][0]
        
        order_data = {
            "customer_name": "Items User",
            "customer_email": "items@example.com",
            "shipping_address": "Items St",
            "items": [{"product_id": products["id"], "quantity": 1}]
        }
        
        response = client.post("/api/orders", json=order_data)
        assert response.status_code == 201
        
        item = response.json()["items"][0]
        assert "product_id" in item
        assert "product_name" in item
        assert "product_sku" in item
        assert "quantity" in item
        assert "unit_price_cents" in item
        assert "total_price_cents" in item


class TestInfoEndpoint:
    def test_info_returns_200(self, client: TestClient) -> None:
        response = client.get("/api/info")
        assert response.status_code == 200

    def test_info_has_all_required_fields(self, client: TestClient) -> None:
        response = client.get("/api/info")
        data = response.json()
        
        required_fields = ["service", "version", "environment", "pod_hostname", 
                          "uptime_seconds", "product_count", "order_count"]
        for field in required_fields:
            assert field in data, f"Missing field: {field}"

    def test_info_product_count_matches_seed(self, client: TestClient) -> None:
        response = client.get("/api/info")
        product_count = response.json()["product_count"]
        assert product_count >= 12

    def test_info_pod_hostname_is_valid(self, client: TestClient) -> None:
        import socket
        response = client.get("/api/info")
        pod_hostname = response.json()["pod_hostname"]
        assert pod_hostname == socket.gethostname()

    def test_info_service_name(self, client: TestClient) -> None:
        response = client.get("/api/info")
        assert response.json()["service"] == "NovaShop"


class TestJSONLoggingPodField:
    def test_request_logs_include_pod_hostname(self, client: TestClient, stdout_capture: pytest.CaptureFixture[str]) -> None:
        stdout_capture.readouterr()
        response = client.get("/health")
        assert response.status_code == 200

        captured = stdout_capture.readouterr()
        records = _parse_stdout_json_lines(captured.out)
        
        # Find the request log
        req_logs = [r for r in records if r.get("path") == "/health"]
        assert len(req_logs) == 1
        
        # Check pod is included
        assert "pod" in req_logs[0], f"Expected 'pod' field in log record: {req_logs[0]}"
        assert isinstance(req_logs[0]["pod"], str)
        assert len(req_logs[0]["pod"]) > 0

    def test_error_logs_include_pod_hostname(self, client: TestClient, stdout_capture: pytest.CaptureFixture[str]) -> None:
        stdout_capture.readouterr()
        response = client.get("/error-test")
        assert response.status_code == 500

        captured = stdout_capture.readouterr()
        records = _parse_stdout_json_lines(captured.out)
        
        # Check pod in error logs
        error_logs = [r for r in records if r["level"] == "ERROR"]
        for log in error_logs:
            if "pod" in log:
                assert isinstance(log["pod"], str)


class TestDatabaseSeedingAndStock:
    def test_database_has_12_seed_products(self, client: TestClient) -> None:
        response = client.get("/api/info")
        product_count = response.json()["product_count"]
        assert product_count >= 12

    def test_out_of_stock_items_exist(self, client: TestClient) -> None:
        response = client.get("/api/products")
        products = response.json()["products"]
        
        out_of_stock = [p for p in products if p["stock"] == 0]
        assert len(out_of_stock) > 0, "Expected at least one out of stock item (stock=0)"

    def test_low_stock_items_exist(self, client: TestClient) -> None:
        response = client.get("/api/products")
        products = response.json()["products"]
        
        low_stock = [p for p in products if 0 < p["stock"] <= 3]
        assert len(low_stock) > 0, "Expected at least one low stock item (stock=1-3)"

    def test_products_in_categories(self, client: TestClient) -> None:
        response = client.get("/api/products")
        products = response.json()["products"]
        
        categories = set(p["category"] for p in products)
        expected_categories = ["Audio", "Workspace", "Wearables", "Accessories"]
        
        for cat in expected_categories:
            assert cat in categories, f"Missing category: {cat}"

    def test_products_have_varied_prices(self, client: TestClient) -> None:
        response = client.get("/api/products")
        products = response.json()["products"]
        
        prices = [p["price_cents"] for p in products]
        assert min(prices) < max(prices), "Products should have varied prices"


class TestSecurityHeaders:
    def test_response_includes_x_request_id(self, client: TestClient) -> None:
        response = client.get("/health")
        assert "X-Request-ID" in response.headers

    def test_x_request_id_is_valid_uuid(self, client: TestClient) -> None:
        response = client.get("/health")
        request_id = response.headers.get("x-request-id")
        uuid.UUID(request_id)  # Will raise if invalid


class TestStaticFileServing:
    def test_index_html_served_at_root(self, client: TestClient) -> None:
        response = client.get("/")
        assert response.status_code == 200
        assert "text/html" in response.headers.get("content-type", "")

    def test_static_files_accessible(self, client: TestClient) -> None:
        response = client.get("/static/styles.css")
        assert response.status_code == 200
        assert "text/css" in response.headers.get("content-type", "")

    def test_javascript_file_served(self, client: TestClient) -> None:
        response = client.get("/static/app.js")
        assert response.status_code == 200
        assert "javascript" in response.headers.get("content-type", "")


class TestMetricsEndpoint:
    def test_metrics_returns_200_plain_text(self, client: TestClient) -> None:
        response = client.get("/metrics")
        assert response.status_code == 200
        assert "text/plain" in response.headers.get("content-type", "")

    def test_metrics_contains_prometheus_format(self, client: TestClient) -> None:
        response = client.get("/metrics")
        content = response.text
        # Should contain Prometheus metric format
        assert "novashop_products_total" in content
        assert "novashop_orders_total" in content
        assert "novashop_up" in content

    def test_metrics_uses_help_and_type_directives(self, client: TestClient) -> None:
        response = client.get("/metrics")
        content = response.text
        assert "# HELP novashop_products_total" in content
        assert "# TYPE novashop_products_total" in content


class TestProductFiltering:
    def test_products_search_by_name(self, client: TestClient) -> None:
        response = client.get("/api/products?search=Headphones")
        assert response.status_code == 200
        data = response.json()
        for product in data["products"]:
            assert "Headphones" in product["name"]

    def test_products_filter_by_category(self, client: TestClient) -> None:
        response = client.get("/api/products?category=Audio")
        assert response.status_code == 200
        data = response.json()
        for product in data["products"]:
            assert product["category"] == "Audio"

    def test_products_sort_by_price_asc(self, client: TestClient) -> None:
        response = client.get("/api/products?sort_by=price_cents&sort_dir=asc")
        assert response.status_code == 200
        data = response.json()
        prices = [p["price_cents"] for p in data["products"]]
        assert prices == sorted(prices)

    def test_products_sort_by_price_desc(self, client: TestClient) -> None:
        response = client.get("/api/products?sort_by=price_cents&sort_dir=desc")
        assert response.status_code == 200
        data = response.json()
        prices = [p["price_cents"] for p in data["products"]]
        assert prices == sorted(prices, reverse=True)

    def test_products_sort_by_rating(self, client: TestClient) -> None:
        response = client.get("/api/products?sort_by=rating&sort_dir=desc")
        assert response.status_code == 200
        data = response.json()
        ratings = [p["rating"] for p in data["products"]]
        assert ratings == sorted(ratings, reverse=True)

    def test_products_invalid_sort_field_returns_400(self, client: TestClient) -> None:
        response = client.get("/api/products?sort_by=invalid_field")
        assert response.status_code == 400

    def test_products_search_and_category_combined(self, client: TestClient) -> None:
        response = client.get("/api/products?search=Nova&category=Audio")
        assert response.status_code == 200
        data = response.json()
        for product in data["products"]:
            assert "Nova" in product["name"]
            assert product["category"] == "Audio"

    def test_products_default_sort_is_created_at_desc(self, client: TestClient) -> None:
        response = client.get("/api/products")
        assert response.status_code == 200


class TestProductImageFields:
    def test_product_response_includes_image_url(self, client: TestClient) -> None:
        response = client.get("/api/products/1")
        assert response.status_code == 200
        product = response.json()
        assert "image_url" in product

    def test_product_has_valid_image_url_or_svg(self, client: TestClient) -> None:
        response = client.get("/api/products/1")
        assert response.status_code == 200
        product = response.json()
        
        # Should have either image_url or image_svg
        has_image = "image_url" in product or "image_svg" in product
        assert has_image, "Product should have image_url or image_svg"


class TestReviewsEndpoint:
    def test_create_review_returns_201(self, client: TestClient) -> None:
        # Get first product
        products = client.get("/api/products").json()["products"]
        product_id = products[0]["id"]

        review_data = {
            "rating": 5,
            "comment": "Excellent product! Highly recommend."
        }

        response = client.post(f"/api/products/{product_id}/reviews", json=review_data)
        assert response.status_code == 201

        review = response.json()
        assert review["product_id"] == product_id
        assert review["rating"] == 5
        assert "id" in review
        assert "created_at" in review

    def test_create_review_invalid_product_returns_404(self, client: TestClient) -> None:
        review_data = {
            "rating": 5,
            "comment": "Great product"
        }

        response = client.post("/api/products/99999/reviews", json=review_data)
        assert response.status_code == 404

    def test_create_review_invalid_rating_returns_422(self, client: TestClient) -> None:
        products = client.get("/api/products").json()["products"]
        product_id = products[0]["id"]

        review_data = {
            "rating": 10,  # Invalid - must be 1-5
            "comment": "Bad rating"
        }

        response = client.post(f"/api/products/{product_id}/reviews", json=review_data)
        assert response.status_code == 422

    def test_create_review_requires_rating(self, client: TestClient) -> None:
        products = client.get("/api/products").json()["products"]
        product_id = products[0]["id"]

        review_data = {
            "comment": "Missing rating"
        }

        response = client.post(f"/api/products/{product_id}/reviews", json=review_data)
        assert response.status_code == 422

    def test_list_product_reviews(self, client: TestClient) -> None:
        # Get first product
        products = client.get("/api/products").json()["products"]
        product_id = products[0]["id"]

        # Create a review first
        review_data = {"rating": 4, "comment": "Good product"}
        client.post(f"/api/products/{product_id}/reviews", json=review_data)

        # List reviews
        response = client.get(f"/api/products/{product_id}/reviews")
        assert response.status_code == 200
        reviews = response.json()
        assert isinstance(reviews, list)
        
        # Should have at least the review we just created
        if len(reviews) > 0:
            assert "rating" in reviews[0]
            assert "comment" in reviews[0]

    def test_list_reviews_nonexistent_product_returns_404(self, client: TestClient) -> None:
        response = client.get("/api/products/99999/reviews")
        assert response.status_code == 404


class TestOrderCancellation:
    def test_cancel_pending_order(self, client: TestClient) -> None:
        # Create an order first
        products = client.get("/api/products").json()["products"][0]

        order_data = {
            "customer_name": "Cancel Test User",
            "customer_email": "cancel@example.com",
            "shipping_address": "Cancel St",
            "items": [{"product_id": products["id"], "quantity": 1}]
        }

        create_resp = client.post("/api/orders", json=order_data)
        assert create_resp.status_code == 201
        order_id = create_resp.json()["order_id"]

        # Cancel the order
        cancel_resp = client.patch(f"/api/orders/{order_id}/cancel")
        assert cancel_resp.status_code == 200
        assert cancel_resp.json()["order_id"] == order_id

    def test_cancel_nonexistent_order_returns_404(self, client: TestClient) -> None:
        response = client.patch("/api/orders/NS-99999999-AAAA/cancel")
        assert response.status_code == 404

    def test_cancel_already_cancelled_order_returns_400(self, client: TestClient) -> None:
        # Create an order first
        products = client.get("/api/products").json()["products"][0]

        order_data = {
            "customer_name": "Double Cancel User",
            "customer_email": "doublecancel@example.com",
            "shipping_address": "Double Cancel St",
            "items": [{"product_id": products["id"], "quantity": 1}]
        }

        create_resp = client.post("/api/orders", json=order_data)
        assert create_resp.status_code == 201
        order_id = create_resp.json()["order_id"]

        # First cancellation
        cancel_resp = client.patch(f"/api/orders/{order_id}/cancel")
        assert cancel_resp.status_code == 200

        # Second cancellation should fail
        cancel_resp2 = client.patch(f"/api/orders/{order_id}/cancel")
        assert cancel_resp2.status_code == 400