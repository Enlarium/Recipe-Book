"""Insert a handful of sample recipes for trying out the test interface.

Dev only. Safe to run repeatedly: ingredients, tags and recipes that already
exist (by name) are reused or skipped.

    uv run python scripts/seed_sample.py [--config recipes.toml]
"""

from sqlalchemy import func, select

from recipes.storage import make_session_factory, repository as repo
from recipes.storage.models import Tag
from recipes.storage.repository import ConfigurationSpec, OptionSpec, PositionSpec, RecipeSpec

# name -> parent name
INGREDIENTS = {
    "Meat": None,
    "Beef": "Meat",
    "Ground beef": "Beef",
    "Beef chuck": "Beef",
    "Chicken": "Meat",
    "Chicken thigh": "Chicken",
    "Chicken breast": "Chicken",
    "Turkey": "Meat",
    "Pork": "Meat",
    "Bacon": "Pork",
    "Italian sausage": "Pork",
    "Onion": None,
    "Garlic": None,
    "Kidney beans": None,
    "Crushed tomatoes": None,
    "Chili powder": None,
    "Cumin": None,
    "Paprika": None,
    "Kale": None,
    "Spinach": None,
    "Potato": None,
    "Chicken broth": None,
    "Heavy cream": None,
    "Basmati rice": None,
    "Yogurt": None,
    "Garam masala": None,
    "Kosher salt": None,
    "Horseradish": None,
    "Carrot": None,
    "Elbow macaroni": None,
    "Cheddar cheese": None,
    "Milk": None,
    "Butter": None,
    "Mayonnaise": None,
    "Dried cranberries": None,
    "Celery": None,
}

# category -> [(tag, parent tag)]
TAGS = {
    "Season": [("Winter", None), ("Fall", None), ("Summer", None), ("Thanksgiving", "Fall")],
    "Equipment": [("Crockpot", None), ("Dutch oven", None), ("Roasting pan", None)],
    "Recipe category": [
        ("Soup", None),
        ("Stew", "Soup"),
        ("Chili", "Soup"),
        ("Main dish", None),
        ("Side dish", None),
        ("Salad", None),
        ("Spice blend", None),
    ],
    "Preparation time": [("Under 30 minutes", None), ("Over 1 hour", None)],
    "Ingredient": [("Beef", None), ("Chicken", None), ("Pork", None), ("Turkey", None)],
}


def opt(ing, name, qty=None, unit=None, prep=None, **kw):
    return OptionSpec(ing[name].id, qty, unit.id if unit else None, prep, **kw)


def line(*options, notes=None):
    return PositionSpec(list(options), notes=notes)


def main() -> None:
    with make_session_factory()() as session:
        u = {a: repo.get_unit(session, a) for a in ["cup", "tbsp", "tsp", "lb", "oz", "can", "clove", "pc"]}

        ing = {}
        for name, parent in INGREDIENTS.items():
            ing[name] = repo.resolve_ingredient(session, name) or repo.create_ingredient(
                session, name, parent_id=ing[parent].id if parent else None
            )

        tags = {}
        for category_name, entries in TAGS.items():
            category = repo.get_tag_category(session, category_name)
            for name, parent in entries:
                existing = session.scalars(
                    select(Tag).where(Tag.category_id == category.id, func.lower(Tag.name) == name.lower())
                ).first()
                tags[category_name, name] = existing or repo.create_tag(
                    session, name, category.id,
                    parent_id=tags[category_name, parent].id if parent else None,
                )

        def t(*keys):
            return [tags[k].id for k in keys]

        recipes = [
            RecipeSpec(
                name="Chili",
                description="Weeknight beef and bean chili",
                preparation_time_seconds=20 * 60,
                cooking_time_seconds=6 * 3600,
                rating=5,
                configurations=[
                    ConfigurationSpec("6 servings", servings=6, positions=[
                        line(opt(ing, "Ground beef", 2, u["lb"]), opt(ing, "Turkey", 2, u["lb"], "ground")),
                        line(opt(ing, "Onion", 1, u["pc"], "diced")),
                        line(opt(ing, "Garlic", 3, u["clove"], "minced")),
                        line(opt(ing, "Kidney beans", 2, u["can"], "drained")),
                        line(opt(ing, "Crushed tomatoes", 1, u["can"])),
                        line(opt(ing, "Chili powder", 3, u["tbsp"])),
                        line(opt(ing, "Cumin", 2, u["tsp"])),
                    ]),
                    ConfigurationSpec("12 servings", servings=12, positions=[
                        line(opt(ing, "Ground beef", 4, u["lb"])),
                        line(opt(ing, "Onion", 2, u["pc"], "diced")),
                        line(opt(ing, "Garlic", 5, u["clove"], "minced")),
                        line(opt(ing, "Kidney beans", 4, u["can"], "drained")),
                        line(opt(ing, "Crushed tomatoes", 2, u["can"])),
                        line(opt(ing, "Chili powder", 5, u["tbsp"]), notes="Not doubled; taste first"),
                        line(opt(ing, "Cumin", 1, u["tbsp"])),
                    ]),
                ],
                instructions=[
                    "Brown the beef with the onion and garlic.",
                    "Move to the crockpot with everything else.",
                    "Cook on low for 6 hours.",
                ],
                tag_ids=t(("Season", "Winter"), ("Equipment", "Crockpot"), ("Recipe category", "Chili"),
                          ("Recipe category", "Main dish"), ("Ingredient", "Beef")),
            ),
            RecipeSpec(
                name="Tuscan Soup",
                description="Sausage, potato and kale in a creamy broth",
                preparation_time_seconds=15 * 60,
                cooking_time_seconds=40 * 60,
                rating=4,
                configurations=[ConfigurationSpec("8 servings", servings=8, positions=[
                    line(opt(ing, "Italian sausage", 1, u["lb"])),
                    line(opt(ing, "Potato", 4, u["pc"], "sliced")),
                    line(opt(ing, "Kale", 4, u["cup"], "chopped"), opt(ing, "Spinach", 4, u["cup"])),
                    line(opt(ing, "Chicken broth", 6, u["cup"])),
                    line(opt(ing, "Heavy cream", 1, u["cup"])),
                    line(opt(ing, "Garlic", 2, u["clove"], "minced")),
                ])],
                instructions=["Brown the sausage.", "Simmer potatoes in broth until tender.",
                              "Stir in kale and cream; heat through."],
                tag_ids=t(("Season", "Fall"), ("Season", "Winter"), ("Equipment", "Dutch oven"),
                          ("Recipe category", "Soup"), ("Ingredient", "Pork")),
            ),
            RecipeSpec(
                name="Chicken Biryani",
                description="Layered spiced rice and chicken",
                preparation_time_seconds=45 * 60,
                cooking_time_seconds=60 * 60,
                resting_time_seconds=2 * 3600,
                rating=5,
                configurations=[ConfigurationSpec("4 servings", servings=4, positions=[
                    line(opt(ing, "Chicken thigh", 2, u["lb"]), opt(ing, "Chicken breast", 2, u["lb"])),
                    line(opt(ing, "Yogurt", 1, u["cup"]), notes="For the marinade"),
                    line(opt(ing, "Garam masala", 2, u["tbsp"])),
                    line(opt(ing, "Basmati rice", 2, u["cup"], "soaked 30 minutes")),
                    line(opt(ing, "Onion", 2, u["pc"], "thinly sliced and fried")),
                ])],
                instructions=["Marinate the chicken for 2 hours.", "Parboil the rice.",
                              "Layer chicken and rice in a Dutch oven and cook covered on low heat."],
                tag_ids=t(("Equipment", "Dutch oven"), ("Recipe category", "Main dish"),
                          ("Preparation time", "Over 1 hour"), ("Ingredient", "Chicken")),
            ),
            RecipeSpec(
                name="Dry-Brined Turkey",
                description="Salted a day ahead for crisp skin",
                preparation_time_seconds=20 * 60,
                cooking_time_seconds=3 * 3600,
                resting_time_seconds=24 * 3600,
                rating=4,
                configurations=[ConfigurationSpec("12-14 lb bird", servings=12, positions=[
                    line(opt(ing, "Turkey", 13, u["lb"], "whole")),
                    line(opt(ing, "Kosher salt", 3, u["tbsp"])),
                    line(opt(ing, "Butter", 4, u["tbsp"], "melted")),
                ])],
                instructions=["Rub with salt and refrigerate uncovered for 24 hours.",
                              "Brush with butter and roast at 325°F until 165°F in the thigh.",
                              "Rest 30 minutes before carving."],
                tag_ids=t(("Season", "Thanksgiving"), ("Equipment", "Roasting pan"),
                          ("Recipe category", "Main dish"), ("Ingredient", "Turkey")),
            ),
            RecipeSpec(
                name="Beef and Horseradish Stew",
                description="Slow-braised chuck with a horseradish kick",
                preparation_time_seconds=30 * 60,
                cooking_time_seconds=3 * 3600,
                rating=3,
                configurations=[ConfigurationSpec("6 servings", servings=6, positions=[
                    line(opt(ing, "Beef chuck", 3, u["lb"], "cubed")),
                    line(opt(ing, "Carrot", 4, u["pc"], "chunked")),
                    line(opt(ing, "Onion", 2, u["pc"], "chopped")),
                    line(opt(ing, "Horseradish", 3, u["tbsp"], "prepared")),
                ])],
                instructions=["Brown the beef in batches.", "Add vegetables and liquid; braise for 3 hours.",
                              "Stir in horseradish before serving."],
                tag_ids=t(("Season", "Winter"), ("Equipment", "Dutch oven"), ("Recipe category", "Stew"),
                          ("Ingredient", "Beef")),
            ),
            RecipeSpec(
                name="Bacon and Spinach Mac and Cheese",
                description="Stovetop mac with bacon and wilted spinach",
                preparation_time_seconds=10 * 60,
                cooking_time_seconds=20 * 60,
                rating=4,
                configurations=[ConfigurationSpec("4 servings", servings=4, positions=[
                    line(opt(ing, "Elbow macaroni", 8, u["oz"])),
                    line(opt(ing, "Bacon", 6, u["pc"], "cooked and crumbled")),
                    line(opt(ing, "Spinach", 2, u["cup"])),
                    line(opt(ing, "Cheddar cheese", 2, u["cup"], "shredded")),
                    line(opt(ing, "Milk", 1, u["cup"])),
                ])],
                instructions=["Boil the pasta.", "Melt cheese into the milk.", "Fold in pasta, bacon and spinach."],
                tag_ids=t(("Recipe category", "Side dish"), ("Preparation time", "Under 30 minutes"),
                          ("Ingredient", "Pork")),
            ),
            RecipeSpec(
                name="Chicken Salad with Dried Fruit",
                rating=4,
                preparation_time_seconds=15 * 60,
                configurations=[ConfigurationSpec("4 servings", servings=4, positions=[
                    line(opt(ing, "Chicken breast", 1, u["lb"], "cooked and diced")),
                    line(opt(ing, "Mayonnaise", 0.5, u["cup"]), opt(ing, "Yogurt", 0.5, u["cup"])),
                    line(opt(ing, "Dried cranberries", 0.5, u["cup"])),
                    line(opt(ing, "Celery", 2, u["pc"], "diced")),
                ])],
                instructions=["Mix everything and chill."],
                tag_ids=t(("Season", "Summer"), ("Recipe category", "Salad"),
                          ("Preparation time", "Under 30 minutes"), ("Ingredient", "Chicken")),
            ),
            RecipeSpec(
                name="Fajita Seasoning",
                description="Homemade spice mix (100% chili-powder based)",
                preparation_time_seconds=5 * 60,
                configurations=[ConfigurationSpec("About 1/4 cup", positions=[
                    line(opt(ing, "Chili powder", 1, u["tbsp"])),
                    line(opt(ing, "Paprika", 1, u["tsp"])),
                    line(opt(ing, "Cumin", 1, u["tsp"])),
                ])],
                instructions=["Combine and store airtight."],
                tag_ids=t(("Recipe category", "Spice blend"), ("Preparation time", "Under 30 minutes")),
            ),
        ]

        added = 0
        for spec in recipes:
            if repo.find_recipes_by_name(session, spec.name):
                continue
            repo.create_recipe(session, spec)
            added += 1
        session.commit()
        print(f"Added {added} recipe(s); {len(recipes) - added} already present.")


if __name__ == "__main__":
    import argparse

    from recipes import config

    ap = argparse.ArgumentParser(description="Insert sample recipes (dev only).")
    ap.add_argument("--config", "-c", metavar="PATH", help="config file (default: ./recipes.toml, ...)")
    config.configure(config.load(ap.parse_args().config))
    main()
