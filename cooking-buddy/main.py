import sys
from crawl import crawl_page

def main() -> None:
    base_url = str(input("Enter URL: "))
    print(f"fetching recipe from: {base_url}...")

    page_data = crawl_page(base_url)
    print(page_data)

    sys.exit(0)
if __name__ == "__main__":
    main()