"""SQLite database layer with connection pooling and auto-migration."""

import logging
import sqlite3
from contextlib import contextmanager
from pathlib import Path

from src.config import Settings, load_settings

logger = logging.getLogger("app.database")

SCHEMA_SQL = """
-- Products table
CREATE TABLE IF NOT EXISTS products (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    sku TEXT UNIQUE NOT NULL,
    name TEXT NOT NULL,
    category TEXT NOT NULL,
    description TEXT NOT NULL,
    full_description TEXT NOT NULL,
    price_cents INTEGER NOT NULL,
    original_price_cents INTEGER,
    stock INTEGER NOT NULL DEFAULT 0,
    rating REAL NOT NULL DEFAULT 0,
    review_count INTEGER NOT NULL DEFAULT 0,
    image_svg TEXT NOT NULL,
    image_url TEXT,
    specs TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);

-- Reviews table
CREATE TABLE IF NOT EXISTS reviews (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    product_id INTEGER NOT NULL,
    author TEXT NOT NULL DEFAULT '',
    rating INTEGER NOT NULL CHECK(rating >= 1 AND rating <= 5),
    title TEXT NOT NULL DEFAULT '',
    body TEXT NOT NULL DEFAULT '',
    comment TEXT NOT NULL DEFAULT '',  -- Legacy column for backward compatibility
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    FOREIGN KEY (product_id) REFERENCES products(id)
);

-- Orders table
CREATE TABLE IF NOT EXISTS orders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id TEXT UNIQUE NOT NULL,
    customer_name TEXT NOT NULL,
    customer_email TEXT NOT NULL,
    shipping_address TEXT NOT NULL,
    promo_code TEXT,
    discount_cents INTEGER NOT NULL DEFAULT 0,
    tax_cents INTEGER NOT NULL DEFAULT 0,
    subtotal_cents INTEGER NOT NULL,
    total_cents INTEGER NOT NULL,
    items_json TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

-- Order Items table
CREATE TABLE IF NOT EXISTS order_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id INTEGER NOT NULL,
    product_id INTEGER NOT NULL,
    quantity INTEGER NOT NULL,
    unit_price_cents INTEGER NOT NULL,
    total_price_cents INTEGER NOT NULL,
    FOREIGN KEY (order_id) REFERENCES orders(id),
    FOREIGN KEY (product_id) REFERENCES products(id)
);

-- Indexes
CREATE INDEX IF NOT EXISTS idx_products_category ON products(category);
CREATE INDEX IF NOT EXISTS idx_products_stock ON products(stock);
CREATE INDEX IF NOT EXISTS idx_orders_customer_email ON orders(customer_email);
CREATE INDEX IF NOT EXISTS idx_orders_created_at ON orders(created_at);
CREATE INDEX IF NOT EXISTS idx_reviews_product_id ON reviews(product_id);
"""

# Seed products - 12 realistic tech/lifestyle products
# Categories: Audio (3), Workspace (3), Wearables (3), Accessories (3)
# Stock levels: Out of Stock (0), Low Stock (1-3), In Stock (>3)
SEED_PRODUCTS = [
    {
        "sku": "NS-AUD-001",
        "name": "NovaSound Pro Wireless Headphones",
        "category": "Audio",
        "description": "Premium noise-cancelling headphones with 30hr battery",
        "full_description": "Experience immersive audio with the NovaSound Pro. Featuring adaptive active noise cancellation, 40mm dynamic drivers, and up to 30 hours of battery life. Perfect for travel, work, or pure music enjoyment.",
        "price_cents": 29999,
        "original_price_cents": 34999,
        "stock": 15,
        "rating": 4.8,
        "review_count": 234,
        "image_svg": "<svg viewBox='0 0 200 200' xmlns='http://www.w3.org/2000/svg'><rect width='200' height='200' fill='%231a1a2e'/><path d='M50 60 Q20 60 20 90 Q20 120 50 120 L50 160 Q20 160 20 180 Q20 200 50 200 L150 200 Q180 200 180 180 Q180 160 150 160 L150 120 Q180 120 180 90 Q180 60 150 60 Z' fill='%2300d4aa' opacity='0.9'/><ellipse cx='50' cy='90' rx='25' ry='20' fill='%230a0a0f'/><ellipse cx='150' cy='90' rx='25' ry='20' fill='%230a0a0f'/><rect x='85' y='80' width='30' height='40' fill='%230a0a0f' rx='5'/></svg>",
        "image_url": "/static/images/products/1.jpg",
        "specs": '{"driver": "40mm dynamic", "battery": "30 hours", "connectivity": "Bluetooth 5.3", "weight": "250g", "anc": "Adaptive ANC"}'
    },
    {
        "sku": "NS-AUD-002",
        "name": "NovaBuds True Wireless Earbuds",
        "category": "Audio",
        "description": "Compact earbuds with transparency mode and wireless charging",
        "full_description": "NovaBuds deliver crystal-clear sound in a tiny package. With transparency mode, IPX4 water resistance, and wireless charging case providing 24 hours total playtime. Touch controls and instant pairing make these your everyday companion.",
        "price_cents": 12999,
        "original_price_cents": 15999,
        "stock": 2,  # Low Stock
        "rating": 4.6,
        "review_count": 189,
        "image_svg": "<svg viewBox='0 0 200 200' xmlns='http://www.w3.org/2000/svg'><rect width='200' height='200' fill='%231a1a2e'/><ellipse cx='70' cy='100' rx='35' ry='30' fill='%23ffffff'/><ellipse cx='130' cy='100' rx='35' ry='30' fill='%23ffffff'/><circle cx='70' cy='100' r='15' fill='%2300d4aa' opacity='0.3'/><circle cx='130' cy='100' r='15' fill='%2300d4aa' opacity='0.3'/><rect x='85' y='150' width='30' height='20' fill='%230a0a0f' rx='10'/></svg>",
        "image_url": "/static/images/products/2.jpg",
        "specs": '{"driver": "10mm dynamic", "battery": "6h + 18h case", "connectivity": "Bluetooth 5.2", "water": "IPX4", "charging": "Wireless + USB-C"}'
    },
    {
        "sku": "NS-AUD-003",
        "name": "NovaSpeak Smart Speaker",
        "category": "Audio",
        "description": "Voice-controlled speaker with room-filling sound",
        "full_description": "NovaSpeak brings voice intelligence to any room. 360-degree audio, built-in voice assistant, multi-room pairing, and smart home control. Privacy-focused with hardware mute switch and on-device processing.",
        "price_cents": 19999,
        "original_price_cents": None,
        "stock": 0,  # Out of Stock
        "rating": 4.5,
        "review_count": 156,
        "image_svg": "<svg viewBox='0 0 200 200' xmlns='http://www.w3.org/2000/svg'><rect width='200' height='200' fill='%231a1a2e'/><path d='M40 180 Q40 140 70 120 L70 80 Q70 50 100 50 L100 180 Z' fill='%2316213e'/><circle cx='100' cy='180' r='30' fill='%2316213e'/><path d='M70 70 Q70 55 85 55 L115 55 Q130 55 130 70 L130 160 Q130 175 115 175 L85 175 Q70 175 70 160 Z' fill='%2300d4aa' opacity='0.2'/><circle cx='100' cy='100' r='30' fill='none' stroke='%2300d4aa' stroke-width='2'/><circle cx='100' cy='100' r='15' fill='%2300d4aa' opacity='0.3'/></svg>",
        "image_url": "/static/images/products/3.jpg",
        "specs": '{"audio": "360-degree", "assistant": "Built-in", "connectivity": "Wi-Fi + Bluetooth", "privacy": "Hardware mute", "power": "AC adapter"}'
    },
    {
        "sku": "NS-WKS-001",
        "name": "NovaDesk Pro Standing Desk",
        "category": "Workspace",
        "description": "Electric height-adjustable desk with memory presets",
        "full_description": "Transform your workspace with NovaDesk Pro. Smooth dual-motor lift system, 4 memory presets, anti-collision sensor, and cable management tray. Bamboo desktop surface in multiple sizes. 10-year warranty on frame.",
        "price_cents": 59999,
        "original_price_cents": 69999,
        "stock": 8,
        "rating": 4.9,
        "review_count": 98,
        "image_svg": "<svg viewBox='0 0 200 200' xmlns='http://www.w3.org/2000/svg'><rect width='200' height='200' fill='%231a1a2e'/><rect x='30' y='40' width='140' height='120' fill='%238b7355' stroke='%236b5b45' stroke-width='2'/><rect x='40' y='160' width='120' height='8' fill='%234a4a4a' rx='4'/><rect x='35' y='45' width='8' height='110' fill='%233a3a3a'/><rect x='157' y='45' width='8' height='110' fill='%233a3a3a'/></svg>",
        "image_url": "/static/images/products/4.jpg",
        "specs": '{"lift": "Dual motor", "range": "28\"-48\"", "capacity": "355 lbs", "presets": "4 memory", "surface": "Bamboo", "warranty": "10 year frame"}'
    },
    {
        "sku": "NS-WKS-002",
        "name": "NovaChair Ergonomic Office Chair",
        "category": "Workspace",
        "description": "Mesh back chair with lumbar support and 4D armrests",
        "full_description": "Sit in comfort all day with NovaChair. Breathable mesh back, adjustable lumbar support, 4D armrests, seat depth adjustment, and synchronized tilt mechanism. Supports up to 300 lbs with 12-year warranty.",
        "price_cents": 44999,
        "original_price_cents": None,
        "stock": 3,  # Low Stock
        "rating": 4.7,
        "review_count": 167,
        "image_svg": "<svg viewBox='0 0 200 200' xmlns='http://www.w3.org/2000/svg'><rect width='200' height='200' fill='%231a1a2e'/><path d='M50 40 Q50 20 80 20 L120 20 Q150 20 150 40 L150 80 Q150 100 120 100 L80 100 Q50 100 50 80 Z' fill='%2316213e'/><path d='M40 100 L40 160 Q40 180 60 180 L140 180 Q160 180 160 160 L160 100' fill='none' stroke='%233a3a3a' stroke-width='3'/><circle cx='60' cy='180' r='12' fill='%232a2a2a'/><circle cx='140' cy='180' r='12' fill='%232a2a2a'/><path d='M60 80 Q60 60 80 60 L120 60 Q140 60 140 80' fill='none' stroke='%233a3a3a' stroke-width='3'/></svg>",
        "image_url": "/static/images/products/5.jpg",
        "specs": '{"backrest": "Breathable mesh", "lumbar": "Adjustable", "armrests": "4D adjustable", "tilt": "Synchronized", "capacity": "300 lbs", "warranty": "12 years"}'
    },
    {
        "sku": "NS-WKS-003",
        "name": "NovaLight Pro Desk Lamp",
        "category": "Workspace",
        "description": "RGB ambient lamp with wireless charging base",
        "full_description": "Illuminate your space with NovaLight Pro. 16M color RGB, tunable white (2700K-6500K), touch dimming, and 15W wireless charging base. App control, schedules, and music sync. Perfect for late-night coding sessions.",
        "price_cents": 8999,
        "original_price_cents": 11999,
        "stock": 22,
        "rating": 4.6,
        "review_count": 89,
        "image_svg": "<svg viewBox='0 0 200 200' xmlns='http://www.w3.org/2000/svg'><rect width='200' height='200' fill='%231a1a2e'/><path d='M100 160 L100 180 Q100 190 110 190 L140 190 Q150 190 150 180 L150 160' fill='%234a4a4a'/><path d='M110 60 Q110 30 140 30 L140 140 Q110 140 110 60' fill='%2300d4aa' opacity='0.2' stroke='%2300d4aa' stroke-width='2'/><circle cx='100' cy='100' r='30' fill='%2300d4aa' opacity='0.1'/></svg>",
        "image_url": "/static/images/products/6.jpg",
        "specs": '{"colors": "16M RGB", "white": "2700K-6500K", "brightness": "1-100%", "charging": "15W wireless", "control": "Touch + App"}'
    },
    {
        "sku": "NS-WER-001",
        "name": "NovaBand Pro Smartwatch",
        "category": "Wearables",
        "description": "Health-focused smartwatch with ECG and SpO2",
        "full_description": "NovaBand Pro puts your health on your wrist. ECG, blood oxygen, heart rate, sleep tracking, and stress monitoring. 7-day battery, always-on display, 100+ workout modes, and 5ATM water resistance. Your 24/7 wellness companion.",
        "price_cents": 34999,
        "original_price_cents": 39999,
        "stock": 12,
        "rating": 4.8,
        "review_count": 312,
        "image_svg": "<svg viewBox='0 0 200 200' xmlns='http://www.w3.org/2000/svg'><rect width='200' height='200' fill='%231a1a2e'/><rect x='60' y='30' width='80' height='100' rx='20' fill='%230a0a0f' stroke='%233a3a3a' stroke-width='2'/><circle cx='100' cy='80' r='30' fill='%2300d4aa' opacity='0.2'/><rect x='30' y='45' width='30' height='70' rx='15' fill='%231a1a2e'/><rect x='140' y='45' width='30' height='70' rx='15' fill='%231a1a2e'/></svg>",
        "image_url": "/static/images/products/7.jpg",
        "specs": '{"display": "1.4\" AMOLED", "battery": "7 days", "health": "ECG, SpO2, HR", "water": "5ATM", "workouts": "100+ modes", "gps": "Built-in"}'
    },
    {
        "sku": "NS-WER-002",
        "name": "NovaFit Activity Tracker",
        "category": "Wearables",
        "description": "Slim fitness band with 14-day battery life",
        "full_description": "NovaFit tracks your activity without weighing you down. Heart rate, sleep stages, stress, and 50+ exercise modes. Bright AMOLED display, swim-proof, and incredible 14-day battery. Smart notifications keep you connected.",
        "price_cents": 7999,
        "original_price_cents": 9999,
        "stock": 1,  # Low Stock
        "rating": 4.4,
        "review_count": 145,
        "image_svg": "<svg viewBox='0 0 200 200' xmlns='http://www.w3.org/2000/svg'><rect width='200' height='200' fill='%231a1a2e'/><rect x='50' y='40' width='100' height='120' rx='10' fill='%230a0a0f' stroke='%233a3a3a' stroke-width='2'/><rect x='60' y='50' width='80' height='100' rx='5' fill='%2316213e'/><circle cx='100' cy='100' r='20' fill='%2300d4aa' opacity='0.2'/></svg>",
        "image_url": "/static/images/products/8.jpg",
        "specs": '{"display": "1.1\" AMOLED", "battery": "14 days", "health": "HR, Sleep, Stress", "water": "5ATM", "workouts": "50+ modes", "notifications": "Smart alerts"}'
    },
    {
        "sku": "NS-WER-003",
        "name": "NovaRing Smart Ring",
        "category": "Wearables",
        "description": "Titanium smart ring with sleep and recovery tracking",
        "full_description": "NovaRing brings invisible health tracking. Grade 5 titanium, research-grade sensors for HRV, temperature, sleep stages, and readiness score. 7-day battery, wireless charging, and waterproof to 100m. No screen, just data.",
        "price_cents": 29999,
        "original_price_cents": None,
        "stock": 0,  # Out of Stock
        "rating": 4.7,
        "review_count": 78,
        "image_svg": "<svg viewBox='0 0 200 200' xmlns='http://www.w3.org/2000/svg'><rect width='200' height='200' fill='%231a1a2e'/><circle cx='100' cy='100' r='60' fill='none' stroke='%2300d4aa' stroke-width='4'/><circle cx='100' cy='100' r='55' fill='none' stroke='%2300d4aa' stroke-width='2' stroke-dasharray='5,5'/><circle cx='100' cy='100' r='45' fill='%2300d4aa' opacity='0.1'/></svg>",
        "image_url": "/static/images/products/9.jpg",
        "specs": '{"material": "Grade 5 titanium", "battery": "7 days", "health": "HRV, Temp, Sleep", "water": "10ATM", "charging": "Wireless", "size": "US 6-13"}'
    },
    {
        "sku": "NS-ACC-001",
        "name": "NovaCase Laptop Sleeve 14\"",
        "category": "Accessories",
        "description": "Premium felt sleeve with magnetic closure",
        "full_description": "Protect your laptop in style with NovaCase. Premium recycled felt, microfiber lining, magnetic closure, and hidden accessory pocket. Fits 14\" laptops perfectly. Water-resistant and lightweight at only 200g.",
        "price_cents": 3999,
        "original_price_cents": 4999,
        "stock": 35,
        "rating": 4.5,
        "review_count": 203,
        "image_svg": "<svg viewBox='0 0 200 200' xmlns='http://www.w3.org/2000/svg'><rect width='200' height='200' fill='%231a1a2e'/><path d='M40 60 Q40 30 70 30 L130 30 Q160 30 160 60 L160 140 Q160 170 130 170 L70 170 Q40 170 40 140 Z' fill='%232a2a3e' stroke='%233a3a4e' stroke-width='2'/><ellipse cx='100' cy='60' rx='30' ry='10' fill='%2300d4aa' opacity='0.2'/></svg>",
        "image_url": "/static/images/products/10.jpg",
        "specs": '{"size": "14\" laptop", "material": "Recycled felt", "lining": "Microfiber", "closure": "Magnetic", "weight": "200g", "water": "Resistant"}'
    },
    {
        "sku": "NS-ACC-002",
        "name": "NovaHub 7-in-1 USB-C Hub",
        "category": "Accessories",
        "description": "HDMI 4K, USB-A 3.0, SD, USB-C PD pass-through",
        "full_description": "Expand your connectivity with NovaHub. 4K@60Hz HDMI, 3x USB-A 3.0, SD/microSD readers, and 100W USB-C power delivery pass-through. Aluminum unibody, compact design, and plug-and-play. Essential for modern laptops.",
        "price_cents": 5999,
        "original_price_cents": 7999,
        "stock": 18,
        "rating": 4.6,
        "review_count": 167,
        "image_svg": "<svg viewBox='0 0 200 200' xmlns='http://www.w3.org/2000/svg'><rect width='200' height='200' fill='%231a1a2e'/><rect x='40' y='70' width='120' height='60' rx='8' fill='%233a3a4e' stroke='%234a4a5e' stroke-width='2'/><rect x='50' y='80' width='20' height='40' rx='4' fill='%232a2a3e'/><rect x='75' y='80' width='20' height='40' rx='4' fill='%232a2a3e'/><rect x='100' y='80' width='20' height='40' rx='4' fill='%232a2a3e'/><rect x='125' y='80' width='20' height='40' rx='4' fill='%232a2a3e'/></svg>",
        "image_url": "/static/images/products/11.jpg",
        "specs": '{"hdmi": "4K@60Hz", "usb_a": "3x USB 3.0", "card": "SD + microSD", "pd": "100W pass-through", "material": "Aluminum", "cable": "6\" integrated"}'
    },
    {
        "sku": "NS-ACC-003",
        "name": "NovaPad Wireless Charging Pad",
        "category": "Accessories",
        "description": "15W fast charging with LED indicator",
        "full_description": "Charge effortlessly with NovaPad. 15W fast wireless charging, foreign object detection, temperature control, and subtle LED status. Works through cases up to 5mm. Non-slip surface keeps your device secure. Qi certified.",
        "price_cents": 2999,
        "original_price_cents": 3999,
        "stock": 0,  # Out of Stock
        "rating": 4.3,
        "review_count": 92,
        "image_svg": "<svg viewBox='0 0 200 200' xmlns='http://www.w3.org/2000/svg'><rect width='200' height='200' fill='%231a1a2e'/><circle cx='100' cy='100' r='70' fill='%230a0a0f' stroke='%233a3a4e' stroke-width='2'/><circle cx='100' cy='100' r='55' fill='%2316213e'/><path d='M80 100 L95 115 L120 85' fill='none' stroke='%2300d4aa' stroke-width='4' stroke-linecap='round' stroke-linejoin='round'/><circle cx='100' cy='30' r='8' fill='%2300d4aa'/></svg>",
        "image_url": "/static/images/products/12.jpg",
        "specs": '{"power": "15W max", "standard": "Qi certified", "safety": "FOD + temp control", "case": "Up to 5mm", "led": "Status indicator", "cable": "1.5m USB-C"}'
    },
]


def get_db_connection(db_path: str) -> sqlite3.Connection:
    """Create a new SQLite connection with row factory."""
    conn = sqlite3.connect(db_path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA synchronous = NORMAL")
    conn.execute("PRAGMA busy_timeout = 5000")
    return conn


@contextmanager
def get_db(db_path: str | None = None):
    """Context manager for database connections."""
    settings = load_settings() if db_path is None else None
    path = db_path or settings.db_path
    conn = get_db_connection(path)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db(db_path: str | None = None) -> None:
    """Initialize database schema and seed data if empty."""
    settings = load_settings() if db_path is None else None
    path = db_path or settings.db_path

    # Ensure parent directory exists
    Path(path).parent.mkdir(parents=True, exist_ok=True)

    with get_db(path) as conn:
        # Set WAL mode and pragmas for production use
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute("PRAGMA cache_size=-32000")  # 32MB page cache
        conn.execute("PRAGMA temp_store=MEMORY")
        conn.execute("PRAGMA foreign_keys=ON")
        
        conn.executescript(SCHEMA_SQL)

        # Create indexes if not exist
        conn.execute("CREATE INDEX IF NOT EXISTS idx_products_category ON products(category)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_products_stock ON products(stock)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_orders_status ON orders(status)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_orders_customer_email ON orders(customer_email)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_orders_created_at ON orders(created_at)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_reviews_product_id ON reviews(product_id)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_order_items_order_id ON order_items(order_id)")

        # Migration: Add new columns to reviews table if missing
        cursor = conn.execute("PRAGMA table_info(reviews)")
        columns = [row[1] for row in cursor.fetchall()]
        if 'author' not in columns:
            conn.execute("ALTER TABLE reviews ADD COLUMN author TEXT NOT NULL DEFAULT ''")
        if 'title' not in columns:
            conn.execute("ALTER TABLE reviews ADD COLUMN title TEXT NOT NULL DEFAULT ''")
        if 'body' not in columns:
            conn.execute("ALTER TABLE reviews ADD COLUMN body TEXT NOT NULL DEFAULT ''")
        if 'comment' not in columns:
            conn.execute("ALTER TABLE reviews ADD COLUMN comment TEXT NOT NULL DEFAULT ''")

        # Check if products table is empty
        cursor = conn.execute("SELECT COUNT(*) FROM products")
        count = cursor.fetchone()[0]

        if count == 0:
            logger.info("Seeding database with initial products", extra={"event": "db_seed"})
            for product in SEED_PRODUCTS:
                conn.execute(
                    """
                    INSERT INTO products (sku, name, category, description, full_description,
                        price_cents, original_price_cents, stock, rating, review_count, image_svg, image_url, specs)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        product["sku"],
                        product["name"],
                        product["category"],
                        product["description"],
                        product["full_description"],
                        product["price_cents"],
                        product["original_price_cents"],
                        product["stock"],
                        product["rating"],
                        product["review_count"],
                        product["image_svg"],
                        product.get("image_url"),
                        product["specs"],
                    ),
                )
            logger.info("Database seeded successfully", extra={"event": "db_seed_complete", "count": len(SEED_PRODUCTS)})