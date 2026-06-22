from mdutils.mdutils import MdUtils

def create_recipe(filename, title, properties, ingredients, method, photos=None, notes=None):
    """
    Build a recipe markdown file with YAML frontmatter.

    filename:    output filename, no extension (e.g. 'Rice')
    title:       recipe title, used as the H1 (e.g. 'Rice')
    properties:  dict of frontmatter fields. Values can be strings or lists
                 (lists are rendered as YAML sequences, e.g. tags).
    ingredients: list of ingredient strings, e.g. ['Rice - 100g', 'Water - 250 ml']
    method:      list of method step strings, rendered as a numbered list
    photos:      optional list of photo urls/paths
    notes:       optional list of note strings
    """
    md = MdUtils(file_name=filename)

    # --- YAML frontmatter ---
    md.write("---\n")
    for key, value in properties.items():
        if isinstance(value, list):
            md.write(f"{key}:\n")
            for item in value:
                md.write(f"  - {item}\n")
        else:
            md.write(f'{key}: "{value}"\n')
    md.write("---\n")

    # --- Title ---
    md.new_header(level=1, title=title, add_table_of_contents='n')

    # --- Ingredients ---
    md.new_header(level=1, title="Ingredients", add_table_of_contents='n')
    md.new_list(ingredients)

    # --- Method ---
    md.new_header(level=1, title="Method", add_table_of_contents='n')
    md.new_list(method, marked_with='1')

    # --- Photos ---
    md.new_header(level=1, title="Photos", add_table_of_contents='n')
    if photos:
        for photo in photos:
            md.write(f"{photo}\n")

    # --- Notes ---
    if notes:
        md.new_header(level=1, title="Notes", add_table_of_contents='n')
        md.new_list(notes)

    md.create_md_file()

    # MdUtils pads the file with a few leading blank lines even when no
    # document title/TOC is used. Strip those so the YAML frontmatter
    # starts on line 1, as required by most static-site / Obsidian parsers.
    out_path = f"{filename}.md"
    with open(out_path, "r") as f:
        content = f.read()
    with open(out_path, "w") as f:
        f.write(content.lstrip("\n"))


if __name__ == "__main__":
    properties = {
        "course": "main",
        "cuisine": "indian",
        "time": "5",
        "tags": ["indian", "lunch"],
    }
    ingredients = ["Rice - 100g", "Water - 250 ml"]
    method = ["Boil water", "Add Rice"]
    photos = ["img url"]
    notes = [
        "Add salt to increase boiling temp of water",
        "Wash rice before adding to boiling water",
    ]

    # create_recipe(
    #     filename="Rice",
    #     title="Rice",
    #     properties=properties,
    #     ingredients=ingredients,
    #     method=method,
    #     photos=photos,
    #     notes=notes,
    # )