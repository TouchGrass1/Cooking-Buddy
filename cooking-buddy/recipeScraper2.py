"""
Recipe scraper — extracts recipe data from a URL and saves it as a
markdown file with YAML frontmatter, compatible with Obsidian / static-site
generators.
"""

import json
import re
import sys
from typing import TypedDict
from urllib.parse import urlparse

import requests
from bs4 import BeautifulSoup, Tag
from mdutils.mdutils import MdUtils


# ---------------------------------------------------------------------------
# Data shape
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
    photos: list[str]
    tags: list[str]
    course: str
    cuisine: str
    source: str


# ---------------------------------------------------------------------------
# HTTP helpers
# ---------------------------------------------------------------------------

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
    """Convert ISO 8601 duration (PT1H30M) to a plain string like '1h 30min'."""
    if not iso:
        return ""
    match = re.match(r"P(?:(\d+)D)?T?(?:(\d+)H)?(?:(\d+)M)?", iso)
    if not match:
        return iso
    days, hours, minutes = match.groups(default="0")
    parts = []
    if int(days):    parts.append(f"{days}d")
    if int(hours):   parts.append(f"{hours}h")
    if int(minutes): parts.append(f"{minutes}min")
    return " ".join(parts) if parts else iso


def _flatten_instruction(step) -> str:
    if isinstance(step, str):
        return step.strip()
    if isinstance(step, dict):
        if step.get("@type") == "HowToSection":
            return "\n".join(
                _flatten_instruction(s) for s in step.get("itemListElement", [])
            )
        return step.get("text", step.get("name", "")).strip()
    return ""


def extract_from_json_ld(html: str) -> dict | None:
    soup = BeautifulSoup(html, "html.parser")
    scripts = soup.find_all("script", type="application/ld+json")

    recipe = None
    for script in scripts:
        try:
            data = json.loads(script.string or "")
        except (json.JSONDecodeError, TypeError):
            continue

        if isinstance(data, dict) and "@graph" in data:
            candidates = data["@graph"]
        elif isinstance(data, list):
            candidates = data
        else:
            candidates = [data]

        for obj in candidates:
            if not isinstance(obj, dict):
                continue
            types = obj.get("@type", "")
            if isinstance(types, str):
                types = [types]
            if "Recipe" in types:
                recipe = obj
                break
        if recipe:
            break

    if not recipe:
        return None

    ingredients = [
        i.strip()
        for i in recipe.get("recipeIngredient", [])
        if isinstance(i, str) and i.strip()
    ]

    raw = recipe.get("recipeInstructions", [])
    if isinstance(raw, str):
        method = [s.strip() for s in raw.split("\n") if s.strip()]
    else:
        method = [_flatten_instruction(s) for s in raw]
        method = [s for s in method if s]

    yield_val = recipe.get("recipeYield", "")
    if isinstance(yield_val, list):
        yield_val = yield_val[0] if yield_val else ""

    raw_image = recipe.get("image", [])
    if isinstance(raw_image, str):
        photos = [raw_image]
    elif isinstance(raw_image, dict):
        photos = [raw_image.get("url", "")]
    elif isinstance(raw_image, list):
        photos = []
        for img in raw_image:
            if isinstance(img, str):
                photos.append(img)
            elif isinstance(img, dict):
                photos.append(img.get("url", ""))
    else:
        photos = []
    photos = [p for p in photos if p]

    keywords = recipe.get("keywords", "")
    if isinstance(keywords, str):
        tags = [k.strip() for k in keywords.split(",") if k.strip()]
    elif isinstance(keywords, list):
        tags = keywords
    else:
        tags = []

    return {
        "title":       recipe.get("name", ""),
        "description": recipe.get("description", ""),
        "prep_time":   _parse_duration(recipe.get("prepTime", "")),
        "cook_time":   _parse_duration(recipe.get("cookTime", "")),
        "total_time":  _parse_duration(recipe.get("totalTime", "")),
        "servings":    str(yield_val),
        "ingredients": ingredients,
        "method":      method,
        "notes":       [],
        "photos":      photos,
        "tags":        tags,
        "course":      recipe.get("recipeCategory", ""),
        "cuisine":     recipe.get("recipeCuisine", ""),
        "source":      "json-ld",
    }


# ---------------------------------------------------------------------------
# Tier 2 — Heuristic HTML fallback
# ---------------------------------------------------------------------------

_INGREDIENT_RE = re.compile(r"ingredient", re.IGNORECASE)
_METHOD_RE     = re.compile(r"instruction|method|direction|step|preparation", re.IGNORECASE)
_NOTES_RE      = re.compile(r"note|tip|hint|variation", re.IGNORECASE)


def _attrs(tag: Tag) -> str:
    classes = " ".join(tag.get("class", []))
    tag_id  = tag.get("id", "")
    return f"{classes} {tag_id}".lower()


def _list_items(container: Tag) -> list[str]:
    return [
        li.get_text(" ", strip=True)
        for li in container.find_all("li")
        if li.get_text(strip=True)
    ]


def _find_section(soup: BeautifulSoup, pattern: re.Pattern) -> list[str]:
    for tag in soup.find_all(True):
        if not isinstance(tag, Tag):
            continue
        if pattern.search(_attrs(tag)):
            if tag.name in ("ul", "ol"):
                items = _list_items(tag)
                if items:
                    return items
            elif tag.name in ("div", "section", "aside"):
                items = _list_items(tag)
                if items:
                    return items

    for heading in soup.find_all(re.compile(r"^h[1-6]$")):
        if pattern.search(heading.get_text()):
            sibling = heading.find_next_sibling()
            while sibling:
                if isinstance(sibling, Tag) and sibling.name in ("ul", "ol"):
                    return _list_items(sibling)
                sibling = sibling.find_next_sibling()
    return []


def extract_from_html(html: str) -> dict:
    soup = BeautifulSoup(html, "html.parser")

    h1 = soup.find("h1")
    title = h1.get_text(strip=True) if isinstance(h1, Tag) else ""

    main = soup.find("main") or soup.find("article") or soup
    first_p = main.find("p") if isinstance(main, Tag) else None
    description = first_p.get_text(strip=True) if isinstance(first_p, Tag) else ""

    return {
        "title":       title,
        "description": description,
        "prep_time":   "",
        "cook_time":   "",
        "total_time":  "",
        "servings":    "",
        "ingredients": _find_section(soup, _INGREDIENT_RE),
        "method":      _find_section(soup, _METHOD_RE),
        "notes":       _find_section(soup, _NOTES_RE),
        "photos":      [],
        "tags":        [],
        "course":      "",
        "cuisine":     "",
        "source":      "html-heuristic",
    }


# ---------------------------------------------------------------------------
# Scrape entry point
# ---------------------------------------------------------------------------

def scrape_recipe(url: str) -> RecipeData | None:
    try:
        html = get_html(url)
    except RuntimeError as e:
        print(f"[error] {e}")
        return None

    data = extract_from_json_ld(html) or extract_from_html(html)
    return RecipeData(url=url, **data)


# ---------------------------------------------------------------------------
# Markdown writer
# ---------------------------------------------------------------------------

def _safe_filename(title: str) -> str:
    """Turn a recipe title into a safe filename slug."""
    slug = title.lower()
    slug = re.sub(r"[^\w\s-]", "", slug)
    slug = re.sub(r"[\s_]+", "-", slug).strip("-")
    return slug or "recipe"


def save_as_markdown(recipe: RecipeData, filename: str | None = None) -> str:
    """
    Write the recipe to a .md file with YAML frontmatter.
    Returns the path of the created file.
    """
    filename = filename or _safe_filename(recipe["title"])
    md = MdUtils(file_name=filename)

    # ---- YAML frontmatter ----
    md.write("---\n")

    frontmatter: dict = {
        "course":      recipe.get("course", ""),
        "cuisine":     recipe.get("cuisine", ""),
        "prep-time":   recipe["prep_time"],
        "cook-time":   recipe["cook_time"],
        "total-time":  recipe["total_time"],
        "servings":    recipe["servings"],
        "tags":        recipe.get("tags", []),
        "url":         recipe["url"],
        "repeat":     "biweekly",
    }

    for key, value in frontmatter.items():
        if isinstance(value, list):
            if value:
                md.write(f"{key}:\n")
                for item in value:
                    md.write(f"  - {item}\n")
        else:
            if value:
                md.write(f'{key}: "{value}"\n')

    md.write("---\n")

    # ---- Title ----
    md.new_header(level=1, title=recipe["title"], add_table_of_contents="n")

    # ---- Description ----
    if recipe.get("description"):
        md.write(f"\n{recipe['description']}\n")

    # ---- Ingredients ----
    md.new_header(level=1, title="Ingredients", add_table_of_contents="n")
    if recipe["ingredients"]:
        md.new_list(recipe["ingredients"])
    else:
        md.write("_No ingredients found._\n")

    # ---- Method ----
    md.new_header(level=1, title="Method", add_table_of_contents="n")
    if recipe["method"]:
        md.new_list(recipe["method"], marked_with="1")
    else:
        md.write("_No method found._\n")

    # ---- Photos ----
    md.new_header(level=1, title="Photos", add_table_of_contents="n")
    if recipe.get("photos"):
        for photo_url in recipe["photos"]:
            md.write(f"![]({photo_url})\n")
    else:
        md.write("_No photos._\n")

    # ---- Notes ----
    if recipe.get("notes"):
        md.new_header(level=1, title="Notes", add_table_of_contents="n")
        md.new_list(recipe["notes"])

    md.create_md_file()

    # Strip leading blank lines so YAML frontmatter starts on line 1
    out_path = f"{filename}.md"
    with open(out_path, "r") as f:
        content = f.read()
    with open(out_path, "w") as f:
        f.write(content.lstrip("\n"))

    return out_path


# ---------------------------------------------------------------------------
# Network
# ---------------------------------------------------------------------------

def add_recipe_to_network(recipe: RecipeData, network_file):
    return


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    test_url = "https://www.bbcgoodfood.com/recipes/super-green-tofu-curry"
    urls = sys.argv[1:] or [test_url]

    for url in urls:
        print(f"\nScraping: {url}")
        recipe = scrape_recipe(url)

        if not recipe:
            print("  Failed — skipping.")
            continue

        print(f"  Title:       {recipe['title']}")
        print(f"  Ingredients: {len(recipe['ingredients'])} found")
        print(f"  Steps:       {len(recipe['method'])} found")
        print(f"  Source:      {recipe['source']}")

        path = save_as_markdown(recipe)
        print(f"  Saved →  {path}")
        print("Ingrdients:", recipe["ingredients"])