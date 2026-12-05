import json
import urllib.request
from datetime import date

API = "https://endoflife.date/api/v1/products/{product}/releases/{release}"


def fetch(product, release, opener=urllib.request.urlopen):
    with opener(API.format(product=product, release=release), timeout=30) as response:
        result = json.load(response)["result"]
    return {
        "regular": result.get("eoasFrom"),
        "security": result.get("eolFrom"),
    }


def days_until(day, today):
    return (date.fromisoformat(day) - today).days if day else None
