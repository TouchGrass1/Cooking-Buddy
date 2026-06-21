from typing import TypedDict
from urllib.parse import urlparse, urljoin
import requests
from bs4 import BeautifulSoup, Tag

class PageData(TypedDict):
    url: str
    heading: str
    first_paragraph: str
    outgoing_links: list[str]
    image_urls: list[str]


def normalize_url(url: str) -> str:
    parsed_url = urlparse(url)
    full_path = f"{parsed_url.netloc}{parsed_url.path}"
    full_path = full_path.rstrip("/")
    return full_path.lower()

def get_heading_from_html(html: str) -> str:
    soup = BeautifulSoup(html, "html.parser")
    h_tag = soup.find("h1") or soup.find("h2")
    return h_tag.get_text(strip=True) if isinstance(h_tag, Tag) else ""

def get_first_paragraph_from_html(html: str) -> str:
    soup = BeautifulSoup(html, "html.parser")

    main_section = soup.find("main")
    if isinstance(main_section, Tag):
        first_p = main_section.find("p")
    else:
        first_p = soup.find("p")

    return first_p.get_text(strip=True) if isinstance(first_p, Tag) else ""

def get_ingredeints_from_html(html: str):
    ingredients = []
    soup = BeautifulSoup(html, "html.parser")
    list_tag = soup.find_all("li")
    lst2 = soup.css.select(".ingredients-list__item-quantity")
    for li in list_tag:
        try:
            class_attr = li['class'][0]
            if "ingredients" in class_attr:
                ingredients.append(li.get_text(strip=True))
        except (KeyError, IndexError):
            pass
    return ingredients

def extract_page_data(html: str, page_url: str) -> PageData:
    return {
        "url": page_url,
        "heading": get_heading_from_html(html),
        #"first_paragraph": get_first_paragraph_from_html(html),
        "lists": get_ingredeints_from_html(html)
    }

def get_html(url: str) -> str:
    try:
        response = requests.get(url, headers={"User-Agent": "BootCrawler/1.0"})
    except Exception as e:
        raise Exception(f"network error while fetching {url}: {e}")

    if response.status_code > 399:
        raise Exception(f"got HTTP error: {response.status_code} {response.reason}")

    content_type = response.headers.get("content-type", "")
    if "text/html" not in content_type:
        raise Exception(f"got non-HTML response: {content_type}")

    return response.text

def crawl_page(
    base_url: str,
) -> dict[str, PageData]:
    
    page_data = {}

    normalized_url = normalize_url(base_url)

    print(f"crawling {base_url}")
    html = safe_get_html(base_url)
    if html is None:
        return page_data

    page_info = extract_page_data(html, base_url)
    page_data[normalized_url] = page_info

    return page_data


def safe_get_html(url: str) -> str | None:
    try:
        return get_html(url)
    except Exception as e:
        print(f"{e}")
        return None