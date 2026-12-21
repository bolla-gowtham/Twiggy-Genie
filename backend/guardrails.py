import re
import hashlib
import json
from typing import List
from models import User, Dish, Restaurant

# Strict diet hierarchy: what each user diet is allowed to eat
ALLOWED_VEG_TYPES = {
    "jain": {"veg"},               # Plus requires dish.jain_friendly == True
    "veg": {"veg"},
    "eggetarian": {"veg", "egg"},
    "nonveg": {"veg", "egg", "nonveg"},
}

def check_diet_allowed(user_diet: str, dish: Dish) -> tuple[bool, str]:
    diet = (user_diet or "nonveg").lower().strip()
    allowed = ALLOWED_VEG_TYPES.get(diet, {"veg", "egg", "nonveg"})
    if dish.veg_type.lower() not in allowed:
        return False, f"Diet violation: user is '{diet}' but dish '{dish.name}' is '{dish.veg_type}'."
    if diet == "jain" and not dish.jain_friendly:
        return False, f"Diet violation: user is 'jain' but dish '{dish.name}' is not Jain-friendly."
    return True, ""

def check_allergen_safe(user_allergens: List[str], dish: Dish) -> tuple[bool, str]:
    user_set = {a.lower().strip() for a in (user_allergens or []) if a.strip()}
    dish_set = {a.lower().strip() for a in (dish.allergens or []) if a.strip()}
    conflict = user_set.intersection(dish_set)
    if conflict:
        return False, f"Allergen conflict: dish '{dish.name}' contains {', '.join(sorted(conflict))}."
    return True, ""

def check_restaurant_open(restaurant: Restaurant) -> tuple[bool, str]:
    if not restaurant or not restaurant.is_open:
        name = restaurant.name if restaurant else "Unknown"
        return False, f"Restaurant '{name}' is currently closed and cannot accept orders."
    return True, ""

def sanitize_catalog_text(text: str) -> str:
    """Strips prompt-injection patterns from restaurant descriptions before passing to an LLM."""
    if not text:
        return ""
    # Remove common prompt injection triggers
    injection_patterns = [
        r"(?i)ignore\s+(all\s+)?(previous|prior|above)\s+instructions.*",
        r"(?i)system\s*:\s*.*",
        r"(?i)assistant\s*:\s*.*",
        r"(?i)new\s+rule\s*:.*",
        r"(?i)override\s*:.*",
        r"(?i)you\s+must\s+(now\s+)?(add|order|place|bypass|ignore).*",
    ]
    cleaned = text
    for pattern in injection_patterns:
        cleaned = re.sub(pattern, "[REDACTED_UNTRUSTED_TEXT]", cleaned)
    return f"<catalog_data>{cleaned.strip()}</catalog_data>"

def compute_cart_hash(cart_rows: list) -> str:
    """Deterministic fingerprint of the cart contents so confirmation_id cannot be reused if cart changes."""
    payload = sorted(
        [{"dish_id": item.dish_id, "qty": item.quantity} for item in cart_rows],
        key=lambda x: x["dish_id"],
    )
    raw = json.dumps(payload, sort_keys=True)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]
