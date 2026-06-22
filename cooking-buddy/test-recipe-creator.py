import unittest
from recipeCreator import (
    create_recipe
)


class TestCrawl(unittest.TestCase):
    def test_create_recipe_basic(self):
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

        create_recipe(
            filename="Rice",
            title="Rice",
            properties=properties,
            ingredients=ingredients,
            method=method,
            photos=photos,
            notes=notes,
        )
if __name__ == "__main__":
    unittest.main()