"""HTML көмекші функциялары."""
import re

from bs4 import BeautifulSoup

# Сайттың "қаңқасы" — мәзір, тақырып, футер, сайдбар: мақала мазмұны емес
CHROME_TAGS = ["nav", "header", "footer", "aside"]
MIN_MAIN_REGION_LEN = 200  # <article>/<main> мәтіні осыдан қысқа болса, бүкіл бет алынады
MIN_H1_TITLE_LEN = 8


def clean_ws(text: str | None) -> str:
    """Барлық бос орындарды бір бос орынға айналдырады."""
    return re.sub(r"\s+", " ", text or "").strip()


def make_soup(raw_html: str) -> BeautifulSoup:
    try:
        return BeautifulSoup(raw_html, "lxml")
    except Exception:
        return BeautifulSoup(raw_html, "html.parser")


def soup_to_text(soup: BeautifulSoup) -> str:
    """Беттің көрінетін мәтіні. Назар аударыңыз: soup ішіндегі қызметтік тегтер өшіріледі."""
    for tag in soup(["script", "style", "noscript", "svg", "nav", "footer", "header"]):
        tag.decompose()
    return clean_ws(soup.get_text(" ", strip=True))


def copy_soup(element) -> BeautifulSoup:
    """Элементтің жеке көшірмесі: оны өзгерту бастапқы бетке әсер етпейді."""
    return make_soup(str(element))


def main_region(soup: BeautifulSoup):
    """Мақала орналасқан бөлік: мәтіні ең көп <article>, болмаса <main>, болмаса бүкіл бет.

    Бірінші емес, ең үлкені алынады: tengrinews.kz-та бірінші <main> — тақырыптағы мәзір.
    """
    for name in ("article", "main"):
        best_el, best_len = None, 0
        for el in soup.find_all(name):
            el_len = len(el.get_text(" ", strip=True))
            if el_len > best_len:
                best_el, best_len = el, el_len
        if best_el is not None and best_len >= MIN_MAIN_REGION_LEN:
            return best_el
    return soup


def extract_title_from_soup(soup: BeautifulSoup, fallback: str = "") -> str:
    """Тақырып: og:title, болмаса <h1>, болмаса <title>."""
    og = soup.find("meta", attrs={"property": "og:title"})
    if og and clean_ws(og.get("content")):
        return clean_ws(og["content"])
    h1 = soup.find("h1")
    if h1 and len(clean_ws(h1.get_text(" ", strip=True))) >= MIN_H1_TITLE_LEN:
        return clean_ws(h1.get_text(" ", strip=True))
    if soup.title and clean_ws(soup.title.string):
        return clean_ws(soup.title.string)
    return fallback
