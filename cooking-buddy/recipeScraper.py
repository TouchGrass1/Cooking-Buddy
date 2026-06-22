"""
Recipe scraper — extracts ingredients, method steps, and metadata from recipe pages.

Strategy:
  1. JSON-LD structured data (schema.org/Recipe) — clean, reliable, used by most major sites.
  2. Heuristic HTML parsing — fallback for sites without structured data.
"""

import json
import re
from typing import TypedDict
from urllib.parse import urlparse
import requests
from bs4 import BeautifulSoup, Tag
import sys


# ---------------------------------------------------------------------------
# Data shapes
# ---------------------------------------------------------------------------

class RecipeData(TypedDict):
    url: str
    title: str
    description: str
    prep_time: str
    cook_time: str
    total_time: str
    servings: str
    ingredients: list[str]
    method: list[str]
    notes: list[str]
    source: str          # "json-ld" | "html-heuristic"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def normalize_url(url: str) -> str:
    parsed = urlparse(url)
    full_path = f"{parsed.netloc}{parsed.path}".rstrip("/")
    return full_path.lower()


def get_html(url: str) -> str:
    headers = {"User-Agent": "RecipeScraper/1.0"}
    try:
        response = requests.get(url, headers=headers, timeout=10)
    except Exception as e:
        raise RuntimeError(f"Network error fetching {url}: {e}")

    if response.status_code >= 400:
        raise RuntimeError(f"HTTP {response.status_code} {response.reason}")

    content_type = response.headers.get("content-type", "")
    if "text/html" not in content_type:
        raise RuntimeError(f"Non-HTML response: {content_type}")

    return response.text


# ---------------------------------------------------------------------------
# Tier 1 — JSON-LD extraction
# ---------------------------------------------------------------------------

def _parse_duration(iso: str) -> str:
    """Convert ISO 8601 duration (PT1H30M) to a readable string."""
    if not iso:
        return ""
    match = re.match(r"P(?:(\d+)D)?T?(?:(\d+)H)?(?:(\d+)M)?", iso)
    if not match:
        return iso
    days, hours, minutes = match.groups(default="0")
    parts = []
    if int(days):   parts.append(f"{days}d")
    if int(hours):  parts.append(f"{hours}h")
    if int(minutes): parts.append(f"{minutes}min")
    return " ".join(parts) if parts else iso


def _flatten_instruction(step) -> str:
    """A step can be a plain string or a HowToStep / HowToSection dict."""
    if isinstance(step, str):
        return step.strip()
    if isinstance(step, dict):
        # HowToSection has itemListElement
        if step.get("@type") == "HowToSection":
            sub = step.get("itemListElement", [])
            return "\n".join(_flatten_instruction(s) for s in sub)
        return step.get("text", step.get("name", "")).strip()
    return ""


def extract_from_json_ld(html: str) -> dict | None:
    """
    Find all <script type="application/ld+json"> blocks and look for a
    schema.org Recipe object (may be nested inside a @graph array).
    """
    soup = BeautifulSoup(html, "html.parser")
    scripts = soup.find_all("script", type="application/ld+json")

    recipe = None
    for script in scripts:
        try:
            data = json.loads(script.string or "")
        except (json.JSONDecodeError, TypeError):
            continue

        # Unwrap @graph
        if isinstance(data, dict) and "@graph" in data:
            candidates = data["@graph"]
        elif isinstance(data, list):
            candidates = data
        else:
            candidates = [data]

        for obj in candidates:
            if not isinstance(obj, dict):
                continue
            obj_type = obj.get("@type", "")
            # @type can be a list e.g. ["Recipe", "Thing"]
            types = obj_type if isinstance(obj_type, list) else [obj_type]
            if "Recipe" in types:
                recipe = obj
                break

        if recipe:
            break

    if not recipe:
        return None

    # --- Ingredients ---
    raw_ingredients = recipe.get("recipeIngredient", [])
    ingredients = [i.strip() for i in raw_ingredients if isinstance(i, str) and i.strip()]

    # --- Method ---
    raw_instructions = recipe.get("recipeInstructions", [])
    if isinstance(raw_instructions, str):
        # Some sites dump a plain string
        method = [s.strip() for s in raw_instructions.split("\n") if s.strip()]
    else:
        method = [_flatten_instruction(s) for s in raw_instructions]
        method = [s for s in method if s]

    # --- Servings ---
    yield_val = recipe.get("recipeYield", "")
    if isinstance(yield_val, list):
        yield_val = yield_val[0] if yield_val else ""
    servings = str(yield_val)

    return {
        "title":       recipe.get("name", ""),
        "description": recipe.get("description", ""),
        "prep_time":   _parse_duration(recipe.get("prepTime", "")),
        "cook_time":   _parse_duration(recipe.get("cookTime", "")),
        "total_time":  _parse_duration(recipe.get("totalTime", "")),
        "servings":    servings,
        "ingredients": ingredients,
        "method":      method,
        "notes":       [],          # rarely in JSON-LD; filled by heuristics if needed
        "source":      "json-ld",
    }


# ---------------------------------------------------------------------------
# Tier 2 — Heuristic HTML parsing
# ---------------------------------------------------------------------------

# Patterns that suggest an element is ingredient-related
_INGREDIENT_PATTERNS = re.compile(
    r"ingredient", re.IGNORECASE
)

# Patterns that suggest an element is a method / instruction step
_METHOD_PATTERNS = re.compile(
    r"instruction|method|direction|step|preparation", re.IGNORECASE
)

# Patterns that suggest a notes / tips section
_NOTES_PATTERNS = re.compile(
    r"note|tip|hint|variation", re.IGNORECASE
)


def _class_str(tag: Tag) -> str:
    """Return all class names as a single lowercase string."""
    classes = tag.get("class", [])
    return " ".join(classes).lower()


def _id_str(tag: Tag) -> str:
    return (tag.get("id") or "").lower()


def _tag_matches(tag: Tag, pattern: re.Pattern) -> bool:
    return bool(
        pattern.search(_class_str(tag))
        or pattern.search(_id_str(tag))
    )


def _extract_list_items(container: Tag) -> list[str]:
    items = container.find_all("li")
    return [li.get_text(" ", strip=True) for li in items if li.get_text(strip=True)]


def _extract_paragraphs_or_items(container: Tag) -> list[str]:
    """Prefer <li> elements; fall back to <p> tags."""
    items = container.find_all("li")
    if items:
        return [li.get_text(" ", strip=True) for li in items if li.get_text(strip=True)]
    paras = container.find_all("p")
    return [p.get_text(" ", strip=True) for p in paras if p.get_text(strip=True)]


def _section_heading_matches(section: Tag, pattern: re.Pattern) -> bool:
    """Check whether the nearest heading inside/above the section matches pattern."""
    heading = section.find(re.compile(r"^h[1-6]$"))
    if heading and pattern.search(heading.get_text()):
        return True
    return False


def extract_from_html(html: str) -> dict:
    soup = BeautifulSoup(html, "html.parser")

    # --- Title ---
    h1 = soup.find("h1")
    title = h1.get_text(strip=True) if isinstance(h1, Tag) else ""

    # --- Description: first <p> inside <main> or <article> ---
    main = soup.find("main") or soup.find("article") or soup
    first_p = main.find("p") if isinstance(main, Tag) else None
    description = first_p.get_text(strip=True) if isinstance(first_p, Tag) else ""

    # --- Ingredients ---
    ingredients: list[str] = []

    # 1. Direct search for containers whose class/id contains "ingredient"
    for tag in soup.find_all(True):
        if not isinstance(tag, Tag):
            continue
        if _tag_matches(tag, _INGREDIENT_PATTERNS):
            if tag.name in ("ul", "ol"):
                ingredients = _extract_list_items(tag)
                if ingredients:
                    break
            elif tag.name in ("div", "section", "aside"):
                items = _extract_list_items(tag)
                if items:
                    ingredients = items
                    break

    # 2. Fallback: look for a heading that says "Ingredients" then grab the next list
    if not ingredients:
        for heading in soup.find_all(re.compile(r"^h[1-6]$")):
            if _INGREDIENT_PATTERNS.search(heading.get_text()):
                sibling = heading.find_next_sibling()
                while sibling:
                    if isinstance(sibling, Tag) and sibling.name in ("ul", "ol"):
                        ingredients = _extract_list_items(sibling)
                        break
                    sibling = sibling.find_next_sibling()
                if ingredients:
                    break

    # --- Method ---
    method: list[str] = []

    for tag in soup.find_all(True):
        if not isinstance(tag, Tag):
            continue
        if _tag_matches(tag, _METHOD_PATTERNS):
            if tag.name in ("ul", "ol"):
                method = _extract_paragraphs_or_items(tag)
                if method:
                    break
            elif tag.name in ("div", "section"):
                items = _extract_paragraphs_or_items(tag)
                if items:
                    method = items
                    break

    if not method:
        for heading in soup.find_all(re.compile(r"^h[1-6]$")):
            if _METHOD_PATTERNS.search(heading.get_text()):
                sibling = heading.find_next_sibling()
                while sibling:
                    if isinstance(sibling, Tag) and sibling.name in ("ul", "ol"):
                        method = _extract_list_items(sibling)
                        break
                    sibling = sibling.find_next_sibling()
                if method:
                    break

    # --- Notes ---
    notes: list[str] = []
    for heading in soup.find_all(re.compile(r"^h[1-6]$")):
        if _NOTES_PATTERNS.search(heading.get_text()):
            sibling = heading.find_next_sibling()
            while sibling:
                if isinstance(sibling, Tag) and sibling.name in ("ul", "ol", "p"):
                    if sibling.name == "p":
                        notes.append(sibling.get_text(" ", strip=True))
                    else:
                        notes = _extract_list_items(sibling)
                    break
                sibling = sibling.find_next_sibling()
            if notes:
                break

    return {
        "title":       title,
        "description": description,
        "prep_time":   "",
        "cook_time":   "",
        "total_time":  "",
        "servings":    "",
        "ingredients": ingredients,
        "method":      method,
        "notes":       notes,
        "source":      "html-heuristic",
    }


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def extract_recipe(html: str, page_url: str) -> RecipeData:
    """
    Try JSON-LD first; fall back to HTML heuristics.
    Always includes the page URL in the result.
    """
    data = extract_from_json_ld(html) or extract_from_html(html)
    return RecipeData(url=page_url, **data)


def scrape_recipe(url: str) -> RecipeData | None:
    try:
        html = get_html(url)
    except RuntimeError as e:
        print(f"[error] {e}")
        return None
    return extract_recipe(html, url)


# ---------------------------------------------------------------------------
# CLI demo
# ---------------------------------------------------------------------------

def _pretty_print(recipe: RecipeData) -> None:
    print(f"\n{'='*60}")
    print(f"  {recipe['title']}")
    print(f"  Source: {recipe['url']}  [{recipe['source']}]")
    print(f"{'='*60}")

    if recipe["description"]:
        print(f"\nDescription:\n  {recipe['description'][:200]}...")

    meta_fields = [
        ("Prep",     recipe["prep_time"]),
        ("Cook",     recipe["cook_time"]),
        ("Total",    recipe["total_time"]),
        ("Servings", recipe["servings"]),
    ]
    meta = "  |  ".join(f"{k}: {v}" for k, v in meta_fields if v)
    if meta:
        print(f"\n{meta}")

    print(f"\nIngredients ({len(recipe['ingredients'])}):")
    for ing in recipe["ingredients"]:
        print(f"  • {ing}")

    print(f"\nMethod ({len(recipe['method'])} steps):")
    for i, step in enumerate(recipe["method"], 1):
        print(f"  {i}. {step}")

    if recipe["notes"]:
        print(f"\nNotes:")
        for note in recipe["notes"]:
            print(f"  ★ {note}")


if __name__ == "__main__":
    test_urls = [
        "https://hebbarskitchen.com/eggless-vegan-banana-bread-recipe/",
    ]

    urls = sys.argv[1:] or test_urls

    for url in urls:
        print(f"\nScraping: {url}")
        recipe = scrape_recipe(url)
        if recipe:
            _pretty_print(recipe)
        else:
            print("  Failed to extract recipe data.")