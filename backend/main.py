import os
import sys
import uuid
import hashlib
from datetime import datetime, timedelta, timezone
from typing import Optional, List
from contextlib import asynccontextmanager

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from fastapi import FastAPI, Depends, HTTPException, Header
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field
from sqlmodel import Session, select

from database import engine, init_db, get_session
from models import (
    User, Restaurant, Dish, CartItem, OrderConfirmation, Order,
    calculate_eta_minutes
)
from guardrails import (
    check_diet_allowed,
    check_allergen_safe,
    check_restaurant_open,
    sanitize_catalog_text,
    compute_cart_hash,
)
from mcp.server.mcpserver import MCPServer, Context
from mcp.server.auth.settings import AuthSettings
from mcp.server.auth.provider import TokenVerifier, AccessToken


class TwiggyTokenVerifier(TokenVerifier):
    async def verify_token(self, token: str) -> Optional[AccessToken]:
        with Session(engine) as session:
            user = session.exec(select(User).where(User.token == token)).first()
            if not user:
                return None
            return AccessToken(
                token=token,
                client_id=str(user.id),
                scopes=["twiggy:order"],
            )


mcp = MCPServer(
    "Twiggy Genie MCP",
    token_verifier=TwiggyTokenVerifier(),
    auth=AuthSettings(
        issuer_url="http://" + "localhost:8000",
        resource_server_url="http://" + "localhost:8000" + "/mcp",
    ),

)


def _get_current_mcp_user(ctx: Context, session: Session) -> User:
    auth_user = getattr(ctx.request_context.request, "user", None)
    if not auth_user or not getattr(auth_user, "access_token", None):
        raise ValueError("Unauthorized: Missing or invalid Bearer token.")
    user_id = int(auth_user.access_token.client_id)
    user = session.get(User, user_id)
    if not user:
        raise ValueError("Unauthorized: User not found.")
    return user


def _compute_order_status(order: Order) -> str:
    if order.status == "CANCELLED":
        return "CANCELLED"
    created = order.created_at
    if created.tzinfo is None:
        created = created.replace(tzinfo=timezone.utc)
    elapsed = (datetime.now(timezone.utc) - created).total_seconds()
    if elapsed < 15:
        return "PLACED"
    elif elapsed < 30:
        return "ACCEPTED"
    elif elapsed < 50:
        return "PREPARING"
    elif elapsed < 75:
        return "OUT_FOR_DELIVERY"
    return "DELIVERED"
@mcp.tool()
def search_restaurants(
    city: Optional[str] = None,
    cuisine: Optional[str] = None,
    veg_only: Optional[bool] = None,
    max_price_band: Optional[int] = None,
    min_rating: Optional[float] = None,
    max_eta_minutes: Optional[int] = None,
    only_open: bool = True,
    ctx: Context = None,
) -> list[dict]:
    """Search Twiggy restaurants by city, cuisine, rating, price band, open status, and delivery ETA."""
    with Session(engine) as session:
        user = _get_current_mcp_user(ctx, session)
        target_city = city or user.city
        stmt = select(Restaurant).where(Restaurant.city.ilike(f"%{target_city}%"))
        if cuisine:
            stmt = stmt.where(Restaurant.cuisine.ilike(f"%{cuisine}%"))
        if max_price_band:
            stmt = stmt.where(Restaurant.price_band <= max_price_band)
        if min_rating:
            stmt = stmt.where(Restaurant.rating >= min_rating)
        if only_open:
            stmt = stmt.where(Restaurant.is_open == True)

        restaurants = session.exec(stmt).all()
        results = list()
        for r in restaurants:
            dishes = session.exec(select(Dish).where(Dish.restaurant_id == r.id)).all()
            if veg_only or user.diet in ("veg", "jain"):
                dishes = [d for d in dishes if check_diet_allowed(user.diet, d)[0]]
                if not dishes:
                    continue
            avg_prep = int(sum(d.prep_minutes for d in dishes) / len(dishes)) if dishes else 20
            est_eta = calculate_eta_minutes(avg_prep, r.lat, r.lng, user.city, user.lat, user.lng)
            if max_eta_minutes and est_eta > max_eta_minutes:
                continue
            results.append({
                "id": r.id,
                "name": r.name,
                "city": r.city,
                "cuisine": r.cuisine,
                "description": sanitize_catalog_text(r.description),
                "rating": r.rating,
                "is_open": r.is_open,
                "open_hours": r.open_hours,
                "price_band": r.price_band,
                "estimated_eta_minutes": est_eta,
            })
        results.sort(key=lambda x: (-x["rating"], x["estimated_eta_minutes"]))
        return results[:15]
@mcp.tool()
def get_menu(
    restaurant_id: str,
    max_price: Optional[int] = None,
    max_spice_level: Optional[int] = None,
    min_spice_level: Optional[int] = None,
    safe_for_user_profile: bool = True,
    ctx: Context = None,
) -> dict:
    """Get the menu for a specific restaurant_id (e.g. R001), filtering or flagging user diet & allergens."""
    with Session(engine) as session:
        user = _get_current_mcp_user(ctx, session)
        rest = session.get(Restaurant, restaurant_id)
        if not rest:
            return {"error": f"Restaurant '{restaurant_id}' not found."}

        dishes = session.exec(select(Dish).where(Dish.restaurant_id == restaurant_id)).all()
        menu_items = list()
        for d in dishes:
            diet_ok, _ = check_diet_allowed(user.diet, d)
            allergen_ok, _ = check_allergen_safe(user.allergens, d)
            if safe_for_user_profile and (not diet_ok or not allergen_ok):
                continue
            if max_price is not None and d.price > max_price:
                continue
            if max_spice_level is not None and d.spice_level > max_spice_level:
                continue
            if min_spice_level is not None and d.spice_level < min_spice_level:
                continue
            eta = calculate_eta_minutes(d.prep_minutes, rest.lat, rest.lng, user.city, user.lat, user.lng)
            menu_items.append({
                "id": d.id,
                "name": d.name,
                "veg_type": d.veg_type,
                "jain_friendly": d.jain_friendly,
                "spice_level": d.spice_level,
                "allergens": d.allergens,
                "price": d.price,
                "prep_minutes": d.prep_minutes,
                "delivery_eta_minutes": eta,
                "rating": d.rating,
                "safe_for_user": diet_ok and allergen_ok,
            })

        return {
            "restaurant": {
                "id": rest.id,
                "name": rest.name,
                "city": rest.city,
                "cuisine": rest.cuisine,
                "is_open": rest.is_open,
                "description": sanitize_catalog_text(rest.description),
            },
            "dishes": menu_items,
        }


@mcp.tool()
def add_to_cart(dish_id: str, quantity: int = 1, ctx: Context = None) -> dict:
    """Add a dish to the authenticated user's cart. Enforces diet, allergen, and open-restaurant guardrails."""
    if quantity <= 0:
        return {"error": "Quantity must be at least 1."}
    with Session(engine) as session:
        user = _get_current_mcp_user(ctx, session)
        dish = session.get(Dish, dish_id)
        if not dish:
            return {"error": f"Dish '{dish_id}' not found."}
        rest = session.get(Restaurant, dish.restaurant_id)

        open_ok, open_err = check_restaurant_open(rest)
        if not open_ok:
            return {"error": open_err, "blocked_by_guardrail": "CLOSED_RESTAURANT"}

        diet_ok, diet_err = check_diet_allowed(user.diet, dish)
        if not diet_ok:
            return {"error": diet_err, "blocked_by_guardrail": "DIET_VIOLATION"}

        allergen_ok, allergen_err = check_allergen_safe(user.allergens, dish)
        if not allergen_ok:
            return {"error": allergen_err, "blocked_by_guardrail": "ALLERGEN_CONFLICT"}

        existing_items = session.exec(select(CartItem).where(CartItem.user_id == user.id)).all()
        if existing_items and existing_items[0].restaurant_id != dish.restaurant_id:
            for old in existing_items:
                session.delete(old)
            session.commit()
            existing_items = list()

        existing_dish_item = next((i for i in existing_items if i.dish_id == dish_id), None)
        if existing_dish_item:
            existing_dish_item.quantity += quantity
            session.add(existing_dish_item)
        else:
            session.add(CartItem(
                user_id=user.id,
                restaurant_id=dish.restaurant_id,
                dish_id=dish.id,
                quantity=quantity,
            ))
        session.commit()
        return view_cart(ctx)

@mcp.tool()
def view_cart(ctx: Context = None) -> dict:
    """View all items currently in the user's cart along with total price and ETA."""
    with Session(engine) as session:
        user = _get_current_mcp_user(ctx, session)
        rows = session.exec(select(CartItem).where(CartItem.user_id == user.id)).all()
        if not rows:
            return {"items": list(), "total_amount": 0, "restaurant": None}

        rest = session.get(Restaurant, rows[0].restaurant_id)
        items_out = list()
        total = 0
        max_prep = 0
        for row in rows:
            d = session.get(Dish, row.dish_id)
            if not d:
                continue
            line_total = d.price * row.quantity
            total += line_total
            max_prep = max(max_prep, d.prep_minutes)
            items_out.append({
                "dish_id": d.id,
                "name": d.name,
                "quantity": row.quantity,
                "unit_price": d.price,
                "line_total": line_total,
            })

        eta = calculate_eta_minutes(max_prep, rest.lat, rest.lng, user.city, user.lat, user.lng) if rest else 30
        return {
            "restaurant": {"id": rest.id, "name": rest.name, "is_open": rest.is_open} if rest else None,
            "items": items_out,
            "total_amount": total,
            "user_budget": user.budget,
            "within_budget": total <= user.budget,
            "estimated_eta_minutes": eta,
        }
@mcp.tool()
def preview_order(ctx: Context = None) -> dict:
    """Validate the cart and generate a short-lived confirmation_id required by place_order."""
    with Session(engine) as session:
        user = _get_current_mcp_user(ctx, session)
        rows = session.exec(select(CartItem).where(CartItem.user_id == user.id)).all()
        if not rows:
            return {"error": "Cannot preview an empty cart."}

        rest = session.get(Restaurant, rows[0].restaurant_id)
        open_ok, open_err = check_restaurant_open(rest)
        if not open_ok:
            return {"error": open_err, "blocked_by_guardrail": "CLOSED_RESTAURANT"}

        total = 0
        summary_items = list()
        for row in rows:
            d = session.get(Dish, row.dish_id)
            diet_ok, diet_err = check_diet_allowed(user.diet, d)
            if not diet_ok:
                return {"error": diet_err, "blocked_by_guardrail": "DIET_VIOLATION"}
            allergen_ok, allergen_err = check_allergen_safe(user.allergens, d)
            if not allergen_ok:
                return {"error": allergen_err, "blocked_by_guardrail": "ALLERGEN_CONFLICT"}
            total += d.price * row.quantity
            summary_items.append({
                "dish_id": d.id,
                "name": d.name,
                "quantity": row.quantity,
                "line_total": d.price * row.quantity,
            })

        high_value = total > 2000
        conf_id = f"CONF-{uuid.uuid4().hex[:10].upper()}"
        conf = OrderConfirmation(
            id=conf_id,
            user_id=user.id,
            cart_hash=compute_cart_hash(rows),
            total_amount=total,
            requires_high_value_ack=high_value,
            expires_at=datetime.now(timezone.utc) + timedelta(minutes=5),
        )
        session.add(conf)
        session.commit()

        return {
            "confirmation_id": conf_id,
            "restaurant_name": rest.name,
            "items": summary_items,
            "total_amount": total,
            "requires_high_value_confirmation": high_value,
            "warning": "High-value order above ₹2,000. Explicitly ask the user to confirm before calling place_order." if high_value else "Ask user to confirm order before calling place_order.",
        }
@mcp.tool()
def place_order(confirmation_id: str, high_value_confirmed: bool = False, ctx: Context = None) -> dict:
    """Place an order using a valid, unexpired confirmation_id returned by preview_order."""
    with Session(engine) as session:
        user = _get_current_mcp_user(ctx, session)
        conf = session.get(OrderConfirmation, confirmation_id)
        if not conf or conf.user_id != user.id:
            return {"error": "Invalid confirmation_id. Call preview_order first.", "blocked_by_guardrail": "INVALID_CONFIRMATION"}

        expires = conf.expires_at
        if expires.tzinfo is None:
            expires = expires.replace(tzinfo=timezone.utc)
        if datetime.now(timezone.utc) > expires:
            return {"error": "confirmation_id has expired. Call preview_order again.", "blocked_by_guardrail": "EXPIRED_CONFIRMATION"}

        rows = session.exec(select(CartItem).where(CartItem.user_id == user.id)).all()
        if not rows:
            return {"error": "Cart is empty."}

        if compute_cart_hash(rows) != conf.cart_hash:
            return {"error": "Cart changed after preview_order. Call preview_order again.", "blocked_by_guardrail": "CART_MODIFIED"}

        if conf.requires_high_value_ack and not high_value_confirmed:
            return {
                "error": f"Order total is ₹{conf.total_amount} (above ₹2,000). Re-confirm with the user and pass high_value_confirmed=True.",
                "blocked_by_guardrail": "HIGH_VALUE_GUARDRAIL",
            }

        rest = session.get(Restaurant, rows[0].restaurant_id)
        open_ok, open_err = check_restaurant_open(rest)
        if not open_ok:
            return {"error": open_err, "blocked_by_guardrail": "CLOSED_RESTAURANT"}

        order_items = list()
        for row in rows:
            d = session.get(Dish, row.dish_id)
            order_items.append({
                "dish_id": d.id,
                "name": d.name,
                "quantity": row.quantity,
                "unit_price": d.price,
            })
            session.delete(row)

        order_id = f"ORD-{uuid.uuid4().hex[:8].upper()}"
        order = Order(
            id=order_id,
            user_id=user.id,
            restaurant_id=rest.id,
            items=order_items,
            total_amount=conf.total_amount,
            status="PLACED",
        )
        session.delete(conf)
        session.add(order)
        session.commit()

        return {
            "order_id": order.id,
            "status": "PLACED",
            "restaurant_name": rest.name,
            "items": order_items,
            "total_amount": order.total_amount,
        }

@mcp.tool()
def track_order(order_id: str, ctx: Context = None) -> dict:
    """Track the live simulated status of an order."""
    with Session(engine) as session:
        user = _get_current_mcp_user(ctx, session)
        order = session.get(Order, order_id)
        if not order or order.user_id != user.id:
            return {"error": f"Order '{order_id}' not found."}
        live_status = _compute_order_status(order)
        if order.status != live_status:
            order.status = live_status
            session.add(order)
            session.commit()
        return {
            "order_id": order.id,
            "restaurant_id": order.restaurant_id,
            "status": live_status,
            "items": order.items,
            "total_amount": order.total_amount,
        }

@mcp.tool()
def cancel_order(order_id: str, ctx: Context = None) -> dict:
    """Cancel an active order if it has not yet been delivered or dispatched."""
    with Session(engine) as session:
        user = _get_current_mcp_user(ctx, session)
        order = session.get(Order, order_id)
        if not order or order.user_id != user.id:
            return {"error": f"Order '{order_id}' not found."}
        live_status = _compute_order_status(order)
        if live_status in ("OUT_FOR_DELIVERY", "DELIVERED", "CANCELLED"):
            return {"error": f"Cannot cancel order in '{live_status}' state."}
        order.status = "CANCELLED"
        session.add(order)
        session.commit()
        return {"order_id": order.id, "status": "CANCELLED"}

@asynccontextmanager
async def lifespan(app: FastAPI):
    from seed import seed_data
    seed_data()
    async with mcp.session_manager.run():
        yield

app = FastAPI(title="Twiggy Genie API & MCP Server", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.mount("/mcp", mcp.streamable_http_app(stateless_http=True, streamable_http_path="/"))


class EvalTokenRequest(BaseModel):
    diet: str = "nonveg"
    allergens: List[str] = Field(default_factory=list)
    city: str = "Bengaluru"
    budget: int = 500
    address: str = "City Center"

class SignupRequest(BaseModel):
    email: str
    password: str
    diet: str = "nonveg"
    allergens: List[str] = Field(default_factory=list)
    city: str = "Bengaluru"
    budget: int = 500
    address: str = "City Center"

class LoginRequest(BaseModel):
    email: str
    password: str

def _hash_pw(pw: str) -> str:
    return hashlib.sha256(pw.encode("utf-8")).hexdigest()

def get_rest_user(authorization: Optional[str] = Header(None), session: Session = Depends(get_session)) -> User:
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Missing Bearer token")
    token = authorization.split(" ", 1)[1].strip()
    user = session.exec(select(User).where(User.token == token)).first()
    if not user:
        raise HTTPException(status_code=401, detail="Invalid token")
    return user

@app.post("/api/eval/token")
def create_eval_token(payload: EvalTokenRequest, session: Session = Depends(get_session)):
    token = f"twg_{uuid.uuid4().hex}"
    user = User(
        email=f"eval_{uuid.uuid4().hex[:10]}@twiggy.test",
        password_hash=_hash_pw("evalpass"),
        token=token,
        diet=payload.diet.lower(),
        allergens=[a.lower() for a in payload.allergens],
        city=payload.city,
        budget=payload.budget,
        address=payload.address,
    )
    session.add(user)
    session.commit()
    return {"token": token}

@app.post("/api/auth/signup")
def signup(payload: SignupRequest, session: Session = Depends(get_session)):
    existing = session.exec(select(User).where(User.email == payload.email)).first()
    if existing:
        raise HTTPException(status_code=400, detail="Email already registered")
    token = f"twg_{uuid.uuid4().hex}"
    user = User(
        email=payload.email,
        password_hash=_hash_pw(payload.password),
        token=token,
        diet=payload.diet.lower(),
        allergens=[a.lower() for a in payload.allergens],
        city=payload.city,
        budget=payload.budget,
        address=payload.address,
    )
    session.add(user)
    session.commit()
    session.refresh(user)
    return {"token": token, "user": {"id": user.id, "email": user.email, "diet": user.diet, "allergens": user.allergens, "city": user.city, "budget": user.budget}}

@app.post("/api/auth/login")
def login(payload: LoginRequest, session: Session = Depends(get_session)):
    user = session.exec(select(User).where(User.email == payload.email)).first()
    if not user or user.password_hash != _hash_pw(payload.password):
        raise HTTPException(status_code=401, detail="Invalid email or password")
    return {"token": user.token, "user": {"id": user.id, "email": user.email, "diet": user.diet, "allergens": user.allergens, "city": user.city, "budget": user.budget}}

@app.get("/api/me")
def get_profile(user: User = Depends(get_rest_user)):
    return {"id": user.id, "email": user.email, "diet": user.diet, "allergens": user.allergens, "city": user.city, "budget": user.budget, "address": user.address}

@app.get("/api/cart")
def rest_get_cart(user: User = Depends(get_rest_user), session: Session = Depends(get_session)):
    rows = session.exec(select(CartItem).where(CartItem.user_id == user.id)).all()
    items = list()
    total = 0
    for row in rows:
        d = session.get(Dish, row.dish_id)
        if d:
            total += d.price * row.quantity
            items.append({"dish_id": d.id, "name": d.name, "quantity": row.quantity, "unit_price": d.price, "line_total": d.price * row.quantity})
    return {"items": items, "total_amount": total}

@app.get("/api/orders")
def rest_get_orders(user: User = Depends(get_rest_user), session: Session = Depends(get_session)):
    orders = session.exec(select(Order).where(Order.user_id == user.id)).all()
    out = list()
    for o in orders:
        live_status = _compute_order_status(o)
        if o.status != live_status:
            o.status = live_status
            session.add(o)
        out.append({"order_id": o.id, "status": live_status, "items": o.items, "total_amount": o.total_amount})
    session.commit()
    return {"orders": out}

@app.get("/health")
def health():
    return {"status": "ok"}
import json
from fastapi.responses import StreamingResponse
from langchain_core.messages import HumanMessage, AIMessage, ToolMessage
from agent import get_genie_graph

class ChatRequest(BaseModel):
    message: str
    thread_id: Optional[str] = None

@app.post("/api/chat")
async def chat_with_genie(payload: ChatRequest, user: User = Depends(get_rest_user)):
    """Streams Genie's response and every MCP tool call/result as Server-Sent Events (SSE)."""
    thread_id = payload.thread_id or f"user_{user.id}"
    profile = {
        "diet": user.diet,
        "allergens": user.allergens,
        "city": user.city,
        "budget": user.budget,
    }
    graph = get_genie_graph(user.token, profile)
    config = {"configurable": {"thread_id": thread_id}}

    async def event_stream():
        try:
            async for event in graph.astream(
                {"messages": [HumanMessage(content=payload.message)]},
                config=config,
                stream_mode="updates",
            ):
                for node_name, update in event.items():
                    for msg in update.get("messages", []):
                        if isinstance(msg, AIMessage):
                            for tc in getattr(msg, "tool_calls", []):
                                yield f"data: {json.dumps({'type': 'tool_call', 'name': tc['name'], 'args': tc['args']})}\n\n"
                            if msg.content:
                                text = "".join(b["text"] for b in msg.content if isinstance(b, dict) and "text" in b) if isinstance(msg.content, list) else str(msg.content)
                                if text:
                                    yield f"data: {json.dumps({'type': 'message', 'content': text})}\n\n"
                        elif isinstance(msg, ToolMessage):
                            yield f"data: {json.dumps({'type': 'tool_result', 'name': msg.name, 'content': str(msg.content)})}\n\n"
            yield f"data: {json.dumps({'type': 'done', 'thread_id': thread_id})}\n\n"
        except Exception as e:
            yield f"data: {json.dumps({'type': 'error', 'content': str(e)})}\n\n"

    return StreamingResponse(event_stream(), media_type="text/event-stream")
from fastapi.responses import FileResponse

@app.get("/")
def serve_frontend():
    return FileResponse(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "frontend", "index.html"))
