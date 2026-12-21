import json
from sqlmodel import Session, select
from database import engine, init_db
from models import Restaurant, Dish

def seed_data():
    init_db()
    with Session(engine) as session:
        if session.exec(select(Restaurant)).first():
            print("Database already seeded.")
            return

        with open("data/twiggy_genie_v1/restaurants.json", "r", encoding="utf-8") as f:
            restaurants = json.load(f)
        for r in restaurants:
            session.add(Restaurant(**r))

        with open("data/twiggy_genie_v1/dishes.json", "r", encoding="utf-8") as f:
            dishes = json.load(f)
        for d in dishes:
            session.add(Dish(**d))

        session.commit()
        print(f"Seeded {len(restaurants)} restaurants and {len(dishes)} dishes into twiggy.db!")

if __name__ == "__main__":
    seed_data()
