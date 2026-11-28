"""Pydantic v2 models for API request/response validation."""

from decimal import Decimal
from typing import Annotated, Literal, Optional
from pydantic import BaseModel, Field, field_validator, ConfigDict
import uuid

# Base config with string whitespace stripping
BASE_CONFIG = ConfigDict(str_strip_whitespace=True)


class ProductBase(BaseModel):
    model_config = BASE_CONFIG

    sku: str = Field(..., min_length=1, max_length=50, pattern=r"^[A-Z0-9\-]+$")
    name: str = Field(..., min_length=1, max_length=200, pattern=r'^[a-zA-Z0-9 .,!?\'"\-\' ]+$')
    category: str = Field(..., min_length=1, max_length=50)
    description: str = Field(..., min_length=1, max_length=500)
    full_description: str = Field(..., min_length=1)
    price_cents: int = Field(..., ge=0)
    original_price_cents: int | None = Field(None, ge=0)
    stock: int = Field(..., ge=0)
    rating: float = Field(..., ge=0, le=5)
    review_count: int = Field(..., ge=0)
    image_svg: str = Field(..., min_length=1)
    image_url: str | None = Field(default=None)
    specs: str = Field(default="{}")
    
    @field_validator("category")
    @classmethod
    def validate_category(cls, v: str) -> str:
        return v.strip()


class ProductResponse(ProductBase):
    id: int
    created_at: str
    updated_at: str
    stock_status: Literal["In Stock", "Low Stock", "Out of Stock"]

    model_config = BASE_CONFIG | ConfigDict(from_attributes=True)

    @staticmethod
    def compute_stock_status(stock: int) -> Literal["In Stock", "Low Stock", "Out of Stock"]:
        if stock <= 0:
            return "Out of Stock"
        elif stock <= 3:
            return "Low Stock"
        return "In Stock"


class ProductListResponse(BaseModel):
    model_config = BASE_CONFIG

    products: list[ProductResponse]
    total: int
    page: int = 1
    limit: int = 12
    total_pages: int = 1


class PromoValidateRequest(BaseModel):
    model_config = BASE_CONFIG

    code: str = Field(..., min_length=1, max_length=20, pattern=r"^[A-Z0-9]+$")

    @field_validator("code", mode="before")
    @classmethod
    def normalize_code(cls, v: str) -> str:
        if isinstance(v, str):
            return v.strip().upper()
        return v


class PromoValidateResponse(BaseModel):
    model_config = BASE_CONFIG

    valid: bool
    code: str
    discount_percent: int = 0
    message: str = ""


class OrderItemRequest(BaseModel):
    model_config = BASE_CONFIG

    product_id: int = Field(..., gt=0)
    quantity: int = Field(..., gt=0, le=99)


class OrderCreateRequest(BaseModel):
    model_config = BASE_CONFIG

    customer_name: str = Field(..., min_length=1, max_length=100, pattern=r'^[a-zA-Z0-9 .,!?\'"\-\' ]+$')
    customer_email: str = Field(..., min_length=1, max_length=255)
    shipping_address: str = Field(..., min_length=1, max_length=500)
    promo_code: str | None = Field(None, max_length=20)
    items: Annotated[list[OrderItemRequest], Field(min_length=1, max_length=50)]

    @field_validator("customer_email", mode="before")
    @classmethod
    def validate_email(cls, v: str) -> str:
        v = v.strip().lower()
        if "@" not in v:
            raise ValueError("Invalid email format")
        return v

    @field_validator("promo_code", mode="before")
    @classmethod
    def normalize_promo_code(cls, v: str | None) -> str | None:
        if v is None:
            return None
        return v.strip().upper()


class OrderItemResponse(BaseModel):
    model_config = BASE_CONFIG

    product_id: int
    product_name: str
    product_sku: str
    quantity: int
    unit_price_cents: int
    total_price_cents: int


class OrderResponse(BaseModel):
    model_config = BASE_CONFIG

    order_id: str
    customer_name: str
    customer_email: str
    shipping_address: str
    promo_code: str | None
    discount_cents: int
    tax_cents: int
    subtotal_cents: int
    total_cents: int
    items: list[OrderItemResponse]
    status: str = "pending"
    created_at: str


class OrderListResponse(BaseModel):
    model_config = BASE_CONFIG

    orders: list[OrderResponse]


class ReviewCreateRequest(BaseModel):
    """Request model for creating a product review."""
    model_config = BASE_CONFIG

    rating: int = Field(..., ge=1, le=5)
    comment: str = Field(..., min_length=1, max_length=1000)
    author: str = Field(default="", min_length=1, max_length=100, pattern=r'^[a-zA-Z0-9 .,!?\'"\-\' ]+$')
    title: str = Field(default="", min_length=1, max_length=100, pattern=r'^[a-zA-Z0-9 .,!?\'"\-\' ]+$')
    body: str = Field(default="", min_length=1, max_length=1000)

    @field_validator("author", "title", "comment", "body")
    @classmethod
    def strip_whitespace(cls, v: str) -> str:
        if isinstance(v, str):
            return v.strip()
        return v


class ReviewResponse(BaseModel):
    model_config = BASE_CONFIG

    id: int
    product_id: int
    rating: int
    comment: str = ""
    body: str = ""
    author: str = ""
    title: str = ""
    created_at: str

    @field_validator("comment", "body", "author", "title", mode="before")
    @classmethod
    def default_empty_string(cls, v: str | None) -> str:
        return v if v is not None else ""


class InfoResponse(BaseModel):
    model_config = BASE_CONFIG

    service: str
    version: str
    environment: str
    pod_hostname: str
    uptime_seconds: int
    product_count: int
    order_count: int
    out_of_stock_count: int = 0
    low_stock_count: int = 0
    db_latency_ms: float = 0.0


PROMO_CODES = {
    "NOVA10": {"discount_percent": 10, "description": "10% off your order"},
    "WELCOME20": {"discount_percent": 20, "description": "20% welcome discount", "min_order": 100},
    "DEVOPS15": {"discount_percent": 15, "description": "15% off tech products"},
}

TAX_RATE = Decimal("0.08")