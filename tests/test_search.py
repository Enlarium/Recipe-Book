import pytest

from recipes.storage import repository as repo
from recipes.storage.repository import RecipeSpec


@pytest.fixture
def tagged(session):
    category = repo.get_tag_category(session, "Recipe category")
    season = repo.get_tag_category(session, "Season")
    soup = repo.create_tag(session, "Soup", category.id)
    stew = repo.create_tag(session, "Stew", category.id, parent_id=soup.id)
    winter = repo.create_tag(session, "Winter", season.id)
    tags = dict(soup=soup, stew=stew, winter=winter)

    def make(name, *tag_names, **kw):
        return repo.create_recipe(
            session, RecipeSpec(name=name, tag_ids=[tags[t].id for t in tag_names], **kw)
        )

    recipes = dict(
        tomato=make("Tomato Soup", "soup"),
        beef=make("Beef Stew", "stew", "winter"),
        chili=make("Winter Chili", "winter"),
        pct=make("100% Rye Bread"),
        under=make("Rye_Bread"),
    )
    return tags, recipes


def names(rs):
    return [r.name for r in rs]


def test_no_filters_lists_all_sorted(session, tagged):
    assert names(repo.search_recipes(session)) == [
        "100% Rye Bread", "Beef Stew", "Rye_Bread", "Tomato Soup", "Winter Chili"
    ]


def test_name_substring_is_case_insensitive(session, tagged):
    assert names(repo.search_recipes(session, query="  sTeW ")) == ["Beef Stew"]
    assert names(repo.search_recipes(session, query="")) == names(repo.search_recipes(session))


def test_words_match_in_any_order_and_with_typos(session):
    for name in ("Thai Shrimp Bisque", "Beef Stew", "Steamed Buns", "Chicken Noodle Soup", "Shortbread"):
        repo.create_recipe(session, RecipeSpec(name=name))

    def find(q):
        return sorted(names(repo.search_recipes(session, query=q)))

    assert find("thai bique") == ["Thai Shrimp Bisque"]  # a letter missing
    assert find("bisque thai") == ["Thai Shrimp Bisque"]  # any order
    assert find("shrmp bisq") == ["Thai Shrimp Bisque"]  # typo + partial word
    assert find("chiken nodle") == ["Chicken Noodle Soup"]  # missing letters
    assert find("noodel") == []  # a swap is two edits, too many under eight letters
    assert find("shortbraed") == ["Shortbread"]  # ...but allowed from eight on
    assert find("bread") == ["Shortbread"]  # substrings still match inside words
    assert find("stew") == ["Beef Stew"]  # no fuzzy hit on "Steamed"
    assert find("thai stew") == []  # every word must match
    assert find("sop") == []  # words under four letters must match exactly
    assert repo.count_recipes(session, query="thai bique") == 1


def test_accents_are_ignored(session):
    for name in ("Gulyás Leves", "Túrós Csusza", "Crème Brûlée", "Rakott Krumpli"):
        repo.create_recipe(session, RecipeSpec(name=name))

    def find(q):
        return sorted(names(repo.search_recipes(session, query=q)))

    assert find("gulyas") == ["Gulyás Leves"]  # plain query, accented name
    assert find("GULYÁS") == ["Gulyás Leves"]  # accented, upper-case query
    assert find("turo") == ["Túrós Csusza"]  # partial word
    assert find("creme brulee") == ["Crème Brûlée"]
    assert find("crème brulé") == ["Crème Brûlée"]  # mixed accents + a missing letter
    assert find("krúmpli") == ["Rakott Krumpli"]  # accent only in the query
    assert find("tú") == ["Túrós Csusza"]  # short words match exactly, accents aside


def test_like_wildcards_are_literal(session, tagged):
    assert names(repo.search_recipes(session, query="%")) == ["100% Rye Bread"]
    assert names(repo.search_recipes(session, query="_")) == ["Rye_Bread"]
    assert names(repo.search_recipes(session, query="\\")) == []


def test_parent_tag_matches_children(session, tagged):
    tags, _ = tagged
    assert names(repo.search_recipes(session, tag_ids=[tags["soup"].id])) == [
        "Beef Stew", "Tomato Soup"
    ]
    assert names(repo.search_recipes(session, tag_ids=[tags["stew"].id])) == ["Beef Stew"]


def test_all_tags_required(session, tagged):
    tags, _ = tagged
    ids = [tags["soup"].id, tags["winter"].id]
    assert names(repo.search_recipes(session, tag_ids=ids)) == ["Beef Stew"]


def test_query_and_tags_combined(session, tagged):
    tags, _ = tagged
    assert names(repo.search_recipes(session, query="winter", tag_ids=[tags["winter"].id])) == [
        "Winter Chili"
    ]
    assert repo.search_recipes(session, query="tomato", tag_ids=[tags["winter"].id]) == []


def test_archived_excluded(session, tagged):
    _, recipes = tagged
    repo.archive_recipe(session, recipes["beef"].id)
    assert "Beef Stew" not in names(repo.search_recipes(session))
    assert "Beef Stew" in names(repo.search_recipes(session, include_archived=True))


def test_limit_and_offset(session, tagged):
    assert names(repo.search_recipes(session, limit=2, offset=1)) == ["Beef Stew", "Rye_Bread"]


def test_list_tags(session, tagged):
    tags, _ = tagged
    repo.archive_tag(session, tags["winter"].id)
    assert [(t.category.name, t.name) for t in repo.list_tags(session)] == [
        ("Recipe category", "Soup"), ("Recipe category", "Stew")
    ]


# --- Grouped tags, ingredients, time, random order ---------------------------

from recipes.storage.repository import ConfigurationSpec, OptionSpec, PositionSpec, SearchCriteria  # noqa: E402


@pytest.fixture
def pantry(session):
    """Recipes with ingredients: meat (parent of beef, chicken), beans, rice."""
    meat = repo.create_ingredient(session, "Meat")
    beef = repo.create_ingredient(session, "Beef", parent_id=meat.id)
    chicken = repo.create_ingredient(session, "Chicken", parent_id=meat.id)
    beans = repo.create_ingredient(session, "Beans")
    rice = repo.create_ingredient(session, "Rice")
    tofu = repo.create_ingredient(session, "Tofu")
    ing = dict(meat=meat, beef=beef, chicken=chicken, beans=beans, rice=rice, tofu=tofu)

    def make(name, *lines, alt=None, **kw):
        """Each line is an ingredient name, or a (default, substitution) pair.
        ``alt`` adds a second configuration with those ingredients."""
        def positions(items):
            out = []
            for item in items:
                default, *subs = item if isinstance(item, tuple) else (item,)
                out.append(PositionSpec([OptionSpec(ing[default].id)] + [OptionSpec(ing[s].id) for s in subs]))
            return out

        configs = [ConfigurationSpec("Main", positions=positions(lines))]
        if alt:
            configs.append(ConfigurationSpec("Alt", positions=positions(alt)))
        return repo.create_recipe(session, RecipeSpec(name=name, configurations=configs, **kw))

    make("Chili", "beef", "beans", cooking_time_seconds=3 * 3600)
    make("Chicken and Rice", "chicken", "rice", preparation_time_seconds=600, cooking_time_seconds=1200)
    make("Rice and Beans", "rice", "beans", preparation_time_seconds=1800, resting_time_seconds=600)
    make("Stir Fry", ("chicken", "tofu"), "rice")
    make("Plain Rice", "rice", alt=["rice", "beef"])
    return ing


def search(session, **kw):
    return sorted(r.name for r in repo.search_recipes(session, SearchCriteria(**kw)))


def test_tags_or_within_category_and_across(session, tagged):
    tags, _ = tagged
    category = repo.get_tag_category(session, "Recipe category")
    bread = repo.create_tag(session, "Bread", category.id)
    repo.tag_recipe(session, tagged[1]["pct"].id, bread.id)
    assert search(session, tag_ids=[tags["stew"].id, bread.id]) == ["100% Rye Bread", "Beef Stew"]
    assert search(session, tag_ids=[tags["soup"].id, bread.id, tags["winter"].id]) == ["Beef Stew"]


def test_unknown_tag_matches_nothing(session, tagged):
    import uuid

    assert search(session, tag_ids=[uuid.uuid4()]) == []


def test_required_ingredients_include_children_and_substitutions(session, pantry):
    assert search(session, required_ingredients=[pantry["beef"].id]) == ["Chili", "Plain Rice"]
    assert search(session, required_ingredients=[pantry["meat"].id]) == [
        "Chicken and Rice", "Chili", "Plain Rice", "Stir Fry"
    ]
    assert search(session, required_ingredients=[pantry["tofu"].id]) == ["Stir Fry"]
    assert search(session, required_ingredients=[pantry["rice"].id, pantry["beans"].id]) == ["Rice and Beans"]


def test_rejected_ingredients_only_defaults(session, pantry):
    # Stir Fry uses chicken by default (rejected); tofu is only a substitution (kept).
    assert search(session, rejected_ingredients=[pantry["chicken"].id]) == ["Chili", "Plain Rice", "Rice and Beans"]
    assert search(session, rejected_ingredients=[pantry["tofu"].id]) == [
        "Chicken and Rice", "Chili", "Plain Rice", "Rice and Beans", "Stir Fry"
    ]
    # Beef in Plain Rice's other configuration still counts.
    assert search(session, rejected_ingredients=[pantry["meat"].id]) == ["Rice and Beans"]


def test_optional_ingredients_min_count(session, pantry):
    optional = [pantry["beans"].id, pantry["rice"].id, pantry["chicken"].id]
    assert search(session, optional_ingredients=optional, min_optional=2) == [
        "Chicken and Rice", "Rice and Beans", "Stir Fry"
    ]
    assert search(session, optional_ingredients=optional, min_optional=3) == []
    assert search(session, optional_ingredients=optional) == [
        "Chicken and Rice", "Chili", "Plain Rice", "Rice and Beans", "Stir Fry"
    ]
    assert len(search(session, optional_ingredients=optional, min_optional=0)) == 5


def test_max_total_minutes(session, pantry):
    assert search(session, max_total_minutes=30) == ["Chicken and Rice"]
    assert search(session, max_total_minutes=40) == ["Chicken and Rice", "Rice and Beans"]
    assert search(session, max_total_minutes=0) == []


def test_time_ranges_or_together(session, pantry):
    # Totals: Chicken and Rice 30, Rice and Beans 40, Chili 180 minutes; the rest have none.
    assert search(session, time_ranges=[(None, 30)]) == ["Chicken and Rice"]
    assert search(session, time_ranges=[(30, 60)]) == ["Rice and Beans"]  # low bound is exclusive
    assert search(session, time_ranges=[(None, 30), (120, 240)]) == ["Chicken and Rice", "Chili"]
    assert search(session, time_ranges=[(30, None)]) == ["Chili", "Rice and Beans"]
    assert search(session, time_ranges=[(None, None)]) == ["Chicken and Rice", "Chili", "Rice and Beans"]
    assert search(session, time_ranges=[(60, 120)]) == []


def test_unit_filter_any_of(session, pantry):
    g, cup = repo.get_unit(session, "g"), repo.get_unit(session, "cup")
    lb = repo.get_unit(session, "lb")
    for name, unit in (("Flour Cake", g), ("Milk Cake", cup)):
        repo.create_recipe(
            session,
            RecipeSpec(name=name, configurations=[
                ConfigurationSpec("Main", positions=[PositionSpec([OptionSpec(pantry["rice"].id, 1, unit.id)])])
            ]),
        )
    assert search(session, unit_ids=[g.id]) == ["Flour Cake"]
    assert search(session, unit_ids=[g.id, cup.id]) == ["Flour Cake", "Milk Cake"]
    assert search(session, unit_ids=[lb.id]) == []


def test_count_matches_search(session, pantry):
    c = SearchCriteria(required_ingredients=[pantry["rice"].id])
    assert repo.count_recipes(session, c) == 4
    assert repo.count_recipes(session) == 5


def test_seeded_order_is_stable_and_pages_cleanly(session, pantry):
    everything = [r.name for r in repo.search_recipes(session, seed="one", limit=None)]
    assert sorted(everything) == search(session)
    assert [r.name for r in repo.search_recipes(session, seed="one", limit=None)] == everything
    pages = [r.name for off in range(0, 5, 2) for r in repo.search_recipes(session, seed="one", limit=2, offset=off)]
    assert pages == everything
    orders = {tuple(r.name for r in repo.search_recipes(session, seed=str(s), limit=None)) for s in range(10)}
    assert len(orders) > 1


def test_sort_by_name_both_ways_and_paged(session, tagged):
    ascending = ["100% Rye Bread", "Beef Stew", "Rye_Bread", "Tomato Soup", "Winter Chili"]
    assert names(repo.search_recipes(session, sort="name", seed="ignored")) == ascending
    assert names(repo.search_recipes(session, sort="name", descending=True)) == ascending[::-1]
    pages = [n for off in range(0, 6, 2)
             for n in names(repo.search_recipes(session, sort="name", descending=True, limit=2, offset=off))]
    assert pages == ascending[::-1]


def test_sort_by_category(session, tagged):
    tags, recipes = tagged
    # In two categories: the alphabetically first one (Soup, not Stew) counts. Seasons don't.
    repo.tag_recipe(session, recipes["under"].id, tags["stew"].id)
    repo.tag_recipe(session, recipes["under"].id, tags["soup"].id)
    uncategorised = ["100% Rye Bread", "Winter Chili"]
    ascending = ["Rye_Bread", "Tomato Soup", "Beef Stew", *uncategorised]
    descending = ["Beef Stew", "Rye_Bread", "Tomato Soup", *uncategorised]
    assert names(repo.search_recipes(session, sort="category")) == ascending
    assert names(repo.search_recipes(session, sort="category", descending=True)) == descending
    for desc, expected in ((False, ascending), (True, descending)):
        pages = [n for off in range(0, 6, 2)
                 for n in names(repo.search_recipes(session, sort="category", descending=desc, limit=2, offset=off))]
        assert pages == expected


def test_unknown_sort_is_refused(session):
    with pytest.raises(ValueError):
        repo.search_recipes(session, sort="rating")
