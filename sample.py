import os
import re
import time
import json
import math
import random
import logging
import traceback
from dataclasses import dataclass, asdict
from typing import List, Dict, Optional, Tuple, Set

import pandas as pd
import numpy as np
from selenium.webdriver.chrome.service import Service
from slugify import slugify
from fake_useragent import UserAgent

from selenium import webdriver
from selenium.webdriver.firefox.options import Options as FirefoxOptions
from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from webdriver_manager.firefox import GeckoDriverManager

# -------------------------- CONFIG --------------------------

TARGET_BRAND_HANDLE = "sherrihill"  # Official handle
MIN_UNIQUE_INFLUENCERS = 100        # stop after reaching this many
OUTPUT_CSV = "sherri_hill_collabs.csv"
OUTPUT_JSON = "sherri_hill_collabs.json"
TOP_PLOT = "top_influencers.png"
LOG_FILE = "run.log"

# Sources to mine:
START_URLS = [
    f"https://www.instagram.com/{TARGET_BRAND_HANDLE}/",           # brand page (posts + reels)
    f"https://www.instagram.com/{TARGET_BRAND_HANDLE}/tagged/",    # people tagging brand
    "https://www.instagram.com/explore/tags/sherrihill/",          # common hashtag
    "https://www.instagram.com/explore/tags/sherri_hill/",         # variant hashtag
]

# Engagement scoring function weights
WEIGHT_LIKES = 1.0
WEIGHT_COMMENTS = 3.0
WEIGHT_VIEWS = 0.10  # reels typically dwarf likes; use small weight

# Safety: max posts to open per source to avoid rate-limits
MAX_POSTS_PER_SOURCE = 100
MAX_TOTAL_POSTS = 200

# Humanlike delays (randomised)
def human_wait(a=1.0, b=2.5):
    time.sleep(random.uniform(a, b))

def long_pause(a=3.5, b=7.0):
    time.sleep(random.uniform(a, b))

# -------------------------- LOGGING --------------------------

logging.basicConfig(
    filename=LOG_FILE,
    level=logging.INFO,
    format="%(asctime)s - %(levelname)s - %(message)s"
)
console = logging.getLogger(__name__)
console.setLevel(logging.INFO)

# -------------------------- MODELS --------------------------

@dataclass
class InfluencerPost:
    influencer_username: str
    post_reel_link: str
    likes: int
    comments: int
    views: int
    caption: str
    followers: int
    total_posts: int
    following: int
    engagement_score: float

# -------------------------- DRIVER --------------------------

# A small list of user-agents (instead of fake_useragent)
USER_AGENTS = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:118.0) Gecko/20100101 Firefox/118.0",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 13.4; rv:117.0) Gecko/20100101 Firefox/117.0",
    "Mozilla/5.0 (X11; Ubuntu; Linux x86_64; rv:116.0) Gecko/20100101 Firefox/116.0"
]

def build_firefox_driver(headless: bool = False) -> webdriver.Firefox:
    opts = FirefoxOptions()
    if headless:
        opts.add_argument("-headless")

    # Firefox profile setup
    profile = webdriver.FirefoxProfile()
    profile.set_preference("privacy.trackingprotection.enabled", True)
    profile.set_preference("privacy.donottrackheader.enabled", True)
    profile.set_preference("dom.webnotifications.enabled", False)
    profile.set_preference("media.navigator.enabled", False)
    profile.set_preference("geo.enabled", False)

    # Pick a random user agent
    user_agent = random.choice(USER_AGENTS)
    profile.set_preference("general.useragent.override", user_agent)

    # Attach profile to options (Selenium 4.6+ way)
    opts.profile = profile

    # Use Service instead of executable_path
    service = Service(GeckoDriverManager().install())

    driver = webdriver.Firefox(
        service=service,
        options=opts
    )
    driver.set_page_load_timeout(45)
    driver.set_script_timeout(45)
    return driver


# -------------------------- HELPERS --------------------------

def safe_get_text(el) -> str:
    try:
        return el.text.strip()
    except Exception:
        return ""

def parse_count_from_text(text: str) -> int:
    if not text:
        return 0
    t = text.lower().replace(",", "").strip()
    # handle abbreviations like 1.2k, 3.4m
    m = re.match(r"([\d\.]+)\s*([km]?)", t)
    if m:
        val = float(m.group(1))
        suf = m.group(2)
        if suf == "k":
            return int(val * 1_000)
        if suf == "m":
            return int(val * 1_000_000)
        return int(val)
    # last resort: digits only
    digits = re.findall(r"\d+", t.replace(",", ""))
    return int(digits[0]) if digits else 0

def scroll_slowly(driver, how_many=6):
    for _ in range(how_many):
        driver.execute_script("window.scrollBy(0, document.body.scrollHeight * 0.4);")
        human_wait(1.2, 2.3)

def accept_cookies_if_any(driver):
    try:
        btns = driver.find_elements(By.XPATH, "//button[contains(., 'Allow')] | //button[contains(., 'Accept')]")
        if btns:
            btns[0].click()
            human_wait()
    except Exception:
        pass

def human_typing(el, text):
    for ch in text:
        el.send_keys(ch)
        time.sleep(random.uniform(0.04, 0.12))

def wait_css(driver, css, timeout=15):
    return WebDriverWait(driver, timeout).until(
        EC.presence_of_element_located((By.CSS_SELECTOR, css))
    )

def element_exists(driver, by, sel, timeout=5):
    try:
        WebDriverWait(driver, timeout).until(EC.presence_of_element_located((by, sel)))
        return True
    except Exception:
        return False

# -------------------------- LOGIN --------------------------

def manual_login(driver):
    driver.get("https://www.instagram.com/accounts/login/")
    print("👉 Please log in manually (username, password, OTP if asked).")
    print("👉 After logging in, press ENTER here in the terminal to continue...")

    input()  # wait for user confirmation

    try:
        WebDriverWait(driver, 60).until(
            EC.presence_of_element_located((
                By.CSS_SELECTOR,
                "svg[aria-label='Home'], input[placeholder='Search']"
            ))
        )
        print("✅ Login detected, continuing with scraping...")
    except Exception:
        print("⚠️ Could not confirm login. Script will still try to continue.")

def wait_for_manual_login(driver, timeout=120):
    driver.get("https://www.instagram.com/accounts/login/")
    print("👉 Please log in manually in the browser window...")
    try:
        WebDriverWait(driver, timeout).until(
            EC.presence_of_element_located((By.CSS_SELECTOR, "svg[aria-label='Home'], input[placeholder='Search']"))
        )
        print("✅ Login detected, continuing with scraping...")
    except Exception:
        print("⚠️ Timeout reached — could not confirm login. Script will still try to continue.")

# -------------------------- DISCOVERY --------------------------

def collect_post_urls_from_grid(driver, max_count=3) -> List[str]:
    """Grab post/reel permalinks from a grid page."""
    urls = set()
    # Thumbnails are <a> links under article main section
    last_size = -1
    attempts = 0
    while len(urls) < max_count and attempts < 12:
        anchors = driver.find_elements(By.XPATH, "//a[contains(@href, '/p/') or contains(@href, '/reel/')]")
        for a in anchors:
            href = a.get_attribute("href")
            if "/p/" in href or "/reel/" in href:
                urls.add(href.split("?")[0])
        if len(urls) == last_size:
            attempts += 1
        else:
            attempts = 0
        last_size = len(urls)
        scroll_slowly(driver, how_many=2)
    return list(urls)[:max_count]

# -------------------------- COLLAB DETECTION --------------------------

def is_sherri_hill_collab(driver) -> bool:
    """
    Heuristics:
    1) 'Paid partnership with Sherri Hill' label present
    2) Post header shows both creator and @sherrihill as collaborator
    3) Caption contains explicit brand partnership tags like #ad with @sherrihill OR paid partnership aria labels
    """
    page = driver.page_source.lower()

    # 1) Paid partnership
    if "paid partnership" in page and "sherri" in page and "hill" in page:
        return True

    # 2) Header having both creators (collab posts show two creators)
    try:
        header_links = driver.find_elements(By.XPATH, "//header//a[contains(@href,'/')]")
        handles = {safe_get_text(a).lstrip("@").lower() for a in header_links if safe_get_text(a)}
        if TARGET_BRAND_HANDLE in handles:
            return True
    except Exception:
        pass

    # 3) Caption checks
    try:
        cap_el = driver.find_element(By.XPATH, "//div[contains(@role,'dialog')]//div[contains(@class, 'x1i10hfl') or contains(@class,'_a9zs') or contains(@class,'_a9zr')]")
        caption = safe_get_text(cap_el).lower()
        if "@sherrihill" in caption or "#sherrihill" in caption or "paid partnership" in caption or "#ad" in caption:
            return True
    except Exception:
        # fallback to page text scan
        if "@sherrihill" in page or "#sherrihill" in page:
            return True

    return False

# -------------------------- METRIC EXTRACTION --------------------------

def extract_post_metrics(driver, full_like_scroll: bool = False) -> Tuple[int, int, int, str, str]:
    influencer_username = ""
    caption = ""
    likes = comments = views = 0

    # --- Influencer username ---
    try:
        # First attempt: standard header
        header_a = driver.find_element(By.XPATH, "//header//a[contains(@href,'/')]")
        influencer_username = safe_get_text(header_a).strip().lstrip("@")
    except Exception:
        try:
            # Second attempt: inside reels/dialog header
            header_a = driver.find_element(By.XPATH, "//div[@role='dialog']//header//a[contains(@href,'/')]")
            influencer_username = safe_get_text(header_a).strip().lstrip("@")
        except Exception:
            try:
                # Last fallback: first non-brand, non-audio <a>
                anchors = driver.find_elements(By.XPATH, "//a[contains(@href,'/')]")
                for a in anchors:
                    text = safe_get_text(a).strip()
                    if text and text.lower() not in ["original audio"] and TARGET_BRAND_HANDLE not in text.lower():
                        influencer_username = text.lstrip("@")
                        break
            except Exception:
                influencer_username = ""

    # --- Caption ---
    try:
        cap_el = driver.find_elements(By.XPATH, "//span[contains(@class,'x193iq5w')]")
        long_texts = [safe_get_text(e) for e in cap_el if len(safe_get_text(e)) > 10]
        if long_texts:
            caption = long_texts[0]
    except Exception:
        pass

    # --- Likes ---
    try:
        like_el = driver.find_elements(By.XPATH, "//span[contains(text(),'like') or contains(text(),'Like')]")
        if like_el and not full_like_scroll:
            likes = parse_count_from_text(safe_get_text(like_el[0]))
    except Exception:
        pass

    # --- Views (for reels) ---
    try:
        view_el = driver.find_elements(By.XPATH, "//span[contains(text(),'views') or contains(text(),'Views')]")
        if view_el:
            views = parse_count_from_text(safe_get_text(view_el[0]))
    except Exception:
        pass

    # --- Comments ---
    try:
        comment_spans = driver.find_elements(By.XPATH, "//ul//span")
        comments = len([c for c in comment_spans if safe_get_text(c)])
    except Exception:
        pass

    return likes, comments, views, caption.strip(), influencer_username

def get_full_likes_count(driver, max_scrolls: int = 100) -> int:
    """
    Scrolls the likes modal (/liked_by/) until all liker usernames are loaded,
    then returns the total count.
    """
    try:
        modal_xpath = "//div[@role='dialog']"
        WebDriverWait(driver, 15).until(
            EC.presence_of_element_located((By.XPATH, modal_xpath))
        )

        last_height = 0
        scrolls = 0

        while scrolls < max_scrolls:
            driver.execute_script(
                "arguments[0].scrollTop = arguments[0].scrollHeight",
                driver.find_element(By.XPATH, modal_xpath)
            )
            time.sleep(1.2)

            liker_spans = driver.find_elements(By.XPATH, "//a[contains(@href,'/')]/span")
            new_height = len(liker_spans)

            if new_height == last_height:
                break

            last_height = new_height
            scrolls += 1

        return last_height

    except Exception as e:
        logging.error(f"Error extracting full likes count: {e}")
        return 0

def extract_profile_metrics(driver, username: str) -> Tuple[int, int, int]:
    """Return (followers, total_posts, following) for a creator."""
    url = f"https://www.instagram.com/{username.strip('/')}/"
    driver.get(url)
    accept_cookies_if_any(driver)
    WebDriverWait(driver, 20).until(EC.presence_of_element_located((By.TAG_NAME, "body")))
    long_pause(2.2, 3.6)

    # Counters usually appear as: Posts, Followers, Following in a row
    followers = total_posts = following = 0
    try:
        # Grab all numbers in the header area
        counters = driver.find_elements(By.XPATH, "//ul//li//span | //ul//li//a//span")
        texts = [safe_get_text(c) for c in counters if safe_get_text(c)]
        # Extract the biggest three numbers (heuristic)
        nums = []
        for t in texts:
            n = parse_count_from_text(t)
            if n > 0:
                nums.append(n)
        nums_sorted = sorted(nums, reverse=True)
        if len(nums_sorted) >= 3:
            # Followers is usually the largest
            followers = nums_sorted[0]
            following = nums_sorted[1]
            total_posts = nums_sorted[2]
        else:
            # Backup: search labels
            page = driver.page_source
            m1 = re.search(r'([\d\.,kKmM]+)\s+followers', page, re.I)
            m2 = re.search(r'([\d\.,kKmM]+)\s+following', page, re.I)
            m3 = re.search(r'([\d\.,kKmM]+)\s+posts', page, re.I)
            if m1: followers = parse_count_from_text(m1.group(1))
            if m2: following = parse_count_from_text(m2.group(1))
            if m3: total_posts = parse_count_from_text(m3.group(1))

    except Exception:
        pass

    return followers, total_posts, following

def compute_engagement(likes: int, comments: int, views: int) -> float:
    return WEIGHT_LIKES * likes + WEIGHT_COMMENTS * comments + WEIGHT_VIEWS * views

# -------------------------- MAIN --------------------------

def main():
    # username = os.getenv("IG_USERNAME") or input("Instagram username: ").strip()
    # password = os.getenv("IG_PASSWORD") or input("Instagram password: ").strip()

    driver = build_firefox_driver(headless=False)
    try:
        manual_login(driver)
        human_wait(2.0, 3.5)

        collected: List[InfluencerPost] = []
        seen_posts: Set[str] = set()
        seen_influencers: Set[str] = set()

        for src in START_URLS:
            if len(collected) >= MIN_UNIQUE_INFLUENCERS or len(seen_posts) >= MAX_TOTAL_POSTS:
                break

            logging.info(f"Opening source: {src}")
            driver.get(src)
            accept_cookies_if_any(driver)
            WebDriverWait(driver, 25).until(EC.presence_of_element_located((By.TAG_NAME, "body")))
            long_pause()

            urls = collect_post_urls_from_grid(driver, max_count=MAX_POSTS_PER_SOURCE)
            random.shuffle(urls)

            for post_url in urls:
                if post_url in seen_posts:
                    continue
                seen_posts.add(post_url)

                # open post in dialog by click (keeps session stable) when possible:
                try:
                    driver.get(post_url)
                    WebDriverWait(driver, 10).until(
                        EC.presence_of_element_located((
                            By.XPATH,
                            "//article | //main | //div[@role='dialog']"
                        ))
                    )
                    human_wait(1.2, 2.4)
                except Exception:
                    logging.warning(f"Skipping broken/private: {post_url}")
                    continue

                # Extract metrics
                try:
                    likes, comments, views, caption, influencer_username = extract_post_metrics(driver)
                    if not influencer_username:
                        # fallback: parse from URL path owner? Not available reliably—skip
                        logging.info(f"No influencer username found for {post_url}, skipping.")
                        continue

                    # Clean username
                    influencer_username = influencer_username.replace("@", "").strip()
                    if influencer_username.lower() == TARGET_BRAND_HANDLE.lower():
                        # Brand-owned post; skip—we need the influencer
                        continue

                    # Get profile metrics (with small delay)
                    followers, total_posts, following = extract_profile_metrics(driver, influencer_username)

                    engagement = compute_engagement(likes, comments, views)

                    item = InfluencerPost(
                        influencer_username=influencer_username,
                        post_reel_link=post_url,
                        likes=int(likes),
                        comments=int(comments),
                        views=int(views),
                        caption=caption,
                        followers=int(followers),
                        total_posts=int(total_posts),
                        following=int(following),
                        engagement_score=float(round(engagement, 2))
                    )
                    collected.append(item)
                    seen_influencers.add(influencer_username.lower())

                    logging.info(f"Collected: @{influencer_username} | {post_url} | E={item.engagement_score}")

                    if len(seen_influencers) >= MIN_UNIQUE_INFLUENCERS:
                        break

                    # polite delays
                    human_wait(1.0, 2.0)
                except Exception as e:
                    logging.error(f"Error on {post_url}: {e}")
                    continue

            if len(seen_influencers) >= MIN_UNIQUE_INFLUENCERS:
                break

        # Deduplicate by influencer+link
        rows = []
        seen_key = set()
        for it in collected:
            key = (it.influencer_username.lower(), it.post_reel_link)
            if key in seen_key:
                continue
            seen_key.add(key)
            rows.append(asdict(it))

        df = pd.DataFrame(rows)

        # Clean/standardize
        if not df.empty:
            # Remove broken metrics (zeros are allowed but filter obviously wrong)
            df["influencer_username"] = df["influencer_username"].str.strip()
            df["post_reel_link"] = df["post_reel_link"].str.strip()
            df["caption"] = df["caption"].fillna("").str.replace(r"\s+", " ", regex=True).str.strip()

            for col in ["likes", "comments", "views", "followers", "total_posts", "following"]:
                df[col] = pd.to_numeric(df[col], errors="coerce").fillna(0).astype(int)
            df["engagement_score"] = pd.to_numeric(df["engagement_score"], errors="coerce").fillna(0).astype(float)

            # Remove completely inaccessible/broken links (heuristic: empty caption + all zeros)
            df = df[~((df["likes"]==0) & (df["comments"]==0) & (df["views"]==0) & (df["caption"]==""))]

            # Keep only first occurrence per influencer (best engagement) or keep all? Task wants sorting by the post found.
            # We'll keep all, then sort; for *final* list of 100 influencers, keep top per influencer.
            df.sort_values("engagement_score", ascending=False, inplace=True)

            # Select top 100 unique influencers (if more gathered)
            df_unique = df.drop_duplicates(subset=["influencer_username"], keep="first").head(MIN_UNIQUE_INFLUENCERS)

            # Save final deliverables (exact field order)
            cols = ["influencer_username","post_reel_link","likes","comments","views","caption","followers","total_posts","following","engagement_score"]
            df_unique.to_csv(OUTPUT_CSV, index=False, columns=cols)
            df_unique.to_json(OUTPUT_JSON, orient="records", force_ascii=False, indent=2)

            # Optional viz of top performers
            try:
                import matplotlib.pyplot as plt
                top = df_unique.head(20)
                plt.figure(figsize=(10, 6))
                plt.barh(top["influencer_username"][::-1], top["engagement_score"][::-1])
                plt.title("Top 20 Sherri Hill Collaborators by Engagement Score")
                plt.xlabel("Engagement Score")
                plt.ylabel("Influencer")
                plt.tight_layout()
                plt.savefig(TOP_PLOT, dpi=200)
                plt.close()
            except Exception as e:
                logging.warning(f"Plot failed: {e}")

            print(f"\nSaved {len(df_unique)} influencers to {OUTPUT_CSV} and {OUTPUT_JSON}")
        else:
            print("\nNo results collected. It may be due to login, rate limits, or UI changes.")

    except Exception as e:
        logging.error("Fatal error:\n" + traceback.format_exc())
        print("Run failed, see run.log")
    finally:
        try:
            driver.quit()
        except Exception:
            pass

if __name__ == "__main__":
    main()

