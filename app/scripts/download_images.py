#!/usr/bin/env python3
"""Idempotent image download + validation script for NovaShop product images.

Download images from Wikimedia Commons (CC-licensed) and verify they are valid JPEGs.
Run from the app/ directory: python scripts/download_images.py
"""

import os
import sys
from pathlib import Path

try:
    import requests
except ImportError:
    print("ERROR: requests not installed. Run: pip install requests")
    sys.exit(1)

# Image download URLs (Wikimedia Commons CC-licensed)
IMAGE_URLS = {
    1: [
        "https://upload.wikimedia.org/wikipedia/commons/thumb/5/5c/PlayStation_5_and_DualSense_with_dualsense_charging_station_2021.jpg/640px-PlayStation_5_and_DualSense_with_dualsense_charging_station_2021.jpg",
        "https://upload.wikimedia.org/wikipedia/commons/thumb/2/2a/DualSense_controller_on_charging_station.jpg/640px-DualSense_controller_on_charging_station.jpg",
    ],
    2: [
        "https://upload.wikimedia.org/wikipedia/commons/thumb/5/59/Oculus_Quest_2_and_Controller.jpg/640px-Oculus_Quest_2_and_Controller.jpg",
        "https://upload.wikimedia.org/wikipedia/commons/thumb/1/1e/Oculus_Quest_2.jpg/640px-Oculus_Quest_2.jpg",
    ],
    3: [
        "https://upload.wikimedia.org/wikipedia/commons/thumb/a/a1/Smart_LED_bulb_color.jpg/640px-Smart_LED_bulb_color.jpg",
        "https://upload.wikimedia.org/wikipedia/commons/thumb/0/03/LED_light_bulb_CLI-119A4206.jpg/640px-LED_light_bulb_CLI-119A4206.jpg",
    ],
    4: [
        "https://upload.wikimedia.org/wikipedia/commons/thumb/4/4f/Modern_desk_setup.jpg/640px-Modern_desk_setup.jpg",
        "https://upload.wikimedia.org/wikipedia/commons/thumb/f/f5/Workspace_desk.jpg/640px-Workspace_desk.jpg",
    ],
    5: [
        "https://upload.wikimedia.org/wikipedia/commons/thumb/6/6f/Modern_office_chair.jpg/640px-Modern_office_chair.jpg",
        "https://upload.wikimedia.org/wikipedia/commons/thumb/3/35/Ergonomic_chair.jpg/640px-Ergonomic_chair.jpg",
    ],
    6: [
        "https://upload.wikimedia.org/wikipedia/commons/thumb/8/85/Smart_LED_desk_lamp.jpg/640px-Smart_LED_desk_lamp.jpg",
        "https://upload.wikimedia.org/wikipedia/commons/thumb/a/a9/LED_desk_lamp.jpg/640px-LED_desk_lamp.jpg",
    ],
    7: [
        "https://upload.wikimedia.org/wikipedia/commons/thumb/f/f0/Fitbit_Charge_5.jpg/640px-Fitbit_Charge_5.jpg",
        "https://upload.wikimedia.org/wikipedia/commons/thumb/1/1c/Smartwatch_on wrist.jpg/640px-Smartwatch_on_wrist.jpg",
    ],
    8: [
        "https://upload.wikimedia.org/wikipedia/commons/thumb/2/2b/Fitbit_versa_2_view.jpg/640px-Fitbit_versa_2_view.jpg",
        "https://upload.wikimedia.org/wikipedia/commons/thumb/c/c5/Fitness_tracker_small.jpg/640px-Fitness_tracker_small.jpg",
    ],
    9: [
        "https://upload.wikimedia.org/wikipedia/commons/thumb/d/d8/Oura_ring.jpg/640px-Oura_ring.jpg",
        "https://upload.wikimedia.org/wikipedia/commons/thumb/b/b5/Ring_concept.jpg/640px-Ring_concept.jpg",
    ],
    10: [
        "https://upload.wikimedia.org/wikipedia/commons/thumb/5/5e/Laptop_sleeve.jpg/640px-Laptop_sleeve.jpg",
        "https://upload.wikimedia.org/wikipedia/commons/thumb/3/3c/Computer_bag.jpg/640px-Computer_bag.jpg",
    ],
    11: [
        "https://upload.wikimedia.org/wikipedia/commons/thumb/d/d1/USB_hub.jpg/640px-USB_hub.jpg",
        "https://upload.wikimedia.org/wikipedia/commons/thumb/0/08/USB_adapter.jpg/640px-USB_adapter.jpg",
    ],
    12: [
        "https://upload.wikimedia.org/wikipedia/commons/thumb/b/b9/Wireless_charger.jpg/640px-Wireless_charger.jpg",
        "https://upload.wikimedia.org/wikipedia/commons/thumb/2/2e/Mobile_phone_wireless_charger.jpg/640px-Mobile_phone_wireless_charger.jpg",
    ],
}

MIN_FILE_SIZE = 10_000  # 10 KB minimum
IMG_DIR = Path("src/static/images/products")


def is_valid_jpg(path: Path) -> bool:
    """Check if file is a valid JPEG by magic bytes."""
    try:
        with open(path, "rb") as f:
            header = f.read(2)
        return header == b"\xff\xd8" and os.path.getsize(path) >= MIN_FILE_SIZE
    except Exception:
        return False


def download_image(product_id: int, url: str) -> bool:
    """Download image from URL, return True if successful and valid."""
    headers = {"User-Agent": "NovaShop-Image-Downloader/1.0"}
    try:
        resp = requests.get(url, headers=headers, timeout=30, allow_redirects=True)
        resp.raise_for_status()
        
        ext = Path(url).suffix.lower()
        filename = f"{IMG_DIR}/{product_id}{ext}"
        
        with open(filename, "wb") as f:
            f.write(resp.content)
        
        # Verify
        if is_valid_jpg(Path(filename)):
            print(f"  ✓ Downloaded {product_id}.jpg ({len(resp.content)} bytes)")
            return True
        else:
            os.remove(filename)
            print(f"  ✗ Invalid JPEG, removed {product_id}.jpg")
            return False
    except Exception as e:
        print(f"  ✗ Failed {url}: {e}")
        return False


def main():
    """Download and validate all product images."""
    print("Downloading product images...")
    
    IMG_DIR.mkdir(parents=True, exist_ok=True)
    
    results = {"ok": [], "bad": []}
    
    for product_id in range(1, 13):
        path = IMG_DIR / f"{product_id}.jpg"
        
        # Check if already valid
        if is_valid_jpg(path):
            size = os.path.getsize(path)
            print(f"  ✓ Already valid: {product_id}.jpg ({size} bytes)")
            results["ok"].append(product_id)
            continue
        
        # Try to download
        urls = IMAGE_URLS.get(product_id, [])
        for url in urls:
            if download_image(product_id, url):
                results["ok"].append(product_id)
                break
        else:
            results["bad"].append(product_id)
    
    # Summary
    print(f"\n{'='*40}")
    print(f"Valid images: {len(results['ok'])}/12")
    if results["bad"]:
        print(f"Failed: {results['bad']}")
        return 1
    
    print("All images validated successfully!")
    return 0


if __name__ == "__main__":
    sys.exit(main())