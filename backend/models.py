import math
from datetime import datetime, timezone
from typing import Optional, List
from sqlmodel import SQLModel, Field, Relationship, Column, JSON

CITY_COORDS = {
    "Bengaluru": (12.9716, 77.5946),
    "Mumbai": (19.0760, 72.8777),
    "Delhi": (28.6139, 77.2090),
    "Hyderabad": (17.3850, 78.4867),
    "Chennai": (13.0827, 80.2707),
    "Pune": (18.5204, 73.8567),
}

def calculate_eta_minutes(prep_minutes: int, rest_lat: float, rest_lng: float, user_city: str, user_lat: Optional[float] = None, user_lng: Optional[float] = None) -> int:
    if user_lat is None or user_lng is None:
        user_lat, user_lng = CITY_COORDS.get(user_city, (12.9716, 77.5946))
    # Haversine distance in km
    r = 6371.0
    phi1, phi2 = math.radians(rest_lat), math.radians(user_lat)
    dphi = math.radians(user_lat - rest_lat)
    dlambda = math.radians(user_lng - rest_lng)
    a = math.sin(dphi / 2)**2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2)**2
    dist_km = 2 * r * math.atan2(math.sqrt(a), math.sqrt(1 - a))
    travel_minutes = max(5, round(dist_km * 2.5))  # ~24 km/h city traffic speed
    return prep_minutes + travel_minutes


class User(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    email: str = Field(unique=True, index=True)
    password_hash: str
    token: str = Field(unique=True, index=True)
    address: str = Field(default="City Center")
    city: str = Field(default="Bengaluru")
    lat: Optional[float] = None
    lng: Optional[float] = None
    diet: str = Field(default="nonveg")  # veg, jain, eggetarian, nonveg
    allergens: List[str] = Field(default_factory=list, sa_column=Column(JSON))
    budget: int = Field(default=500)


class Restaurant(SQLModel, table=True):
    id: str = Field(primary_key=True)
    name: str
    city: str = Field(index=True)
    cuisine: str = Field(index=True)
    description: str
    lat: float
    lng: float
    rating: float
    open_hours: str
    is_open: bool
    price_band: int


class Dish(SQLModel, table=True):
    id: str = Field(primary_key=True)
    restaurant_id: str = Field(foreign_key="restaurant.id", index=True)
    name: str
    veg_type: str  # veg, egg, nonveg
    jain_friendly: bool
    spice_level: int
    allergens: List[str] = Field(default_factory=list, sa_column=Column(JSON))
    price: int
    prep_minutes: int
    rating: float


class CartItem(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    user_id: int = Field(foreign_key="user.id", index=True)
    restaurant_id: str = Field(foreign_key="restaurant.id")
    dish_id: str = Field(foreign_key="dish.id")
    quantity: int = Field(default=1)


class OrderConfirmation(SQLModel, table=True):
    id: str = Field(primary_key=True)
    user_id: int = Field(foreign_key="user.id", index=True)
    cart_hash: str
    total_amount: int
    requires_high_value_ack: bool = False
    expires_at: datetime


class Order(SQLModel, table=True):
    id: str = Field(primary_key=True)
    user_id: int = Field(foreign_key="user.id", index=True)
    restaurant_id: str = Field(foreign_key="restaurant.id")
    items: List[dict] = Field(default_factory=list, sa_column=Column(JSON))
    total_amount: int
    status: str = Field(default="PLACED")  # PLACED, ACCEPTED, PREPARING, OUT_FOR_DELIVERY, DELIVERED, CANCELLED
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
